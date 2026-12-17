# AGENTS.md

Instructions for AI agents that use this repository, for example to help with a migration. If you change the
repository itself, also follow [CONTRIBUTING.md](CONTRIBUTING.md).

## Purpose

This repository helps customers migrate Azure Databricks workspaces from the legacy Azure Government environment to
the new Azure Government environment. It contains documentation and example tooling. See [README.md](README.md) for
the migration approach and the five migration stages.

## Terminology

Both environments are Azure Databricks on Microsoft Azure Government. Use only these terms:

- "legacy environment" and "legacy workspace" for the migration source (`*.databricks.azure.us`)
- "new environment" and "new workspace" for the migration target (`*.usgov.databricks.azure.us`)

These terms are not proper nouns. Do not capitalize them in a sentence. Do not use other names for the environments.

## Where to find the guides

| Path | Contents |
|---|---|
| `docs/runbook.md` | The steps of a migration in order, with the guide and the check for each step. |
| `docs/<NN>-<stage>/` | The guide for one migration stage. `<NN>` is the stage number in the README. |
| `docs/01-prepare-legacy-workspace/` | Stage 1: assess the legacy workspace. |
| `docs/03-migrate-workspace-assets/` | Stage 3: set up, export, modify, and apply. Read the pages in their number order. |
| `examples/<NN>-<stage>/` | Example code for the stage with the same number, for example `install-exporter.sh`. |
| `src/azgov_migration/` | The assessment: `assess.py` and the rules in `rules.toml`. The inventory notebook is in `src/notebooks/`. |
| `skills/` | Skills for AI agents, for example `check-export`, which runs the readiness check of the assessment. |
| `databricks.yml`, `resources/` | The bundle. Target `legacy`: the assessment job. Target `new`: tables, a dashboard, and the skills. |

## Migration approach

All guides follow these decisions:

- Workspaces move directly to Unity Catalog in the new environment. Do not use the Hive metastore in the new
  environment.
- Terraform provisions the new workspaces. The guides recommend the
  [Security Reference Architecture (SRA)](https://github.com/databricks/terraform-databricks-sra/tree/main/azure).
- The Databricks Terraform provider exporter moves the workspace assets in three steps: export, modify, and apply.
- The export does not include workspace settings. Configure the settings of the new workspace separately.
- The export does not include all-purpose clusters. Create the clusters that you need in the new workspace.
- The modify step depends on the customer environment. The guides give examples, not one fixed procedure.
- In the new environment, users and groups exist at the account level. In the exported Terraform, change user and
  group resources to `data` blocks. Do not only rename the resources.
- Artifacts move out of DBFS in stage 1, and become a Unity Catalog volume in stage 2.

## Exporter and Terraform behavior

The guides depend on this tested behavior:

- **One tested provider version.** Use the provider version in `docs/03-migrate-workspace-assets/01-setup.md` for
  the export and the apply. Other versions are not tested.
- **Identity.** Run the export and the apply as a dedicated workspace admin identity. The exporter exports
  permissions only when it runs as a workspace admin. It does not export the grants of the identity that runs it.
- **Authentication in the legacy environment.** OAuth user-to-machine authentication (`databricks auth login`) is
  not available. A Databricks-managed service principal cannot authenticate. Use a Microsoft Entra ID service
  principal with a client secret, or the Azure CLI.
- **Environment variables.** The exporter and Terraform read `DATABRICKS_*` environment variables. These variables
  can override the selected profile.
- **Services.** The exporter adds each service in `-listing` to `-services`. To leave out a service, leave it out of
  both options. The export command leaves out `settings`, `wsconf`, and `compute`.
- **Job tasks on all-purpose clusters.** Without the `compute` service, a job task that uses an all-purpose cluster
  keeps the legacy cluster ID as text (`existing_cluster_id`). The apply then fails for that job.
- **Secret scopes.** The exporter exports an Azure Key Vault-backed scope as a Databricks-backed scope without
  secrets.
- **Bundle jobs.** The exporter exports jobs that a bundle deployed. These jobs have a `deployment` block with
  `kind = "BUNDLE"`. Deploy their bundle to the new workspace instead.
- **Tables.** The exporter does not export Hive metastore tables. The assessment inventory notebook collects them.
- **Assessment.** `assess.py` does not connect to a workspace. It reads the export, the inventory, and saved lists of
  the new workspace (`databricks clusters spark-versions` and `list-node-types`). The readiness check before the apply
  needs both lists.
- **Node types.** Map node types in the modify step. The `-nodeTypeMappingFile` option works only from one cloud to
  a different cloud. To find the node types that the new workspace can start, examine `node_info.status` in the
  output of `databricks clusters list-node-types`.
