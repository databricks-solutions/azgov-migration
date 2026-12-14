# azgov-migration

Guidance and example tooling for migrating Azure Databricks workspaces from the legacy Azure Government environment
to the new Azure Government environment.

This repository explains the overall migration approach and links to detailed guides for each stage. It also includes
example code you can adapt for your own migration.

## Terminology

Both environments are Azure Databricks on Microsoft Azure Government, so this repository uses the following terms to
tell them apart:

| Term                    | Meaning                                                                    | Workspace URL domain          |
|-------------------------|----------------------------------------------------------------------------|-------------------------------|
| **legacy environment**  | The environment your existing workspaces run in today (migration source). | `*.databricks.azure.us`       |
| **new environment**     | The environment you are migrating to (migration target).                  | `*.usgov.databricks.azure.us` |

## Who this is for

- **Customers** planning and running a migration from the legacy environment to the new environment
- **System integrators (SIs)** carrying out migrations on behalf of customers
- **Databricks account teams** advising customers through the process

The guides assume familiarity with Azure Databricks administration, [Terraform](https://developer.hashicorp.com/terraform/intro),
and a command line of your choice.

## Migration approach

Migrations follow these principles:

- **Migrate straight to Unity Catalog.** Workspaces move directly into Unity Catalog in the new environment. There is
  no intermediate step that uses the Hive metastore in the new environment.
- **Keep users and groups the same.** Where possible, users and groups map 1:1 from the legacy environment to the new
  environment.
- **Keep your data architecture.** The legacy `hive_metastore` maps 1:1 to a single Unity Catalog catalog in the new
  environment.
- **Use Terraform.** New workspaces are provisioned with Terraform, and workspace assets are moved with the Databricks
  Terraform provider's resource exporter.

A workspace migration has five stages:

1. **Prepare the legacy workspace.** Clean up assets you don't need, assess dependencies and permissions, upgrade jobs
   to Databricks Runtime 13.3 LTS or above, move artifacts out of DBFS, and move tables to external storage. None of
   this depends on the new environment, so it can start right away. To take an inventory of the workspace, run the
   exporter against it (see [Export the legacy workspace](docs/03-migrate-workspace-assets/02-export.md)), and
   review the clusters, jobs, mounts, init scripts, and table locations in the export. Tools that need Databricks SQL,
   Unity Catalog, or serverless compute, such as the [UCX](https://github.com/databrickslabs/ucx) assessment, don't
   run in the legacy environment.
2. **Provision the new workspace.** Deploy the new workspace, its networking, and Unity Catalog. Then expose the
   artifacts you moved out of DBFS as a Unity Catalog volume, so migrated code can reference them.
3. **Migrate workspace assets.** Export assets from the legacy workspace as Terraform code, modify the code for the new
   environment, and apply it to the new workspace.
4. **Migrate data to Unity Catalog.** Create storage credentials and external locations for the table storage,
   register the external tables in Unity Catalog, and grant access to them. Then convert the tables to managed tables,
   and update code to reference the Unity Catalog assets. The exporter doesn't do any of this, so use other tooling.
   You can start this stage before stage 3: register the tables before you apply jobs that read them, so you can
   validate the jobs right away. Tools that migrate tables in place, such as UCX, expect the Hive metastore and Unity
   Catalog in the same workspace. They can't move tables from the legacy environment to the new environment.
5. **Validate and cut over.** Validate all critical workloads in the new workspace before cutting over and
   decommissioning the legacy workspace.

## Tools

| Tool | Used for |
|------|----------|
| [Databricks Security Reference Architecture (SRA)](https://github.com/databricks/terraform-databricks-sra/tree/main/azure) | Provisioning new workspaces, networking, and Unity Catalog. See `template_azure_gov.example.tfvars` for an Azure Government starting point. |
| [Databricks Terraform provider resource exporter](https://registry.terraform.io/providers/databricks/databricks/latest/docs/guides/experimental-exporter) | Exporting legacy workspace assets (jobs, notebooks, clusters, permissions, and more) as Terraform code. Note that the exporter is experimental. |
| [Terraform](https://developer.hashicorp.com/terraform/install) | Applying exported assets to the new workspace |
| [Azure CLI](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli) | Authenticating to Azure Government (`az cloud set --name AzureUSGovernment`) |

You will need admin access to both the legacy workspace you are migrating from and the new workspace you are migrating
to.

## Repository contents

Guides are organized by migration stage. Guides for the other stages will be added and linked here.

**Stage 3: Migrate workspace assets**

1. [Set up your environment](docs/03-migrate-workspace-assets/01-setup.md): Choose where to run the tools, install
   the exporter, choose the identity for the migration, and configure authentication.
2. [Export the legacy workspace](docs/03-migrate-workspace-assets/02-export.md): Run the exporter against the legacy
   workspace.
3. [Modify the exported Terraform](docs/03-migrate-workspace-assets/03-modify.md): Prepare the exported code for the
   new environment.

**Examples**

- [`install-exporter.sh`](examples/03-migrate-workspace-assets/install-exporter.sh): Installs a pinned exporter
  version and verifies its checksum.
- [`node-type-mapping.example.json`](examples/03-migrate-workspace-assets/node-type-mapping.example.json): A starting
  point for mapping legacy node types to node types that support virtual network encryption.
- [`workspace-settings.example.tf`](examples/03-migrate-workspace-assets/workspace-settings.example.tf): Workspace
  settings to manage in code for the new workspace, instead of exporting them from the legacy workspace.

## Migration bundle

The bundle in [`databricks.yml`](databricks.yml) loads exports into tables in the new workspace, and checks them. It
deploys a job that loads the exports, a pipeline with one view for each check, and a dashboard. Run the commands from
the root of your copy of this repository. You need the Databricks CLI, [uv](https://docs.astral.sh/uv/) to build the
Python wheel, serverless compute in the new workspace, and a catalog for the tables.

1. Export each legacy workspace into its own folder in `export/`. The script uses the profile `legacy` and the
   exporter from `install-exporter.sh`, and it saves the secret scope list:

   ```sh
   databricks bundle run export --profile new --var catalog=<catalog> --var export_name=<name>
   ```

2. Upload the exports, and deploy the job, the pipeline, and the dashboard:

   ```sh
   databricks bundle deploy --profile new --var catalog=<catalog>
   ```

   The bundle uploads only the `.tf` files and `legacy-secret-scopes.json` from `export/`. It does not upload
   `.tfvars` files, notebooks, or workspace files.

3. Load the exports and refresh the checks:

   ```sh
   databricks bundle run refresh --profile new --var catalog=<catalog>
   ```

4. Open the `azgov-migration status` dashboard. In the `dev` target, its name starts with `[dev <user>]`. The view
   `check_results` has one row for each FAIL or WARN result.

The CLI keeps a local deployment cache for each bundle target. If you deploy the same target to two workspaces, the
second deploy fails. Use a different target for each new workspace.

## Getting help

Contact your Databricks account team with questions about your migration. If you find a problem with this repository,
open an issue.

## Disclaimer

The code and examples in this repository are provided as-is for reference. They are not covered by Databricks support
SLAs. Review and test everything in a non-production environment before using it in your migration.
