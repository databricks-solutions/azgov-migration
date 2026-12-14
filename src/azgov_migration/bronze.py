"""Turn an export of the Databricks Terraform provider exporter into rows for the bronze tables.

Bronze keeps the syntax of the export: one row for each HCL block, with its attributes. The silver and gold tables
(the SQL in pipeline/) give the rows their meaning. This module uses only the Python standard library, so it runs
locally and in a Databricks job.

The module reads only .tf files and legacy-secret-scopes.json. It never reads .tfvars files, so no secret values go
into the tables.
"""
import json
import os

from . import hcl

SCOPE_LIST = "legacy-secret-scopes.json"

# The column order of each bronze table. The job uses these DDL strings as the table schemas.
SCHEMAS = {
    "bronze_exports": "export_id STRING, load_id STRING, loaded_at STRING, tf_file_count INT, has_scope_list BOOLEAN",
    "bronze_blocks": (
        "export_id STRING, load_id STRING, block_id STRING, parent_id STRING, file STRING, line INT, depth INT, "
        "kind STRING, labels ARRAY<STRING>, is_map BOOLEAN, resource_type STRING, address STRING, path STRING, "
        "attrs_raw MAP<STRING, STRING>, attrs_literal MAP<STRING, STRING>, attrs_list MAP<STRING, ARRAY<STRING>>, "
        "attr_lines MAP<STRING, INT>"
    ),
    "bronze_legacy_scopes": (
        "export_id STRING, load_id STRING, name STRING, backend_type STRING, keyvault_dns_name STRING, "
        "keyvault_resource_id STRING"
    ),
    "bronze_spark_versions": "load_id STRING, key STRING, name STRING",
    "bronze_node_types": (
        "load_id STRING, node_type_id STRING, status ARRAY<STRING>, is_deprecated BOOLEAN, num_cores DOUBLE, "
        "memory_mb BIGINT"
    ),
}


def columns(table):
    """Return the column names of a bronze table, in order."""
    return [c.strip().split(" ", 1)[0] for c in split_top(SCHEMAS[table])]


def split_top(ddl):
    """Split a DDL column list at the commas that are not inside < >."""
    parts, depth, cur = [], 0, []
    for ch in ddl:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def find_exports(export_root):
    """Return (export_id, directory) for each export under export_root.

    Each subfolder with .tf files is one export, and its name is the export_id. If export_root itself has .tf files,
    it is one export, with the name of the folder as the export_id.
    """
    def has_tf(d):
        return any(f.endswith(".tf") for f in os.listdir(d))

    if not os.path.isdir(export_root):
        raise FileNotFoundError(f"export root not found: {export_root}")
    if has_tf(export_root):
        return [(os.path.basename(os.path.normpath(export_root)), export_root)]
    out = []
    for name in sorted(os.listdir(export_root)):
        d = os.path.join(export_root, name)
        if os.path.isdir(d) and not name.startswith(".") and has_tf(d):
            out.append((name, d))
    return out


def block_rows(export_id, load_id, export_dir):
    """Return one row (a dict) for each HCL block in the .tf files of one export."""
    rows = []
    for f in sorted(x for x in os.listdir(export_dir) if x.endswith(".tf")):
        root = hcl.parse_tf(os.path.join(export_dir, f), f)
        for b in root.walk():
            if b.kind == "root":
                continue
            top = b.top()
            depth, p = 0, b
            while p.parent is not None and p.parent.parent is not None:
                depth += 1
                p = p.parent
            literal, lists = {}, {}
            for k, (raw, _) in b.attrs.items():
                v = hcl.literal(raw)
                if v is not None:
                    literal[k] = v
                elif raw.startswith("["):
                    items, other = hcl.hcl_list(raw)
                    if not other:
                        lists[k] = items
            parent = b.parent if b.parent is not None and b.parent.kind != "root" else None
            rows.append({
                "export_id": export_id,
                "load_id": load_id,
                "block_id": f"{f}:{b.line}",
                "parent_id": f"{parent.file}:{parent.line}" if parent else None,
                "file": f,
                "line": b.line,
                "depth": depth,
                "kind": b.kind,
                "labels": list(b.labels),
                "is_map": b.is_map,
                "resource_type": top.labels[0] if top.kind in ("resource", "data") and top.labels else None,
                "address": b.address(),
                "path": b.path(),
                "attrs_raw": {k: raw for k, (raw, _) in b.attrs.items()},
                "attrs_literal": literal,
                "attrs_list": lists,
                "attr_lines": {k: ln for k, (_, ln) in b.attrs.items()},
            })
    return rows


def scope_rows(export_id, load_id, export_dir):
    """Return one row for each scope in legacy-secret-scopes.json, or no rows if the file is not there."""
    path = os.path.join(export_dir, SCOPE_LIST)
    if not os.path.isfile(path):
        return []
    data = json.loads(hcl.read_text(path))
    if isinstance(data, dict):
        data = data.get("scopes", [])
    rows = []
    for s in data:
        md = s.get("keyvault_metadata") or {}
        rows.append({"export_id": export_id, "load_id": load_id, "name": s.get("name"),
                     "backend_type": s.get("backend_type"), "keyvault_dns_name": md.get("dns_name"),
                     "keyvault_resource_id": md.get("resource_id")})
    return rows


def spark_version_rows(load_id, spark_versions):
    """Rows from the response of GET /api/2.0/clusters/spark-versions (a dict with a "versions" list)."""
    return [{"load_id": load_id, "key": v.get("key"), "name": v.get("name")}
            for v in spark_versions.get("versions", []) if v.get("key")]


def node_type_rows(load_id, node_types):
    """Rows from the response of GET /api/2.0/clusters/list-node-types (a dict with a "node_types" list)."""
    return [{"load_id": load_id, "node_type_id": n.get("node_type_id"),
             "status": [str(s) for s in ((n.get("node_info") or {}).get("status") or [])],
             "is_deprecated": bool(n.get("is_deprecated")), "num_cores": n.get("num_cores"),
             "memory_mb": n.get("memory_mb")}
            for n in node_types.get("node_types", []) if n.get("node_type_id")]


def build(export_root, load_id, loaded_at, spark_versions=None, node_types=None):
    """Return {table: [rows]} for all exports under export_root, and for the two lists of the new workspace."""
    tables = {t: [] for t in SCHEMAS}
    for export_id, d in find_exports(export_root):
        blocks = block_rows(export_id, load_id, d)
        scopes = scope_rows(export_id, load_id, d)
        tables["bronze_blocks"] += blocks
        tables["bronze_legacy_scopes"] += scopes
        tables["bronze_exports"].append({
            "export_id": export_id, "load_id": load_id, "loaded_at": loaded_at,
            "tf_file_count": sum(1 for f in os.listdir(d) if f.endswith(".tf")),
            "has_scope_list": os.path.isfile(os.path.join(d, SCOPE_LIST)),
        })
    if spark_versions is not None:
        tables["bronze_spark_versions"] = spark_version_rows(load_id, spark_versions)
    if node_types is not None:
        tables["bronze_node_types"] = node_type_rows(load_id, node_types)
    return tables
