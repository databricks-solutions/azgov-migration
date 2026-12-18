#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Combine the assessment reports of many workspaces into one portfolio report.

Each input is a report folder from assess.py (summary.json, and optionally findings.csv and
external_locations.csv). Writes portfolio.md, workspaces.csv, rules.csv, node_types.csv, and shared_storage.csv.
The same inputs always produce the same output.

Usage:
  uv run src/azgov_migration/aggregate.py reports/finance-prod reports/hr-dev --out reports/portfolio
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SEVERITIES = ["blocker", "required", "review", "info"]
NODE_TYPE = re.compile(r"\bStandard_[A-Za-z0-9_\-]+")


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load(report_dir: Path) -> dict:
    summary = json.loads((report_dir / "summary.json").read_text())
    return {
        "name": report_dir.name,
        "summary": summary,
        "findings": read_csv(report_dir / "findings.csv"),
        "locations": read_csv(report_dir / "external_locations.csv"),
    }


def to_csv(header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def build(reports: list[dict]) -> dict[str, str]:
    reports = sorted(reports, key=lambda r: r["name"])
    names = [r["name"] for r in reports]

    ws_rows = []
    for r in reports:
        s = r["summary"]
        inv = s.get("inventory", {})
        active = next((v for k, v in inv.items() if k.startswith("jobs active")), "")
        ws_rows.append([
            r["name"], *[s["findings_by_severity"].get(sev, 0) for sev in SEVERITIES], s["effort_hours_total"],
            s["effort_size"], inv.get("databricks_job", inv.get("jobs (all)", "")), active,
            inv.get("databricks_cluster", ""), inv.get("Hive metastore tables", ""),
            inv.get("Hive metastore table size (Delta, GiB)", ""), s.get("rules_version", ""),
        ])
    ws_rows.sort(key=lambda row: (-row[5], row[0]))  # largest effort first
    ws_header = ["workspace", *SEVERITIES, "effort_hours", "effort_size", "jobs", "active_jobs", "clusters",
                 "hms_tables", "hms_delta_gib", "rules_version"]

    rule_counts: dict[str, dict[str, int]] = defaultdict(dict)
    for r in reports:
        for rule_id, n in r["summary"]["findings_by_rule"].items():
            rule_counts[rule_id][r["name"]] = n
    rule_rows = [[rule_id, sum(c.values()), len(c), *[c.get(n, 0) for n in names]]
                 for rule_id, c in sorted(rule_counts.items())]
    rule_rows.sort(key=lambda row: (-row[2], -row[1], row[0]))

    node_types: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in reports:
        for f in r["findings"]:
            if f["rule_id"] in ("NODE-001", "NODE-002"):
                for nt in set(NODE_TYPE.findall(f["detail"])):
                    node_types[nt][r["name"]] += 1
    node_rows = sorted(([nt, sum(c.values()), len(c), " ".join(sorted(c))] for nt, c in node_types.items()),
                       key=lambda row: (-row[1], row[0]))

    storage: dict[str, dict[str, int]] = defaultdict(dict)
    for r in reports:
        for loc in r["locations"]:
            storage[loc["storage_root"]][r["name"]] = int(loc["tables"] or 0)
    shared_rows = sorted(([root, len(c), sum(c.values()), " ".join(sorted(c))]
                          for root, c in storage.items() if len(c) > 1), key=lambda row: (-row[1], row[0]))

    total_hours = round(sum(row[5] for row in ws_rows), 1)
    md = ["# Assessment portfolio\n", f"{len(reports)} workspaces. Estimated effort: {total_hours} hours. The effort "
          "weights are placeholders until they are calibrated.\n", "## Workspaces\n",
          "| " + " | ".join(ws_header[:9]) + " |", "|" + "---|" * 9]
    md += ["| " + " | ".join(str(v) for v in row[:9]) + " |" for row in ws_rows]
    md += ["", "## Rules across workspaces\n", "| Rule | Findings | Workspaces |", "|---|---|---|"]
    md += [f"| {row[0]} | {row[1]} | {row[2]} |" for row in rule_rows]
    if node_rows:
        md += ["", "## Node types to map\n",
               "Node types that do not support virtual network encryption, by number of findings.\n",
               "| Node type | Findings | Workspaces |", "|---|---|---|"]
        md += [f"| {row[0]} | {row[1]} | {row[2]} |" for row in node_rows]
    if shared_rows:
        md += ["", "## Storage shared by workspaces\n",
               "Workspaces that use the same storage need a coordinated migration plan for that storage.\n",
               "| Storage root | Workspaces | Tables | Workspace names |", "|---|---|---|---|"]
        md += [f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} |" for row in shared_rows]
    md.append("")

    return {
        "portfolio.md": "\n".join(md),
        "workspaces.csv": to_csv(ws_header, ws_rows),
        "rules.csv": to_csv(["rule_id", "findings", "workspaces", *names], rule_rows),
        "node_types.csv": to_csv(["node_type", "findings", "workspaces", "workspace_names"], node_rows),
        "shared_storage.csv": to_csv(["storage_root", "workspaces", "tables", "workspace_names"], shared_rows),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", nargs="+", type=Path, help="Report folders written by assess.py")
    parser.add_argument("--out", type=Path, default=Path("portfolio"), help="Output folder")
    args = parser.parse_args(argv)
    missing = [str(p) for p in args.reports if not (p / "summary.json").exists()]
    if missing:
        parser.error(f"no summary.json in: {', '.join(missing)}")
    names = [p.name for p in args.reports]
    if len(set(names)) != len(names):
        parser.error("report folder names must be unique, because they are used as workspace names")
    outputs = build([load(p) for p in args.reports])
    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (args.out / name).write_text(content)
    print(f"Wrote {', '.join(outputs)} to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
