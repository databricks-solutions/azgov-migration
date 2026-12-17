"""Tests for the bundle job notebooks, the fan-out runner, and the aggregation."""

import csv
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the root of the repository
PKG = ROOT / "src" / "azgov_migration"
NOTEBOOKS = ROOT / "src" / "notebooks"
EXPORT = HERE / "fixtures" / "legacy_export"
sys.path.insert(0, str(PKG))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


run_exporter = load_module("run_exporter", NOTEBOOKS / "run_exporter.py")
run_assess = load_module("run_assess", NOTEBOOKS / "run_assess.py")
aggregate = load_module("aggregate", PKG / "aggregate.py")
run_assessments = load_module("run_assessments", PKG / "run_assessments.py")
assess = load_module("assess", PKG / "assess.py")


class LocalDbutils:
    """dbutils with dbfs:/ mapped to a local folder and file: mapped to the local file system."""

    def __init__(self, dbfs_root: Path, params: dict, notebook_path: str = "/Users/sp/nb"):
        self.dbfs_root = dbfs_root
        self.exit_value = None
        defaults = {}
        self.widgets = SimpleNamespace(text=lambda k, d: defaults.__setitem__(k, d),
                                       get=lambda k: params.get(k, defaults[k]))
        self.fs = SimpleNamespace(cp=self.cp, rm=self.rm, ls=self.ls)
        ctx = SimpleNamespace(apiUrl=lambda: SimpleNamespace(get=lambda: "https://adb-1.2.databricks.azure.us"),
                              apiToken=lambda: SimpleNamespace(get=lambda: "run-token"),
                              notebookPath=lambda: SimpleNamespace(get=lambda: notebook_path))
        self.notebook = SimpleNamespace(
            exit=lambda v: setattr(self, "exit_value", v),
            entry_point=SimpleNamespace(getDbutils=lambda: SimpleNamespace(
                notebook=lambda: SimpleNamespace(getContext=lambda: ctx))))

    def local(self, path: str) -> Path:
        if path.startswith("dbfs:/"):
            return self.dbfs_root / path[len("dbfs:/"):]
        if path.startswith("file:"):
            return Path(path[len("file:"):])
        return Path(path)

    def cp(self, src, dst, recurse=False):
        s, d = self.local(src), self.local(dst)
        if s.is_dir():
            assert recurse, f"copying a folder needs recurse=True: {src}"
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)

    def rm(self, path, recurse=False):
        p = self.local(path)
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()

    def ls(self, path):
        p = self.local(path)
        if not p.exists():
            raise FileNotFoundError(path)
        return list(p.iterdir())


FAKE_EXPORTER = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
assert args[0] == "exporter", args
directory = next(a.split("=", 1)[1] for a in args if a.startswith("-directory="))
os.makedirs(directory, exist_ok=True)
env = {k: v for k, v in os.environ.items() if k.startswith("DATABRICKS_")}
open(os.path.join(directory, "compute.tf"), "w").write('resource "databricks_cluster" "c" {\\n  cluster_name = "c"\\n}\\n')
open(os.path.join(directory, "args.json"), "w").write(json.dumps({"args": args, "env": env}))
print("[INFO] Done. Please edit the files and roll out new environment.")
"""


def make_release(folder: Path, version: str, tamper: bool = False):
    folder.mkdir(parents=True, exist_ok=True)
    zip_name = f"terraform-provider-databricks_{version}_linux_amd64.zip"
    with zipfile.ZipFile(folder / zip_name, "w") as z:
        info = zipfile.ZipInfo(f"terraform-provider-databricks_v{version}")
        info.external_attr = (stat.S_IFREG | 0o755) << 16
        z.writestr(info, FAKE_EXPORTER)
    digest = hashlib.sha256((folder / zip_name).read_bytes()).hexdigest()
    if tamper:
        digest = "0" * 64
    (folder / f"terraform-provider-databricks_{version}_SHA256SUMS").write_text(
        f"{'1' * 64}  terraform-provider-databricks_{version}_darwin_arm64.zip\n{digest}  {zip_name}\n")


@pytest.mark.skipif(os.name == "nt", reason="the fake exporter is a script")
def test_run_exporter(tmp_path, monkeypatch):
    make_release(tmp_path / "dbfs" / "staged", "1.143.0")
    monkeypatch.setenv("DATABRICKS_HOST", "https://wrong.example.com")  # must not leak into the exporter
    monkeypatch.setenv("DATABRICKS_RUNTIME_VERSION", "15.4")
    dbutils = LocalDbutils(tmp_path / "dbfs", {"output_path": "dbfs:/assessment/export",
                                               "exporter_source": "dbfs:/staged", "extra_args": "-last-active-days=90"})
    (tmp_path / "dbfs" / "assessment" / "export").mkdir(parents=True)
    (tmp_path / "dbfs" / "assessment" / "export" / "stale.tf").write_text("old")
    run_exporter.main(dbutils)
    out = tmp_path / "dbfs" / "assessment" / "export"
    assert (out / "compute.tf").exists() and (out / "exporter.log").exists()
    assert not (out / "stale.tf").exists()  # the previous export is replaced
    record = json.loads((out / "args.json").read_text())
    assert record["env"] == {"DATABRICKS_HOST": "https://adb-1.2.databricks.azure.us",
                             "DATABRICKS_TOKEN": "run-token", "DATABRICKS_AUTH_TYPE": "pat"}
    args = record["args"]
    assert "-noformat" in args and "-skip-interactive" in args and "-last-active-days=90" in args
    assert "-listing=all,-settings,-wsconf" in args and "-excludeRegex=azgov-migration" in args


def test_run_exporter_rejects_a_bad_checksum(tmp_path):
    make_release(tmp_path / "dbfs" / "staged", "1.143.0", tamper=True)
    dbutils = LocalDbutils(tmp_path / "dbfs", {"exporter_source": "dbfs:/staged"})
    with pytest.raises(RuntimeError, match="Checksum mismatch"):
        run_exporter.main(dbutils)


def test_run_assess(tmp_path):
    dbfs = tmp_path / "dbfs"
    shutil.copytree(EXPORT, dbfs / "assessment" / "export")
    # The bundle deploys src/azgov_migration next to src/notebooks. Point the notebook path at a copy of that layout.
    files = tmp_path / "Workspace" / "Users" / "sp" / "files"
    (files / "src" / "notebooks").mkdir(parents=True)
    (files / "src" / "azgov_migration").mkdir()
    shutil.copy2(PKG / "assess.py", files / "src" / "azgov_migration")
    shutil.copy2(PKG / "rules.toml", files / "src" / "azgov_migration")
    dbutils = LocalDbutils(dbfs, {"assessment_root": "dbfs:/assessment", "workspace_name": "finance"},
                           notebook_path="/Users/sp/files/src/notebooks/run_assess")
    original = run_assess.bundle_dir
    run_assess.bundle_dir = lambda d: str(files / "src")
    try:
        run_assess.main(dbutils)
    finally:
        run_assess.bundle_dir = original
    assert (dbfs / "assessment" / "report" / "report.md").exists()
    summary = json.loads(dbutils.exit_value)
    assert summary["workspace"] == "finance" and summary["findings_by_severity"]["blocker"] > 0
    assert original(dbutils).endswith("/Workspace/Users/sp/files/src")


def test_run_assess_needs_an_input(tmp_path):
    dbutils = LocalDbutils(tmp_path / "dbfs", {"assessment_root": "dbfs:/nothing"})
    run_assess.bundle_dir = lambda d: str(ROOT / "src")
    with pytest.raises(RuntimeError, match="Found neither"):
        run_assess.main(dbutils)


def test_assess_skips_the_assessment_bundle_code(tmp_path):
    export = tmp_path / "export"
    shutil.copytree(EXPORT, export)
    own = export / "notebooks" / "Users" / "sp" / ".bundle" / "azgov-migration" / "legacy" / "files"
    own.mkdir(parents=True)
    shutil.copy2(NOTEBOOKS / "inventory_notebook.py", own)
    assert assess.main(["--export-dir", str(export), "--out", str(tmp_path / "r")]) == 0
    with open(tmp_path / "r" / "findings.csv") as f:
        assert not any(".bundle" in row["object_name"] for row in csv.DictReader(f))


def make_reports(tmp_path) -> list[Path]:
    reports = []
    for name, extra in (("finance", []), ("hr", ["--exclude-code-paths", "notebooks/"])):
        out = tmp_path / "reports" / name
        assess.main(["--export-dir", str(EXPORT), "--workspace-name", name, "--out", str(out), *extra])
        reports.append(out)
    # Both workspaces use the same storage.
    for out, tables in zip(reports, (3, 2)):
        (out / "external_locations.csv").write_text(
            f"storage_root,tables,size_bytes,mount_points\nabfss://lake@acct.dfs.core.usgovcloudapi.net/,{tables},0,\n")
    return reports


def test_aggregate(tmp_path):
    reports = make_reports(tmp_path)
    out = tmp_path / "portfolio"
    assert aggregate.main([*map(str, reports), "--out", str(out)]) == 0
    with open(out / "workspaces.csv") as f:
        rows = {r["workspace"]: r for r in csv.DictReader(f)}
    assert set(rows) == {"finance", "hr"}
    assert float(rows["finance"]["effort_hours"]) > float(rows["hr"]["effort_hours"])  # hr skipped the notebooks
    with open(out / "node_types.csv") as f:
        nodes = {r["node_type"]: r for r in csv.DictReader(f)}
    assert nodes["Standard_DS3_v2"]["workspaces"] == "2"
    with open(out / "shared_storage.csv") as f:
        shared = list(csv.DictReader(f))
    assert shared == [{"storage_root": "abfss://lake@acct.dfs.core.usgovcloudapi.net/", "workspaces": "2",
                       "tables": "5", "workspace_names": "finance hr"}]
    with open(out / "rules.csv") as f:
        rules = {r["rule_id"]: r for r in csv.DictReader(f)}
    assert rules["CODE-001"]["finance"] == "1" and rules["CODE-001"]["hr"] == "0"
    first = {p.name: p.read_bytes() for p in out.iterdir()}
    aggregate.main([*map(str, reversed(reports)), "--out", str(out)])
    assert {p.name: p.read_bytes() for p in out.iterdir()} == first  # input order doesn't matter


FAKE_CLI = """#!/usr/bin/env python3
import json, os, shutil, sys
args = sys.argv[1:]
with open(os.environ["FAKE_CLI_LOG"], "a") as log:
    log.write(json.dumps({"cwd": os.getcwd(), "args": args}) + "\\n")
profile = args[args.index("-p") + 1]
if profile == "broken" and args[:2] == ["bundle", "run"]:
    sys.exit(3)
if args[:2] == ["fs", "cp"]:
    assert args[4].endswith("/report"), args
    shutil.copytree(os.environ["FAKE_REPORT"], args[5])
"""


@pytest.mark.skipif(os.name == "nt", reason="the fake CLI is a script")
def test_run_assessments(tmp_path, monkeypatch):
    report = make_reports(tmp_path)[0]
    cli = tmp_path / "fake-databricks"
    cli.write_text(FAKE_CLI)
    cli.chmod(0o755)
    log = tmp_path / "cli.log"
    monkeypatch.setenv("FAKE_CLI_LOG", str(log))
    monkeypatch.setenv("FAKE_REPORT", str(report))
    workspaces = tmp_path / "workspaces.csv"
    workspaces.write_text("name,profile,assessment_root,collect_grants,node_type_id,spark_version\n"
                          "finance,legacy-finance,,TRUE,Standard_DS4_v2,\n"
                          "hr,legacy-hr,dbfs:/custom/root/,,,\n"
                          "ops,broken,,,,\n")
    out = tmp_path / "out"
    code = run_assessments.main([str(workspaces), "--out", str(out), "--work-dir", str(tmp_path / "work"),
                                 "--parallel", "3", "--destroy", "--cli", str(cli)])
    assert code == 1  # ops failed
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    by_ws = {}
    for c in calls:
        by_ws.setdefault(Path(c["cwd"]).parent.name, []).append(c["args"])
    assert [a[:2] for a in by_ws["finance"]] == [["bundle", "deploy"], ["bundle", "run"], ["fs", "cp"],
                                                 ["bundle", "destroy"]]
    deploy, run_ = by_ws["finance"][0], by_ws["finance"][1]
    assert "--var=node_type_id=Standard_DS4_v2" in deploy
    assert run_[-1] == ("assessment_root=dbfs:/FileStore/azgov-migration/assessment,workspace_name=finance,"
                        "collect_grants=true")
    assert "--var=assessment_root=dbfs:/custom/root" in by_ws["hr"][0]
    assert [a[:2] for a in by_ws["ops"]] == [["bundle", "deploy"], ["bundle", "run"], ["bundle", "destroy"]]
    assert len({Path(c["cwd"]) for c in calls}) == 3  # each workspace has its own bundle copy
    assert (tmp_path / "work" / "finance" / "bundle" / "databricks.yml").exists()
    assert not (tmp_path / "work" / "finance" / "bundle" / "tests").exists()
    assert (out / "portfolio" / "portfolio.md").exists()
    assert sorted(p.name for p in out.iterdir()) == ["finance", "hr", "portfolio"]
