# Set up your environment

Before you export anything, set up a machine that can run the exporter against the legacy workspace and Terraform
against the new workspace. This page covers where to run the tools, how to install them, and how to authenticate to
both environments.

## Choose where to run

The machine you use needs:

- **Network access to both workspaces.** The export connects to the legacy workspace (`*.databricks.azure.us`), and
  the apply connects to the new workspace (`*.usgov.databricks.azure.us`). If a workspace restricts access with
  front-end Private Link or IP access lists, run from a machine inside an allowed network, such as a VM in Azure
  Government.
- **Access to download the tools.** You download the exporter from GitHub, and `terraform init` downloads providers
  from the Terraform Registry. If the machine has no internet access, download the tools elsewhere and use a
  [provider mirror](https://developer.hashicorp.com/terraform/cli/config/config-file#provider-installation).
- **Disk space for the export.** The export includes the source of every exported notebook and workspace file.

You don't have to use the same machine for both steps. If no single machine can reach both workspaces, run the export
on one machine, then copy the exported directory to another machine for the apply.

## Install prerequisites

| Tool | Required | Notes |
|------|----------|-------|
| [Terraform](https://developer.hashicorp.com/terraform/install) | Yes | Used for the apply. The exporter also runs `terraform fmt` on the files it generates, so Terraform must be on your `PATH`. |
| [Azure CLI](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli) | If you authenticate with the Azure CLI | See [Configure authentication](#configure-authentication). |
| [Databricks CLI](https://learn.microsoft.com/en-us/azure/databricks/dev-tools/cli/install) | No | Useful for verifying authentication. |

## Install the exporter

The exporter is built into the Databricks Terraform provider binary, so the exporter version is the provider version.

> [!IMPORTANT]
> Use provider version **1.143.0** for the export and the apply. This version has been tested from a legacy
> workspace to a new workspace. Other versions haven't been tested.

The rest of this guide assumes you have an `exporter` alias that runs `terraform-provider-databricks_v1.143.0 exporter`.

### macOS and Linux

Run the [install script](../../examples/03-migrate-workspace-assets/install-exporter.sh). It downloads version 1.143.0
for your platform, verifies the checksum, and prints the alias to add to your shell:

```sh
./install-exporter.sh
```

```text
Installed the exporter to /Users/you/.databricks-exporter/1.143.0/darwin_arm64/terraform-provider-databricks_v1.143.0
Run this command (or add it to your shell profile) to create the exporter alias:

  alias exporter='/Users/you/.databricks-exporter/1.143.0/darwin_arm64/terraform-provider-databricks_v1.143.0 exporter'
```

Use `-a` to choose a different architecture (`darwin_arm64`, `darwin_amd64`, `linux_amd64`, or `linux_arm64`), and `-d`
to change the install directory.

### Windows

1. From the [v1.143.0 release](https://github.com/databricks/terraform-provider-databricks/releases/tag/v1.143.0),
   download `terraform-provider-databricks_1.143.0_windows_amd64.zip` and
   `terraform-provider-databricks_1.143.0_SHA256SUMS`.
2. Check that the hash of the zip file matches its entry in `SHA256SUMS`:

   ```powershell
   Get-FileHash .\terraform-provider-databricks_1.143.0_windows_amd64.zip -Algorithm SHA256
   ```

3. Extract the zip file. It contains `terraform-provider-databricks_v1.143.0.exe`.
4. Define an `exporter` function in your PowerShell session (or your PowerShell profile):

   ```powershell
   function exporter { & "C:\path\to\terraform-provider-databricks_v1.143.0.exe" exporter @args }
   ```

### Check the installation

```sh
exporter -h
```

The command prints the exporter's options. It also prints some `[DEBUG]` lines on startup, which you can ignore.

## Configure authentication

You need workspace admin access to both the legacy workspace and the new workspace. The exporter and Terraform support
the same [authentication methods](https://registry.terraform.io/providers/databricks/databricks/latest/docs#authentication)
as the Databricks Terraform provider.

The simplest approach is to create one configuration profile per workspace in `~/.databrickscfg`, then select a profile
with the `DATABRICKS_CONFIG_PROFILE` environment variable. Copy each workspace URL from the workspace's **Overview** page
in the Azure portal.

### Using the Azure CLI (recommended)

Log in to Azure Government:

```sh
az cloud set --name AzureUSGovernment
az login
```

If your workspaces are in a different Microsoft Entra ID tenant from your default, add `--tenant <tenant-id>` to
`az login`.

Then create a profile for each workspace:

```ini
[legacy]
host      = https://adb-<workspace-id>.<n>.databricks.azure.us
auth_type = azure-cli

[new]
host      = https://adb-<workspace-id>.<n>.usgov.databricks.azure.us
auth_type = azure-cli
```

The Azure CLI uses one cloud at a time. To switch back to Azure Commercial later, run
`az cloud set --name AzureCloud`.

### Using personal access tokens

```ini
[legacy]
host  = https://adb-<workspace-id>.<n>.databricks.azure.us
token = <legacy-workspace-token>

[new]
host  = https://adb-<workspace-id>.<n>.usgov.databricks.azure.us
token = <new-workspace-token>
```

> [!WARNING]
> `~/.databrickscfg` can contain credentials. Keep it out of source control.

> [!IMPORTANT]
> The exporter and Terraform also read `DATABRICKS_*` environment variables, such as `DATABRICKS_HOST` and
> `DATABRICKS_WORKSPACE_ID`. These variables can conflict with your profile, and the export then fails or is
> incomplete. Before you run the exporter or Terraform, unset all `DATABRICKS_*` variables except
> `DATABRICKS_CONFIG_PROFILE`. To list them, run `env | grep ^DATABRICKS_` (macOS and Linux) or
> `Get-ChildItem Env:DATABRICKS_*` (PowerShell).

> [!NOTE]
> OAuth user-to-machine authentication (`databricks auth login`) isn't available in the legacy environment.

## Verify access

If you have the Databricks CLI installed, check that each profile authenticates as your user:

```sh
databricks current-user me --profile legacy
databricks current-user me --profile new
```

Then check that the exporter can connect to the legacy workspace by running a small export of cluster policies:

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=policies -services=policies -directory=setup-check
```

If the exporter can reach the legacy workspace, the command ends with:

```text
[INFO] ...: Done. Please edit the files and roll out new environment.
```

The `setup-check` directory then contains a `policies.tf` file with any custom cluster policies, along with
`databricks.tf`, `import.sh`, and `exporter-run-stats.json`. The output also includes the warning
`can't get current UC metastore`, which is expected because legacy workspaces don't use Unity Catalog. Delete the
`setup-check` directory afterward.

## Checklist

- [ ] The machine (or machines) can reach the legacy workspace and the new workspace
- [ ] Terraform is installed and on your `PATH`
- [ ] Exporter version 1.143.0 is installed, and the `exporter` alias works
- [ ] Profiles exist for the legacy workspace and the new workspace, and both authenticate as a workspace admin

Next: [Export](02-export.md)
