#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Assess many legacy workspaces, and combine the reports into a portfolio report.

Reads a CSV file with one row per workspace:

  name,profile,assessment_root,collect_grants,node_type_id,spark_version
  finance-prod,legacy-finance,,true,,
  hr-dev,legacy-hr,,,Standard_DS4_v2,

Only name and profile are required. Each profile in ~/.databrickscfg must authenticate as the identity for the
migration in that workspace. Empty values use the bundle defaults.

For each workspace, in its own copy of the bundle in --work-dir/<name>/:

1. Deploy the target legacy, and run the inventory job.
2. Download the inventory, and delete it from the workspace.
3. Export the workspace on this computer with the export script, with all-purpose clusters.
4. Run assess.py with the export and the inventory. The report goes to --out/<name>/.

Then aggregate.py combines the reports in --out/portfolio/.

Usage:
  uv run src/azgov_migration/run_assessments.py workspaces.csv --out reports [--parallel 4] [--destroy]
"""

from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]  # the root of the repository, with databricks.yml
DEFAULT_ROOT = "dbfs:/FileStore/azgov-migration/assessment"
# The files that the target legacy and the export script need.
BUNDLE_FILES = ["databricks.yml", "resources", "src/notebooks", "scripts"]


def read_workspaces(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        rows = [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]
    names = [r["name"] for r in rows]
    if not all(names) or not all(r.get("profile") for r in rows):
        raise SystemExit("Every row needs a name and a profile.")
    if len(set(names)) != len(names):
        raise SystemExit("Workspace names must be unique.")
    return rows


def run(cmd: list[str], cwd: Path, log) -> None:
    log.write(f"$ {' '.join(cmd)}\n")
    log.flush()
    try:
        result = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False)
    except OSError as e:  # for example, a --cli path that does not exist
        raise RuntimeError(f"{cmd[0]} could not start: {e.strerror or e}") from e
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed with exit code {result.returncode}")


def assess_workspace(ws: dict, args: argparse.Namespace, lists: list[str]) -> tuple[str, str]:
    name, profile, cli = ws["name"], ws["profile"], args.cli
    root = (ws.get("assessment_root") or DEFAULT_ROOT).rstrip("/")
    work = args.work_dir / name
    # Each workspace gets its own copy of the bundle, so the local deployment state of one workspace never mixes
    # with another, and workspaces can run in parallel. The export script writes the export into this copy.
    bundle = work / "bundle"
    bundle.mkdir(parents=True, exist_ok=True)
    for item in BUNDLE_FILES:
        src, dst = REPO / item, bundle / item
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, dst)
    variables = [f"--var=assessment_root={root}"]
    for key in ("node_type_id", "spark_version"):
        if ws.get(key):
            variables.append(f"--var={key}={ws[key]}")
    params = [f"assessment_root={root}"]
    if ws.get("collect_grants"):
        params.append(f"collect_grants={ws['collect_grants'].lower()}")
    export_vars = [f"--var=export_name={name}", "--var=export_compute=true"]
    if args.exporter_binary:
        export_vars.append(f"--var=exporter_binary={args.exporter_binary}")
    inventory, export, report = work / "inventory", bundle / "export" / name, args.out / name
    # Remove the report of an earlier run first, so that a failed run does not leave an old report.
    shutil.rmtree(report, ignore_errors=True)
    with open(work / "run.log", "w") as log:
        try:
            run([cli, "bundle", "deploy", "-t", "legacy", "-p", profile, *variables], bundle, log)
            run([cli, "bundle", "run", "inventory", "-t", "legacy", "-p", profile, "--params", ",".join(params)],
                bundle, log)
            inputs, note = [], ""
            if root.startswith("dbfs:/"):
                shutil.rmtree(inventory, ignore_errors=True)
                run([cli, "fs", "cp", "-r", "--overwrite", f"{root}/inventory", str(inventory), "-p", profile],
                    bundle, log)
                inputs = ["--inventory-dir", str(inventory)]
                # The inventory is on this computer now. Delete it from the workspace: the default folder is in the
                # DBFS root, which all users of the workspace can read.
                try:
                    run([cli, "fs", "rm", "-r", f"{root}/inventory", "-p", profile], bundle, log)
                except RuntimeError:
                    note = f" (delete {root}/inventory in the workspace yourself)"
            else:
                note = f" (no inventory: download {root}/inventory, and run assess.py again)"
            shutil.rmtree(export, ignore_errors=True)
            run([cli, "bundle", "run", "export", "-t", "legacy", "-p", profile, *export_vars], bundle, log)
            run([sys.executable, str(HERE / "assess.py"), "--export-dir", str(export), *inputs, *lists,
                 "--workspace-name", name, "--out", str(report)], bundle, log)
            status = "ok" + note
        except RuntimeError as e:
            status = f"failed: {e}. See {work / 'run.log'}"
        finally:
            if args.destroy:
                try:
                    run([cli, "bundle", "destroy", "-t", "legacy", "-p", profile, "--auto-approve", *variables],
                        bundle, log)
                except RuntimeError as e:
                    status += f"; destroy failed: {e}"
    return name, status


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workspaces", type=Path, help="CSV file with name and profile columns")
    parser.add_argument("--out", type=Path, default=Path("reports"), help="Folder for the reports")
    parser.add_argument("--work-dir", type=Path, default=Path(".assessment-runs"),
                        help="Folder for the bundle copies, the exports, the inventories, and the logs")
    parser.add_argument("--parallel", type=int, default=1, help="Number of workspaces to assess at the same time")
    parser.add_argument("--destroy", action="store_true", help="Remove the job and bundle files after each run")
    parser.add_argument("--exporter-binary", type=Path,
                        help="The provider binary. The default is the binary that install-exporter.sh installs.")
    parser.add_argument("--new-node-types", type=Path, help="The saved node types of the new workspace, for assess.py")
    parser.add_argument("--new-spark-versions", type=Path,
                        help="The saved runtime versions of the new workspace, for assess.py")
    parser.add_argument("--cli", default="databricks", help="Databricks CLI executable")
    args = parser.parse_args(argv)

    # The commands run in the bundle copies, so make each path absolute.
    args.out, args.work_dir = args.out.resolve(), args.work_dir.resolve()
    if args.exporter_binary:
        args.exporter_binary = args.exporter_binary.expanduser().resolve()
    lists = []
    for flag, path in (("--new-node-types", args.new_node_types), ("--new-spark-versions", args.new_spark_versions)):
        if path:
            lists += [flag, str(path.resolve())]

    workspaces = read_workspaces(args.workspaces)
    args.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        results = list(pool.map(lambda ws: assess_workspace(ws, args, lists), workspaces))
    failed = 0
    for name, status in results:
        print(f"{name}: {status}")
        failed += status.startswith("failed")
    # Only the workspaces that passed. A failed workspace has no current report.
    reports = [args.out / name for name, status in results
               if status.startswith("ok") and (args.out / name / "summary.json").exists()]
    if reports:
        sys.path.insert(0, str(HERE))
        import aggregate
        aggregate.main([*map(str, reports), "--out", str(args.out / "portfolio")])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
