"""Fake spark, dbutils, and REST objects for testing inventory_notebook.py without a Databricks workspace."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace


class Row(tuple):
    def __new__(cls, fields: dict):
        row = super().__new__(cls, fields.values())
        row._fields = fields
        return row

    def asDict(self):  # noqa: N802 - matches pyspark.sql.Row
        return dict(self._fields)


class Result:
    def __init__(self, rows):
        self._rows = rows

    def collect(self):
        return list(self._rows)


def describe_rows(info: dict):
    rows = [Row({"col_name": "id", "data_type": "bigint", "comment": None}),
            Row({"col_name": "", "data_type": "", "comment": ""}),
            Row({"col_name": "# Detailed Table Information", "data_type": "", "comment": ""})]
    rows += [Row({"col_name": k, "data_type": v, "comment": ""}) for k, v in info.items()]
    return rows


# Hive metastore: database -> table -> DESCRIBE TABLE EXTENDED details
TABLES = {
    "default": {
        "scratch": {"Type": "MANAGED", "Provider": "delta", "Location": "dbfs:/user/hive/warehouse/scratch"},
    },
    "sales": {
        "orders": {"Type": "EXTERNAL", "Provider": "delta", "Location": "dbfs:/mnt/lake/bronze/orders"},
        "customers": {"Type": "MANAGED", "Provider": "delta", "Location": "dbfs:/mnt/lake/silver/customers"},
        "legacy_csv": {"Type": "EXTERNAL", "Provider": "csv",
                       "Location": "abfss://raw@lake.dfs.core.usgovcloudapi.net/legacy"},
        "serde": {"Type": "EXTERNAL", "Provider": "hive",
                  "Location": "abfss://raw@lake.dfs.core.usgovcloudapi.net/serde"},
        "orders_v": {"Type": "VIEW", "View Text": "SELECT * FROM sales.orders"},
        "broken": None,  # DESCRIBE fails
    },
}
SIZES = {"scratch": 2 * 1024**3, "orders": 10 * 1024**3, "customers": 5 * 1024**3}


class FakeSpark:
    def __init__(self, table_acl: bool = False, spark_version: str = "13.3.x-scala2.12"):
        self.table_acl = table_acl
        self.conf = SimpleNamespace(get=lambda key, default=None: {
            "spark.databricks.clusterUsageTags.sparkVersion": spark_version,
            "spark.databricks.clusterUsageTags.dataSecurityMode": "SINGLE_USER",
        }.get(key, default))

    def sql(self, query: str):
        q = " ".join(query.split())
        if q == "SHOW DATABASES":
            return Result([Row({"databaseName": d}) for d in sorted(TABLES)])
        if m := re.fullmatch(r"DESCRIBE DATABASE EXTENDED `(.+)`", q):
            return Result([Row({"k": "Location", "v": f"dbfs:/user/hive/warehouse/{m.group(1)}.db"}),
                           Row({"k": "Owner", "v": "admin"})])
        if m := re.fullmatch(r"SHOW TABLES IN `(.+)`", q):
            db = m.group(1)
            return Result([Row({"database": db, "tableName": t, "isTemporary": False}) for t in TABLES[db]])
        if m := re.fullmatch(r"SHOW USER FUNCTIONS IN `(.+)`", q):
            return Result([Row({"function": "spark_catalog.sales.mask_email"})] if m.group(1) == "sales" else [])
        if m := re.fullmatch(r"DESCRIBE TABLE EXTENDED `(.+)`\.`(.+)`", q):
            info = TABLES[m.group(1)][m.group(2)]
            if info is None:
                raise RuntimeError("Path does not exist: abfss://gone@old.dfs.core.usgovcloudapi.net/broken\nstack")
            return Result(describe_rows(info))
        if m := re.fullmatch(r"DESCRIBE DETAIL `(.+)`\.`(.+)`", q):
            return Result([Row({"sizeInBytes": SIZES.get(m.group(2), 1024), "numFiles": 3})])
        if q.startswith("SHOW GRANTS ON"):
            if not self.table_acl:
                raise RuntimeError("Table Access Control is not enabled on this cluster.")
            if q == "SHOW GRANTS ON CATALOG hive_metastore":
                return Result([Row({"Principal": "admins", "ActionType": "OWN", "ObjectType": "CATALOG$",
                                    "ObjectKey": ""})])
            if q == "SHOW GRANTS ON TABLE hive_metastore.`sales`.`orders`":
                return Result([
                    Row({"Principal": "analysts", "ActionType": "SELECT", "ObjectType": "TABLE",
                         "ObjectKey": "`hive_metastore`.`sales`.`orders`"}),
                    # SHOW GRANTS also returns grants on the parent database; the notebook drops them.
                    Row({"Principal": "analysts", "ActionType": "USAGE", "ObjectType": "DATABASE",
                         "ObjectKey": "`hive_metastore`.`sales`"}),
                ])
            if q == "SHOW GRANTS ON DATABASE hive_metastore.`sales`":
                return Result([Row({"Principal": "analysts", "ActionType": "USAGE", "ObjectType": "DATABASE",
                                    "ObjectKey": "`hive_metastore`.`sales`"})])
            return Result([])
        raise AssertionError(f"Unexpected query: {query}")


FileInfo = SimpleNamespace
DBFS = {
    "dbfs:/": [FileInfo(path="dbfs:/FileStore/", size=0), FileInfo(path="dbfs:/databricks/", size=0),
               FileInfo(path="dbfs:/mnt/", size=0), FileInfo(path="dbfs:/tmp/", size=0),
               FileInfo(path="dbfs:/user/", size=0), FileInfo(path="dbfs:/root.txt", size=10)],
    "dbfs:/FileStore/": [FileInfo(path="dbfs:/FileStore/raw/", size=0),
                         FileInfo(path="dbfs:/FileStore/azgov-migration/", size=0)],
    "dbfs:/FileStore/raw/": [FileInfo(path="dbfs:/FileStore/raw/sales.csv", size=3 * 1024**2),
                             FileInfo(path="dbfs:/FileStore/raw/2024/", size=0)],
    "dbfs:/FileStore/raw/2024/": [FileInfo(path="dbfs:/FileStore/raw/2024/jan.csv", size=1024**2)],
    "dbfs:/FileStore/azgov-migration/": [FileInfo(path="dbfs:/FileStore/azgov-migration/inventory/", size=0)],
    "dbfs:/FileStore/azgov-migration/inventory/": [],
    "dbfs:/databricks/": [FileInfo(path="dbfs:/databricks/init/", size=0)],
    "dbfs:/databricks/init/": [FileInfo(path="dbfs:/databricks/init/legacy.sh", size=200)],
    "dbfs:/tmp/": [],
    "dbfs:/user/": [FileInfo(path="dbfs:/user/hive/", size=0)],
    "dbfs:/user/hive/": [FileInfo(path="dbfs:/user/hive/warehouse/", size=0)],
}


class FakeDbutils:
    def __init__(self, out_dir: Path, params: dict | None = None):
        self.out_dir = out_dir
        self.params = params or {}
        self.written: dict[str, str] = {}
        defaults = {}

        def text(key, default):
            defaults[key] = default

        def get(key):
            return self.params.get(key, defaults[key])

        def put(path, content, overwrite):
            assert overwrite is True
            self.written[path] = content
            name = path.rsplit("/", 1)[-1]
            (self.out_dir / name).write_text(content)

        def ls(path):
            if path not in DBFS:
                raise RuntimeError(f"java.io.FileNotFoundException: {path}")
            return DBFS[path]

        mounts = [SimpleNamespace(mountPoint="/mnt/lake", source="abfss://lake@lakeacct.dfs.core.usgovcloudapi.net/"),
                  SimpleNamespace(mountPoint="/mnt/lake/silver",
                                  source="abfss://silver@lakeacct.dfs.core.usgovcloudapi.net/data"),
                  SimpleNamespace(mountPoint="/databricks-datasets", source="databricks-datasets")]
        ctx = SimpleNamespace(apiUrl=lambda: SimpleNamespace(get=lambda: "https://adb-1.2.databricks.azure.us"),
                              apiToken=lambda: SimpleNamespace(get=lambda: "test-token"))
        self.widgets = SimpleNamespace(text=text, get=get)
        self.fs = SimpleNamespace(put=put, ls=ls, mounts=lambda: mounts)
        self.notebook = SimpleNamespace(entry_point=SimpleNamespace(
            getDbutils=lambda: SimpleNamespace(notebook=lambda: SimpleNamespace(getContext=lambda: ctx))))


NOW_MS = 1_765_000_000_000
DAY_MS = 86_400_000


class FakeApi:
    def __init__(self, host, token, session=None):
        assert host.startswith("https://") and token

    def get(self, path, params=None):
        params = params or {}
        if path == "/api/2.1/jobs/list":
            return {"jobs": [
                {"job_id": 111, "creator_user_name": "a@example.com", "settings": {"name": "Nightly ETL"}},
                {"job_id": 222, "creator_user_name": "b@example.com",
                 "settings": {"name": "Paused", "schedule": {"pause_status": "PAUSED"}}},
            ]}
        if path == "/api/2.1/jobs/runs/list":
            if params["job_id"] == 111:
                return {"runs": [{"start_time": NOW_MS - 2 * DAY_MS}]}
            return {"runs": [{"start_time": NOW_MS - 400 * DAY_MS}]}
        if path == "/api/2.0/clusters/list":
            return {"clusters": [
                {"cluster_id": "0123-456789", "cluster_name": "Shared Autoscaling", "cluster_source": "UI",
                 "state": "TERMINATED", "spark_version": "10.4.x-scala2.12", "node_type_id": "Standard_DS3_v2"},
                {"cluster_id": "0123-job", "cluster_name": "job-111-run-1", "cluster_source": "JOB"},
            ]}
        if path == "/api/2.0/secrets/scopes/list":
            return {"scopes": [
                {"name": "lake", "backend_type": "DATABRICKS"},
                {"name": "kv", "backend_type": "AZURE_KEYVAULT",
                 "keyvault_metadata": {"dns_name": "https://kv-legacy.vault.usgovcloudapi.net/", "resource_id": "x"}},
            ]}
        if path == "/api/2.0/global-init-scripts":
            return {"scripts": [{"name": "certs", "enabled": True, "position": 0}]}
        if path == "/api/2.0/mlflow/experiments/search":
            if params.get("page_token") is None:
                return {"experiments": [{"experiment_id": "1", "name": "/Users/a/exp", "lifecycle_stage": "active"}],
                        "next_page_token": "p2"}
            return {"experiments": [{"experiment_id": "2", "name": "/Users/a/old", "lifecycle_stage": "deleted"}]}
        if path == "/api/2.0/mlflow/registered-models/search":
            return {"registered_models": [{"name": "churn", "latest_versions": [{"version": "3"}]}]}
        raise AssertionError(f"Unexpected API call: {path}")

    def paginate(self, path, key, params=None):
        params = dict(params or {})
        while True:
            body = self.get(path, params)
            yield from body.get(key, [])
            if not body.get("next_page_token"):
                return
            params["page_token"] = body["next_page_token"]
