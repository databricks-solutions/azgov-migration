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

Manage the settings of the new workspace in code, together with the code that provisions the workspace, such as your
[Security Reference Architecture](https://github.com/databricks/terraform-databricks-sra/tree/main/azure)
configuration. For a starting point, see
[`workspace-settings.example.tf`](../../examples/03-migrate-workspace-assets/workspace-settings.example.tf). To see
which legacy settings the customer depends on, you can export them to a separate directory for review, without
applying them:

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=settings,wsconf -services=settings,wsconf -directory=legacy-settings
```

The exporter adds each service in `-listing` to `-services`, so omit the two services from both options.

## Decide which clusters to export

The command above exports every all-purpose cluster in the legacy workspace. Before you run it, decide which clusters
you want in the new workspace. Many legacy clusters use node types, access modes, or Databricks Runtime versions that
the new workspace doesn't support, so each exported cluster needs changes before the apply. See
[Modify the exported Terraform](03-modify.md).

| Cluster type | Recommendation |
|---|---|
| Job clusters (defined in a job's `new_cluster` or `job_cluster`) | Export them with the job. They're part of the job definition, not separate clusters. |
| All-purpose clusters that jobs use (`existing_cluster_id`) | Export them, or change the jobs to use job clusters. A job cluster starts for each run and costs less than an all-purpose cluster. |
| Shared team clusters | Export them if the team wants the same configuration in the new workspace. You already need to update their node types and access modes, as you do for job clusters. |
| Personal and inactive clusters | Don't export them. Users can create new clusters in the new workspace from a cluster policy. |

To export only the clusters that other exported objects use, such as jobs that use `existing_cluster_id`, remove
`compute` from `-listing` and keep it in `-services`:

```sh
DATABRICKS_CONFIG_PROFILE=legacy exporter -skip-interactive -listing=all,-settings,-wsconf,-compute -services=all,-settings,-wsconf -directory=export
```

The exporter then doesn't list clusters, but it still exports a cluster that an exported object refers to.

Other options that limit the export:

- `-last-active-days=<n>` skips clusters and jobs that haven't been active in the last `n` days.
- `-excludeRegex=<regex>` skips resources whose names match the regex. Not every resource type supports it, so check
  the export for the resources that you expect to skip.

To find the jobs that use an all-purpose cluster after the export, search the exported files:

```sh
grep -l existing_cluster_id export/*.tf
```

## What to expect

- The export can take several minutes, even for a small workspace.
- The log contains errors for services that the legacy environment doesn't support, such as Unity Catalog
  (`Listing failed: uc-catalogs service`). These errors are expected.
- The `export` directory contains `.tf` files, the source of the exported notebooks and files (`notebooks/` and
  `workspace_files/`), a `vars.tf` file with a variable for each secret value, and `import.sh`. You don't need
  `import.sh` for a migration.
- Azure Key Vault-backed secret scopes are exported as Databricks-backed scopes without secrets. See
  [Modify the exported Terraform](03-modify.md).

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
