# Export the legacy workspace

> [!NOTE]
> This page is a stub. More detailed guidance will be added.

Run the exporter against the legacy workspace. The exporter writes Terraform code for the workspace assets to a
directory. Complete [Set up your environment](01-setup.md) first.

## Run the export

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=all,-settings,-wsconf,-compute -services=all,-settings,-wsconf,-compute -excludeRegex=azgov-migration -directory=export
```

This command exports all supported assets except workspace settings and all-purpose clusters. It writes them to the
`export` directory. The `-excludeRegex` option leaves out the job and the files of the inventory bundle of this
repository, if that bundle is still in the legacy workspace. See
[Assess the legacy workspace](../01-prepare-legacy-workspace/01-assess.md).

The exporter adds each service in `-listing` to `-services`. To prevent the export of a service, remove it from both
options.

### Do not export workspace settings

The `settings` and `wsconf` services export the settings of the legacy workspace (`databricks_workspace_setting_v2`
and `databricks_workspace_conf` resources). An apply of these resources overwrites the settings of the new workspace
with the legacy values. For example, it can turn off `enforceUserIsolation` and `disable_legacy_dbfs` in the new
workspace.

Manage the settings of the new workspace separately, in code, together with the code that provisions the workspace,
such as your [Security Reference Architecture](https://github.com/databricks/terraform-databricks-sra/tree/main/azure)
configuration. For a starting point, see
[`workspace-settings.example.tf`](../../examples/03-migrate-workspace-assets/workspace-settings.example.tf).

### Do not export all-purpose clusters

The `compute` service exports all-purpose clusters (`databricks_cluster` resources). Terraform starts each cluster
when it creates it. The exported clusters also keep the legacy node types and access modes. Create the all-purpose
clusters that you need in the new workspace, with a Unity Catalog access mode.

The export still includes job clusters, because they are part of their jobs. It also includes cluster policies and
instance pools, because they are in the `policies` and `pools` services.

A job task that runs on an all-purpose cluster keeps the legacy cluster ID. To find these tasks after the export,
search the exported files:

```sh
grep -l existing_cluster_id export/*.tf
```

Change these tasks before the apply. See [Modify the exported Terraform](03-modify.md).

### Limit the export

These options make the export smaller:

- `-last-active-days=<n>` skips jobs that haven't been active in the last `n` days.
- `-excludeRegex=<regex>` skips resources whose names match the regex. Not every resource type supports it, so check
  the export for the resources that you expect to skip.

## Save the secret scope list

The export does not show which secret scopes are Azure Key Vault-backed. After the export, save the list of secret
scopes of the legacy workspace in the `export` directory:

```sh
databricks secrets list-scopes --profile legacy --output json > export/legacy-secret-scopes.json
```

The file has the backend type of each scope. For each Azure Key Vault-backed scope, it also has the DNS name and the
resource ID of the Key Vault. You need these values when you create the scope again in the new environment. The file
does not contain secret values.

## What to expect

- The export can take several minutes, even for a small workspace.
- The log contains errors for services that the legacy environment doesn't support, such as Unity Catalog
  (`Listing failed: uc-catalogs service`). These errors are expected.
- The `export` directory contains `.tf` files, the source of the exported notebooks and files (`notebooks/` and
  `workspace_files/`), a `vars.tf` file with a variable for each secret value, and `import.sh`. You don't need
  `import.sh` for a migration.
- Azure Key Vault-backed secret scopes are exported as Databricks-backed scopes without secrets. To find them, use
  `legacy-secret-scopes.json`. See [Modify the exported Terraform](03-modify.md).

## Export again for the migration and the cutover

Export the legacy workspace again for each apply. Don't apply an export from earlier in the migration, such as the
export for the assessment:

- The fixes that you make in the legacy workspace before the migration, such as Databricks Runtime upgrades and
  moving files out of DBFS, aren't in an earlier export.
- Users keep changing notebooks, jobs, and permissions in the legacy workspace until the cutover.
- The `-incremental` option doesn't replace a full export. It detects changes only for notebooks and a few other
  resource types, and it doesn't detect deleted clusters, jobs, and most other resources.

Instead, reuse what you build from an earlier export: the mapping tables (node types, service principal application
IDs, user names, and groups) and the scripts that make the changes in
[Modify the exported Terraform](03-modify.md). You can then run the same changes on each new export. Make a final
export during a change freeze just before the cutover.

Next: [Modify the exported Terraform](03-modify.md)
