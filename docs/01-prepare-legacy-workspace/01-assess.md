# Assess the legacy workspace

Before you plan a migration, assess the legacy workspace to find what has to change and how much work it is. The
assessment combines two sources:

- **The exporter output.** It contains the assets that you migrate in stage 3: clusters, jobs, cluster policies,
  pipelines, groups, service principals, secret scopes, Git folders, and the source of notebooks and workspace files.
- **The inventory notebook.** It collects what the exporter doesn't export: Hive metastore tables, views, and functions,
  table access control grants, DBFS mounts, DBFS root usage, job activity, secret scope backends, global init scripts,
  and MLflow objects.

[`assess.py`](../../examples/01-prepare-legacy-workspace/assessment/assess.py) applies the rules in
[`rules.toml`](../../examples/01-prepare-legacy-workspace/assessment/rules.toml) to both sources and writes a report.
The assessment doesn't use AI: the same inputs and rules always produce the same report.

The legacy environment doesn't offer Databricks SQL, Unity Catalog, or serverless compute, so the assessment uses only
the exporter, a notebook on classic compute, and the REST API.

## Before you begin

- Complete [Set up your environment](../03-migrate-workspace-assets/01-setup.md). The assessment uses the same
  machine, exporter, identity, and `legacy` profile as the migration.
- Install Python 3.10 or above on that machine.
- Make sure that you can create a cluster with Databricks Runtime 13.3 LTS or above in the legacy workspace.

## Step 1: Export the legacy workspace

Run the export as described in [Export the legacy workspace](../03-migrate-workspace-assets/02-export.md). For the
assessment, export all clusters, so that the report covers every cluster that someone could ask to migrate:

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=all,-settings,-wsconf -services=all,-settings,-wsconf -directory=export
```

## Step 2: Run the inventory notebook

1. Import the notebook into the legacy workspace:

   ```sh
   databricks workspace import /Shared/azgov-migration/inventory \
     --file examples/01-prepare-legacy-workspace/assessment/inventory_notebook.py \
     --language PYTHON --format SOURCE --profile legacy
   ```

2. Create a cluster with Databricks Runtime 13.3 LTS or above, in single user or no isolation shared access mode.
   One worker is enough for most workspaces.
3. Run the notebook on the cluster as the identity for the migration, which is a workspace admin. Set the
   `output_path` parameter if you don't want to use the default, `dbfs:/FileStore/azgov-migration/inventory`. The
   notebook only reads from the workspace and writes only to `output_path`.
4. If the workspace uses table access control, run the notebook again on a cluster with table access control, with
   the `sections` parameter set to `grants`. Other clusters can't read table access control grants.
5. Download the output:

   ```sh
   databricks fs cp -r dbfs:/FileStore/azgov-migration/inventory ./inventory --profile legacy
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

## Step 3 (optional): Get the node types of the new workspace

By default, the assessment checks node types against the VM series that support virtual network encryption. If the
new workspace exists, check against the node types that it can start instead:

```sh
databricks clusters list-node-types --profile new --output json > node-types-new.json
```

## Step 4: Run the assessment

```sh
cd examples/01-prepare-legacy-workspace/assessment
python3 -m pip install -r requirements.txt
python3 assess.py \
  --export-dir ../../../export \
  --inventory-dir ../../../inventory \
  --new-node-types ../../../node-types-new.json \
  --workspace-name "<workspace name>" \
  --out ../../../assessment-report
```

You can pass only `--export-dir` or only `--inventory-dir`. The report then lists what wasn't assessed.

## Read the report

The `assessment-report` directory contains:

| File | Contents |
|---|---|
| `report.md` | Summary, inventory counts, findings by rule, candidate external locations, and details for each rule. |
| `findings.csv` | Every finding, with its rule, severity, stage, object, location, and a link to the guidance. |
| `external_locations.csv` | The storage that tables and mounts use. Each storage root needs a storage credential and an external location in the new environment. |
| `summary.json` | Counts and effort estimates, for tracking across workspaces. |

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

### What the assessment doesn't cover

- Table names without a catalog or database in code, such as `SELECT * FROM sales`.
- Storage account permissions in Azure (RBAC and ACLs), such as the permissions that credential passthrough users
  rely on.
- Systems outside the workspace that call it, such as Azure Data Factory or applications that use the REST API.
- Jobs deployed with Databricks Asset Bundles, which the exporter doesn't export.

## Protect the output

The export contains the source of every notebook, and the inventory contains table locations, principal names, and
Key Vault names. Treat both, and the report, as sensitive. Delete the inventory from `output_path` after you download
it.
