# Databricks notebook source
# MAGIC %md
# MAGIC # Legacy workspace inventory
# MAGIC
# MAGIC Collects the parts of a legacy workspace that the exporter does not export: Hive metastore tables, views, and
# MAGIC functions, table access control grants, DBFS mounts, DBFS root usage, job and cluster activity, secret scope
# MAGIC backends, global init scripts, and MLflow objects. `assess.py` reads the output.
# MAGIC
# MAGIC **Requirements**
# MAGIC
# MAGIC - Databricks Runtime 13.3 LTS or above.
# MAGIC - Run as a workspace admin, on a single user or no-isolation cluster. To collect table access control grants, run
# MAGIC   the `grants` section again on a cluster with table access control (`LEGACY_TABLE_ACL`).
# MAGIC - The notebook only reads from the workspace. It writes only to `output_path`.
# MAGIC
# MAGIC **Parameters**
# MAGIC
# MAGIC | Parameter | Default | Meaning |
# MAGIC |---|---|---|
# MAGIC | `output_path` | `dbfs:/FileStore/azgov-migration/inventory` | Folder for the output files. Any path that `dbutils.fs.put` can write, such as `abfss://...`. |
# MAGIC | `sections` | `all` | Comma-separated sections to collect: `tables`, `grants`, `mounts`, `dbfs`, `activity`, `secrets`, `init_scripts`, `mlflow`. |
# MAGIC | `databases` | `all` | Comma-separated Hive metastore databases to inventory. |
# MAGIC | `table_sizes` | `true` | Collect the size of Delta tables with `DESCRIBE DETAIL`. Turn off for faster runs. |
# MAGIC | `activity_days` | `90` | Activity window for jobs. |
# MAGIC | `dbfs_depth` | `2` | Folder depth for DBFS root sizes. |
# MAGIC | `dbfs_max_entries` | `200000` | Maximum number of DBFS entries to list. Sizes are marked as truncated beyond this. |
# MAGIC | `parallelism` | `8` | Number of tables to describe at the same time. |
# MAGIC
# MAGIC Download the output with the Databricks CLI, for example
# MAGIC `databricks fs cp -r dbfs:/FileStore/azgov-migration/inventory ./inventory --profile legacy`.

# COMMAND ----------

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

INVENTORY_SCHEMA_VERSION = 1
NOTEBOOK_VERSION = "0.1.0"
ALL_SECTIONS = ["tables", "grants", "mounts", "dbfs", "activity", "secrets", "init_scripts", "mlflow"]
DBFS_SKIP_PREFIXES = (
    "dbfs:/mnt/",
    "dbfs:/databricks-datasets/",
    "dbfs:/Volumes/",
    "dbfs:/databricks-results/",
    "dbfs:/user/hive/warehouse/",
)


def quote(name):
    return "`" + name.replace("`", "``") + "`"


def parse_describe_extended(rows):
    """Turn DESCRIBE TABLE EXTENDED rows into a dict of the detailed table information."""
    info = {}
    in_detail = False
    for row in rows:
        key = (row[0] or "").strip()
        value = row[1]
        if key == "# Detailed Table Information":
            in_detail = True
            continue
        if in_detail:
            if key.startswith("#"):
                break
            if key:
                info[key] = value
    return info


def describe_table(spark, database, table, table_sizes):
    record = {"database": database, "table": table}
    try:
        info = parse_describe_extended(
            spark.sql(f"DESCRIBE TABLE EXTENDED {quote(database)}.{quote(table)}").collect()
        )
        record["type"] = (info.get("Type") or "").upper() or None
        record["provider"] = (info.get("Provider") or "").lower() or None
        record["location"] = info.get("Location")
        record["owner"] = info.get("Owner")
        if record["type"] == "VIEW":
            record["view_text"] = info.get("View Text") or info.get("View Original Text")
        if table_sizes and record["provider"] == "delta":
            detail = spark.sql(f"DESCRIBE DETAIL {quote(database)}.{quote(table)}").collect()[0].asDict()
            record["size_bytes"] = detail.get("sizeInBytes")
            record["num_files"] = detail.get("numFiles")
    except Exception as e:  # noqa: BLE001 - record any error per table and continue
        record["error"] = f"{type(e).__name__}: {str(e).splitlines()[0][:500]}"
    return record


def list_databases(spark, databases_param):
    names = sorted(row[0] for row in spark.sql("SHOW DATABASES").collect())
    if databases_param.strip().lower() != "all":
        wanted = {d.strip() for d in databases_param.split(",") if d.strip()}
        names = [n for n in names if n in wanted]
    return names


def collect_tables(spark, databases_param, table_sizes, parallelism):
    databases, tables, functions, errors = [], [], [], []
    for db in list_databases(spark, databases_param):
        try:
            info = {row[0]: row[1] for row in spark.sql(f"DESCRIBE DATABASE EXTENDED {quote(db)}").collect()}
            databases.append({"database": db, "location": info.get("Location"), "owner": info.get("Owner")})
        except Exception as e:  # noqa: BLE001
            databases.append({"database": db, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:500]}"})
        try:
            rows = spark.sql(f"SHOW TABLES IN {quote(db)}").collect()
            for row in rows:
                d = row.asDict()
                if not d.get("isTemporary"):
                    tables.append((db, d["tableName"]))
        except Exception as e:  # noqa: BLE001
            errors.append({"database": db, "step": "show_tables", "error": str(e).splitlines()[0][:500]})
        try:
            for row in spark.sql(f"SHOW USER FUNCTIONS IN {quote(db)}").collect():
                functions.append({"database": db, "function": row[0]})
        except Exception as e:  # noqa: BLE001
            errors.append({"database": db, "step": "show_functions", "error": str(e).splitlines()[0][:500]})
    with ThreadPoolExecutor(max_workers=max(1, parallelism)) as pool:
        records = list(pool.map(lambda t: describe_table(spark, t[0], t[1], table_sizes), tables))
    records.sort(key=lambda r: (r["database"], r["table"]))
    functions.sort(key=lambda r: (r["database"], r["function"]))
    return {"databases": databases, "tables": records, "functions": functions, "errors": errors}


TACL_DISABLED_FRAGMENT = "Table Access Control is not enabled on this cluster"
# SHOW GRANTS can return grants on other objects, such as the catalog when you ask for a database. Keep only the rows
# whose object type matches the object that was asked for.
GRANT_REPORTED_AS = {"CATALOG": "CATALOG$", "DATABASE": "DATABASE", "TABLE": "TABLE", "VIEW": "TABLE",
                     "FUNCTION": "FUNCTION", "ANY FILE": "ANY_FILE", "ANONYMOUS FUNCTION": "ANONYMOUS_FUNCTION"}


def collect_grants(spark, databases_param):
    grants, errors = [], []

    def show(object_type, object_key):
        target = f"{object_type} {object_key}" if object_key else object_type
        expected = GRANT_REPORTED_AS[object_type]
        for row in spark.sql(f"SHOW GRANTS ON {target}").collect():
            principal, action_type, reported_type, reported_key = tuple(row)[:4]
            if reported_type != expected:
                continue
            grants.append({"principal": principal, "action_type": action_type, "object_type": object_type,
                           "object_key": reported_key or object_key})

    try:
        show("CATALOG", "hive_metastore")
    except Exception as e:  # noqa: BLE001
        if TACL_DISABLED_FRAGMENT in str(e):
            return {"available": False, "reason": "Table access control is not enabled on this cluster.", "grants": []}
        raise
    for object_type in ("ANY FILE", "ANONYMOUS FUNCTION"):
        try:
            show(object_type, "")
        except Exception as e:  # noqa: BLE001
            errors.append({"object": object_type, "error": str(e).splitlines()[0][:500]})
    for db in list_databases(spark, databases_param):
        try:
            show("DATABASE", f"hive_metastore.{quote(db)}")
            rows = spark.sql(f"SHOW TABLES IN {quote(db)}").collect()
        except Exception as e:  # noqa: BLE001
            errors.append({"object": db, "error": str(e).splitlines()[0][:500]})
            continue
        for row in rows:
            d = row.asDict()
            if d.get("isTemporary"):
                continue
            key = f"hive_metastore.{quote(db)}.{quote(d['tableName'])}"
            try:
                show("TABLE", key)
            except Exception as e:  # noqa: BLE001
                errors.append({"object": key, "error": str(e).splitlines()[0][:500]})
    unique = {json.dumps(g, sort_keys=True) for g in grants}
    grants = sorted((json.loads(g) for g in unique),
                    key=lambda g: (g["object_type"], g["object_key"], g["principal"], g["action_type"]))
    return {"available": True, "grants": grants, "errors": errors}


def collect_mounts(dbutils):
    mounts = [{"mount_point": m.mountPoint, "source": m.source} for m in dbutils.fs.mounts()]
    return {"mounts": sorted(mounts, key=lambda m: m["mount_point"])}


def dbfs_bucket(path, depth):
    """Return the folder at `depth` levels below dbfs:/ that contains `path`, for example dbfs:/tmp/a/ for depth 2."""
    parts = [p for p in path[len("dbfs:/"):].split("/") if p]
    if not path.endswith("/"):
        parts = parts[:-1]  # a file belongs to its folder
    return "dbfs:/" + "".join(p + "/" for p in parts[:depth])


def collect_dbfs(dbutils, depth, max_entries):
    """Sum the file sizes in the DBFS root by folder, `depth` levels deep, listing at most `max_entries` entries.

    Mounts, datasets, and the Hive warehouse folder are skipped. The tables section reports table sizes.
    """
    totals = {}
    seen = 0
    truncated = False
    queue = ["dbfs:/"]
    errors = []
    while queue and not truncated:
        path = queue.pop(0)
        try:
            entries = sorted(dbutils.fs.ls(path), key=lambda e: e.path)
        except Exception as e:  # noqa: BLE001
            errors.append({"path": path, "error": str(e).splitlines()[0][:300]})
            continue
        for entry in entries:
            if entry.path.startswith(DBFS_SKIP_PREFIXES):
                continue
            seen += 1
            if seen > max_entries:
                truncated = True
                break
            bucket = totals.setdefault(dbfs_bucket(entry.path, depth), {"size_bytes": 0, "file_count": 0})
            if entry.path.endswith("/"):
                queue.append(entry.path)
            else:
                bucket["size_bytes"] += entry.size
                bucket["file_count"] += 1
    rows = [{"path": p, **v} for p, v in sorted(totals.items())]
    return {"depth": depth, "max_entries": max_entries, "truncated": truncated, "folders": rows, "errors": errors}


class Api:
    """Minimal REST client that uses the notebook's own credentials."""

    def __init__(self, host, token, session=None):
        import requests

        self.host = host.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def get(self, path, params=None):
        for attempt in range(6):
            r = self.session.get(self.host + path, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(2**attempt, 30))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return r.json()

    def paginate(self, path, key, params=None):
        params = dict(params or {})
        while True:
            body = self.get(path, params)
            yield from body.get(key, [])
            token = body.get("next_page_token")
            if not token:
                return
            params["page_token"] = token


def collect_activity(api, activity_days, now_ms):
    window_start = now_ms - activity_days * 86_400_000
    jobs = []
    for job in api.paginate("/api/2.1/jobs/list", "jobs", {"limit": 100}):
        settings = job.get("settings", {})
        last_run = None
        runs = api.get("/api/2.1/jobs/runs/list", {"job_id": job["job_id"], "limit": 1}).get("runs", [])
        if runs:
            last_run = runs[0].get("start_time")
        schedule = settings.get("schedule") or {}
        jobs.append(
            {
                "job_id": job["job_id"],
                "name": settings.get("name"),
                "creator": job.get("creator_user_name"),
                "last_run_start_time": last_run,
                "active_in_window": bool(last_run and last_run >= window_start),
                "schedule_pause_status": schedule.get("pause_status"),
            }
        )
    clusters = []
    for c in api.get("/api/2.0/clusters/list").get("clusters", []):
        if c.get("cluster_source") == "JOB":
            continue
        clusters.append(
            {
                "cluster_id": c["cluster_id"],
                "name": c.get("cluster_name"),
                "cluster_source": c.get("cluster_source"),
                "state": c.get("state"),
                "last_activity_time": c.get("last_activity_time") or c.get("last_restarted_time"),
                "spark_version": c.get("spark_version"),
                "node_type_id": c.get("node_type_id"),
                "data_security_mode": c.get("data_security_mode"),
            }
        )
    return {
        "activity_days": activity_days,
        "window_start_ms": window_start,
        "jobs": sorted(jobs, key=lambda j: j["job_id"]),
        "clusters": sorted(clusters, key=lambda c: c["cluster_id"]),
    }


def collect_secrets(api):
    scopes = []
    for s in api.get("/api/2.0/secrets/scopes/list").get("scopes", []):
        scopes.append(
            {
                "name": s["name"],
                "backend_type": s.get("backend_type"),
                "keyvault_dns_name": (s.get("keyvault_metadata") or {}).get("dns_name"),
            }
        )
    return {"scopes": sorted(scopes, key=lambda s: s["name"])}


def collect_init_scripts(api):
    scripts = [
        {"name": s.get("name"), "enabled": s.get("enabled"), "position": s.get("position")}
        for s in api.get("/api/2.0/global-init-scripts").get("scripts", [])
    ]
    return {"global_init_scripts": sorted(scripts, key=lambda s: (s["position"] or 0, s["name"] or ""))}


def collect_mlflow(api):
    experiments = [
        {"experiment_id": e["experiment_id"], "name": e.get("name"), "lifecycle_stage": e.get("lifecycle_stage")}
        for e in api.paginate("/api/2.0/mlflow/experiments/search", "experiments", {"max_results": 1000})
    ]
    models = [
        {"name": m["name"], "latest_versions": len(m.get("latest_versions", []))}
        for m in api.paginate("/api/2.0/mlflow/registered-models/search", "registered_models", {"max_results": 1000})
    ]
    return {
        "experiments": sorted(experiments, key=lambda e: e["experiment_id"]),
        "registered_models": sorted(models, key=lambda m: m["name"]),
    }


def run_section(name, fn):
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        data = fn()
        status, error = "ok", None
    except Exception as e:  # noqa: BLE001 - one failed section does not stop the others
        data, status, error = {}, "error", f"{type(e).__name__}: {str(e).splitlines()[0][:500]}"
    return {"section": name, "status": status, "error": error, "collected_at": started, **data}


def write_json(dbutils, output_path, name, payload):
    dbutils.fs.put(f"{output_path.rstrip('/')}/{name}.json", json.dumps(payload, indent=1, sort_keys=True), True)


def main(spark, dbutils):
    widgets = {
        "output_path": "dbfs:/FileStore/azgov-migration/inventory",
        "sections": "all",
        "databases": "all",
        "table_sizes": "true",
        "activity_days": "90",
        "dbfs_depth": "2",
        "dbfs_max_entries": "200000",
        "parallelism": "8",
    }
    for key, default in widgets.items():
        dbutils.widgets.text(key, default)
    p = {key: dbutils.widgets.get(key).strip() for key in widgets}
    sections = ALL_SECTIONS if p["sections"].lower() == "all" else [s.strip() for s in p["sections"].split(",")]
    unknown = sorted(set(sections) - set(ALL_SECTIONS))
    if unknown:
        raise ValueError(f"Unknown sections: {unknown}. Valid sections: {ALL_SECTIONS}")

    version = spark.conf.get("spark.databricks.clusterUsageTags.sparkVersion", "")
    major_minor = tuple(int(x) for x in version.split(".")[:2]) if version[:1].isdigit() else (0, 0)
    if major_minor < (13, 3):
        raise RuntimeError(f"This notebook needs Databricks Runtime 13.3 LTS or above. This cluster runs {version}.")

    ctx = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
    now_ms = int(time.time() * 1000)
    clients = {}

    def api():
        # Create the REST client only for sections that need it, so the grants section can run on a table access
        # control cluster, where the notebook token can be restricted.
        if "api" not in clients:
            clients["api"] = Api(ctx.apiUrl().get(), ctx.apiToken().get())
        return clients["api"]

    collectors = {
        "tables": lambda: collect_tables(spark, p["databases"], p["table_sizes"].lower() == "true", int(p["parallelism"])),
        "grants": lambda: collect_grants(spark, p["databases"]),
        "mounts": lambda: collect_mounts(dbutils),
        "dbfs": lambda: collect_dbfs(dbutils, int(p["dbfs_depth"]), int(p["dbfs_max_entries"])),
        "activity": lambda: collect_activity(api(), int(p["activity_days"]), now_ms),
        "secrets": lambda: collect_secrets(api()),
        "init_scripts": lambda: collect_init_scripts(api()),
        "mlflow": lambda: collect_mlflow(api()),
    }
    results = {}
    for name in sections:
        result = run_section(name, collectors[name])
        write_json(dbutils, p["output_path"], name, result)
        results[name] = result["status"]
        print(f"{name}: {result['status']}" + (f" ({result['error']})" if result["error"] else ""))

    manifest = {
        "schema_version": INVENTORY_SCHEMA_VERSION,
        "notebook_version": NOTEBOOK_VERSION,
        "workspace_url": ctx.apiUrl().get(),
        "spark_version": version,
        "data_security_mode": spark.conf.get("spark.databricks.clusterUsageTags.dataSecurityMode", None),
        "parameters": p,
        "sections": results,
    }
    write_json(dbutils, p["output_path"], f"manifest_{'_'.join(sections) if len(sections) < len(ALL_SECTIONS) else 'all'}", manifest)
    print(f"Wrote the inventory to {p['output_path']}")


# COMMAND ----------

if __name__ == "__main__":
    main(spark, dbutils)  # noqa: F821 - spark and dbutils are defined in Databricks notebooks
