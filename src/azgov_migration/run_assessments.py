#!/usr/bin/env python3
"""Deploy and run the assessment bundle in many legacy workspaces, then download and aggregate the reports.

Reads a CSV file with one row per workspace:

  name,profile,assessment_root,collect_grants,node_type_id,spark_version
  finance-prod,legacy-finance,,true,,
  hr-dev,legacy-hr,,,Standard_DS4_v2,

Only name and profile are required. Each profile in ~/.databrickscfg must authenticate as the identity for the
migration in that workspace. Empty values use the bundle defaults.

Usage:
  python3 src/azgov_migration/run_assessments.py workspaces.csv --out reports [--parallel 4] [--destroy]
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
BUNDLE_FILES = ["databricks.yml", "resources", "src"]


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
    result = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed with exit code {result.returncode}")


def assess_workspace(ws: dict, work_dir: Path, out_dir: Path, destroy: bool, cli: str) -> tuple[str, str]:
    name, profile = ws["name"], ws["profile"]
    root = (ws.get("assessment_root") or DEFAULT_ROOT).rstrip("/")
    # Each workspace gets its own copy of the bundle, so the local deployment state of one workspace never mixes
    # with another, and workspaces can run in parallel.
    bundle = work_dir / name / "bundle"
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
    params = [f"assessment_root={root}", f"workspace_name={name}"]
    if ws.get("collect_grants"):
        params.append(f"collect_grants={ws['collect_grants'].lower()}")

    report_dir = out_dir / name
    with open(work_dir / name / "run.log", "w") as log:
        try:
            run([cli, "bundle", "deploy", "-t", "legacy", "-p", profile, *variables], bundle, log)
            run([cli, "bundle", "run", "assessment", "-t", "legacy", "-p", profile, "--params", ",".join(params)],
                bundle, log)
            if root.startswith("dbfs:/"):
                if report_dir.exists():
                    shutil.rmtree(report_dir)
                run([cli, "fs", "cp", "-r", "--overwrite", f"{root}/report", str(report_dir), "-p", profile],
                    bundle, log)
                status = "ok"
            else:
                status = f"ok (download the report from {root}/report yourself)"
        except RuntimeError as e:
            status = f"failed: {e}. See {work_dir / name / 'run.log'}"
        finally:
            if destroy:
                try:
                    run([cli, "bundle", "destroy", "-t", "legacy", "-p", profile, "--auto-approve", *variables],
                        bundle, log)
                except RuntimeError as e:
                    status += f"; destroy failed: {e}"
    return name, status


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workspaces", type=Path, help="CSV file with name and profile columns")
    parser.add_argument("--out", type=Path, default=Path("reports"), help="Folder for the downloaded reports")
    parser.add_argument("--work-dir", type=Path, default=Path(".assessment-runs"), help="Folder for bundle copies and logs")
    parser.add_argument("--parallel", type=int, default=1, help="Number of workspaces to assess at the same time")
    parser.add_argument("--destroy", action="store_true", help="Remove the job and bundle files after each run")
    parser.add_argument("--cli", default="databricks", help="Databricks CLI executable")
    args = parser.parse_args(argv)

    workspaces = read_workspaces(args.workspaces)
    args.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        results = list(pool.map(
            lambda ws: assess_workspace(ws, args.work_dir.resolve(), args.out.resolve(), args.destroy, args.cli),
            workspaces))
    failed = 0
    for name, status in results:
        print(f"{name}: {status}")
        failed += status.startswith("failed")

    reports = [args.out / name for name, status in results if (args.out / name / "summary.json").exists()]
    if reports:
        sys.path.insert(0, str(HERE))
        import aggregate

        aggregate.main([*map(str, reports), "--out", str(args.out / "portfolio")])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
