# Databricks notebook source
# MAGIC %md
# MAGIC # Run the assessment
# MAGIC
# MAGIC Copies the export and the inventory from `assessment_root` to local disk, runs `assess.py`, and copies the report
# MAGIC to `assessment_root/report`. The notebook exits with the contents of `summary.json`, so a script that starts the
# MAGIC job can read the summary from the run output.

# COMMAND ----------

import json
import os
import sys
import tempfile


def bundle_dir(dbutils):
    """Return the local path of the src folder of the bundle (the parent of the folder of this notebook)."""
    ctx = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
    notebook_path = ctx.notebookPath().get()
    return os.path.dirname(os.path.dirname("/Workspace" + notebook_path))


def exists(dbutils, path):
    try:
        dbutils.fs.ls(path)
        return True
    except Exception:  # noqa: BLE001
        return False


def main(dbutils):
    widgets = {"assessment_root": "dbfs:/FileStore/azgov-migration/assessment", "workspace_name": "",
               "new_node_types_path": "", "new_spark_versions_path": ""}
    for key, default in widgets.items():
        dbutils.widgets.text(key, default)
    p = {key: dbutils.widgets.get(key).strip() for key in widgets}
    root = p["assessment_root"].rstrip("/")

    here = bundle_dir(dbutils)
    if here not in sys.path:
        sys.path.insert(0, here)
    from azgov_migration import assess

    local = tempfile.mkdtemp(prefix="assess-")
    args = ["--rules", os.path.join(here, "azgov_migration", "rules.toml"), "--out", os.path.join(local, "report")]
    for name, flag in (("export", "--export-dir"), ("inventory", "--inventory-dir")):
        if exists(dbutils, f"{root}/{name}"):
            dbutils.fs.cp(f"{root}/{name}", f"file:{local}/{name}", True)
            args += [flag, f"{local}/{name}"]
    if len(args) == 4:
        raise RuntimeError(f"Found neither {root}/export nor {root}/inventory.")
    if p["new_node_types_path"]:
        dbutils.fs.cp(p["new_node_types_path"], f"file:{local}/node-types-new.json")
        args += ["--new-node-types", f"{local}/node-types-new.json"]
    if p["new_spark_versions_path"]:
        dbutils.fs.cp(p["new_spark_versions_path"], f"file:{local}/spark-versions-new.json")
        args += ["--new-spark-versions", f"{local}/spark-versions-new.json"]
    if p["workspace_name"]:
        args += ["--workspace-name", p["workspace_name"]]

    assess.main(args)
    dbutils.fs.rm(f"{root}/report", True)
    dbutils.fs.cp(f"file:{local}/report", f"{root}/report", True)
    with open(f"{local}/report/summary.json") as f:
        summary = json.load(f)
    print(f"Wrote the report to {root}/report")
    dbutils.notebook.exit(json.dumps(summary))


# COMMAND ----------

if __name__ == "__main__":
    main(dbutils)  # noqa: F821 - dbutils is defined in Databricks notebooks
