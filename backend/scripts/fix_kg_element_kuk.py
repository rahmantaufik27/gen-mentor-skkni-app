"""
Repair the SKKNI structure in the knowledge graph (fix-knowledge-question-base).

Problem (found 2026-11-22, all six units): every ElementCompetency was linked to
EVERY PerformanceCriterion (KUK) of its unit, and the element headings
("Elemen N - <name>:") were stored as PerformanceCriterion nodes as well.

Rule used: KUK "n.m ..." belongs to element n; element n is the element whose
text matches the heading node "Elemen n - <element text>".

Changes (one transaction):
  * delete every HAS_PERFORMANCE_CRITERION link that breaks the rule
  * DETACH DELETE the heading nodes (they are not KUK)
  * set ElementCompetency.nomor = n

Not changed: the ASSESSED_BY links (KUK -> question). Every KUK is still linked
to every question of its unit; which question tests which KUK is not in the data.

Usage (from backend/, backend venv):
  python scripts/fix_kg_element_kuk.py plan      # dry run
  python scripts/fix_kg_element_kuk.py apply     # backup, apply, verify
Restore with scripts/restore_kg_element_kuk.py <backup.json>.
"""

import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.neo4j_service import get_neo4j_service  # noqa: E402

DB = "fix-knowledge-question-base"
BACKUP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kg_backups")

neo = get_neo4j_service()
driver = neo._get_driver()


def read(cypher, **params):
    with driver.session(database=DB) as s:
        return [r.data() for r in s.run(cypher, params)]


def norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def make_plan():
    plan = []
    for u in read("MATCH (cu:CompetencyUnit) RETURN cu.kode AS kode ORDER BY kode"):
        kode = u["kode"]
        els = read("MATCH (:CompetencyUnit {kode:$k})-[:HAS_ELEMENT]->(e:ElementCompetency) "
                   "RETURN elementId(e) AS id, e.text AS text, e.nomor AS nomor", k=kode)
        pcs = read("MATCH (:CompetencyUnit {kode:$k})-[:HAS_ELEMENT]->(:ElementCompetency)-[:HAS_PERFORMANCE_CRITERION]->(pc:PerformanceCriterion) "
                   "RETURN DISTINCT elementId(pc) AS id, pc.text AS text", k=kode)
        links = read("MATCH (:CompetencyUnit {kode:$k})-[:HAS_ELEMENT]->(e:ElementCompetency)-[r:HAS_PERFORMANCE_CRITERION]->(pc:PerformanceCriterion) "
                     "RETURN elementId(e) AS e, elementId(pc) AS pc, e.text AS e_text, pc.text AS pc_text, properties(r) AS props", k=kode)
        number_to_el, headings, keep, problems = {}, [], set(), []
        for p in pcs:
            m = re.match(r"^\s*elemen\s*(\d+)\s*\W*\s*(.*?)\s*:?\s*$", p["text"] or "", re.I)
            if not m:
                continue
            headings.append(p)
            name = norm(m.group(2))
            match = [e for e in els if norm(e["text"]) == name or name.startswith(norm(e["text"])) or norm(e["text"]).startswith(name)]
            if len(match) == 1:
                number_to_el[int(m.group(1))] = match[0]
            else:
                problems.append(f"heading '{p['text']}' matches {len(match)} elements")
        heading_ids = {h["id"] for h in headings}
        for p in pcs:
            if p["id"] in heading_ids:
                continue
            m = re.match(r"^\s*(\d+)\.\d+", p["text"] or "")
            if not m or int(m.group(1)) not in number_to_el:
                problems.append(f"KUK without a usable number: {p['text']}")
                continue
            keep.add((number_to_el[int(m.group(1))]["id"], p["id"]))
        existing = {(l["e"], l["pc"]) for l in links}
        plan.append({
            "unit": kode,
            "remove": [l for l in links if (l["e"], l["pc"]) not in keep],
            "headings": headings,
            "numbers": [{"id": e["id"], "text": e["text"], "nomor": num, "old_nomor": e["nomor"]} for num, e in sorted(number_to_el.items())],
            "keep": len(keep), "missing": len(keep - existing), "problems": problems,
        })
    return plan


def counts():
    """What the app sees: questions and reference materials per unit."""
    out = {}
    for u in read("MATCH (cu:CompetencyUnit) RETURN cu.kode AS kode ORDER BY kode"):
        k = u["kode"]
        out[k] = {"questions": len(neo._query_completeknowledgebase_questions([k])),
                  "materials": len(neo.get_existing_learning_materials(k))}
    out["_all_test_questions"] = len(neo.get_all_test_questions())
    return out


def backup(plan):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    heading_rels = {}
    for unit in plan:
        for h in unit["headings"]:
            heading_rels[h["id"]] = read(
                "MATCH (h) WHERE elementId(h) = $id "
                "OPTIONAL MATCH (h)-[r]-(o) "
                "RETURN labels(h) AS labels, properties(h) AS props, type(r) AS type, startNode(r) = h AS outgoing, "
                "elementId(o) AS other, labels(o) AS other_labels, properties(r) AS rel_props", id=h["id"])
    path = os.path.join(BACKUP_DIR, f"kg_element_kuk_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"database": DB, "created": datetime.now().isoformat(), "plan": plan, "heading_nodes": heading_rels},
                  f, ensure_ascii=False, indent=1, default=str)
    return path


def apply(plan):
    def tx_fn(tx):
        removed = deleted = numbered = 0
        for unit in plan:
            for l in unit["remove"]:
                res = tx.run("MATCH (e)-[r:HAS_PERFORMANCE_CRITERION]->(pc) WHERE elementId(e) = $e AND elementId(pc) = $pc "
                             "DELETE r RETURN count(*) AS n", e=l["e"], pc=l["pc"]).single()
                removed += res["n"]
            for h in unit["headings"]:
                res = tx.run("MATCH (h:PerformanceCriterion) WHERE elementId(h) = $id DETACH DELETE h RETURN count(*) AS n", id=h["id"]).single()
                deleted += res["n"]
            for e in unit["numbers"]:
                tx.run("MATCH (e:ElementCompetency) WHERE elementId(e) = $id SET e.nomor = $n", id=e["id"], n=e["nomor"])
                numbered += 1
        return removed, deleted, numbered

    with driver.session(database=DB) as s:
        return s.execute_write(tx_fn)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "plan"
    plan = make_plan()
    for u in plan:
        print(f"{u['unit']}: remove {len(u['remove'])} links, delete {len(u['headings'])} heading nodes, "
              f"number {len(u['numbers'])} elements, keep {u['keep']} (missing {u['missing']}), problems {u['problems'] or 'none'}")
    if any(u["problems"] or u["missing"] for u in plan):
        sys.exit("Stopping: the plan has problems or missing links; nothing was changed.")
    if mode != "apply":
        sys.exit(0)
    before = counts()
    path = backup(plan)
    print("backup:", path)
    removed, deleted, numbered = apply(plan)
    print(f"applied: removed {removed} links, deleted {deleted} heading nodes, numbered {numbered} elements")
    after = counts()
    print("app-visible counts (before -> after):")
    ok = True
    for k in before:
        same = before[k] == after[k]
        ok &= same
        print(f"  {k}: {before[k]} -> {after[k]} {'OK' if same else 'CHANGED'}")
    print("verification:", "all counts unchanged" if ok else "COUNTS CHANGED, consider restoring from the backup")
