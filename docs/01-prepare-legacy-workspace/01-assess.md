# Assess the legacy workspace

Before you plan a migration, assess the legacy workspace to find what has to change and how much work it is. The
assessment combines two sources:

- **The exporter output.** It contains the assets that you migrate in stage 3: clusters, jobs, cluster policies,
  pipelines, groups, service principals, secret scopes, Git folders, and the source of notebooks and workspace files.
- **The inventory notebook.** It collects what the exporter does not export: Hive metastore tables, views, and
  functions, table access control grants, DBFS mounts, DBFS root usage, job activity, secret scope backends, global
  init scripts, and MLflow objects.

[`assess.py`](../../src/azgov_migration/assess.py) applies the rules in
[`rules.toml`](../../src/azgov_migration/rules.toml) to both sources and writes a report.
The assessment does not use AI: the same inputs and rules always produce the same report.

The legacy environment does not offer Databricks SQL, Unity Catalog, or serverless compute, so the assessment uses only
the exporter, a notebook on classic compute, and the REST API.

The inventory notebook runs in the legacy workspace. The export and `assess.py` run on your computer.

For where the assessment fits in the migration, see the [migration runbook](../runbook.md).

## Before you begin

- Complete [Set up your environment](../03-migrate-workspace-assets/01-setup.md). The assessment uses the same
  machine, exporter, identity, and `legacy` profile as the migration.
- Install [uv](https://docs.astral.sh/uv/getting-started/installation/) on that machine. The tools of this
  repository use only the Python standard library, so uv does not need access to PyPI. If the machine does not
  have Python 3.11 or later, uv downloads it from GitHub.
- If you cannot install uv, install Python 3.11 or later, and use `python3` instead of `uv run` in the commands.
- Make sure that you can create a cluster with Databricks Runtime 13.3 LTS or above in the legacy workspace.

## Choose how to run the assessment

| Option | When to use it |
|---|---|
| [Run the steps](#run-the-steps) | You assess one legacy workspace. |
| [Assess many workspaces](#assess-many-workspaces) | You have more than one legacy workspace. A script runs the steps for each workspace and combines the reports. |

## Run the steps

### Step 1: Collect the inventory

Run the inventory notebook in the legacy workspace. Run it as a job (recommended), or run the notebook yourself.

#### Run the inventory as a job

The target `legacy` of the [bundle](https://learn.microsoft.com/en-us/azure/databricks/dev-tools/bundles/)
deploys a job with these tasks:

| Task | Cluster | What it does |
|---|---|---|
| `inventory` | Single node | Runs the inventory notebook, and writes the output to `<assessment_root>/inventory`. |
| `grants` | Table access control, one worker | Collects table access control grants. Runs only if the `collect_grants` job parameter is `true`. |

The job runs as the identity that deploys it, so deploy it as the identity for the migration.

Before you deploy the job, make sure that:

- The Databricks CLI can deploy a bundle to the legacy workspace with the `legacy` profile.
- If you collect grants, the identity for the migration can create a job cluster with table access control. The
  `grants` task runs on this cluster, and it writes its output to `assessment_root`.

1. Deploy the bundle from the root of your copy of this repository. The bundle does not set a workspace host, so the
   profile selects the workspace:

   ```sh
   databricks bundle deploy -t legacy -p legacy
   ```

   To change a setting, add `--var`, for example `--var=node_type_id=Standard_DS4_v2`. See the variables in
   [`databricks.yml`](../../databricks.yml).

2. Run the job. Set `collect_grants=true` if the workspace uses table access control:

   ```sh
   databricks bundle run inventory -t legacy -p legacy --params collect_grants=true
   ```

3. Download the inventory, and then delete it from the workspace:

   ```sh
   databricks fs cp -r dbfs:/FileStore/azgov-migration/assessment/inventory ./inventory -p legacy
   databricks fs rm -r dbfs:/FileStore/azgov-migration/assessment/inventory -p legacy
   ```

4. Remove the job and the bundle files when you no longer need them:

   ```sh
   databricks bundle destroy -t legacy -p legacy
   ```

#### Run the inventory notebook yourself

1. Import the notebook into the legacy workspace:

   ```sh
   databricks workspace import /Shared/azgov-migration/inventory \
     --file src/notebooks/inventory_notebook.py \
     --language PYTHON --format SOURCE --profile legacy
   ```

2. Create a cluster with Databricks Runtime 13.3 LTS or above, in single user or no isolation shared access mode.
   One worker is enough for most workspaces.
3. Run the notebook on the cluster as the identity for the migration, which is a workspace admin. Set the
   `output_path` parameter if you do not want to use the default, `dbfs:/FileStore/azgov-migration/inventory`. The
   notebook only reads from the workspace and writes only to `output_path`.
4. If the workspace uses table access control, run the notebook again on a cluster with table access control, with
   the `sections` parameter set to `grants`. Other clusters cannot read table access control grants.
5. Download the output, and then delete it from the workspace:

   ```sh
   databricks fs cp -r dbfs:/FileStore/azgov-migration/inventory ./inventory --profile legacy
   databricks fs rm -r dbfs:/FileStore/azgov-migration/inventory --profile legacy
   ```

The notebook writes one JSON file per section and a manifest. If a section fails, for example because of a missing
permission, the other sections still run, and the report lists the failed section.

| Parameter | Default | Meaning |
|---|---|---|
| `output_path` | `dbfs:/FileStore/azgov-migration/inventory` | Folder for the output. Any path that `dbutils.fs.put` can write, such as an `abfss://` path. |
| `sections` | `all` | Sections to collect: `tables`, `grants`, `mounts`, `dbfs`, `activity`, `secrets`, `init_scripts`, `mlflow`. |
| `databases` | `all` | Hive metastore databases to inventory. |
| `table_sizes` | `true` | Collect the size of Delta tables. Set to `false` for faster runs in large workspaces. |
| `activity_days` | `90` | A job without runs in this window is reported as inactive. |
| `dbfs_depth` | `2` | Folder depth for DBFS root usage. |
| `dbfs_max_entries` | `200000` | Maximum number of DBFS entries to list. |
| `parallelism` | `8` | Number of tables to describe at the same time. |

### Step 2: Export the legacy workspace

Export the workspace on your computer. For the assessment, also export the all-purpose clusters, so that the report
covers every cluster that someone could ask to migrate. Do not apply this export. For the migration, export again
without the all-purpose clusters, as described in
[Export the legacy workspace](../03-migrate-workspace-assets/02-export.md).

Use the `export` script of the bundle. It uses the exporter from `install-exporter.sh`, and it saves the secret scope
list. It does not export the job and the files of the bundle:

```sh
databricks bundle run export -t legacy -p legacy --var export_name=<name> --var export_compute=true
```

The script writes the export to `export/<name>/`.

To run the exporter yourself, use this command, and then
[save the secret scope list](../03-migrate-workspace-assets/02-export.md#save-the-secret-scope-list) in the export
directory:

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=all,-settings,-wsconf -services=all,-settings,-wsconf -excludeRegex=azgov-migration -directory=export/<name>
```

### Step 3 (optional): Get the lists of the new workspace

By default, the assessment checks node types against the VM series that support virtual network encryption, and it
does not check if the new workspace offers the runtime versions. If the new workspace exists, save the node types that
it can start and the runtime versions that it offers:

```sh
mkdir -p lists
databricks clusters list-node-types --profile new --output json > lists/node-types-new.json
databricks clusters spark-versions --profile new --output json > lists/spark-versions-new.json
```

The `lists` script of the bundle saves the same lists to `lists/`: `databricks bundle run lists -t new -p new`.

### Step 4: Run the assessment

Run the command from the root of your copy of this repository:

```sh
uv run src/azgov_migration/assess.py \
  --export-dir export/<name> \
  --inventory-dir inventory \
  --new-node-types lists/node-types-new.json \
  --new-spark-versions lists/spark-versions-new.json \
  --workspace-name "<workspace name>" \
  --out assessment-report
```

You can pass only `--export-dir` or only `--inventory-dir`. The report then lists what was not assessed.

If the export directory has `legacy-secret-scopes.json`, `assess.py` uses it to find the Azure Key Vault-backed
secret scopes in the export.

## Assess many workspaces

[`run_assessments.py`](../../src/azgov_migration/run_assessments.py) runs the steps for each workspace in a CSV file.
For each workspace, it runs the inventory job, downloads the inventory and deletes it from the workspace, exports the
workspace on your computer with the all-purpose clusters, and runs `assess.py`. Then
[`aggregate.py`](../../src/azgov_migration/aggregate.py) combines the reports.

1. Create a profile for each workspace in `~/.databrickscfg`. Each profile authenticates as the identity for the
   migration in that workspace. See [Configure authentication](../03-migrate-workspace-assets/01-setup.md#configure-authentication).
2. List the workspaces in a CSV file. Only `name` and `profile` are required. See
   [`workspaces.example.csv`](../../examples/01-prepare-legacy-workspace/workspaces.example.csv):

   ```text
   name,profile,assessment_root,collect_grants,node_type_id,spark_version
   finance-prod,legacy-finance-prod,,true,,
   hr-dev,legacy-hr-dev,,,Standard_DS4_v2,
   ```

3. Run the assessments from the root of your copy of this repository:

   ```sh
   uv run src/azgov_migration/run_assessments.py workspaces.csv --out reports --parallel 4 --destroy
   ```

   - `--destroy` removes the job and the bundle files from each workspace after the run.
   - To check the node types and the runtime versions against the new workspace, add `--new-node-types` and
     `--new-spark-versions` with the lists from step 3.
   - The script uses the exporter from `install-exporter.sh`. To use a different exporter, add
     `--exporter-binary <path>`.

   The exports, the inventories, and the logs are in `.assessment-runs/<name>/`. Treat them as sensitive. See
   [Protect the output](#protect-the-output).

The `reports` folder then contains a folder for each workspace and a `portfolio` folder:

| File | Contents |
|---|---|
| `portfolio.md` | Findings and effort for each workspace, rules across workspaces, node types to map, and storage that more than one workspace uses. |
| `workspaces.csv` | One row per workspace, ordered by estimated effort. |
| `rules.csv` | Findings for each rule in each workspace. |
| `node_types.csv` | Node types that do not support virtual network encryption, across workspaces. |
| `shared_storage.csv` | Storage roots that more than one workspace uses. Migrate the workspaces that share storage together. |

To combine reports that you already have, run
`uv run src/azgov_migration/aggregate.py reports/<name> ... --out reports/portfolio`.

> [!NOTE]
> `summary.json` contains the workspace name (or URL), counts, and effort estimates, but no names of tables,
> principals, or code, and no error messages. To track progress across customers, share `summary.json` instead of
> the full report.

## Read the report

The `assessment-report` directory contains:

| File | Contents |
|---|---|
| `report.md` | Summary, inventory counts, findings by rule, candidate external locations, and details for each rule. |
| `findings.csv` | Every finding, with its rule, severity, stage, object, location, and a link to the guidance. |
| `external_locations.csv` | The storage that tables and mounts use. Each storage root needs a storage credential and an external location in the new environment. |
| `summary.json` | Counts and effort estimates, for tracking across workspaces. |
| `findings.jsonl`, `rules.jsonl`, `resources.jsonl`, `cluster_specs.jsonl` | The findings, the result of each rule, the resources of the export, and the cluster specifications, as JSON Lines files (one JSON object on each line). Load them into tables, for example for a dashboard. |

Each finding has a severity:

| Severity | Meaning |
|---|---|
| `blocker` | The asset fails to apply or to run in the new environment until you change it. |
| `required` | You have to change or recreate the asset as part of the migration. |
| `review` | Someone has to decide what to do with the asset. |
| `info` | Inventory only. |

The effort estimate multiplies the number of findings for each rule by an effort weight, with a maximum for each rule.
The weights in `rules.toml` are placeholders. Calibrate them with the results of real migrations before you use the
estimate for planning.

### What the assessment does not cover

- Table names without a catalog or database in code, such as `SELECT * FROM sales`.
- Storage account permissions in Azure (RBAC and ACLs), such as the permissions that credential passthrough users
  rely on.
- Systems outside the workspace that call it, such as Azure Data Factory or applications that use the REST API.
- Power BI and Tableau reports that use the workspace. Ask the owners of the reports to check them.

## Use the assessment as a readiness check

`assess.py` can also check that the changes for a stage are complete. With `--fail-on`, it exits with code 3 if
there are findings of that severity or higher, so a script or pipeline can stop before the next step. It writes the
report in both cases.

| When | Command | Checks |
|---|---|---|
| After the stage 1 fixes in the legacy workspace ([runbook](../runbook.md#stage-1-prepare-the-legacy-workspace) step 1.6) | `uv run src/azgov_migration/assess.py --export-dir export/<name> --inventory-dir inventory --fail-on blocker --stages 1` | No stage 1 blockers remain, such as old Databricks Runtime versions, DBFS init scripts, or tables in the DBFS root. |
| Before the apply ([runbook](../runbook.md#stage-3-migrate-workspace-assets) step 3.3) | `uv run src/azgov_migration/assess.py --export-dir modified --new-node-types lists/node-types-new.json --new-spark-versions lists/spark-versions-new.json --fail-on blocker` | The modified export has no blockers, such as node types that the new workspace cannot start, runtime versions that it does not offer, legacy access modes, or job tasks with a legacy cluster ID. |

A readiness check for stage 3 needs `--new-node-types` and `--new-spark-versions`. Without them, the check stops with
an error, because the patterns in `rules.toml` can accept a node type that the new workspace cannot start, and only
the list of the new workspace shows the runtime versions that it offers.

For an exception that you accept, such as a cluster that you will fix by hand after the apply, add `--allow <rule ID>`.
The readiness check does not check permissions of the identity for the migration, because the export does not contain
them.

## Protect the output

The export contains the source of every notebook, and the inventory contains table locations, principal names, and
Key Vault names. Treat both, and the report, as sensitive. Delete the inventory from the workspace after you download
it. Delete the exports in `export/` and `.assessment-runs/` when you no longer need them.

> [!WARNING]
> The default output location of the inventory, `dbfs:/FileStore/azgov-migration/`, is in the DBFS root. All users of
> the legacy workspace can read the DBFS root. Set `assessment_root` (bundle job) or `output_path` (notebook) to a
> location that only the migration team can read. If you use the default location, delete the inventory immediately
> after you download it, for example with `databricks fs rm -r dbfs:/FileStore/azgov-migration -p legacy`.
