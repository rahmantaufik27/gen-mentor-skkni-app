"""
Copy the GAMASKILL knowledge graph from the local Neo4j (two databases) into ONE target
database, e.g. a fresh Neo4j Community server reached through an SSH tunnel.

What is copied
  * every node and relationship of the local KG database ("fix-knowledge-question-base"):
    competency structure, learning materials, and the question bank;
  * from the local app database ("neo4j"): only the Unit nodes, the catalogue Concept nodes
    and their HAS_CONCEPT relationships (used by the Materials pages).
What is NOT copied
  * User nodes and MASTERY relationships (the target starts with no learners);
  * legacy Evaluation / Answer / Option / Level nodes.

Usage (target must be empty unless --force):
  ssh -N -L 17687:127.0.0.1:7687 srvllm@<server> &
  python scripts/copy_kg_to_server.py --target bolt://127.0.0.1:17687 --target-user neo4j \
         --target-password-file <file> [--dry-run]
Source credentials come from backend/neo4j.ini. No credential is printed.
"""
import argparse
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from neo4j import GraphDatabase  # noqa: E402

from config.neo4j_config import Neo4jConfig  # noqa: E402

KG_DB = "fix-knowledge-question-base"
APP_DB = "neo4j"
TMP_LABEL = "_KgCopy"
BATCH = 500


def esc(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def read_source(drv):
    """Return (nodes, rels). nodes: [(key, labels, props)], rels: [(type, start_key, end_key, props)]."""
    nodes, rels = [], []
    with drv.session(database=KG_DB) as s:
        for r in s.run("MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"):
            nodes.append(("kg:" + r["id"], sorted(r["labels"]), dict(r["props"])))
        for r in s.run("MATCH (a)-[r]->(b) RETURN type(r) AS t, elementId(a) AS a, elementId(b) AS b, properties(r) AS props"):
            rels.append((r["t"], "kg:" + r["a"], "kg:" + r["b"], dict(r["props"])))
    with drv.session(database=APP_DB) as s:
        for r in s.run("MATCH (u:Unit) RETURN elementId(u) AS id, labels(u) AS labels, properties(u) AS props"):
            nodes.append(("app:" + r["id"], sorted(r["labels"]), dict(r["props"])))
        for r in s.run("MATCH (u:Unit)-[h:HAS_CONCEPT]->(c:Concept) "
                       "RETURN elementId(u) AS a, elementId(c) AS b, labels(c) AS labels, properties(c) AS cprops, properties(h) AS props"):
            nodes.append(("app:" + r["b"], sorted(r["labels"]), dict(r["cprops"])))
            rels.append(("HAS_CONCEPT", "app:" + r["a"], "app:" + r["b"], dict(r["props"])))
    # a Concept could be reached from two units; keep one copy of each node
    seen, unique = set(), []
    for n in nodes:
        if n[0] not in seen:
            seen.add(n[0])
            unique.append(n)
    return unique, rels


def summarize(nodes, rels):
    by_label, by_type = defaultdict(int), defaultdict(int)
    for _, labels, _ in nodes:
        for l in labels:
            by_label[l] += 1
    for t, *_ in rels:
        by_type[t] += 1
    return dict(by_label), dict(by_type)


def write_target(drv, db, nodes, rels):
    with drv.session(database=db) as s:
        s.run(f"CREATE INDEX kg_copy_key IF NOT EXISTS FOR (n:{TMP_LABEL}) ON (n._key)").consume()
        s.run("CALL db.awaitIndexes()").consume()
        groups = defaultdict(list)
        for key, labels, props in nodes:
            groups[tuple(labels)].append({"key": key, "props": props})
        for labels, rows in groups.items():
            lab = ":".join(esc(l) for l in labels + (TMP_LABEL,))
            for i in range(0, len(rows), BATCH):
                s.run(f"UNWIND $rows AS row CREATE (n:{lab}) SET n = row.props, n._key = row.key",
                      rows=rows[i:i + BATCH]).consume()
        rgroups = defaultdict(list)
        for t, a, b, props in rels:
            rgroups[t].append({"a": a, "b": b, "props": props})
        for t, rows in rgroups.items():
            for i in range(0, len(rows), BATCH):
                s.run(f"UNWIND $rows AS row MATCH (a:{TMP_LABEL} {{_key: row.a}}) MATCH (b:{TMP_LABEL} {{_key: row.b}}) "
                      f"CREATE (a)-[r:{esc(t)}]->(b) SET r = row.props", rows=rows[i:i + BATCH]).consume()
        s.run(f"MATCH (n:{TMP_LABEL}) REMOVE n._key, n:{TMP_LABEL}").consume()
        s.run("DROP INDEX kg_copy_key IF EXISTS").consume()


def count_target(drv, db):
    with drv.session(database=db) as s:
        lab = {r["l"]: r["c"] for r in s.run("MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c")}
        typ = {r["t"]: r["c"] for r in s.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")}
    return lab, typ


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="bolt URI of the target server, e.g. bolt://127.0.0.1:17687")
    ap.add_argument("--target-user", default="neo4j")
    ap.add_argument("--target-password-file", required=True)
    ap.add_argument("--target-db", default="neo4j")
    ap.add_argument("--dry-run", action="store_true", help="read and report only; write nothing")
    ap.add_argument("--force", action="store_true", help="allow writing into a non-empty target database")
    args = ap.parse_args()

    src = Neo4jConfig().get_connection_params()
    sdrv = GraphDatabase.driver(src["uri"], auth=(src["user"], src["password"]))
    nodes, rels = read_source(sdrv)
    sdrv.close()
    src_lab, src_typ = summarize(nodes, rels)
    print(f"source: {len(nodes)} nodes, {len(rels)} relationships")
    for k in sorted(src_lab):
        print(f"  {k}: {src_lab[k]}")

    with open(args.target_password_file, encoding="utf-8") as f:
        tpw = f.read().strip()
    tdrv = GraphDatabase.driver(args.target, auth=(args.target_user, tpw))
    tdrv.verify_connectivity()
    with tdrv.session(database=args.target_db) as s:
        existing = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
    print(f"target {args.target_db}: {existing} nodes before copy")
    if existing and not args.force:
        sys.exit("target is not empty; stopping (use --force to write anyway)")
    if args.dry_run:
        print("dry run: nothing written")
        tdrv.close()
        return

    write_target(tdrv, args.target_db, nodes, rels)
    lab, typ = count_target(tdrv, args.target_db)
    tdrv.close()
    ok = all(lab.get(k, 0) == v for k, v in src_lab.items()) and all(typ.get(k, 0) == v for k, v in src_typ.items())
    print(f"target after copy: {sum(typ.values())} relationships; labels and types match source: {ok}")
    if not ok:
        for k, v in src_lab.items():
            if lab.get(k, 0) != v:
                print(f"  label {k}: source {v}, target {lab.get(k, 0)}")
        for k, v in src_typ.items():
            if typ.get(k, 0) != v:
                print(f"  type {k}: source {v}, target {typ.get(k, 0)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
