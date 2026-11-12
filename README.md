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
   this depends on the new environment, so it can start right away.
2. **Provision the new workspace.** Deploy the new workspace, its networking, and Unity Catalog. Then expose the
   artifacts you moved out of DBFS as a Unity Catalog volume, so migrated code can reference them.
3. **Migrate workspace assets.** Export assets from the legacy workspace as Terraform code, modify the code for the new
   environment, and apply it to the new workspace.
4. **Migrate data to Unity Catalog.** Register external tables in Unity Catalog, then convert them to managed tables.
   Update code to reference the Unity Catalog assets.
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

Detailed guides for each migration stage will be added to this repository and linked here.

## Getting help

Contact your Databricks account team with questions about your migration. If you find a problem with this repository,
open an issue.

## Disclaimer

The code and examples in this repository are provided as-is for reference. They are not covered by Databricks support
SLAs. Review and test everything in a non-production environment before using it in your migration.
