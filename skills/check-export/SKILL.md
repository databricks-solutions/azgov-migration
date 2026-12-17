---
name: check-export
description: Check if Terraform code from the Databricks Terraform provider exporter is ready to apply. Use it after the export of a workspace in the legacy Azure Government environment (*.databricks.azure.us), and before the apply to a workspace in the new Azure Government environment (*.usgov.databricks.azure.us). It runs the assessment tool of the azgov-migration repository with the runtime versions and the node types of the new workspace, and it reports the findings. It does not change files.
---

# Check an export before the apply

This skill runs the readiness check of the assessment tool on the Terraform code that the exporter wrote for a legacy
workspace. It finds problems before the apply to the new workspace: values that make the apply fail, and values that
the migration guide tells you to change.

The tool is `src/azgov_migration/assess.py` in the same copy of the repository as this skill. It reads the export
directory and two lists from the new workspace. It uses only the Python standard library (Python 3.11 or later).

## Rules

- Do not change the files in the export directory. Report the problems. The user changes a copy of the export.
- Do not show secret values. Do not show the contents of `.tfvars` files.
- Make only read-only calls, and only to the new workspace.
- Do not run `terraform apply` or `terraform destroy`.

## Step 1: Find the export directory

The export directory has the `.tf` files that the exporter wrote, for example `databricks.tf`, `jobs.tf`, and
`vars.tf`. If you do not know the path, ask the user.

The export directory can also have `legacy-secret-scopes.json`, the list of secret scopes of the legacy workspace. The
tool needs this file to find Azure Key Vault-backed scopes. If the file is not there, tell the user. The user can make
the file with this command:

```sh
databricks secrets list-scopes --profile legacy --output json > <export-dir>/legacy-secret-scopes.json
```

## Step 2: Get the lists of the new workspace

The check needs the runtime versions and the node types of the new workspace.

If the user gives saved lists (`spark-versions-new.json` and `node-types-new.json`), use them, and go to step 3. If
you cannot reach the new workspace, for example because you run in a different workspace, ask the user for saved
lists. The user can make them with the CLI commands in this step.

Otherwise, get the lists. Both calls are read-only. Save each response as a JSON file in a working folder. Do not save
the files in the export directory. In a Databricks workspace, do not use `/tmp`, because it goes away at the end of the
session. Use a folder in the home folder of the user, for example `/Workspace/Users/<user>/export-check/`.

Make sure that the calls go to the new workspace. Its host ends with `.usgov.databricks.azure.us`.

With the Databricks CLI, use the profile of the new workspace (`new` in the migration guide):

```sh
databricks clusters spark-versions --profile new --output json > spark-versions-new.json
databricks clusters list-node-types --profile new --output json > node-types-new.json
```

In the new workspace, for example in Genie Code or a notebook, use the Databricks SDK for Python:

```python
import json
import os
from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
folder = f"/Workspace/Users/{w.current_user.me().user_name}/export-check"
os.makedirs(folder, exist_ok=True)
with open(f"{folder}/spark-versions-new.json", "w") as f:
    json.dump(w.clusters.spark_versions().as_dict(), f)
with open(f"{folder}/node-types-new.json", "w") as f:
    json.dump(w.clusters.list_node_types().as_dict(), f)
```

## Step 3: Run the readiness check

Find the root of the repository: the folder that has `skills/` and `src/`. This skill is in
`<root>/skills/check-export/`. In a Git folder of the repository, and in the files of the bundle target `new`, `src/` is
next to `skills/`. If you cannot find `<root>/src/azgov_migration/assess.py`, look in the current folder, and then ask
the user.

Run the tool with uv. If uv is not available, use `python3` (Python 3.11 or later) instead of `uv run`. Write the
output to the working folder, not to the export directory:

```sh
uv run <root>/src/azgov_migration/assess.py \
  --export-dir <export-dir> \
  --new-spark-versions <folder>/spark-versions-new.json \
  --new-node-types <folder>/node-types-new.json \
  --workspace-name <name> \
  --out <folder>/report \
  --fail-on blocker
```

You can also run the tool from Python, for example in a notebook cell:

```python
import sys

sys.path.insert(0, "<root>/src")
from azgov_migration import assess

folder = "/Workspace/Users/<user>/export-check"
exit_code = assess.main([
    "--export-dir", "<export-dir>",
    "--new-spark-versions", f"{folder}/spark-versions-new.json",
    "--new-node-types", f"{folder}/node-types-new.json",
    "--workspace-name", "<name>",
    "--out", f"{folder}/report",
    "--fail-on", "blocker",
])
```

If the user gave saved lists, use the paths of those files.

Exit codes:

| Exit code | Meaning |
|---|---|
| 0 | No blocker finding. The readiness check passed. |
| 2 | An input error, for example a file that is not there. The tool writes the error to standard error. |
| 3 | One or more blocker findings. The readiness check failed. |

The tool writes these files to the output folder: `report.md` (the summary, and each finding with its
recommendation), `findings.csv` (one row for each finding), and `summary.json` (the counts).

## Step 4: Report the results

Read `report.md` and `findings.csv`, and then tell the user the results:

1. Give the path of the report.
2. Give the result of the readiness check (the exit code), and the number of findings for each severity.
3. Count findings, not rules. One rule can have many findings. For example: "The readiness check failed: 16 blocker
   findings for 4 rules. There are also 5 required and 2 review findings."
4. List each blocker finding, with the file and the line, and the recommendation.
5. List the required findings, and then the review findings. If there are many, group them by rule.
6. Tell the user to change a copy of the export, and then to run this check again.

The severities:

- **blocker**: Change this before the apply. The apply or the workload fails.
- **required**: Change or create this again as part of the migration.
- **review**: Someone must decide what to do.
- **info**: Inventory only.

The migration guide is in the public azgov-migration repository:
<https://github.com/databricks-solutions/azgov-migration/tree/main/docs>
