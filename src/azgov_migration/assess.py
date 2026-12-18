#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Deterministic assessment of a legacy Azure Government workspace.

Reads the exporter output for the legacy workspace and/or the output of inventory_notebook.py, applies the rules in
rules.toml, and writes report.md, findings.csv, external_locations.csv, and summary.json. The same inputs and rules
always produce the same output.

Usage:
  uv run src/azgov_migration/assess.py --export-dir export --inventory-dir inventory --out assessment-report

Readiness check on the modified export before the apply (exits with code 3 if blockers remain):
  uv run src/azgov_migration/assess.py --export-dir modified --new-node-types lists/node-types-new.json \
    --new-spark-versions lists/spark-versions-new.json --fail-on blocker --out readiness
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys

if sys.version_info < (3, 11):
    sys.exit("assess.py needs Python 3.11 or later.")

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import tomllib

try:
    from . import hcl
except ImportError:  # run as a script, for example python3 src/azgov_migration/assess.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hcl

TOOL_VERSION = "0.1.0"
SEVERITY_ORDER = {"blocker": 0, "required": 1, "review": 2, "info": 3}
CODE_EXTENSIONS = {".py", ".sql", ".scala", ".r", ".ipynb", ".sh"}
BUILTIN_GROUPS = {"admins", "users", "account users"}
LEGACY_ACCESS_MODES = {"NONE", "LEGACY_TABLE_ACL", "LEGACY_PASSTHROUGH", "LEGACY_SINGLE_USER", "LEGACY_SINGLE_USER_STANDARD"}
UC_ACCESS_MODES = {"USER_ISOLATION", "SINGLE_USER", "DATA_SECURITY_MODE_AUTO", "DATA_SECURITY_MODE_STANDARD",
                   "DATA_SECURITY_MODE_DEDICATED"}
POLICY_KEYS = ("definition", "policy_family_definition_overrides")
SCOPE_LIST = "legacy-secret-scopes.json"  # the output of databricks secrets list-scopes, saved with the export
EXPORT_ALSO = {"SEC-002"}  # inventory rules that the export can also check
LEGACY_SPARK_CONF = ("spark.databricks.passthrough.enabled", "spark.databricks.acl.dfAclsEnabled",
                     "spark.databricks.repl.allowedLanguages")
DIRECT_STORAGE_CONF = re.compile(r"^(spark\.hadoop\.)?fs\.azure\.(account|sas)")
NODE_TYPE_TEXT = re.compile(r"\bStandard_[A-Za-z0-9_\-]+")
DBR_TEXT = re.compile(r"\b\d+\.\d+\.x-[A-Za-z0-9.\-]+")
MD_DETAIL_LIMIT = 50
GATE_FAILED = 3  # exit code when --fail-on finds findings (argparse uses 2 for usage errors)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    object_type: str
    object_name: str
    location: str
    detail: str


# ----------------------------------------------------------------------------------------------------------------------
# Rules
# ----------------------------------------------------------------------------------------------------------------------
class Rules:
    def __init__(self, path: Path, new_node_types: Path | None, new_spark_versions: Path | None = None):
        self.path = path
        data = tomllib.loads(path.read_text())
        self.version = data["version"]
        self.docs_base_url = data["docs_base_url"].rstrip("/")
        self.by_id = {r["id"]: r for r in data["rules"]}
        self.code_rules = [(r["id"], re.compile(r["pattern"])) for r in data["rules"] if r["source"] == "code"]
        self.supported_patterns = [re.compile(p) for p in data["node_types"]["supported_patterns"]]
        self.min_dbr = tuple(int(x) for x in data["dbr"]["minimum"].split("."))
        self.effort_sizes = data.get("effort", {}).get("sizes", [])
        self.node_types: dict[str, dict] | None = None  # all node types that the new workspace lists
        self.new_node_types: set[str] | None = None  # the node types that the new workspace can start
        self.new_node_types_source = None
        if new_node_types:
            body = json.loads(hcl.read_text(new_node_types))
            types = body.get("node_types", body) if isinstance(body, dict) else body
            self.node_types = {t["node_type_id"]: t for t in types}
            self.new_node_types = {
                k for k, t in self.node_types.items() if not ((t.get("node_info") or {}).get("status"))
            }
            self.new_node_types_source = new_node_types.name
        self.spark_versions: set[str] | None = None  # the runtime versions that the new workspace offers
        self.spark_versions_source = None
        if new_spark_versions:
            body = json.loads(hcl.read_text(new_spark_versions))
            versions = body.get("versions", body) if isinstance(body, dict) else body
            self.spark_versions = {v["key"] if isinstance(v, dict) else v for v in versions}
            self.spark_versions_source = new_spark_versions.name

    def node_type_supported(self, node_type: str) -> bool:
        if self.new_node_types is not None:
            return node_type in self.new_node_types
        return any(p.match(node_type) for p in self.supported_patterns)

    def node_type_deprecated(self, node_type: str) -> bool:
        return bool(self.node_types and (self.node_types.get(node_type) or {}).get("is_deprecated"))

    def version_offered(self, version: str) -> bool:
        """True if the new workspace offers the runtime version, or if there is no list of versions."""
        return self.spark_versions is None or version.startswith("auto:") or version in self.spark_versions

    def doc_url(self, rule_id: str) -> str:
        return f"{self.docs_base_url}/{self.by_id[rule_id]['doc']}"


def parse_dbr(spark_version: str) -> tuple[int, int] | None:
    m = re.match(r"^(\d+)\.(\d+)\.", spark_version)
    return (int(m.group(1)), int(m.group(2))) if m else None


# ----------------------------------------------------------------------------------------------------------------------
# Exporter output
# ----------------------------------------------------------------------------------------------------------------------
@dataclass
class Resource:
    type: str
    name: str
    block: hcl.Block
    file: str
    line: int

    @property
    def address(self) -> str:
        return f"{self.type}.{self.name}"

    @property
    def location(self) -> str:
        return f"{self.file}:{self.line}"

    def at(self, line: int | None) -> str:
        """The location of a line in this resource, for example jobs.tf:42."""
        return f"{self.file}:{line or self.line}"

    def get(self, key: str, default=None):
        """The value of an attribute of the resource, or the default if the attribute is not there."""
        return self.block.value(key) if key in self.block.attrs else default

    @property
    def display_name(self) -> str:
        for key in ("cluster_name", "name", "display_name", "path", "url", "application_id", "mount_name"):
            value = self.get(key)
            if isinstance(value, str) and not value.startswith("${"):
                return value
        return self.name


def load_export(export_dir: Path) -> list[Resource]:
    resources = []
    for tf in sorted(export_dir.glob("*.tf")):
        for b in hcl.parse_tf(tf, tf.name).children:
            if b.kind == "resource" and len(b.labels) == 2:
                resources.append(Resource(b.labels[0], b.labels[1], b, tf.name, b.line))
    return resources


def load_variables(export_dir: Path) -> list[hcl.Block]:
    return [b for tf in sorted(export_dir.glob("*.tf")) for b in hcl.parse_tf(tf, tf.name).children
            if b.kind == "variable" and b.labels]


def load_scope_list(export_dir: Path) -> list[dict] | None:
    path = export_dir / SCOPE_LIST
    if not path.exists():
        return None
    body = json.loads(hcl.read_text(path))
    scopes = body.get("scopes", []) if isinstance(body, dict) else body
    return [s for s in scopes if isinstance(s, dict)]


def analyze_secrets(resources: list[Resource], variables: list[hcl.Block], scope_list: list[dict] | None,
                    sections: dict) -> list[Finding]:
    """Azure Key Vault-backed scopes (SEC-002, SEC-004) and secret variables that need a value (SEC-003)."""
    out: list[Finding] = []
    scopes = [r for r in resources if r.type == "databricks_secret_scope"]
    names = {r.name for r in scopes}
    secrets_of, refs_of, used = Counter(), defaultdict(list), set()
    for r in resources:
        m = re.match(r"^\$\{databricks_secret_scope\.([\w-]+)\.", str(r.get("scope", "")))
        if m and m.group(1) in names:
            if r.type == "databricks_secret":
                secrets_of[m.group(1)] += 1
            else:
                refs_of[m.group(1)].append(r.address)
        if r.type == "databricks_secret":
            for key in ("string_value", "binary_value"):
                v = re.match(r"^var\.([\w-]+)$", r.block.raw(key) or "")
                if v:
                    used.add(v.group(1))

    # The backend of each scope comes from the scope list or from the inventory.
    key_vault = {}
    for s in scope_list or []:
        if s.get("backend_type") == "AZURE_KEYVAULT":
            key_vault[s.get("name")] = (s.get("keyvault_metadata") or {}).get("dns_name") or ""
    inventory = sections.get("secrets", {})
    if inventory.get("status") == "ok":
        for s in inventory.get("scopes", []):
            if s.get("backend_type") == "AZURE_KEYVAULT":
                key_vault.setdefault(s.get("name"), s.get("keyvault_dns_name") or "")
    backend_known = scope_list is not None or inventory.get("status") == "ok"

    for r in scopes:
        name = r.display_name
        parts = ([short(refs_of[r.name])] if refs_of[r.name] else []) + (
            [f"{secrets_of[r.name]} databricks_secret blocks"] if secrets_of[r.name] else [])
        refers = f" Blocks that refer to it: {', '.join(parts)}." if parts else ""
        if r.block.has("keyvault_metadata"):
            out.append(Finding("SEC-002", r.type, name, r.location, "The export has a keyvault_metadata block." + refers))
        elif name in key_vault:
            out.append(Finding("SEC-002", r.type, name, r.location,
                               f"Azure Key Vault-backed in the legacy workspace (Key Vault {key_vault[name] or 'unknown'}). "
                               "The export has it as a Databricks-backed scope without secrets." + refers))
        elif not backend_known and not secrets_of[r.name]:
            out.append(Finding("SEC-004", r.type, name, r.location,
                               f"No secrets in the export, and no {SCOPE_LIST} or inventory shows the backend."))

    for v in variables:
        name = v.labels[0]
        if name in used and "default" not in v.attrs:
            out.append(Finding("SEC-003", "variable", name, f"{v.file}:{v.line}",
                               f"var.{name} has no default value, so the apply needs a value."))
    return out


def check_cluster_spec(rules: Rules, r: Resource, spec: hcl.Block, out: list[Finding]):
    path = spec.index_path()
    where = f"{r.address}{'.' + path if path else ''}"
    for key in ("node_type_id", "driver_node_type_id"):
        node_type = spec.value(key)
        if not isinstance(node_type, str) or node_type.startswith("${"):
            continue
        if not rules.node_type_supported(node_type):
            out.append(Finding("NODE-001", r.type, r.display_name, r.at(spec.line_of(key)),
                               f"{where}.{key} = {node_type}"))
        elif rules.node_type_deprecated(node_type):
            out.append(Finding("NODE-003", r.type, r.display_name, r.at(spec.line_of(key)),
                               f"{where}.{key} = {node_type}"))
    spark_version = spec.value("spark_version")
    if isinstance(spark_version, str):
        at = r.at(spec.line_of("spark_version"))
        dbr = parse_dbr(spark_version)
        # The workspace selects the version of an auto: value, for example auto:latest-lts.
        if dbr is None and not spark_version.startswith("auto:"):
            out.append(Finding("DBR-002", r.type, r.display_name, at, f"{where}.spark_version = {spark_version}"))
        elif dbr is not None and dbr < rules.min_dbr:
            out.append(Finding("DBR-001", r.type, r.display_name, at, f"{where}.spark_version = {spark_version}"))
        elif not rules.version_offered(spark_version):
            out.append(Finding("DBR-003", r.type, r.display_name, at, f"{where}.spark_version = {spark_version}"))
        mode = spec.value("data_security_mode")
        if mode is None or mode in LEGACY_ACCESS_MODES:
            out.append(Finding("ACCESS-001", r.type, r.display_name, r.at(spec.line_of("data_security_mode")),
                               f"{where}.data_security_mode = {mode or 'not set'}"))
        elif isinstance(mode, str) and not mode.startswith("${") and mode not in UC_ACCESS_MODES:
            out.append(Finding("ACCESS-004", r.type, r.display_name, r.at(spec.line_of("data_security_mode")),
                               f"{where}.data_security_mode = {mode}"))
    preloaded = spec.value("preloaded_spark_versions")
    for version in preloaded if isinstance(preloaded, list) else []:
        if not isinstance(version, str) or version.startswith("${"):
            continue
        at = r.at(spec.line_of("preloaded_spark_versions"))
        dbr = parse_dbr(version)
        if dbr is not None and dbr < rules.min_dbr:
            out.append(Finding("DBR-001", r.type, r.display_name, at, f"{where}.preloaded_spark_versions = {version}"))
        elif not rules.version_offered(version):
            out.append(Finding("DBR-003", r.type, r.display_name, at, f"{where}.preloaded_spark_versions = {version}"))
    conf, conf_lines = spec.map("spark_conf"), spec.map_lines("spark_conf")
    for key in sorted(conf):
        at = r.at(conf_lines.get(key) or spec.line_of("spark_conf"))
        if key in LEGACY_SPARK_CONF:
            out.append(Finding("ACCESS-002", r.type, r.display_name, at, f"{where}.spark_conf: {key}"))
        elif DIRECT_STORAGE_CONF.match(key):
            out.append(Finding("ACCESS-003", r.type, r.display_name, at, f"{where}.spark_conf: {key}"))
    for i, script in enumerate(spec.blocks("init_scripts")):
        dbfs = script.block("dbfs")
        if dbfs is not None:
            dest = dbfs.value("destination") or ""
            out.append(Finding("INIT-001", r.type, r.display_name, r.at(dbfs.line_of("destination")),
                               f"{where}.init_scripts[{i}]: {dest}"))


def policy_rules(r: Resource) -> list[tuple[str, str, dict]] | None:
    """The rules of a cluster policy as (attribute, rule name, rule). None if a definition is not JSON."""
    out = []
    for key in POLICY_KEYS:
        raw = r.block.raw(key)
        if raw is None:
            continue
        text = hcl.literal(raw) or hcl.jsonencode_object(raw)
        try:
            parsed = json.loads(text) if text else None
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            return None
        out += [(key, name, rule) for name, rule in parsed.items() if isinstance(rule, dict)]
    return out


def rule_values(rule: dict) -> dict:
    """The values of a policy rule: fixed, default, allowlist, and the regex pattern."""
    t = rule.get("type")
    return {
        "fixed": [rule["value"]] if t == "fixed" and isinstance(rule.get("value"), str) else [],
        "default": [rule["defaultValue"]] if isinstance(rule.get("defaultValue"), str) else [],
        "allow": [v for v in rule.get("values", []) if isinstance(v, str)] if t == "allowlist" else [],
        "regex": rule["pattern"] if t == "regex" and isinstance(rule.get("pattern"), str) else None,
    }


def regex_matches(pattern: str, values) -> list[str] | None:
    try:
        rx = re.compile(pattern)
    except re.error:
        return None
    return sorted(v for v in values if rx.search(v))


def short(values: list[str], n: int = 8) -> str:
    values = sorted(values)
    return ", ".join(values[:n]) + (f", and {len(values) - n} more" if len(values) > n else "")


def analyze_policy(rules: Rules, r: Resource, out: list[Finding]):
    parsed = policy_rules(r)
    if parsed is None:  # a definition that is not JSON, for example an expression: search its text
        definition = str(r.get("definition", ""))
        at = r.at(r.block.line_of("definition"))
        for nt in sorted(set(NODE_TYPE_TEXT.findall(definition))):
            if not rules.node_type_supported(nt):
                out.append(Finding("NODE-002", r.type, r.display_name, at, nt))
        for sv in sorted(set(DBR_TEXT.findall(definition))):
            if (parse_dbr(sv) or (0, 0)) < rules.min_dbr:
                out.append(Finding("DBR-001", r.type, r.display_name, at, f"policy allows {sv}"))
        for mode in sorted(set(re.findall(r"LEGACY_[A-Z_]+", definition))):
            out.append(Finding("ACCESS-001", r.type, r.display_name, at, f"policy sets {mode}"))
        for key in LEGACY_SPARK_CONF:
            if key in definition:
                out.append(Finding("ACCESS-002", r.type, r.display_name, at, f"policy sets {key}"))
        return

    def add(rule_id, detail):
        out.append(Finding(rule_id, r.type, r.display_name, at, detail))

    for key, name, rule in parsed:
        at = r.at(r.block.line_of(key))
        v = rule_values(rule)
        values = [("fixed", x) for x in v["fixed"]] + [("default", x) for x in v["default"]]
        if name in ("node_type_id", "driver_node_type_id"):
            for kind, nt in values:
                if not rules.node_type_supported(nt):
                    add("NODE-002", f"policy rule {name} ({kind}) = {nt}")
                elif rules.node_type_deprecated(nt):
                    add("NODE-003", f"policy rule {name} ({kind}) = {nt}")
            bad = [nt for nt in v["allow"] if not rules.node_type_supported(nt)]
            if bad and len(bad) == len(v["allow"]):
                add("NODE-002", f"policy rule {name} (allowlist): no allowed node type can start: {short(bad)}")
            elif bad:
                add("NODE-004", f"policy rule {name} (allowlist): these node types cannot start: {short(bad)}")
            if v["regex"] is not None and rules.new_node_types is not None:
                if regex_matches(v["regex"], rules.new_node_types) == []:
                    add("NODE-002", f"policy rule {name} (regex): no node type that the new workspace can start "
                                    f"matches {v['regex']}")
        elif name == "spark_version":
            for kind, sv in values:
                dbr = parse_dbr(sv)
                if dbr is not None and dbr < rules.min_dbr:
                    add("DBR-001", f"policy rule spark_version ({kind}) = {sv}")
                elif not rules.version_offered(sv):
                    add("DBR-003", f"policy rule spark_version ({kind}) = {sv}")
            for sv in v["allow"]:
                dbr = parse_dbr(sv)
                if dbr is not None and dbr < rules.min_dbr:
                    add("DBR-001", f"policy rule spark_version (allowlist) allows {sv}")
            bad = [sv for sv in v["allow"] if not rules.version_offered(sv)]
            if bad and len(bad) == len(v["allow"]):
                add("DBR-003", f"policy rule spark_version (allowlist): no allowed version is offered: {short(bad)}")
            elif bad:
                add("DBR-004", f"policy rule spark_version (allowlist): these versions are not offered: {short(bad)}")
            if v["regex"] is not None and rules.spark_versions is not None:
                if regex_matches(v["regex"], rules.spark_versions) == []:
                    add("DBR-003", f"policy rule spark_version (regex): no version that the new workspace offers "
                                   f"matches {v['regex']}")
        elif name == "data_security_mode":
            for kind, mode in values:
                if mode in LEGACY_ACCESS_MODES:
                    add("ACCESS-001", f"policy rule data_security_mode ({kind}) = {mode}")
            legacy = [m for m in v["allow"] if m in LEGACY_ACCESS_MODES]
            if legacy and len(legacy) == len(v["allow"]):
                add("ACCESS-001", f"policy rule data_security_mode (allowlist): only legacy access modes: {short(legacy)}")
            elif legacy:
                add("ACCESS-005", f"policy rule data_security_mode (allowlist): also legacy access modes: {short(legacy)}")
            if v["regex"] is not None:
                matched = regex_matches(v["regex"], LEGACY_ACCESS_MODES)
                if matched:
                    add("ACCESS-005", f"policy rule data_security_mode (regex): {v['regex']} matches legacy access "
                                      f"modes: {short(matched)}")
        elif name.startswith("spark_conf.") and name[len("spark_conf."):] in LEGACY_SPARK_CONF:
            if rule.get("type") != "forbidden":
                add("ACCESS-002", f"policy rule {name} ({rule.get('type')})")


def analyze_export(rules: Rules, resources: list[Resource], suppress: set[str]) -> list[Finding]:
    out: list[Finding] = []
    for r in resources:
        b = r.block
        if r.type == "databricks_cluster_policy":
            analyze_policy(rules, r, out)
            continue

        for d in b.walk():
            path = d.index_path()
            if "node_type_id" in d.attrs or "spark_version" in d.attrs or "driver_node_type_id" in d.attrs:
                check_cluster_spec(rules, r, d, out)
            for lib_key in ("jar", "whl", "egg"):
                value = d.value(lib_key)
                if isinstance(value, str):
                    at = r.at(d.line_of(lib_key))
                    if lib_key == "egg":
                        out.append(Finding("LIB-002", r.type, r.display_name, at, f"{path}: {value}"))
                    if value.startswith("dbfs:/") or "databricks_dbfs_file." in value:
                        out.append(Finding("LIB-001", r.type, r.display_name, at, f"{path}.{lib_key}: {value}"))
            value = d.value("requirements")
            if isinstance(value, str) and value.startswith(("dbfs:/", "/dbfs/")):
                out.append(Finding("LIB-003", r.type, r.display_name, r.at(d.line_of("requirements")),
                                   f"{path}.requirements: {value}"))
            value = d.value("python_file")
            if isinstance(value, str) and value.startswith("dbfs:/"):
                out.append(Finding("LIB-001", r.type, r.display_name, r.at(d.line_of("python_file")),
                                   f"{path}.python_file: {value}"))

        if r.type == "databricks_cluster":
            out.append(Finding("CLU-001", r.type, r.display_name, r.location, r.address))
        elif r.type == "databricks_job":
            for d in b.walk():
                path = d.index_path()
                if "existing_cluster_id" in d.attrs:
                    # A reference, such as ${databricks_cluster.x.id}, is a cluster in the export. Any other value
                    # is the ID of a legacy cluster, which does not exist in the new workspace.
                    cluster_id = d.value("existing_cluster_id")
                    rule_id = "JOB-001" if isinstance(cluster_id, str) and cluster_id.startswith("${") else "JOB-005"
                    out.append(Finding(rule_id, r.type, r.display_name, r.at(d.line_of("existing_cluster_id")),
                                       f"{path}: {d.value('task_key') or ''} uses {cluster_id}"))
                if d.has("spark_submit_task"):
                    out.append(Finding("JOB-004", r.type, r.display_name, r.at(d.line_of("spark_submit_task")),
                                       f"{path}: {d.value('task_key') or ''}"))
            for trigger in ("schedule", "trigger", "continuous"):
                block = b.block(trigger)
                if block is not None and block.value("pause_status") != "PAUSED":
                    out.append(Finding("JOB-002", r.type, r.display_name, r.at(block.line), trigger))
            deployment = b.block("deployment")
            if deployment is not None and deployment.value("kind") == "BUNDLE":
                out.append(Finding("JOB-006", r.type, r.display_name, r.at(deployment.line_of("kind")),
                                   f"deployment.kind = BUNDLE, metadata_file_path = "
                                   f"{deployment.value('metadata_file_path') or ''}"))
            run_as = b.block("run_as")
            if run_as is not None and run_as.value("service_principal_name"):
                out.append(Finding("JOB-003", r.type, r.display_name, r.at(run_as.line_of("service_principal_name")),
                                   f"run_as {run_as.value('service_principal_name')}"))
        elif r.type == "databricks_pipeline":
            if not r.get("catalog"):
                present = [k for k in ("target", "storage") if r.get(k)]
                detail = ", ".join(f"{k} = {r.get(k)}" for k in present) or "no catalog"
                out.append(Finding("DLT-001", r.type, r.display_name, r.at(b.line_of(present[0]) if present else None),
                                   detail))
        elif r.type == "databricks_repo":
            out.append(Finding("GIT-001", r.type, r.display_name, r.location, str(r.get("url", ""))))
        elif r.type == "databricks_group":
            if str(r.get("display_name", "")).lower() not in BUILTIN_GROUPS:
                out.append(Finding("IAM-001", r.type, r.display_name, r.location, r.address))
        elif r.type == "databricks_service_principal":
            out.append(Finding("IAM-002", r.type, str(r.get("display_name", r.name)), r.location,
                               f"application_id = {r.get('application_id') or 'not set'}"))
        elif r.type == "databricks_secret_scope":
            out.append(Finding("SEC-001", r.type, r.display_name, r.location, r.address))
        elif r.type == "databricks_global_init_script":
            out.append(Finding("INIT-002", r.type, r.display_name, r.location, r.address))
        elif r.type == "databricks_mount" and "MNT-001" not in suppress:
            out.append(Finding("MNT-001", r.type, r.display_name, r.location, r.address))
        elif r.type == "databricks_dbfs_file":
            out.append(Finding("LIB-001", r.type, str(r.get("path", r.name)), r.location, r.address))
    return out


def code_files(export_dir: Path, exclude: re.Pattern | None) -> list[Path]:
    return sorted(
        p for p in export_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in CODE_EXTENSIONS and ".terraform" not in p.parts
        and not (exclude and exclude.search(p.relative_to(export_dir).as_posix()))
    )


def scan_code(rules: Rules, export_dir: Path, exclude: re.Pattern | None) -> tuple[list[Finding], int]:
    out = []
    files = code_files(export_dir, exclude)
    for f in files:
        rel = f.relative_to(export_dir).as_posix()
        lines = f.read_text(errors="replace").splitlines()
        for rule_id, pattern in rules.code_rules:
            hits = [i + 1 for i, line in enumerate(lines) if pattern.search(line)]
            if hits:
                shown = ", ".join(str(h) for h in hits[:10]) + (" ..." if len(hits) > 10 else "")
                out.append(Finding(rule_id, "code", rel, f"{rel}:{hits[0]}", f"{len(hits)} lines: {shown}"))
    return out, len(files)


# ----------------------------------------------------------------------------------------------------------------------
# Inventory notebook output
# ----------------------------------------------------------------------------------------------------------------------
def load_inventory(inventory_dir: Path) -> tuple[dict, list[dict]]:
    sections, manifests = {}, []
    for f in sorted(inventory_dir.glob("*.json")):
        body = json.loads(f.read_text())
        if f.name.startswith("manifest"):
            manifests.append(body)
        elif "section" in body:
            sections[body["section"]] = body
    return sections, manifests


def location_kind(location: str | None) -> str:
    if not location:
        return "unknown"
    if location.startswith("dbfs:/mnt/"):
        return "mount"
    if location.startswith("dbfs:/Volumes/"):
        return "volume"
    if location.startswith("dbfs:/"):
        return "dbfs_root"
    return "cloud"


def resolve_mount(location: str, mounts: list[dict]) -> str:
    """Replace a dbfs:/mnt/... prefix with the mount source, using the longest matching mount point."""
    path = location[len("dbfs:"):]
    best = None
    for m in mounts:
        mp = m["mount_point"].rstrip("/")
        if path == mp or path.startswith(mp + "/"):
            if best is None or len(mp) > len(best["mount_point"].rstrip("/")):
                best = m
    if not best:
        return location
    return best["source"].rstrip("/") + path[len(best["mount_point"].rstrip("/")):]


def storage_root(url: str) -> str | None:
    m = re.match(r"^(abfss?|wasbs?)://([^/@]+@[^/]+)", url)
    if m:
        return f"{m.group(1)}://{m.group(2)}/"
    m = re.match(r"^(adl)://([^/]+)", url)
    if m:
        return f"{m.group(1)}://{m.group(2)}/"
    return None


def root_storage_account(url: str) -> bool:
    """True for a path in the workspace root storage account, whose name starts with dbstorage."""
    m = re.match(r"^(abfss?|wasbs?)://[^@/]+@([^./]+)\.", url)
    return bool(m and m.group(2).lower().startswith("dbstorage"))


def human_bytes(n: int | None) -> str:
    if n is None:
        return ""
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def analyze_inventory(sections: dict, manifests: list[dict], export_present: bool):
    out: list[Finding] = []
    ok = {name: s for name, s in sections.items() if s.get("status") == "ok"}
    mounts = ok.get("mounts", {}).get("mounts", [])
    output_paths = {m.get("parameters", {}).get("output_path", "").rstrip("/") + "/" for m in manifests}
    ext_locations: dict[str, dict] = defaultdict(lambda: {"tables": 0, "size_bytes": 0, "mounts": set()})

    for m in mounts:
        root = storage_root(m["source"])
        if root and not root_storage_account(m["source"]):
            ext_locations[root]["mounts"].add(m["mount_point"])
        out.append(Finding("MNT-002", "mount", m["mount_point"], "mounts.json", m["source"]))

    for t in ok.get("tables", {}).get("tables", []):
        name = f"{t['database']}.{t['table']}"
        if t.get("error"):
            out.append(Finding("TBL-006", "table", name, "tables.json", t["error"]))
            continue
        if t.get("type") == "VIEW":
            out.append(Finding("TBL-005", "view", name, "tables.json", "view"))
            continue
        loc = t.get("location")
        kind = location_kind(loc)
        size = human_bytes(t.get("size_bytes"))
        if kind == "dbfs_root":
            out.append(Finding("TBL-001", "table", name, "tables.json", f"{loc}" + (f" ({size})" if size else "")))
        elif t.get("type") == "MANAGED":
            out.append(Finding("TBL-002", "table", name, "tables.json", str(loc)))
        provider = t.get("provider")
        if provider == "hive":
            out.append(Finding("TBL-004", "table", name, "tables.json", "provider hive"))
        elif provider and provider != "delta":
            out.append(Finding("TBL-003", "table", name, "tables.json", f"provider {provider}"))
        if loc and kind in ("mount", "cloud"):
            resolved = resolve_mount(loc, mounts) if kind == "mount" else loc
            if root_storage_account(resolved):
                out.append(Finding("TBL-007", "table", name, "tables.json", resolved + (f" ({size})" if size else "")))
                continue  # the workspace root storage account cannot be an external location
            root = storage_root(resolved)
            if root:
                ext_locations[root]["tables"] += 1
                ext_locations[root]["size_bytes"] += t.get("size_bytes") or 0

    for fn in ok.get("tables", {}).get("functions", []):
        out.append(Finding("FN-001", "function", f"{fn['database']}.{fn['function']}", "tables.json", "function"))

    grants = ok.get("grants", {})
    if grants.get("available"):
        for g in grants.get("grants", []):
            out.append(Finding("GRANT-001", g["object_type"].lower(), g["object_key"] or g["object_type"],
                               "grants.json", f"{g['action_type']} to {g['principal']}"))

    dbfs = ok.get("dbfs", {})
    for folder in dbfs.get("folders", []):
        path = folder["path"]
        if any(path.startswith(p) for p in output_paths if p != "/"):
            continue
        if path.startswith("dbfs:/databricks/init/"):
            out.append(Finding("DBFS-002", "dbfs", path, "dbfs.json", f"{folder['file_count']} files"))
        elif folder.get("size_bytes", 0) > 0:
            out.append(Finding("DBFS-001", "dbfs", path, "dbfs.json",
                               f"{folder['file_count']} files, {human_bytes(folder['size_bytes'])}"))

    for s in ok.get("secrets", {}).get("scopes", []):
        if s.get("backend_type") == "AZURE_KEYVAULT":
            out.append(Finding("SEC-002", "secret_scope", s["name"], "secrets.json", s.get("keyvault_dns_name") or ""))

    if not export_present:
        for s in ok.get("init_scripts", {}).get("global_init_scripts", []):
            out.append(Finding("INIT-002", "global_init_script", s["name"], "init_scripts.json",
                               "enabled" if s.get("enabled") else "disabled"))

    mlflow = ok.get("mlflow", {})
    experiments = [e for e in mlflow.get("experiments", []) if e.get("lifecycle_stage") != "deleted"]
    if experiments:
        out.append(Finding("MLF-001", "mlflow", "experiments", "mlflow.json", f"{len(experiments)} experiments"))
    for m in mlflow.get("registered_models", []):
        out.append(Finding("MLF-002", "model", m["name"], "mlflow.json", f"{m['latest_versions']} latest versions"))

    activity = ok.get("activity", {})
    for j in activity.get("jobs", []):
        if not j.get("active_in_window"):
            out.append(Finding("ACT-001", "job", str(j.get("name")), "activity.json",
                               f"job_id {j['job_id']}, last run {j.get('last_run_start_time') or 'never'}"))

    locations = [
        {"storage_root": root, "tables": v["tables"], "size_bytes": v["size_bytes"],
         "mount_points": " ".join(sorted(v["mounts"]))}
        for root, v in sorted(ext_locations.items())
    ]
    return out, locations


# ----------------------------------------------------------------------------------------------------------------------
# Report
# ----------------------------------------------------------------------------------------------------------------------
def digest_inputs(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def effort_by_rule(rules: Rules, counts: Counter) -> dict[str, float]:
    result = {}
    for rule_id, n in counts.items():
        r = rules.by_id[rule_id]
        hours = n * float(r.get("effort_hours", 0))
        cap = r.get("effort_cap_hours")
        result[rule_id] = round(min(hours, float(cap)) if cap is not None else hours, 2)
    return result


def size_label(rules: Rules, hours: float) -> str:
    label = ""
    for size in rules.effort_sizes:
        label = size["label"]
        if hours < size["below_hours"]:
            return label
    return label


def md_escape(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


CLUSTER_SPEC_KEYS = ("spark_version", "node_type_id", "driver_node_type_id", "data_security_mode")


def block_index(resources: list[Resource]) -> dict:
    """For each file, the blocks of the resources, so that a finding can find its block from its line."""
    index = defaultdict(list)
    for r in resources:
        for b in r.block.walk():
            if not b.is_map:
                index[r.file].append((b.line, b.end, r, b))
    return index


def locate(index: dict, location: str) -> tuple[str, int | None, str, str]:
    """Return the file, the line, the resource address, and the block path of a location such as jobs.tf:42."""
    file, _, line = location.rpartition(":")
    if not file or not line.isdigit():
        return location, None, "", ""
    best = None
    for start, end, r, b in index.get(file, []):
        if start <= int(line) <= end and (best is None or start >= best[0]):
            best = (start, end, r, b)  # the innermost block that contains the line
    if best is None:
        return file, int(line), "", ""
    return file, int(line), best[2].address, best[3].path()


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(row) + "\n" for row in rows)


def table_outputs(rules: Rules, findings: list[Finding], counts: Counter, effort: dict, meta: dict,
                  resources: list[Resource], assessed: set[str]) -> dict:
    """JSON Lines files with flat fields, to load into tables. Each file has the same fields in each line."""
    base = {"run_id": meta["input_digest"][:16], "workspace": meta["workspace"]}
    index = block_index(resources)
    finding_rows = []
    for f in findings:
        r = rules.by_id[f.rule_id]
        file, line, address, block_path = locate(index, f.location)
        finding_rows.append({**base, "rule_id": f.rule_id, "title": r["title"], "severity": r["severity"],
                             "stage": r["stage"], "source": r["source"], "object_type": f.object_type,
                             "object_name": f.object_name, "address": address, "block_path": block_path,
                             "file": file, "line": line, "detail": f.detail, "recommendation": r["recommendation"],
                             "doc_url": rules.doc_url(f.rule_id)})
    rule_rows = [{**base, "rule_id": rule_id, "title": r["title"], "severity": r["severity"], "stage": r["stage"],
                  "findings": counts.get(rule_id, 0), "effort_hours": effort.get(rule_id, 0.0),
                  "assessed": r["source"] in assessed or (rule_id in EXPORT_ALSO and "export" in assessed)}
                 for rule_id, r in sorted(rules.by_id.items())]
    resource_rows = [{**base, "resource_type": r.type, "address": r.address, "file": r.file, "line": r.line}
                     for r in sorted(resources, key=lambda x: (x.file, x.line))]
    spec_rows = []
    for r in sorted(resources, key=lambda x: (x.file, x.line)):
        if r.type == "databricks_cluster_policy":
            continue
        for b in r.block.walk():
            if not b.is_map and any(k in b.attrs for k in CLUSTER_SPEC_KEYS[:3]):
                spec_rows.append({**base, "address": r.address, "block_path": b.path(),
                                  **{k: b.value(k) for k in CLUSTER_SPEC_KEYS}, "file": r.file, "line": b.line})
    return {"findings.jsonl": jsonl(finding_rows), "rules.jsonl": jsonl(rule_rows),
            "resources.jsonl": jsonl(resource_rows), "cluster_specs.jsonl": jsonl(spec_rows)}


def build_outputs(rules: Rules, findings: list[Finding], stats: dict, locations: list[dict], meta: dict,
                  resources: list[Resource] = (), assessed: set[str] = frozenset()) -> dict:
    findings = sorted(
        set(findings),
        key=lambda f: (SEVERITY_ORDER[rules.by_id[f.rule_id]["severity"]], f.rule_id, f.location, f.object_name, f.detail),
    )
    counts = Counter(f.rule_id for f in findings)
    effort = effort_by_rule(rules, counts)
    by_severity = Counter(rules.by_id[f.rule_id]["severity"] for f in findings)
    effort_stage: dict[int, float] = defaultdict(float)
    for rule_id, hours in effort.items():
        effort_stage[rules.by_id[rule_id]["stage"]] += hours
    total = round(sum(effort.values()), 1)

    # summary.json holds only counts and estimates, so it can be shared. Error text stays in report.md.
    summary = {
        "tool_version": TOOL_VERSION,
        "rules_version": rules.version,
        **{k: v for k, v in meta.items() if k != "limitations"},
        "findings_by_severity": {s: by_severity.get(s, 0) for s in SEVERITY_ORDER},
        "findings_by_rule": dict(sorted(counts.items())),
        "effort_hours_by_rule": dict(sorted(effort.items())),
        "effort_hours_by_stage": {str(k): round(v, 1) for k, v in sorted(effort_stage.items())},
        "effort_hours_total": total,
        "effort_size": size_label(rules, total),
        "inventory": stats,
    }

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["rule_id", "severity", "stage", "title", "object_type", "object_name", "location", "detail", "doc"])
    for f in findings:
        r = rules.by_id[f.rule_id]
        w.writerow([f.rule_id, r["severity"], r["stage"], r["title"], f.object_type, f.object_name, f.location,
                    f.detail, rules.doc_url(f.rule_id)])
    findings_csv = buf.getvalue()

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["storage_root", "tables", "size_bytes", "mount_points"])
    for loc in locations:
        w.writerow([loc["storage_root"], loc["tables"], loc["size_bytes"], loc["mount_points"]])
    locations_csv = buf.getvalue()

    md = []
    md.append(f"# Legacy workspace assessment: {meta['workspace']}\n")
    md.append(f"Tool version {TOOL_VERSION}, rules version {rules.version}. Input digest `{meta['input_digest'][:16]}`.\n")
    md.append("Sources: " + ", ".join(meta["sources"]) + ".\n")
    if meta.get("node_type_source"):
        md.append(f"Node types checked against: {meta['node_type_source']}.\n")
    if meta.get("spark_version_source"):
        md.append(f"Runtime versions checked against: {meta['spark_version_source']}.\n")
    md.append("## Summary\n")
    md.append("| Severity | Findings |\n|---|---|")
    for s in SEVERITY_ORDER:
        md.append(f"| {s} | {by_severity.get(s, 0)} |")
    md.append("")
    md.append(f"**Estimated effort:** {total} hours ({summary['effort_size']}). The effort weights in `rules.toml` are "
              "placeholders. Calibrate them before you use this estimate for planning.\n")
    md.append("| Stage | Effort (hours) |\n|---|---|")
    for stage, hours in sorted(effort_stage.items()):
        md.append(f"| {stage} | {round(hours, 1)} |")
    md.append("")

    md.append("## Inventory\n")
    md.append("| Item | Count |\n|---|---|")
    for key, value in stats.items():
        md.append(f"| {md_escape(key)} | {value} |")
    md.append("")

    md.append("## Findings by rule\n")
    md.append("| Rule | Severity | Stage | Title | Findings | Effort (hours) |\n|---|---|---|---|---|---|")
    for rule_id in sorted(counts, key=lambda i: (SEVERITY_ORDER[rules.by_id[i]["severity"]], i)):
        r = rules.by_id[rule_id]
        md.append(f"| [{rule_id}](#{rule_id.lower()}) | {r['severity']} | {r['stage']} | {md_escape(r['title'])} | "
                  f"{counts[rule_id]} | {effort[rule_id]} |")
    md.append("")

    if locations:
        md.append("## Candidate external locations\n")
        md.append("Storage that tables and mounts use. Each storage root needs a storage credential and an external "
                  "location in the new environment. Size includes only Delta tables.\n")
        md.append("| Storage root | Tables | Size | Mount points |\n|---|---|---|---|")
        for loc in locations:
            md.append(f"| {md_escape(loc['storage_root'])} | {loc['tables']} | {human_bytes(loc['size_bytes'] or None)} | "
                      f"{md_escape(loc['mount_points'])} |")
        md.append("")

    md.append("## Details\n")
    grouped = defaultdict(list)
    for f in findings:
        grouped[f.rule_id].append(f)
    for rule_id in sorted(grouped, key=lambda i: (SEVERITY_ORDER[rules.by_id[i]["severity"]], i)):
        r = rules.by_id[rule_id]
        items = grouped[rule_id]
        md.append(f"### {rule_id}\n")
        md.append(f"**{md_escape(r['title'])}** ({r['severity']}, stage {r['stage']}). {r['recommendation']} "
                  f"[Guidance]({rules.doc_url(rule_id)})\n")
        md.append("| Object | Location | Detail |\n|---|---|---|")
        for f in items[:MD_DETAIL_LIMIT]:
            md.append(f"| {md_escape(f.object_name)} | {md_escape(f.location)} | {md_escape(f.detail)} |")
        if len(items) > MD_DETAIL_LIMIT:
            md.append(f"\n{len(items) - MD_DETAIL_LIMIT} more in `findings.csv`.")
        md.append("")

    if meta.get("limitations"):
        md.append("## Not assessed\n")
        for item in meta["limitations"]:
            md.append(f"- {item}")
        md.append("")

    return {
        "report.md": "\n".join(md),
        "findings.csv": findings_csv,
        "external_locations.csv": locations_csv,
        "summary.json": json.dumps(summary, indent=2, sort_keys=False) + "\n",
        **table_outputs(rules, findings, counts, effort, meta, list(resources), set(assessed)),
    }


def run(args) -> dict:
    rules = Rules(args.rules, args.new_node_types, args.new_spark_versions)
    findings: list[Finding] = []
    stats: dict[str, int] = {}
    sources, limitations, digest_files = [], [], [args.rules]
    digest_files += [f for f in (args.new_node_types, args.new_spark_versions) if f]  # the lists change the result
    locations: list[dict] = []
    sections: dict = {}
    manifests: list[dict] = []

    if args.inventory_dir:
        sections, manifests = load_inventory(args.inventory_dir)
        digest_files += sorted(args.inventory_dir.glob("*.json"))
        sources.append(f"inventory ({', '.join(sorted(sections))})")
        for name in ("tables", "grants", "mounts", "dbfs", "activity", "secrets", "init_scripts", "mlflow"):
            s = sections.get(name)
            if s is None:
                limitations.append(f"Inventory section `{name}` was not collected.")
            elif s.get("status") != "ok":
                limitations.append(f"Inventory section `{name}` failed: {s.get('error')}")
        g = sections.get("grants", {})
        if g.get("status") == "ok" and not g.get("available"):
            limitations.append("Table access control grants were not collected: " + g.get("reason", "") +
                               " If the workspace uses table access control, run the `grants` section on a cluster "
                               "with table access control.")
        if sections.get("dbfs", {}).get("truncated"):
            limitations.append("DBFS root sizes are truncated at `dbfs_max_entries` entries.")
    else:
        limitations.append("No inventory: Hive metastore tables, grants, mounts, DBFS usage, job activity, "
                           "secret scope backends, and MLflow objects were not assessed.")

    suppress = {"MNT-001"} if sections.get("mounts", {}).get("status") == "ok" else set()
    resources: list[Resource] = []
    if args.export_dir:
        resources = load_export(args.export_dir)
        findings += analyze_export(rules, resources, suppress)
        scope_list = load_scope_list(args.export_dir)
        findings += analyze_secrets(resources, load_variables(args.export_dir), scope_list, sections)
        if scope_list is not None:
            digest_files.append(args.export_dir / SCOPE_LIST)
        elif sections.get("secrets", {}).get("status") != "ok":
            limitations.append(f"Azure Key Vault-backed secret scopes were not checked (SEC-002): the export has no "
                               f"{SCOPE_LIST}, and there is no inventory. Scopes with no secrets are SEC-004.")
        exclude = re.compile(args.exclude_code_paths) if args.exclude_code_paths else None
        code_findings, n_code_files = scan_code(rules, args.export_dir, exclude)
        findings += code_findings
        digest_files += sorted(args.export_dir.glob("*.tf"))
        digest_files += code_files(args.export_dir, exclude)
        sources.append("exporter output")
        for rtype, n in sorted(Counter(r.type for r in resources).items()):
            stats[rtype] = n
        stats["code files scanned"] = n_code_files
        if rules.new_node_types is None:
            limitations.append("Node types were checked against the patterns in rules.toml, not against the new "
                               "workspace. A node type can match a pattern and not start in the new workspace. For "
                               "the readiness check, use --new-node-types.")
        if rules.spark_versions is None:
            limitations.append("Runtime versions were not checked against the versions that the new workspace "
                               "offers (DBR-003, DBR-004). For the readiness check, use --new-spark-versions.")
    else:
        limitations.append("No exporter output: clusters, jobs, policies, permissions, and code were not assessed.")

    if sections:
        inv_findings, locations = analyze_inventory(sections, manifests, bool(args.export_dir))
        exported = {f.object_name for f in findings if f.rule_id == "SEC-002"}  # the export already reports these
        findings += [f for f in inv_findings if not (f.rule_id == "SEC-002" and f.object_name in exported)]
        ok = {n: s for n, s in sections.items() if s.get("status") == "ok"}
        tables = ok.get("tables", {}).get("tables", [])
        if "tables" in ok:
            stats["Hive metastore databases"] = len(ok["tables"].get("databases", []))
            stats["Hive metastore tables"] = sum(1 for t in tables if t.get("type") != "VIEW")
            stats["Hive metastore views"] = sum(1 for t in tables if t.get("type") == "VIEW")
            stats["Hive metastore table size (Delta, GiB)"] = round(
                sum(t.get("size_bytes") or 0 for t in tables) / 1024**3, 1)
        if "activity" in ok:
            jobs = ok["activity"].get("jobs", [])
            stats[f"jobs active in the last {ok['activity'].get('activity_days')} days"] = sum(
                1 for j in jobs if j.get("active_in_window"))
            stats["jobs (all)"] = len(jobs)
        if "mounts" in ok:
            stats["DBFS mounts"] = len(ok["mounts"].get("mounts", []))

    meta = {
        "workspace": args.workspace_name or (manifests[0].get("workspace_url") if manifests else "legacy workspace"),
        "sources": sources,
        "input_digest": digest_inputs(digest_files),
        "node_type_source": rules.new_node_types_source or "virtual network encryption series in rules.toml",
        "spark_version_source": rules.spark_versions_source or "",
        "limitations": limitations + [
            "Unqualified table names in code (for example `SELECT * FROM sales`) are not detected.",
            "Storage account permissions in Azure (RBAC and ACLs) are not assessed.",
            "Systems outside the workspace that call it, such as Azure Data Factory, are not assessed.",
        ],
    }
    assessed = ({"export", "code"} if args.export_dir else set()) | ({"inventory"} if args.inventory_dir else set())
    return build_outputs(rules, findings, stats, locations, meta, resources, assessed)


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--export-dir", type=Path, help="Exporter output directory for the legacy workspace")
    parser.add_argument("--inventory-dir", type=Path, help="Downloaded output of inventory_notebook.py")
    parser.add_argument("--new-node-types", type=Path,
                        help="Output of `databricks clusters list-node-types --output json` for the new workspace")
    parser.add_argument("--new-spark-versions", type=Path,
                        help="Output of `databricks clusters spark-versions --output json` for the new workspace")
    parser.add_argument("--rules", type=Path, default=here / "rules.toml", help="Rules file (default: rules.toml)")
    parser.add_argument("--workspace-name", help="Name for the report title")
    parser.add_argument("--exclude-code-paths", default=r"(^|/)\.bundle/azgov-migration/",
                        help="Regular expression for exported code paths to skip (default: the files of this bundle)")
    parser.add_argument("--out", type=Path, default=Path("assessment-report"), help="Output directory")
    parser.add_argument("--fail-on", choices=["blocker", "required", "review"],
                        help=f"Exit with code {GATE_FAILED} if there are findings of this severity or higher. Use it "
                             "as a readiness check on the modified export before the apply.")
    parser.add_argument("--stages", default="1,2,3,4,5",
                        help="Comma-separated migration stages whose rules --fail-on checks (default: all). For "
                             "example, 1 checks that the stage 1 fixes in the legacy workspace are complete.")
    parser.add_argument("--allow", action="append", default=[], metavar="RULE_ID",
                        help="Rule that does not fail the check, for an accepted exception. Can be repeated.")
    args = parser.parse_args(argv)
    if not args.export_dir and not args.inventory_dir:
        parser.error("pass --export-dir, --inventory-dir, or both")
    for p in (args.export_dir, args.inventory_dir):
        if p and not p.is_dir():
            parser.error(f"{p} is not a directory")
    try:  # Read the input files here, so that a missing or bad file is a usage error (exit code 2).
        Rules(args.rules, args.new_node_types, args.new_spark_versions)
    except (OSError, ValueError, KeyError, TypeError) as e:
        parser.error(f"cannot read the rules or the lists of the new workspace: {e}")
    stages = None
    if args.fail_on:
        try:
            stages = {int(x) for x in args.stages.split(",") if x.strip()}
        except ValueError:
            parser.error(f"--stages must be comma-separated numbers, not {args.stages!r}")
        rules = Rules(args.rules, None)
        unknown = sorted(set(args.allow) - set(rules.by_id))
        if unknown:
            parser.error(f"unknown rule IDs in --allow: {', '.join(unknown)}")
        list_stages = {rules.by_id[rule_id]["stage"] for rule_id in ("NODE-001", "NODE-002", "DBR-003")}
        missing = [flag for flag, path in (("--new-node-types", args.new_node_types),
                                           ("--new-spark-versions", args.new_spark_versions)) if not path]
        if args.export_dir and missing and stages & list_stages:
            parser.error(f"--fail-on for stage 3 needs {' and '.join(missing)}. Without the lists of the new "
                         "workspace, the check cannot find node types that the new workspace cannot start and "
                         "runtime versions that it does not offer.")

    outputs = run(args)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (args.out / name).write_text(content)
    summary = json.loads(outputs["summary.json"])
    print(f"Wrote {', '.join(outputs)} to {args.out}")
    print("Findings: " + ", ".join(f"{k} {v}" for k, v in summary["findings_by_severity"].items()))
    print(f"Estimated effort: {summary['effort_hours_total']} hours ({summary['effort_size']})")
    if args.fail_on:
        failing = gate_failures(rules, summary["findings_by_rule"], args.fail_on, set(args.allow), stages)
        if failing:
            print(f"Readiness check failed: findings at severity {args.fail_on} or higher in stages "
                  f"{','.join(map(str, sorted(stages)))}:")
            for rule_id, n in failing:
                print(f"  {rule_id} ({rules.by_id[rule_id]['severity']}): {n} - {rules.by_id[rule_id]['title']}")
            return GATE_FAILED
        print(f"Readiness check passed: no findings at severity {args.fail_on} or higher"
              + (f" (allowed: {', '.join(sorted(args.allow))})" if args.allow else "") + ".")
    return 0


def gate_failures(rules: Rules, counts: dict, fail_on: str, allow: set[str],
                  stages: set[int] | None = None) -> list[tuple[str, int]]:
    limit = SEVERITY_ORDER[fail_on]
    return sorted(
        (rule_id, n) for rule_id, n in counts.items()
        if n and rule_id not in allow and SEVERITY_ORDER[rules.by_id[rule_id]["severity"]] <= limit
        and (stages is None or rules.by_id[rule_id]["stage"] in stages)
    )


if __name__ == "__main__":
    sys.exit(main())
