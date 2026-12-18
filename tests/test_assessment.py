import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the root of the repository
PKG = ROOT / "src" / "azgov_migration"
FIXTURES = HERE / "fixtures"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import fakes  # noqa: E402


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


from azgov_migration import assess  # noqa: E402
inventory = load_module("inventory_notebook", ROOT / "src" / "notebooks" / "inventory_notebook.py")


# ----------------------------------------------------------------------------------------------------------------------
# Inventory notebook
# ----------------------------------------------------------------------------------------------------------------------
# The inventory_dir fixture is in conftest.py.


def read(out, name):
    return json.loads((out / f"{name}.json").read_text())


def test_inventory_writes_every_section(inventory_dir):
    for name in inventory.ALL_SECTIONS:
        assert read(inventory_dir, name)["status"] == "ok", name
    assert read(inventory_dir, "manifest_all")["sections"] == {s: "ok" for s in inventory.ALL_SECTIONS}
    assert read(inventory_dir, "manifest_grants")["sections"] == {"grants": "ok"}


def test_inventory_tables(inventory_dir):
    tables = {f"{t['database']}.{t['table']}": t for t in read(inventory_dir, "tables")["tables"]}
    assert tables["default.scratch"]["location"] == "dbfs:/user/hive/warehouse/scratch"
    assert tables["default.scratch"]["size_bytes"] == 2 * 1024**3
    assert tables["sales.orders_v"]["type"] == "VIEW"
    assert tables["sales.orders_v"]["view_text"] == "SELECT * FROM sales.orders"
    assert "size_bytes" not in tables["sales.legacy_csv"]
    assert tables["sales.broken"]["error"].startswith("RuntimeError: Path does not exist")
    assert "stack" not in tables["sales.broken"]["error"]
    assert list(tables) == sorted(tables)


def test_inventory_grants_only_on_table_acl_cluster(tmp_path, monkeypatch):
    monkeypatch.setattr(inventory, "Api", fakes.FakeApi)
    out = tmp_path / "inv"
    out.mkdir()
    inventory.main(fakes.FakeSpark(table_acl=False), fakes.FakeDbutils(out, {"sections": "grants"}))
    grants = read(out, "grants")
    assert grants["status"] == "ok" and grants["available"] is False


def test_inventory_grants_filter_parent_objects(inventory_dir):
    grants = read(inventory_dir, "grants")["grants"]
    assert {(g["object_type"], g["principal"], g["action_type"]) for g in grants} == {
        ("CATALOG", "admins", "OWN"),
        ("DATABASE", "analysts", "USAGE"),
        ("TABLE", "analysts", "SELECT"),
    }


def test_inventory_dbfs_buckets(inventory_dir):
    folders = {f["path"]: f for f in read(inventory_dir, "dbfs")["folders"]}
    assert folders["dbfs:/FileStore/raw/"]["size_bytes"] == 4 * 1024**2  # includes the 2024/ subfolder
    assert folders["dbfs:/"]["size_bytes"] == 10
    assert "dbfs:/databricks/init/" in folders
    assert not any(p.startswith(("dbfs:/mnt/", "dbfs:/user/hive/warehouse/")) for p in folders)


def test_dbfs_bucket():
    assert inventory.dbfs_bucket("dbfs:/a/b/c/file.txt", 2) == "dbfs:/a/b/"
    assert inventory.dbfs_bucket("dbfs:/a/", 2) == "dbfs:/a/"
    assert inventory.dbfs_bucket("dbfs:/file.txt", 2) == "dbfs:/"


def test_inventory_activity(inventory_dir):
    jobs = {j["job_id"]: j for j in read(inventory_dir, "activity")["jobs"]}
    assert jobs[111]["active_in_window"] is True
    assert jobs[222]["active_in_window"] is False
    clusters = read(inventory_dir, "activity")["clusters"]
    assert [c["cluster_id"] for c in clusters] == ["0123-456789"]  # job clusters are skipped


def test_inventory_rejects_old_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(inventory, "Api", fakes.FakeApi)
    with pytest.raises(RuntimeError, match="13.3 LTS"):
        inventory.main(fakes.FakeSpark(spark_version="12.2.x-scala2.12"), fakes.FakeDbutils(tmp_path))


def test_inventory_rejects_unknown_section(tmp_path, monkeypatch):
    monkeypatch.setattr(inventory, "Api", fakes.FakeApi)
    with pytest.raises(ValueError, match="Unknown sections"):
        inventory.main(fakes.FakeSpark(), fakes.FakeDbutils(tmp_path, {"sections": "tables,nope"}))


def test_section_failure_is_recorded(tmp_path, monkeypatch):
    class BrokenApi(fakes.FakeApi):
        def get(self, path, params=None):
            if path == "/api/2.0/secrets/scopes/list":
                raise PermissionError("403 Forbidden")
            return super().get(path, params)

    monkeypatch.setattr(inventory, "Api", BrokenApi)
    inventory.main(fakes.FakeSpark(), fakes.FakeDbutils(tmp_path, {"sections": "secrets,init_scripts"}))
    assert read(tmp_path, "secrets")["status"] == "error"
    assert read(tmp_path, "init_scripts")["status"] == "ok"


# ----------------------------------------------------------------------------------------------------------------------
# assess.py
# ----------------------------------------------------------------------------------------------------------------------
def run_assess(tmp_path, *extra):
    out = tmp_path / "report"
    assert assess.main([*extra, "--workspace-name", "test", "--out", str(out)]) == 0
    with open(out / "findings.csv") as f:
        rows = list(csv.DictReader(f))
    return out, rows


def by_rule(rows):
    result = {}
    for row in rows:
        result.setdefault(row["rule_id"], []).append(row)
    return result


def test_export_rules(tmp_path):
    _, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"))
    rules = by_rule(rows)
    details = lambda rule_id: sorted(r["detail"] for r in rules.get(rule_id, []))  # noqa: E731

    assert any("Standard_DS3_v2" in d for d in details("NODE-001"))
    assert any("Standard_E8s_v3" in d for d in details("NODE-001"))
    assert any("Standard_DS4_v2" in d for d in details("NODE-001"))  # pipeline cluster
    assert not any("Standard_E8ds_v5" in d or "Standard_D4ds_v5" in d for d in details("NODE-001"))
    # The policy allows Standard_DS3_v2 and Standard_E8ds_v5, so clusters can still use one allowed node type.
    assert "NODE-002" not in rules
    assert details("NODE-004") == ["policy rule node_type_id (allowlist): these node types cannot start: Standard_DS3_v2"]
    assert any("10.4.x" in d for d in details("DBR-001"))
    assert any("12.2.x" in d for d in details("DBR-001"))
    assert "policy rule spark_version (fixed) = 11.3.x-scala2.12" in details("DBR-001")
    assert any("LEGACY_PASSTHROUGH" in d for d in details("ACCESS-001"))
    assert any("not set" in d for d in details("ACCESS-001"))  # job cluster without data_security_mode
    assert "policy rule data_security_mode (fixed) = LEGACY_TABLE_ACL" in details("ACCESS-001")
    assert len(rules["ACCESS-002"]) == 2
    assert len(rules["ACCESS-003"]) == 1
    assert len(rules["INIT-001"]) == 1
    assert len(rules["LIB-002"]) == 1
    lib = details("LIB-001")
    assert any("legacy.jar" in d for d in lib) and any("old.egg" in d for d in lib)
    assert any(r["object_type"] == "databricks_dbfs_file" for r in rules["LIB-001"])
    assert len(rules["JOB-001"]) == 1
    assert [r["object_name"] for r in rules["JOB-002"]] == ["Nightly ETL"]  # the paused job isn't reported
    assert len(rules["JOB-003"]) == 1
    assert len(rules["JOB-004"]) == 1
    assert details("DLT-001") == ["target = bronze, storage = dbfs:/pipelines/bronze"]
    assert len(rules["CLU-001"]) == 2
    assert len(rules["GIT-001"]) == 1
    assert [r["object_name"] for r in rules["IAM-001"]] == ["data-engineers"]  # admins is built in
    assert len(rules["IAM-002"]) == 1
    assert len(rules["SEC-001"]) == 1
    assert len(rules["INIT-002"]) == 1


def test_code_rules(tmp_path):
    _, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"))
    code = {(r["rule_id"], r["object_name"]) for r in rows if r["object_type"] == "code"}
    nb = "notebooks/Users/analyst/ingest.py"
    sql = "workspace_files/Shared/helper.sql"
    assert code == {
        ("CODE-001", nb), ("CODE-002", nb), ("CODE-002", sql), ("CODE-003", nb), ("CODE-004", nb),
        ("CODE-005", nb), ("CODE-006", nb), ("CODE-007", nb),
    }


def test_inventory_rules(tmp_path, inventory_dir):
    out, rows = run_assess(tmp_path, "--inventory-dir", str(inventory_dir))
    rules = by_rule(rows)
    names = lambda rule_id: sorted(r["object_name"] for r in rules.get(rule_id, []))  # noqa: E731
    assert names("TBL-001") == ["default.scratch"]
    assert names("TBL-002") == ["sales.customers"]
    assert names("TBL-003") == ["sales.legacy_csv"]
    assert names("TBL-004") == ["sales.serde"]
    assert names("TBL-005") == ["sales.orders_v"]
    assert names("TBL-006") == ["sales.broken"]
    assert names("FN-001") == ["sales.spark_catalog.sales.mask_email"]
    assert len(rules["GRANT-001"]) == 3
    assert len(rules["MNT-002"]) == 3
    assert names("DBFS-001") == ["dbfs:/", "dbfs:/FileStore/raw/"]  # the inventory output folder is skipped
    assert names("DBFS-002") == ["dbfs:/databricks/init/"]
    assert names("SEC-002") == ["kv"]
    assert names("INIT-002") == ["certs"]  # from the inventory, because there's no export
    assert rules["MLF-001"][0]["detail"] == "1 experiments"  # deleted experiments aren't counted
    assert names("MLF-002") == ["churn"]
    assert names("ACT-001") == ["Paused"]

    with open(out / "external_locations.csv") as f:
        locations = {r["storage_root"]: r for r in csv.DictReader(f)}
    lake = "abfss://lake@lakeacct.dfs.core.usgovcloudapi.net/"
    silver = "abfss://silver@lakeacct.dfs.core.usgovcloudapi.net/"
    raw = "abfss://raw@lake.dfs.core.usgovcloudapi.net/"
    assert locations[lake]["tables"] == "1"  # sales.orders through /mnt/lake
    assert locations[silver]["tables"] == "1"  # sales.customers through the longer mount point /mnt/lake/silver
    assert locations[raw]["tables"] == "2"


def test_mount_findings_prefer_inventory(tmp_path, inventory_dir):
    _, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"), "--inventory-dir", str(inventory_dir))
    rules = by_rule(rows)
    assert "MNT-001" not in rules and len(rules["MNT-002"]) == 3
    assert [r["object_type"] for r in rules["INIT-002"]] == ["databricks_global_init_script"]  # not reported twice


def test_new_node_types_file(tmp_path):
    node_types = tmp_path / "node-types.json"
    node_types.write_text(json.dumps({"node_types": [
        {"node_type_id": "Standard_E8s_v3"},
        {"node_type_id": "Standard_E8ds_v5", "node_info": {"status": ["NotEnabledOnSubscription"]}},
        {"node_type_id": "Standard_D4ds_v5", "node_info": {}},
    ]}))
    _, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"), "--new-node-types", str(node_types))
    flagged = {r["detail"].rsplit(" = ", 1)[-1] for r in rows if r["rule_id"] == "NODE-001"}
    assert "Standard_E8s_v3" not in flagged  # available in the new workspace
    assert "Standard_E8ds_v5" in flagged  # listed, but can't start
    assert "Standard_D4ds_v5" not in flagged


def test_output_is_deterministic(tmp_path, inventory_dir):
    args = ["--export-dir", str(FIXTURES / "legacy_export"), "--inventory-dir", str(inventory_dir)]
    out1, _ = run_assess(tmp_path / "a", *args)
    out2, _ = run_assess(tmp_path / "b", *args)
    for name in ("report.md", "findings.csv", "external_locations.csv", "summary.json", "findings.jsonl",
                 "rules.jsonl", "resources.jsonl", "cluster_specs.jsonl"):
        assert (out1 / name).read_bytes() == (out2 / name).read_bytes(), name


def test_summary_and_effort(tmp_path, inventory_dir):
    out, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"), "--inventory-dir", str(inventory_dir))
    summary = json.loads((out / "summary.json").read_text())
    assert sum(summary["findings_by_severity"].values()) == len(rows)
    assert summary["effort_hours_total"] == round(sum(summary["effort_hours_by_rule"].values()), 1)
    assert summary["effort_size"] in {"S", "M", "L", "XL"}
    assert summary["inventory"]["Hive metastore tables"] == 6
    report = (out / "report.md").read_text()
    assert "## Candidate external locations" in report and "### NODE-001" in report


def test_requires_an_input(tmp_path):
    with pytest.raises(SystemExit):
        assess.main(["--out", str(tmp_path)])


def test_every_rule_is_documented():
    rules = assess.Rules(PKG / "rules.toml", None)
    for rule_id, rule in rules.by_id.items():
        assert rule["severity"] in assess.SEVERITY_ORDER, rule_id
        assert rule["stage"] in (1, 2, 3, 4, 5), rule_id
        assert rule["doc"].startswith(("docs/", "README.md")), rule_id
        assert (ROOT / rule["doc"].split("#")[0]).exists(), rule_id


def test_supported_node_type_patterns():
    rules = assess.Rules(PKG / "rules.toml", None)
    for ok in ("Standard_D4ds_v5", "Standard_E8s_v4", "Standard_E16-4ds_v5", "Standard_E8ds_v6", "Standard_F8as_v6",
               "Standard_L8s_v3", "Standard_M128s_v2", "Standard_D8as_v5"):
        assert rules.node_type_supported(ok), ok
    for bad in ("Standard_DS3_v2", "Standard_E8s_v3", "Standard_F8s_v2", "Standard_L8s_v2", "Standard_D4s_v3",
                "Standard_NC6s_v3"):
        assert not rules.node_type_supported(bad), bad


def test_grants_only_run_does_not_use_the_api(tmp_path, monkeypatch):
    class NoApi:
        def __init__(self, *args, **kwargs):
            raise AssertionError("the grants section must not create a REST client")

    monkeypatch.setattr(inventory, "Api", NoApi)
    inventory.main(fakes.FakeSpark(table_acl=True), fakes.FakeDbutils(tmp_path, {"sections": "grants"}))
    assert read(tmp_path, "grants")["available"] is True


def test_summary_has_no_error_text(tmp_path, inventory_dir):
    (inventory_dir / "secrets.json").write_text(json.dumps(
        {"section": "secrets", "status": "error", "error": "403 on abfss://secret-path@acct/"}))
    out, _ = run_assess(tmp_path, "--inventory-dir", str(inventory_dir))
    assert "secret-path" not in (out / "summary.json").read_text()
    assert "secret-path" in (out / "report.md").read_text()  # the report still explains what failed


def spark_versions_file(tmp_path, *keys):
    """Write a runtime version list of the new workspace, in the format of `databricks clusters spark-versions`."""
    path = tmp_path / "spark-versions-new.json"
    path.write_text(json.dumps({"versions": [{"key": k, "name": k} for k in keys]}))
    return path


def lists(tmp_path, *node_type_ids, versions=("13.3.x-scala2.12", "15.4.x-scala2.12")):
    """The options for both lists of the new workspace."""
    return ["--new-node-types", str(node_types_file(tmp_path, *node_type_ids)),
            "--new-spark-versions", str(spark_versions_file(tmp_path, *versions))]


def node_types_file(tmp_path, *node_type_ids):
    """Write a node type list of the new workspace, in the format of `databricks clusters list-node-types`."""
    path = tmp_path / "node-types-new.json"
    path.write_text(json.dumps({"node_types": [{"node_type_id": n} for n in node_type_ids]}))
    return path


def test_fail_on_blocker(tmp_path, capsys):
    args = ["--export-dir", str(FIXTURES / "legacy_export"), "--out", str(tmp_path / "r"),
            *lists(tmp_path, "Standard_E8ds_v6")]
    assert assess.main([*args, "--fail-on", "blocker"]) == assess.GATE_FAILED
    assert "NODE-001 (blocker)" in capsys.readouterr().out
    assert (tmp_path / "r" / "report.md").exists()  # the report is written even when the check fails


def test_fail_on_passes_on_a_clean_export(tmp_path, capsys):
    clean = tmp_path / "modified"
    clean.mkdir()
    (clean / "compute.tf").write_text('''resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "15.4.x-scala2.12"
  node_type_id       = "Standard_E8ds_v5"
  data_security_mode = "USER_ISOLATION"
}
''')
    args = ["--export-dir", str(clean), "--out", str(tmp_path / "r"), *lists(tmp_path, "Standard_E8ds_v5")]
    assert assess.main([*args, "--fail-on", "blocker"]) == 0
    assert "Readiness check passed" in capsys.readouterr().out
    assert assess.main([*args, "--fail-on", "review"]) == 0  # CLU-001 is info, below review


def test_fail_on_allow(tmp_path, capsys):
    export = tmp_path / "modified"
    export.mkdir()
    (export / "compute.tf").write_text('''resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "15.4.x-scala2.12"
  node_type_id       = "Standard_DS3_v2"
  data_security_mode = "USER_ISOLATION"
}
''')
    args = ["--export-dir", str(export), "--out", str(tmp_path / "r"), "--fail-on", "blocker",
            *lists(tmp_path, "Standard_E8ds_v6")]
    assert assess.main(args) == assess.GATE_FAILED
    assert assess.main([*args, "--allow", "NODE-001"]) == 0
    assert "allowed: NODE-001" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        assess.main([*args, "--allow", "NOPE-001"])


def test_fail_on_stages(tmp_path, capsys):
    export = tmp_path / "legacy"
    export.mkdir()
    # Stage 1 is done (supported runtime, no DBFS init scripts), but the node type is a stage 3 change.
    (export / "compute.tf").write_text('''resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "13.3.x-scala2.12"
  node_type_id       = "Standard_DS3_v2"
  data_security_mode = "SINGLE_USER"
}
''')
    args = ["--export-dir", str(export), "--out", str(tmp_path / "r"), "--fail-on", "blocker"]
    assert assess.main([*args, "--stages", "1"]) == 0  # stage 1 doesn't need the node types of the new workspace
    assert assess.main([*args, *lists(tmp_path, "Standard_E8ds_v6"), "--stages", "1,3"]) == assess.GATE_FAILED
    assert "in stages 1,3" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        assess.main([*args, "--stages", "one"])


def test_fail_on_stage_3_needs_new_node_types(tmp_path, capsys):
    # The patterns in rules.toml accept Standard_E8ds_v5, but a new workspace can list it and not start it.
    export = tmp_path / "modified"
    export.mkdir()
    (export / "compute.tf").write_text('''resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "15.4.x-scala2.12"
  node_type_id       = "Standard_E8ds_v5"
  data_security_mode = "USER_ISOLATION"
}
''')
    args = ["--export-dir", str(export), "--out", str(tmp_path / "r"), "--fail-on", "blocker"]
    with pytest.raises(SystemExit) as e:
        assess.main(args)
    assert e.value.code == 2
    assert "needs --new-node-types" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()  # the check stops before the run
    assert assess.main([*args, "--stages", "1"]) == 0


def test_report_says_when_node_types_come_from_patterns(tmp_path):
    out, _ = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"))
    assert "checked against the patterns in rules.toml" in (out / "report.md").read_text()
    out, _ = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"),
                        "--new-node-types", str(node_types_file(tmp_path, "Standard_E8ds_v6")))
    assert "checked against the patterns in rules.toml" not in (out / "report.md").read_text()


def test_job_task_with_a_legacy_cluster_id(tmp_path, capsys):
    # Without the compute service, the export keeps the legacy cluster ID as text. The apply then fails for the job.
    export = tmp_path / "modified"
    export.mkdir()
    (export / "jobs.tf").write_text('''resource "databricks_job" "etl" {
  name = "etl"
  task {
    task_key            = "literal"
    existing_cluster_id = "0123-456789-abcdefgh"
  }
  task {
    task_key            = "reference"
    existing_cluster_id = databricks_cluster.shared.id
  }
}
''')
    _, rows = run_assess(tmp_path, "--export-dir", str(export))
    detail = {r["rule_id"]: r["detail"] for r in rows if r["rule_id"] in ("JOB-001", "JOB-005")}
    assert "literal uses 0123-456789-abcdefgh" in detail["JOB-005"]
    assert "reference uses ${databricks_cluster.shared.id}" in detail["JOB-001"]
    args = ["--export-dir", str(export), "--out", str(tmp_path / "r"), "--fail-on", "blocker",
            *lists(tmp_path, "Standard_E8ds_v6")]
    assert assess.main(args) == assess.GATE_FAILED
    assert "JOB-005 (blocker)" in capsys.readouterr().out


def test_table_files(tmp_path, inventory_dir):
    out, rows = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"),
                           "--inventory-dir", str(inventory_dir))
    tables = {}
    for name in ("findings", "rules", "resources", "cluster_specs"):
        lines = [json.loads(line) for line in (out / f"{name}.jsonl").read_text().splitlines()]
        assert lines, name
        assert len({tuple(line) for line in lines}) == 1, name  # the same fields in each line
        tables[name] = lines
    assert len(tables["findings"]) == len(rows)  # one line for each row of findings.csv
    summary = json.loads((out / "summary.json").read_text())
    assert {r["run_id"] for lines in tables.values() for r in lines} == {summary["input_digest"][:16]}
    assert set(r["rule_id"] for r in tables["rules"]) == set(assess.Rules(PKG / "rules.toml", None).by_id)
    assert sum(r["findings"] for r in tables["rules"]) == len(rows)
    node = next(f for f in tables["findings"]
                if f["rule_id"] == "NODE-001" and f["address"] == "databricks_job.nightly_etl_111")
    assert (node["block_path"], node["file"], node["line"]) == ("job_cluster[main].new_cluster", "jobs.tf", 7)
    mount = next(f for f in tables["findings"] if f["rule_id"] == "MNT-002")
    assert (mount["file"], mount["line"], mount["address"]) == ("mounts.json", None, "")
    assert len(tables["resources"]) == 14
    spec = next(s for s in tables["cluster_specs"] if s["address"] == "databricks_cluster.shared_autoscaling_0123_456789")
    assert (spec["spark_version"], spec["data_security_mode"]) == ("10.4.x-scala2.12", "LEGACY_PASSTHROUGH")


def test_rules_file_marks_rules_without_input(tmp_path):
    out, _ = run_assess(tmp_path, "--export-dir", str(FIXTURES / "legacy_export"))
    rows = {}
    for line in (out / "rules.jsonl").read_text().splitlines():
        row = json.loads(line)
        rows[row["rule_id"]] = row
    assert rows["TBL-001"]["assessed"] is False and rows["TBL-001"]["findings"] == 0  # no inventory
    assert rows["NODE-001"]["assessed"] is True


def test_fail_on_stage_3_needs_both_lists(tmp_path, capsys):
    args = ["--export-dir", str(FIXTURES / "legacy_export"), "--out", str(tmp_path / "r"), "--fail-on", "blocker",
            "--new-node-types", str(node_types_file(tmp_path, "Standard_E8ds_v6"))]
    with pytest.raises(SystemExit):
        assess.main(args)
    assert "needs --new-spark-versions" in capsys.readouterr().err


def write_export(tmp_path, text):
    export = tmp_path / "export"
    export.mkdir()
    (export / "main.tf").write_text(text)
    return export


def findings(rows, rule_id):
    return sorted((r["location"], r["detail"]) for r in rows if r["rule_id"] == rule_id)


def test_runtime_versions_of_the_new_workspace(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "14.2.x-scala2.12"
  node_type_id       = "Standard_E8ds_v6"
  data_security_mode = "SINGLE_USER"
}
resource "databricks_instance_pool" "p" {
  instance_pool_name       = "p"
  node_type_id             = "Standard_E8ds_v6"
  preloaded_spark_versions = ["11.3.x-scala2.12", "15.4.x-scala2.12", "14.1.x-scala2.12"]
}
resource "databricks_cluster_policy" "pol" {
  name       = "pol"
  definition = "{\"spark_version\": {\"type\": \"allowlist\", \"values\": [\"14.1.x-scala2.12\", \"15.4.x-scala2.12\"]}, \"spark_version.x\": {\"type\": \"fixed\", \"value\": \"1\"}}"
}
resource "databricks_cluster_policy" "regex" {
  name       = "regex"
  definition = jsonencode({
    "spark_version" : { "type" : "regex", "pattern" : "^9\\." }
  })
}
""")
    _, rows = run_assess(tmp_path, "--export-dir", str(export), *lists(tmp_path, "Standard_E8ds_v6"))
    assert findings(rows, "DBR-003") == [
        ("main.tf:10", "databricks_instance_pool.p.preloaded_spark_versions = 14.1.x-scala2.12"),
        ("main.tf:18", "policy rule spark_version (regex): no version that the new workspace offers matches ^9\\."),
        ("main.tf:3", "databricks_cluster.c.spark_version = 14.2.x-scala2.12"),
    ]
    assert findings(rows, "DBR-004") == [
        ("main.tf:14", "policy rule spark_version (allowlist): these versions are not offered: 14.1.x-scala2.12")]
    assert findings(rows, "DBR-001") == [("main.tf:10", "databricks_instance_pool.p.preloaded_spark_versions = 11.3.x-scala2.12")]
    # Without the list, the rules that need it do not run, and the report says so.
    out, rows = run_assess(tmp_path / "without", "--export-dir", str(export))
    assert not findings(rows, "DBR-003") and not findings(rows, "DBR-004")
    assert "use --new-spark-versions" in (out / "report.md").read_text()


def test_node_types_of_the_new_workspace(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_cluster" "c" {
  cluster_name        = "c"
  spark_version       = "15.4.x-scala2.12"
  node_type_id        = "Standard_E4ds_v6"
  driver_node_type_id = "Standard_D8ds_v5"
  data_security_mode  = "SINGLE_USER"
}
resource "databricks_cluster_policy" "pol" {
  name       = "pol"
  definition = jsonencode({
    "node_type_id" : { "type" : "allowlist", "values" : ["Standard_D4ds_v6", "Standard_D8ds_v5"] },
    "driver_node_type_id" : { "type" : "fixed", "value" : "Standard_D8ds_v5" }
  })
}
resource "databricks_cluster_policy" "regex" {
  name       = "regex"
  definition = "{\"node_type_id\": {\"type\": \"regex\", \"pattern\": \"^Standard_F\"}}"
}
""")
    node_types = tmp_path / "node-types-new.json"
    node_types.write_text(json.dumps({"node_types": [
        {"node_type_id": "Standard_D4ds_v6"},
        {"node_type_id": "Standard_D8ds_v5", "node_info": {"status": ["NotEnabledOnSubscription"]}},
        {"node_type_id": "Standard_E4ds_v6", "is_deprecated": True},
    ]}))
    _, rows = run_assess(tmp_path, "--export-dir", str(export), "--new-node-types", str(node_types))
    assert findings(rows, "NODE-001") == [("main.tf:5", "databricks_cluster.c.driver_node_type_id = Standard_D8ds_v5")]
    assert findings(rows, "NODE-003") == [("main.tf:4", "databricks_cluster.c.node_type_id = Standard_E4ds_v6")]
    assert findings(rows, "NODE-004") == [
        ("main.tf:10", "policy rule node_type_id (allowlist): these node types cannot start: Standard_D8ds_v5")]
    assert findings(rows, "NODE-002") == [
        ("main.tf:10", "policy rule driver_node_type_id (fixed) = Standard_D8ds_v5"),
        ("main.tf:17", "policy rule node_type_id (regex): no node type that the new workspace can start matches ^Standard_F"),
    ]


def test_access_modes_in_policies_by_rule_type(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "15.4.x-scala2.12"
  node_type_id       = "Standard_E8ds_v6"
  data_security_mode = "SHARED_SPECIAL"
}
resource "databricks_cluster_policy" "forbidden" {
  name       = "forbidden"
  definition = jsonencode({
    "data_security_mode" : { "type" : "blocklist", "values" : ["LEGACY_TABLE_ACL"] },
    "spark_conf.spark.databricks.passthrough.enabled" : { "type" : "forbidden" }
  })
}
resource "databricks_cluster_policy" "some" {
  name       = "some"
  definition = jsonencode({
    "data_security_mode" : { "type" : "allowlist", "values" : ["USER_ISOLATION", "LEGACY_SINGLE_USER"] }
  })
}
resource "databricks_cluster_policy" "only" {
  name       = "only"
  definition = jsonencode({
    "data_security_mode" : { "type" : "allowlist", "values" : ["LEGACY_PASSTHROUGH"] },
    "spark_conf.spark.databricks.passthrough.enabled" : { "type" : "fixed", "value" : "true" }
  })
}
resource "databricks_cluster_policy" "regex" {
  name       = "regex"
  definition = jsonencode({
    data_security_mode = { type = "regex", pattern = "LEGACY_.*" }
  })
}
""")
    _, rows = run_assess(tmp_path, "--export-dir", str(export))
    assert findings(rows, "ACCESS-004") == [("main.tf:5", "databricks_cluster.c.data_security_mode = SHARED_SPECIAL")]
    assert findings(rows, "ACCESS-001") == [
        ("main.tf:22", "policy rule data_security_mode (allowlist): only legacy access modes: LEGACY_PASSTHROUGH")]
    assert findings(rows, "ACCESS-002") == [("main.tf:22", "policy rule spark_conf.spark.databricks.passthrough.enabled (fixed)")]
    access5 = findings(rows, "ACCESS-005")
    assert [loc for loc, _ in access5] == ["main.tf:16", "main.tf:29"]
    assert "also legacy access modes: LEGACY_SINGLE_USER" in access5[0][1]
    assert "LEGACY_.* matches legacy access modes" in access5[1][1]
    # The policy that forbids the modes gives no finding.
    assert not [r for r in rows if r["object_name"] == "forbidden"]


SECRETS_EXPORT = r"""resource "databricks_job" "bundle_job" {
  name = "bundle job"
  deployment {
    kind               = "BUNDLE"
    metadata_file_path = "/Workspace/Users/someone/.bundle/app/dev/state/metadata.json"
  }
}
resource "databricks_secret_scope" "kv_scope" {
  name = "kv"
}
resource "databricks_secret" "kv_api_key" {
  key          = "api-key"
  string_value = var.string_value_kv_api_key
  scope        = databricks_secret_scope.kv_scope.id
}
resource "databricks_secret_acl" "kv_readers" {
  principal  = "readers"
  permission = "READ"
  scope      = databricks_secret_scope.kv_scope.name
}
resource "databricks_secret_scope" "empty" {
  name = "empty"
}
resource "databricks_secret_scope" "meta" {
  name = "meta"
  keyvault_metadata {
    dns_name    = "https://meta.vault.usgovcloudapi.net/"
    resource_id = "<resource-id>"
  }
}
variable "string_value_kv_api_key" {
  description = ""
}
variable "with_default" {
  default = "x"
}
"""


def test_bundle_jobs_and_secret_scopes(tmp_path):
    export = write_export(tmp_path, SECRETS_EXPORT)
    (export / "legacy-secret-scopes.json").write_text(json.dumps([
        {"name": "kv", "backend_type": "AZURE_KEYVAULT",
         "keyvault_metadata": {"dns_name": "https://kv.vault.usgovcloudapi.net/", "resource_id": "<resource-id>"}},
        {"name": "empty", "backend_type": "DATABRICKS"},
    ]))
    out, rows = run_assess(tmp_path, "--export-dir", str(export))
    assert findings(rows, "JOB-006") == [
        ("main.tf:4", "deployment.kind = BUNDLE, metadata_file_path = /Workspace/Users/someone/.bundle/app/dev/state/metadata.json")]
    sec2 = {r["object_name"]: (r["location"], r["detail"]) for r in rows if r["rule_id"] == "SEC-002"}
    assert set(sec2) == {"kv", "meta"}
    assert sec2["kv"][0] == "main.tf:8"
    assert "https://kv.vault.usgovcloudapi.net/" in sec2["kv"][1]
    assert "databricks_secret_acl.kv_readers, 1 databricks_secret blocks" in sec2["kv"][1]
    assert sec2["meta"] == ("main.tf:24", "The export has a keyvault_metadata block.")
    assert not findings(rows, "SEC-004")  # the scope list shows the backend of each scope
    assert findings(rows, "SEC-003") == [
        ("main.tf:31", "var.string_value_kv_api_key has no default value, so the apply needs a value.")]
    # The scope list is an input of the report.
    summary = json.loads((out / "summary.json").read_text())
    (export / "legacy-secret-scopes.json").unlink()
    out, rows = run_assess(tmp_path / "without", "--export-dir", str(export))
    assert json.loads((out / "summary.json").read_text())["input_digest"] != summary["input_digest"]
    # Without a scope list or an inventory, a scope with no secrets can be Azure Key Vault-backed.
    assert [r["object_name"] for r in rows if r["rule_id"] == "SEC-004"] == ["empty"]
    assert [r["object_name"] for r in rows if r["rule_id"] == "SEC-002"] == ["meta"]


def test_inventory_and_export_report_a_scope_once(tmp_path, inventory_dir):
    # The inventory fakes have the Azure Key Vault-backed scope kv. The export also has it.
    export = write_export(tmp_path, SECRETS_EXPORT)
    _, rows = run_assess(tmp_path, "--export-dir", str(export), "--inventory-dir", str(inventory_dir))
    kv = [r for r in rows if r["rule_id"] == "SEC-002" and r["object_name"] == "kv"]
    assert len(kv) == 1 and kv[0]["object_type"] == "databricks_secret_scope"
    assert "https://kv-legacy.vault.usgovcloudapi.net/" in kv[0]["detail"]
    assert not findings(rows, "SEC-004")  # the inventory shows the backends


def test_tables_in_the_workspace_root_storage_account(tmp_path):
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    (inventory / "mounts.json").write_text(json.dumps({"section": "mounts", "status": "ok", "mounts": [
        {"mount_point": "/mnt/root", "source": "abfss://root@dbstoragexyz789.dfs.core.usgovcloudapi.net/"}]}))
    (inventory / "tables.json").write_text(json.dumps({"section": "tables", "status": "ok", "databases": ["db"],
                                                       "functions": [], "tables": [
        {"database": "db", "table": "direct", "type": "EXTERNAL", "provider": "delta",
         "location": "abfss://data@dbstorageabc123.dfs.core.usgovcloudapi.net/direct"},
        {"database": "db", "table": "on_mount", "type": "EXTERNAL", "provider": "delta", "location": "dbfs:/mnt/root/t"},
        {"database": "db", "table": "lake", "type": "EXTERNAL", "provider": "delta",
         "location": "abfss://lake@acct.dfs.core.usgovcloudapi.net/lake"},
    ]}))
    out, rows = run_assess(tmp_path, "--inventory-dir", str(inventory))
    assert sorted((r["object_name"], r["detail"]) for r in rows if r["rule_id"] == "TBL-007") == [
        ("db.direct", "abfss://data@dbstorageabc123.dfs.core.usgovcloudapi.net/direct"),
        ("db.on_mount", "abfss://root@dbstoragexyz789.dfs.core.usgovcloudapi.net/t"),
    ]
    # The workspace root storage account cannot be an external location.
    with open(out / "external_locations.csv") as f:
        assert [r["storage_root"] for r in csv.DictReader(f)] == ["abfss://lake@acct.dfs.core.usgovcloudapi.net/"]


def test_requirements_files_hostnames_and_azure_sql(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_cluster" "c" {
  cluster_name       = "c"
  spark_version      = "15.4.x-scala2.12"
  node_type_id       = "Standard_E8ds_v6"
  data_security_mode = "SINGLE_USER"
  library {
    requirements = "dbfs:/FileStore/requirements.txt"
  }
}
""")
    notebook = export / "notebooks" / "Shared" / "load.py"
    notebook.parent.mkdir(parents=True)
    notebook.write_text("host = 'adb-1234567890123456.7.databricks.azure.us'\n"
                        "url = 'jdbc:sqlserver://sales.database.usgovcloudapi.net:1433;database=sales'\n"
                        "# The metastore is Azure Database for MySQL, not Azure SQL:\n"
                        "# nc -zv metastore.mysql.database.usgovcloudapi.net 3306\n")
    _, rows = run_assess(tmp_path, "--export-dir", str(export))
    assert findings(rows, "LIB-003") == [("main.tf:7", "library[0].requirements: dbfs:/FileStore/requirements.txt")]
    assert findings(rows, "CODE-008") == [("notebooks/Shared/load.py:1", "1 lines: 1")]
    assert findings(rows, "CODE-009") == [("notebooks/Shared/load.py:2", "1 lines: 2")]


def test_service_principal_without_an_application_id(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_service_principal" "entra" {
  application_id = "11111111-2222-3333-4444-555555555555"
  display_name   = "entra-sp"
}
resource "databricks_service_principal" "managed" {
  display_name = "managed-sp"
}
""")
    _, rows = run_assess(tmp_path, "--export-dir", str(export))
    assert findings(rows, "IAM-002") == [
        ("main.tf:1", "application_id = 11111111-2222-3333-4444-555555555555"),
        ("main.tf:5", "application_id = not set"),
    ]


def test_a_list_file_that_cannot_be_read_is_an_input_error(tmp_path, capsys):
    not_json = tmp_path / "not-json.json"
    not_json.write_text("not json")
    wrong_shape = tmp_path / "wrong-shape.json"
    wrong_shape.write_text(json.dumps({"node_types": ["Standard_E8ds_v5"]}))
    for path in (tmp_path / "missing.json", not_json, wrong_shape):
        with pytest.raises(SystemExit) as e:
            assess.main(["--export-dir", str(FIXTURES / "legacy_export"), "--new-node-types", str(path),
                         "--out", str(tmp_path / "report")])
        assert e.value.code == 2, path.name
        assert "cannot read the rules or the lists of the new workspace" in capsys.readouterr().err
    assert not (tmp_path / "report").exists()


def test_auto_runtime_versions_can_be_read(tmp_path):
    export = write_export(tmp_path, r"""resource "databricks_cluster" "auto" {
  cluster_name       = "auto"
  spark_version      = "auto:latest-lts"
  node_type_id       = "Standard_E8ds_v6"
  data_security_mode = "LEGACY_SINGLE_USER"
}
resource "databricks_cluster" "ref" {
  cluster_name       = "ref"
  spark_version      = var.spark_version
  node_type_id       = "Standard_E8ds_v6"
  data_security_mode = "SINGLE_USER"
}
""")
    _, rows = run_assess(tmp_path, "--export-dir", str(export), *lists(tmp_path, "Standard_E8ds_v6"))
    assert sorted((r["rule_id"], r["object_name"]) for r in rows if r["rule_id"].startswith("DBR-")) == [
        ("DBR-002", "ref")]  # only the expression cannot be read
    assert [r["object_name"] for r in rows if r["rule_id"] == "ACCESS-001"] == ["auto"]  # the other checks still run
