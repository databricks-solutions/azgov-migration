"""Local command: write the bronze rows of the exports as JSON Lines files, one file for each table.

Usage:
  azgov-migration bronze --export-root export --out out [--spark-versions FILE] [--node-types FILE]

Use it to look at the rows before a deploy, or to test the conversion without Databricks.
"""
import argparse
import datetime
import json
import os
import sys
import uuid

from . import bronze, hcl


def main(argv=None):
    ap = argparse.ArgumentParser(prog="azgov-migration")
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("bronze", help="write the bronze rows as JSON Lines files")
    b.add_argument("--export-root", required=True, help="the folder with one subfolder for each export")
    b.add_argument("--out", required=True, help="the folder for the .jsonl files")
    b.add_argument("--spark-versions", help="JSON from GET /api/2.0/clusters/spark-versions (new workspace)")
    b.add_argument("--node-types", help="JSON from GET /api/2.0/clusters/list-node-types (new workspace)")
    a = ap.parse_args(argv)

    def load(path):
        return json.loads(hcl.read_text(path)) if path else None

    load_id = uuid.uuid4().hex
    loaded_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        tables = bronze.build(a.export_root, load_id, loaded_at, load(a.spark_versions), load(a.node_types))
    except (FileNotFoundError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    os.makedirs(a.out, exist_ok=True)
    for table, rows in tables.items():
        with open(os.path.join(a.out, f"{table}.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")
        print(f"{table}: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
