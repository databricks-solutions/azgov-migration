# Legacy workspace assessment

A deterministic assessment of a legacy workspace. See
[Assess the legacy workspace](../docs/01-prepare-legacy-workspace/01-assess.md) for how to run it.

| File | Purpose |
|---|---|
| `notebooks/inventory_notebook.py` | Databricks notebook (Databricks Runtime 13.3 LTS or above) that collects what the exporter does not export. |
| `azgov_migration/assess.py` | Applies the rules to the exporter output and the inventory, and writes the report. Needs Python 3.11 or later, and only the standard library. |
| `azgov_migration/hcl.py` | Reads the Terraform code that the exporter writes. |
| `azgov_migration/rules.toml` | Rules, severities, effort weights, code patterns, and supported node types. |
| `../databricks.yml`, `../resources/`, `notebooks/` | The bundle. The target `legacy` runs the inventory notebook as a job in a legacy workspace. |
| `azgov_migration/run_assessments.py` | For each workspace in a CSV file, runs the inventory job, exports the workspace on your computer, and runs `assess.py`. Then combines the reports. |
| `azgov_migration/aggregate.py` | Combines the reports of many workspaces into one portfolio report. |
| `azgov_migration/load.py` | Loads the JSON Lines files of `assess.py` into tables in the new workspace (target `new`). |
| `../scripts/` | The scripts `export` and `lists`, which the bundle runs on your computer. |
| `../examples/01-prepare-legacy-workspace/workspaces.example.csv` | Example input for `run_assessments.py`. |
| `../tests/` | Tests with a sample export and fakes for the notebook. |

Run the tools with uv, for example `uv run src/azgov_migration/assess.py --help`. Each tool starts with inline script
metadata, so uv uses Python 3.11 or later and needs no package index. Without uv, use `python3` instead of `uv run`.

## Change the rules

Each rule in `rules.toml` has an ID, a severity, a stage, an effort weight, and a link to guidance. Code rules
(`CODE-*`) are regular expressions in `rules.toml`. The other rules are implemented in `assess.py`. When you change
the rules, increase `version` in `rules.toml`, because the report shows it.

## Run the tests

Run the tests from the root of the repository, with Python 3.11 or later and `pytest`:

```sh
uv run --with pytest pytest
```

Or install `pytest`, and run `python3 -m pytest`.
