"""
Undo scripts/fix_kg_element_kuk.py from its backup file: recreates the deleted
heading nodes (with their properties and relationships) and the removed
HAS_PERFORMANCE_CRITERION links, and restores ElementCompetency.nomor.

Usage (from backend/, backend venv):
  python scripts/restore_kg_element_kuk.py kg_backups/kg_element_kuk_<timestamp>.json
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.neo4j_service import get_neo4j_service  # noqa: E402

backup = json.load(open(sys.argv[1], encoding="utf-8"))
DB = backup["database"]
driver = get_neo4j_service()._get_driver()


def tx_fn(tx):
    restored_links = restored_nodes = 0
    new_ids = {}
    # heading nodes and their relationships (other nodes keep their elementIds)
    for old_id, rels in backup["heading_nodes"].items():
        first = rels[0]
        label = ":".join(f"`{l}`" for l in first["labels"])
        node = tx.run(f"CREATE (h:{label}) SET h = $props RETURN elementId(h) AS id", props=first["props"]).single()
        new_ids[old_id] = node["id"]
        restored_nodes += 1
        for r in rels:
            if not r["type"]:
                continue
            arrow = "(h)-[x:`{t}`]->(o)" if r["outgoing"] else "(o)-[x:`{t}`]->(h)"
            tx.run(f"MATCH (h) WHERE elementId(h) = $h MATCH (o) WHERE elementId(o) = $o "
                   f"CREATE {arrow.format(t=r['type'])} SET x = $props",
                   h=node["id"], o=r["other"], props=r["rel_props"] or {})
    # removed links between elements and real KUK (links to headings were recreated above)
    for unit in backup["plan"]:
        heading_ids = {h["id"] for h in unit["headings"]}
        for l in unit["remove"]:
            if l["pc"] in heading_ids:
                continue
            tx.run("MATCH (e) WHERE elementId(e) = $e MATCH (pc) WHERE elementId(pc) = $pc "
                   "MERGE (e)-[x:HAS_PERFORMANCE_CRITERION]->(pc) SET x += $props",
                   e=l["e"], pc=l["pc"], props=l.get("props") or {})
            restored_links += 1
        for e in unit["numbers"]:
            if e["old_nomor"] is None:
                tx.run("MATCH (e) WHERE elementId(e) = $id REMOVE e.nomor", id=e["id"])
            else:
                tx.run("MATCH (e) WHERE elementId(e) = $id SET e.nomor = $n", id=e["id"], n=e["old_nomor"])
    return restored_nodes, restored_links


with driver.session(database=DB) as s:
    nodes, links = s.execute_write(tx_fn)
print(f"restored {nodes} heading nodes and {links} element-KUK links")
