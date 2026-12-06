"""
Ollama-backed LLMProvider (default: qwen3:4b-instruct on a local Ollama server).

Uses only the standard library (urllib) so it adds no new dependency to the
backend. Configurable entirely via environment variables so switching host
or model needs no code change:

    OLLAMA_HOST    default http://localhost:11434
    OLLAMA_MODEL   default qwen3:4b-instruct
    OLLAMA_NUM_CTX     default 8192 (context window sent with every request)
    OLLAMA_NUM_PREDICT default 4096 (output cap; a capped reply has done_reason "length")
    OLLAMA_TIMEOUT default 480 (seconds, per chat request). Raised twice:
                   120 -> 240 -> 480. A direct /api/chat timing probe on
                   this machine measured ~12 tokens/sec generation
                   (eval_duration) on this CPU-only 4B model - there's no
                   GPU acceleration here, so that's a hard throughput
                   ceiling, not transient load. The DETAILED learning
                   material prompts in materials_service.py can easily run
                   2000-4000+ output tokens, which is 170-330+s of pure
                   generation time alone at that rate, on top of several
                   more seconds evaluating the long (~6k-token) reference
                   prompt. 480s gives headroom above the worst realistic
                   case; it does not make generation itself any faster -
                   only a faster model/host or shorter requested output
                   would do that.
"""

import json
import os
import urllib.error
import urllib.request
from typing import Dict, List, Optional

from services.llm.base import LLMProvider, LLMProviderError


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class OllamaProvider(LLMProvider):
    """Talks to a local Ollama server's /api/chat endpoint."""

    def __init__(
        self,
        host: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.model = model or os.environ.get("OLLAMA_MODEL", "qwen3:4b-instruct")
        try:
            self.timeout = timeout if timeout is not None else float(os.environ.get("OLLAMA_TIMEOUT", "480"))
        except ValueError:
            self.timeout = 480.0
        # Context window and output cap, sent with every request (0 = leave Ollama's default).
        # With the server default of 4,096 tokens a Stage-4 prompt plus its material can
        # overflow the window; Ollama then shifts the context, the instructions and the turn
        # markers drop out, and the model may never emit its end token (it invents a new user
        # turn and keeps writing until the timeout). 8,192 holds the longest measured prompt +
        # material (~5,750 tokens); 4,096 output tokens is above every measured material
        # (max ~3,400) and stops a runaway generation in about 100 s instead of 480 s.
        self.num_ctx = _env_int("OLLAMA_NUM_CTX", 8192)
        self.num_predict = _env_int("OLLAMA_NUM_PREDICT", 4096)
        self.last_done_reason = None
        self.last_counts = {}

    @property
    def name(self) -> str:
        return f"ollama:{self.model}"

    def is_available(self) -> bool:
        try:
            req = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False

    def chat(self, messages: List[Dict[str, str]]) -> str:
        request = {"model": self.model, "messages": messages, "stream": False}
        options = {k: v for k, v in (("num_ctx", self.num_ctx), ("num_predict", self.num_predict)) if v > 0}
        if options:
            request["options"] = options
        payload = json.dumps(request).encode("utf-8")

        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise LLMProviderError(self._http_error_message(e)) from e
        except urllib.error.URLError as e:
            raise LLMProviderError(
                f"Could not reach Ollama at {self.host} - is it running? "
                f"Start it with `ollama serve` and pull the model with "
                f"`ollama pull {self.model}`. ({e.reason})"
            ) from e
        except TimeoutError as e:
            raise LLMProviderError(
                f"The assistant took too long to respond (over {self.timeout:.0f}s). Please try again."
            ) from e
        except Exception as e:
            raise LLMProviderError(f"Unexpected error talking to Ollama: {e}") from e

        self.last_done_reason = body.get("done_reason")     # "stop", or "length" at the output cap
        self.last_counts = {"prompt": body.get("prompt_eval_count"), "output": body.get("eval_count")}
        content = (body.get("message") or {}).get("content", "").strip()
        if not content:
            raise LLMProviderError("The assistant returned an empty response. Please try again.")
        return content

    def _http_error_message(self, err: "urllib.error.HTTPError") -> str:
        """Turn Ollama's JSON error body into a friendly message (e.g. model not pulled)."""
        detail = ""
        try:
            detail = (json.loads(err.read().decode("utf-8")) or {}).get("error", "")
        except Exception:
            pass
        if err.code == 404 or "not found" in detail.lower():
            return (
                f"The model '{self.model}' isn't available on Ollama. "
                f"Pull it first with `ollama pull {self.model}`."
            )
        return f"Ollama returned an error (HTTP {err.code}): {detail or err.reason}"
