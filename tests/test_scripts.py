"""Tests for the scripts that the bundle runs on your computer (scripts/)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="the scripts need bash")

FAKE_EXPORTER = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
directory = next(a.split("=", 1)[1] for a in args if a.startswith("-directory="))
os.makedirs(directory, exist_ok=True)
env = {k: v for k, v in os.environ.items() if k.startswith("DATABRICKS_")}
open(os.path.join(directory, "args.json"), "w").write(json.dumps({"args": args, "env": env}))
"""

FAKE_CLI = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if os.environ.get("FAKE_CLI_ENV_LOG"):  # the DATABRICKS_* variables that reach the CLI
    with open(os.environ["FAKE_CLI_ENV_LOG"], "a") as f:
        f.write(json.dumps({k: v for k, v in os.environ.items() if k.startswith("DATABRICKS_")}) + "\\n")
if args[:2] == ["secrets", "list-scopes"]:
    print(json.dumps([{"name": "kv", "backend_type": "AZURE_KEYVAULT"}]))
elif args[:2] == ["clusters", "spark-versions"]:
    print(json.dumps({"versions": [{"key": "15.4.x-scala2.12"}]}))
elif args[:2] == ["clusters", "list-node-types"]:
    print(json.dumps({"node_types": [{"node_type_id": "Standard_E8ds_v5"}]}))
else:
    sys.exit(f"unexpected command: {args}")
"""


def executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.fixture
def bundle(tmp_path):
    """A bundle root with a copy of the scripts, so that the scripts write to tmp_path and not to the repository."""
    root = tmp_path / "bundle"
    shutil.copytree(ROOT / "scripts", root / "scripts")
    executable(tmp_path / "bin" / "databricks", FAKE_CLI)
    return root


def run_script(root: Path, name: str, **env) -> subprocess.CompletedProcess:
    path = f"{root.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run(["bash", str(root / "scripts" / f"{name}.sh")], cwd=root, capture_output=True, text=True,
                          env={"PATH": path, "HOME": str(root.parent / "home"), **env})


def test_export_checks_its_inputs(bundle):
    cases = [
        ({"DATABRICKS_BUNDLE_TARGET": "new"}, "target legacy"),
        ({"DATABRICKS_BUNDLE_TARGET": "legacy"}, "export_name"),
        ({"DATABRICKS_BUNDLE_TARGET": "legacy", "EXPORT_NAME": "finance"}, "profile"),
        ({"DATABRICKS_BUNDLE_TARGET": "legacy", "EXPORT_NAME": "finance", "DATABRICKS_CONFIG_PROFILE": "legacy"},
         "Exporter not found"),  # no exporter in the home folder
    ]
    for env, message in cases:
        p = run_script(bundle, "export", **env)
        assert p.returncode == 2 and message in p.stderr, (env, p.stderr)
    assert not (bundle / "export").exists()


def export(bundle, **env):
    """Run the export script with the exporter where install-exporter.sh installs it. Return the exporter record."""
    version = re.search(r"^version=(\S+)", (bundle / "scripts" / "export.sh").read_text(), re.M).group(1)
    home = bundle.parent / "home"
    executable(home / ".databricks-exporter" / version / "linux_amd64" / f"terraform-provider-databricks_v{version}",
               FAKE_EXPORTER)
    p = run_script(bundle, "export", DATABRICKS_BUNDLE_TARGET="legacy", DATABRICKS_CONFIG_PROFILE="legacy",
                   DATABRICKS_HOST="https://wrong.example.com", EXPORT_NAME="finance", **env)
    assert p.returncode == 0, p.stderr
    return json.loads((bundle / "export" / "finance" / "args.json").read_text())


def test_export(bundle):
    record = export(bundle)
    assert record["env"] == {"DATABRICKS_CONFIG_PROFILE": "legacy"}  # only the profile reaches the exporter
    assert "-listing=all,-settings,-wsconf,-compute" in record["args"]
    assert "-services=all,-settings,-wsconf,-compute" in record["args"]
    assert "-excludeRegex=azgov-migration" in record["args"]  # not the job and the files of this bundle
    assert json.loads((bundle / "export" / "finance" / "legacy-secret-scopes.json").read_text()) == [
        {"name": "kv", "backend_type": "AZURE_KEYVAULT"}]


def test_export_for_the_assessment_has_all_purpose_clusters(bundle):
    record = export(bundle, EXPORT_COMPUTE="true")
    assert "-listing=all,-settings,-wsconf" in record["args"]
    assert "-services=all,-settings,-wsconf" in record["args"]
    assert "-excludeRegex=azgov-migration" in record["args"]


def test_lists(bundle):
    p = run_script(bundle, "lists", DATABRICKS_BUNDLE_TARGET="legacy")
    assert p.returncode == 2 and "target new" in p.stderr
    p = run_script(bundle, "lists", DATABRICKS_BUNDLE_TARGET="new")
    assert p.returncode == 2 and "profile" in p.stderr
    env_log = bundle.parent / "cli-env.jsonl"
    p = run_script(bundle, "lists", DATABRICKS_BUNDLE_TARGET="new", DATABRICKS_CONFIG_PROFILE="new",
                   DATABRICKS_HOST="https://wrong.example.com", FAKE_CLI_ENV_LOG=str(env_log))
    assert p.returncode == 0, p.stderr
    calls = [json.loads(line) for line in env_log.read_text().splitlines()]
    assert len(calls) == 2 and all(c == {"DATABRICKS_CONFIG_PROFILE": "new"} for c in calls)  # only the profile
    assert json.loads((bundle / "lists" / "spark-versions-new.json").read_text())["versions"]
    assert json.loads((bundle / "lists" / "node-types-new.json").read_text())["node_types"]


def test_the_bundle_runs_the_script_files():
    scripts = re.findall(r"content: bash (scripts/\S+\.sh)", (ROOT / "databricks.yml").read_text())
    assert sorted(scripts) == ["scripts/export.sh", "scripts/lists.sh"]
    assert all((ROOT / s).is_file() for s in scripts)
