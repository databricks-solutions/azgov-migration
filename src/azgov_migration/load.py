#!/usr/bin/env python3
"""Load the JSON Lines files of assess.py into Delta tables.

The load job of the bundle target new runs this file as a Python task:

  load.py --root /Workspace/.../files/out --catalog CATALOG --schema SCHEMA

It reads each findings.jsonl, rules.jsonl, resources.jsonl, and cluster_specs.jsonl below --root, for example
out/<workspace>/findings.jsonl, and it replaces the tables assessment_findings, assessment_rules,
assessment_resources, and assessment_cluster_specs. It uses only the Python standard library and the Spark session of
the Databricks runtime.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# The columns of each table, in the order of the files that assess.py writes.
TABLES = {
    "findings": [("run_id", "string"), ("workspace", "string"), ("rule_id", "string"), ("title", "string"),
                 ("severity", "string"), ("stage", "int"), ("source", "string"), ("object_type", "string"),
                 ("object_name", "string"), ("address", "string"), ("block_path", "string"), ("file", "string"),
                 ("line", "int"), ("detail", "string"), ("recommendation", "string"), ("doc_url", "string")],
    "rules": [("run_id", "string"), ("workspace", "string"), ("rule_id", "string"), ("title", "string"),
              ("severity", "string"), ("stage", "int"), ("findings", "int"), ("effort_hours", "double"),
              ("assessed", "boolean")],
    "resources": [("run_id", "string"), ("workspace", "string"), ("resource_type", "string"), ("address", "string"),
                  ("file", "string"), ("line", "int")],
    "cluster_specs": [("run_id", "string"), ("workspace", "string"), ("address", "string"), ("block_path", "string"),
                      ("spark_version", "string"), ("node_type_id", "string"), ("driver_node_type_id", "string"),
                      ("data_security_mode", "string"), ("file", "string"), ("line", "int")],
}


def read_rows(root: str, name: str) -> list[dict]:
    """The rows of all files with this name below root."""
    rows = []
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        if f"{name}.jsonl" in files:
            with open(os.path.join(folder, f"{name}.jsonl"), encoding="utf-8") as f:
                rows += [json.loads(line) for line in f if line.strip()]
    return rows


def to_tuple(row: dict, columns: list[tuple[str, str]]) -> tuple:
    """The values of a row in the order and the types of the columns."""
    out = []
    for column, kind in columns:
        v = row.get(column)
        if v is not None:
            if kind == "string" and not isinstance(v, str):
                v = json.dumps(v) if isinstance(v, (list, dict)) else str(v)
            elif kind == "int":
                v = int(v)
            elif kind == "double":
                v = float(v)
            elif kind == "boolean":
                v = bool(v)
        out.append(v)
    return tuple(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, help="The folder with the output folders of assess.py")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--schema", required=True)
    args = parser.parse_args(argv)

    tables = {name: read_rows(args.root, name) for name in TABLES}
    if not tables["rules"]:
        sys.exit(f"No rules.jsonl below {args.root}. Run assess.py with --out out/<workspace>, and deploy again.")

    from pyspark.sql import SparkSession  # in the Databricks runtime, not a dependency of the package

    spark = SparkSession.builder.getOrCreate()
    for name, columns in TABLES.items():
        schema = ", ".join(f"`{c}` {kind}" for c, kind in columns)
        df = spark.createDataFrame([to_tuple(r, columns) for r in tables[name]], schema=schema)
        table = f"`{args.catalog}`.`{args.schema}`.`assessment_{name}`"
        df.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(table)
        print(f"{table}: {len(tables[name])} rows")
    workspaces = sorted({r["workspace"] for r in tables["rules"]})
    print(f"Loaded {len(workspaces)} workspaces: {', '.join(workspaces)}")
    return 0


if __name__ == "__main__":
    # Do not call sys.exit() on success: the Python task of a Databricks job reports each SystemExit as a failure.
    main()
