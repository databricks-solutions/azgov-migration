"""Job entry point: load the exports into the bronze Delta tables.

Usage (a python_wheel_task in the refresh job):
  load_bronze --export-root /Workspace/.../files/export --catalog CATALOG --schema SCHEMA

The task runs in the new workspace. It reads the exports that the bundle uploaded, and it gets the runtime versions
and the node types of the new workspace with read-only API calls. Each run replaces the bronze tables.
"""
import argparse
import datetime
import uuid

from . import bronze


def main(argv=None):
    ap = argparse.ArgumentParser(prog="load_bronze")
    ap.add_argument("--export-root", required=True)
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--schema", required=True)
    a = ap.parse_args(argv)

    # These modules are in the Databricks runtime. They are not dependencies of the package.
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.runtime import spark

    w = WorkspaceClient()
    load_id = uuid.uuid4().hex
    loaded_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    tables = bronze.build(a.export_root, load_id, loaded_at,
                          spark_versions=w.clusters.spark_versions().as_dict(),
                          node_types=w.clusters.list_node_types().as_dict())
    if not tables["bronze_exports"]:
        raise SystemExit(f"No exports with .tf files in {a.export_root}")
    for table, rows in tables.items():
        cols = bronze.columns(table)
        df = spark.createDataFrame([tuple(r.get(c) for c in cols) for r in rows], schema=bronze.SCHEMAS[table])
        name = f"`{a.catalog}`.`{a.schema}`.`{table}`"
        df.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(name)
        print(f"{name}: {len(rows)} rows")
    print(f"load_id {load_id}: {len(tables['bronze_exports'])} exports")


if __name__ == "__main__":
    main()
