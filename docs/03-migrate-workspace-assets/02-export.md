# Export the legacy workspace

> [!NOTE]
> This page is a stub. More detailed guidance will be added.

Run the exporter against the legacy workspace. The exporter writes Terraform code for the workspace assets to a
directory. Complete [Set up your environment](01-setup.md) first.

## Run the export

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=all,-settings,-wsconf -services=all,-settings,-wsconf -directory=export
```

This command exports all supported assets except workspace settings, and writes them to the `export` directory.

### Why the command omits workspace settings

The `settings` and `wsconf` services export the settings of the legacy workspace (`databricks_workspace_setting_v2`
and `databricks_workspace_conf` resources). If you apply them, they overwrite the settings of the new workspace with
the legacy values. For example, they can turn off `enforceUserIsolation` and `disable_legacy_dbfs` in the new
workspace. Configure the settings of the new workspace separately.

The exporter adds each service in `-listing` to `-services`, so omit the two services from both options.

## What to expect

- The export can take several minutes, even for a small workspace.
- The log contains errors for services that the legacy environment doesn't support, such as Unity Catalog
  (`Listing failed: uc-catalogs service`). These errors are expected.
- The `export` directory contains `.tf` files, the source of the exported notebooks and files (`notebooks/` and
  `workspace_files/`), a `vars.tf` file with a variable for each secret value, and `import.sh`. You don't need
  `import.sh` for a migration.
- Azure Key Vault-backed secret scopes are exported as Databricks-backed scopes without secrets. See
  [Modify the exported Terraform](03-modify.md).

Next: [Modify the exported Terraform](03-modify.md)
