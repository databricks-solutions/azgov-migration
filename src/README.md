# Legacy workspace assessment

A deterministic assessment of a legacy workspace. See
[Assess the legacy workspace](../docs/01-prepare-legacy-workspace/01-assess.md) for how to run it.

| File | Purpose |
|---|---|
| `notebooks/inventory_notebook.py` | Databricks notebook (Databricks Runtime 13.3 LTS or above) that collects what the exporter doesn't export. |
| `azgov_migration/assess.py` | Applies the rules to the exporter output and the inventory, and writes the report. Needs Python 3.10 or above. |
| `azgov_migration/rules.toml` | Rules, severities, effort weights, code patterns, and supported node types. |
| `../requirements.txt` | Pinned dependencies for `assess.py`. |
| `../databricks.yml`, `../resources/`, `notebooks/` | Bundle that runs the assessment as a job in a legacy workspace (target `legacy`). |
| `azgov_migration/run_assessments.py` | Deploys and runs the bundle in each workspace in a CSV file, and downloads the reports. |
| `azgov_migration/aggregate.py` | Combines the reports of many workspaces into one portfolio report. |
| `../examples/01-prepare-legacy-workspace/workspaces.example.csv` | Example input for `run_assessments.py`. |
| `../tests/` | Tests with a sample export and fakes for the notebook. |

## Change the rules

Each rule in `rules.toml` has an ID, a severity, a stage, an effort weight, and a link to guidance. Code rules
(`CODE-*`) are regular expressions in `rules.toml`. The other rules are implemented in `assess.py`. When you change
the rules, increase `version` in `rules.toml`, because the report shows it.

## Run the tests

Run the commands from the root of the repository:

```sh
python3 -m pip install -r requirements.txt pytest
python3 -m pytest tests
```
