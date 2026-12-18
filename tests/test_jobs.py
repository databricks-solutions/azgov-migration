"""Tests for the runner of many workspaces and the aggregation."""

import csv
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the root of the repository
NOTEBOOKS = ROOT / "src" / "notebooks"
EXPORT = HERE / "fixtures" / "legacy_export"
sys.path.insert(0, str(ROOT / "src"))

from azgov_migration import aggregate, assess, run_assessments  # noqa: E402


def test_assess_skips_the_assessment_bundle_code(tmp_path):
    export = tmp_path / "export"
    shutil.copytree(EXPORT, export)
    own = export / "notebooks" / "Users" / "sp" / ".bundle" / "azgov-migration" / "legacy" / "files"
    own.mkdir(parents=True)
    shutil.copy2(NOTEBOOKS / "inventory_notebook.py", own)
    assert assess.main(["--export-dir", str(export), "--out", str(tmp_path / "r")]) == 0
    with open(tmp_path / "r" / "findings.csv") as f:
        assert not any(".bundle" in row["object_name"] for row in csv.DictReader(f))


def test_the_target_legacy_uploads_the_notebook_from_an_ignored_folder():
    # run_assessments.py deploys copies of the bundle in .assessment-runs/, which .gitignore lists. The bundle sync obeys
    # .gitignore, so the target legacy must include the notebook. Without the include, the deploy uploads no files.
    text = (ROOT / "databricks.yml").read_text()
    legacy = text[text.index("\n  legacy:\n"):text.index("\n  new:\n")]
    assert "      include:\n        - src/notebooks/*.py" in legacy
    assert ".assessment-runs/" in (ROOT / ".gitignore").read_text().splitlines()
    assert (NOTEBOOKS / "inventory_notebook.py").is_file()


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
if profile == "broken" and args[:3] == ["bundle", "run", "inventory"]:
    sys.exit(3)
if args[:2] == ["fs", "cp"]:
    assert args[4].endswith("/inventory"), args
    shutil.copytree(os.environ["FAKE_INVENTORY"], args[5])
if args[:2] == ["fs", "rm"] and profile == "legacy-hr":
    sys.exit(1)  # the delete fails in this workspace
if args[:3] == ["bundle", "run", "export"]:
    name = next(a[len("--var=export_name="):] for a in args if a.startswith("--var=export_name="))
    shutil.copytree(os.environ["FAKE_EXPORT"], os.path.join(os.getcwd(), "export", name))
"""


@pytest.mark.skipif(os.name == "nt", reason="the fake CLI is a script")
def test_run_assessments(tmp_path, monkeypatch, capsys, inventory_dir):
    cli = tmp_path / "fake-databricks"
    cli.write_text(FAKE_CLI)
    cli.chmod(0o755)
    log = tmp_path / "cli.log"
    monkeypatch.setenv("FAKE_CLI_LOG", str(log))
    monkeypatch.setenv("FAKE_INVENTORY", str(inventory_dir))
    monkeypatch.setenv("FAKE_EXPORT", str(EXPORT))
    node_types = tmp_path / "node-types-new.json"
    node_types.write_text(json.dumps({"node_types": [{"node_type_id": "Standard_E8ds_v5"}]}))
    workspaces = tmp_path / "workspaces.csv"
    workspaces.write_text("name,profile,assessment_root,collect_grants,node_type_id,spark_version\n"
                          "finance,legacy-finance,,TRUE,Standard_DS4_v2,\n"
                          "hr,legacy-hr,dbfs:/custom/root/,,,\n"
                          "ops,broken,,,,\n")
    out = tmp_path / "out"
    shutil.copytree(make_reports(tmp_path)[0], out / "ops")  # the report of an earlier run that passed
    code = run_assessments.main([str(workspaces), "--out", str(out), "--work-dir", str(tmp_path / "work"),
                                 "--parallel", "3", "--destroy", "--cli", str(cli), "--exporter-binary", "exporter",
                                 "--new-node-types", str(node_types)])
    assert code == 1  # ops failed
    printed = capsys.readouterr().out
    assert "hr: ok (delete dbfs:/custom/root/inventory in the workspace yourself)" in printed
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    by_ws = {}
    for c in calls:
        by_ws.setdefault(Path(c["cwd"]).parent.name, []).append(c["args"])
    assert [a[:3] for a in by_ws["finance"]] == [["bundle", "deploy", "-t"], ["bundle", "run", "inventory"],
                                                 ["fs", "cp", "-r"], ["fs", "rm", "-r"], ["bundle", "run", "export"],
                                                 ["bundle", "destroy", "-t"]]
    deploy, run_, _, remove, export = by_ws["finance"][:5]
    assert remove[3:] == ["dbfs:/FileStore/azgov-migration/assessment/inventory", "-p", "legacy-finance"]
    assert "--var=node_type_id=Standard_DS4_v2" in deploy
    assert run_[-1] == "assessment_root=dbfs:/FileStore/azgov-migration/assessment,collect_grants=true"
    assert "--var=export_name=finance" in export and "--var=export_compute=true" in export
    assert f"--var=exporter_binary={Path.cwd() / 'exporter'}" in export  # an absolute path
    assert "--var=assessment_root=dbfs:/custom/root" in by_ws["hr"][0]
    assert [a[:3] for a in by_ws["ops"]] == [["bundle", "deploy", "-t"], ["bundle", "run", "inventory"],
                                             ["bundle", "destroy", "-t"]]
    assert len({Path(c["cwd"]) for c in calls}) == 3  # each workspace has its own bundle copy
    bundle = tmp_path / "work" / "finance" / "bundle"
    assert (bundle / "databricks.yml").exists() and (bundle / "scripts" / "export.sh").exists()
    assert not (bundle / "tests").exists() and not (bundle / "src" / "azgov_migration").exists()
    summary = json.loads((out / "finance" / "summary.json").read_text())
    assert len(summary["sources"]) == 2  # the export and the inventory
    assert summary["node_type_source"] == "node-types-new.json"
    assert (out / "portfolio" / "portfolio.md").exists()
    assert sorted(p.name for p in out.iterdir()) == ["finance", "hr", "portfolio"]  # no old report of ops
    with open(out / "portfolio" / "workspaces.csv") as f:
        assert {r["workspace"] for r in csv.DictReader(f)} == {"finance", "hr"}


def test_run_assessments_with_a_cli_that_does_not_start(tmp_path, capsys):
    workspaces = tmp_path / "workspaces.csv"
    workspaces.write_text("name,profile\nfinance,legacy-finance\n")
    out = tmp_path / "out"
    code = run_assessments.main([str(workspaces), "--out", str(out), "--work-dir", str(tmp_path / "work"),
                                 "--cli", str(tmp_path / "no-such-cli")])
    assert code == 1
    printed = capsys.readouterr().out
    assert "finance: failed:" in printed and "no-such-cli could not start" in printed
    assert not (out / "portfolio").exists()
