"""
Controller for Learning Reflection endpoints.

Thin pass-through to ReflectionService, matching the other controllers'
convention of normalizing exceptions into {"success": False, "error": ...}.
"""

from typing import Dict, Optional

from services.reflection_service import ReflectionService


class ReflectionController:
    """Controller for reflection questions + entries."""

    def __init__(self, reflection_service: ReflectionService):
        self.reflection_service = reflection_service

    def _safe(self, fn, *args) -> Dict:
        try:
            return fn(*args)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_questions(self) -> Dict:
        return self._safe(self.reflection_service.get_questions)

    def list_entries(self, user_id: str) -> Dict:
        return self._safe(self.reflection_service.list_entries, user_id)

    def save_entry(self, user_id: str, entry_id: Optional[str], unit_code: Optional[str], answers: Dict) -> Dict:
        return self._safe(self.reflection_service.save_entry, user_id, entry_id, unit_code, answers)

    def set_followup(self, user_id: str, entry_id: str, status: str) -> Dict:
        return self._safe(self.reflection_service.set_followup, user_id, entry_id, status)
