# Modify the exported Terraform

> [!NOTE]
> This page is a stub. More detailed guidance and examples will be added.

Modify the exported Terraform as needed for your environment. The changes that you need depend on your legacy
workspace and on how you set up the new environment, so review the exported code before you apply it.

Make your changes in a copy of the export directory, not in the export itself. You can then export again and
compare the two.

## Common changes

The changes below are examples. Your export can need some, all, or none of them.

| Change | Why |
|---|---|
| Map node types | The new environment requires virtual network encryption, which works only with some VM series, so many legacy node types aren't available. The apply fails for job clusters and instance pools that use a node type that the new workspace doesn't offer. Also update cluster policy definitions that set a node type, because a cluster must match its policy. See [Map node types](#map-node-types). |
| Change runtime versions | The apply fails for clusters, job clusters, and instance pools with a Databricks Runtime version that the new workspace does not offer. Also update cluster policy definitions that set or allow a version. To list the versions that the new workspace offers, run `databricks clusters spark-versions --profile new`. Test each workload on the version that you choose. |
| Change job tasks that use an all-purpose cluster | The export does not include all-purpose clusters. A job task that runs on an all-purpose cluster keeps the legacy cluster ID as text (`existing_cluster_id = "<cluster-id>"`). The apply then fails for this job with "Cluster <cluster-id> does not exist". To find these tasks, search the exported code for `existing_cluster_id`. Change each task to use a job cluster: add a `job_cluster` block to the job, and set `job_cluster_key` in the task. |
| Map service principal application IDs | If you create new service principals for the new environment, for example in a different Microsoft Entra ID tenant, their application IDs differ from the legacy ones. The export refers to service principals by application ID in `databricks_service_principal` resources, in `run_as` blocks of jobs, in `databricks_permissions` blocks, and in home folder paths (`/Users/<application-id>`). Make a table of legacy and new application IDs and replace every occurrence. A job whose `run_as` service principal doesn't exist in the new workspace fails at the apply. |
| Map user names | If a user has a different user name in the new environment, change the user name in the exported code. Don't only rename the exported `databricks_user` resource: it has `force = true` and the legacy `external_id`, so an apply would take over the user in the new workspace. Change it to a `data "databricks_user"` block instead. |
| Use account-level groups | An exported `databricks_group` resource creates a workspace-local group. Unity Catalog grants can't use workspace-local groups. If your groups come from your identity provider, change the exported groups to `data "databricks_group"` blocks. |
| Remove permissions on service principal home folders | The export can contain `data "databricks_directory"` blocks for service principal home folders (`/Users/<application-id>`). These folders don't exist in the new workspace yet, so `terraform plan` fails. The related `databricks_permissions` blocks give each service principal `CAN_MANAGE` on its own home folder, which is the default. |
| Remove the identity for the migration | The export contains the identity that ran it (see [Choose the identity for the migration](01-setup.md#choose-the-identity-for-the-migration)): a `databricks_service_principal` or `databricks_user` resource, its group memberships, such as in `admins`, and its home folder. The home folder contains folders that the workspace creates when the identity signs in, such as `.db_internal` and `.conversations`. Remove these blocks and the blocks that refer to them. If the identity that ran the export had grants, the export doesn't include them. Add them to the `databricks_permissions` blocks before the apply. |
| Recreate Azure Key Vault-backed secret scopes | The export doesn't keep the Key Vault reference of an Azure Key Vault-backed scope. It exports the scope as a Databricks-backed scope with the same name and without secrets. To find these scopes, look for the backend type `AZURE_KEYVAULT` in `legacy-secret-scopes.json` (see [Save the secret scope list](02-export.md#save-the-secret-scope-list)). Remove these scopes and the blocks that refer to them from the export. Then create the scopes in the new environment with a Key Vault that the new environment can reach. To create a Key Vault-backed scope, you need a Microsoft Entra ID token. |
| Review legacy access modes | Job clusters and cluster policies keep legacy access modes, such as `LEGACY_TABLE_ACL`, `LEGACY_PASSTHROUGH`, and `LEGACY_SINGLE_USER`. Change them to a Unity Catalog access mode (`USER_ISOLATION` or `SINGLE_USER`). See [Replace credential passthrough](#replace-credential-passthrough). |
| Pause job schedules | The export doesn't set `pause_status`, so schedules are active in the new workspace after the apply. Pause them if the legacy jobs still run. |
| Add Git credentials for Git folders | The export contains Git folders as `databricks_repo` resources. To create a Git folder for a private repository, the user who runs the apply must have a Git credential in the new workspace. If there is no credential, the apply fails with "No Git credential configured, but credential required for this repository". Add the Git credential in the new workspace before the apply. |
| Remove objects that you don't need | The export can include cluster logs and Databricks Asset Bundle files from user folders. It also includes the jobs that a bundle deployed. These jobs have a `deployment` block with `kind = "BUNDLE"`. Remove them from the export, and deploy their bundle to the new workspace instead, with a target for the new workspace. |
| Provide secret values | The export doesn't include secret values unless you use `-export-secrets`. Each secret is a variable in `vars.tf`, and the apply needs a value for each one. |

## Map node types

The new environment requires
[virtual network encryption](https://learn.microsoft.com/en-us/azure/virtual-network/virtual-network-encryption-overview),
which supports only some VM series, such as D-series and E-series v4 and later. Many legacy workspaces use older
series, such as `Standard_DS3_v2` or `Standard_E8s_v3`, so you have to map them to a supported series with similar
vCPUs and memory. For example, map `Standard_E8s_v3` to `Standard_E8ds_v5`.

1. Find the node types that the new workspace can start. See
   [Find the node types of the new workspace](#find-the-node-types-of-the-new-workspace).
2. List the node types in the export:

   ```sh
   grep -ohE '"Standard_[A-Za-z0-9_]+"' export/*.tf | sort | uniq -c
   ```

3. Write a mapping file for each legacy node type. Use
   [`node-type-mapping.example.json`](../../examples/03-migrate-workspace-assets/node-type-mapping.example.json) as a
   starting point.
4. Replace the node types in your copy of the export (here, `modified`):

   ```sh
   jq -r '.mappings[] | "s/\"\(.legacy)\"/\"\(.new)\"/g"' node-type-mapping.json > node-type-mapping.sed
   sed -i.bak -f node-type-mapping.sed modified/*.tf
   ```

   The replacement covers `node_type_id`, `driver_node_type_id`, and instance pools, and the node types in cluster
   policy definitions. Check the policies afterward, because a policy can also limit node types with a regular
   expression (`"type": "regex"`).

> [!NOTE]
> The exporter's `-nodeTypeMappingFile` option maps node types between clouds, such as from AWS to Azure. It doesn't
> map node types from Azure to Azure.

### Find the node types of the new workspace

The new workspace can list a node type that it can't start. To see the status of each node type, run this
command:

```sh
databricks clusters list-node-types --profile new --output json
```

In the output, a node type that you can use has an empty `node_info` value. A node type that the new workspace
can't start has a `node_info.status` value, such as `NotEnabledOnSubscription`. A cluster with such a node type
doesn't start, and the error can look like a capacity error (`CLOUD_PROVIDER_RESOURCE_STOCKOUT`).

Azure sets which VM sizes each subscription can use in each region. Because of this, the node types that you can use
depend on the subscription and the region of the new workspace. A mapping that works for one new workspace can fail
for a different one. Check the node types for each new workspace. To use a node type with `NotEnabledOnSubscription`,
ask Azure support for access to the VM size. See
[Resolve errors for SKU not available](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-sku-not-available).

## Replace credential passthrough

Clusters with Microsoft Entra ID credential passthrough read storage as the user who runs the code. Unity Catalog
doesn't support credential passthrough. In Unity Catalog, access to storage goes through storage credentials,
external locations, and grants.

To find job clusters and cluster policies that use passthrough, table access control, or direct storage access,
search your copy of the export:

```sh
grep -n -E 'LEGACY_PASSTHROUGH|LEGACY_TABLE_ACL|passthrough\.enabled|dfAclsEnabled|fs\.azure\.account' modified/*.tf
```

For each match:

1. Change `data_security_mode` to `USER_ISOLATION` (standard access mode) or `SINGLE_USER` (dedicated access mode).
2. Remove the legacy Spark configuration, such as `spark.databricks.passthrough.enabled`,
   `spark.databricks.acl.dfAclsEnabled`, and `spark.databricks.repl.allowedLanguages`.
3. Remove `spark.hadoop.fs.azure.account.*` settings that give the cluster direct access to storage with a service
   principal secret. Create an external location for the storage instead.
4. Grant the users of the cluster access to the tables, volumes, or external locations that the code reads.

Code that reads `abfss://` paths keeps working only if the user has access to an external location that covers the
path. Plan to change this code to use Unity Catalog tables and volumes. See stage 4 in the
[migration approach](../../README.md#migration-approach).

## Known gaps

The exporter doesn't migrate these assets. Plan for them separately.

| Asset | What to do |
|---|---|
| MLflow experiments and runs | The legacy environment doesn't support exporting MLflow experiments through the API, so the exporter doesn't export them. If you need the run history, use a separate tool to copy the experiments, or record the results that you need before the cutover. |
| Models in the workspace model registry | The workspace model registry isn't available with Unity Catalog. Register the models that you need in Unity Catalog in the new workspace, and update the code that loads them (`models:/<catalog>.<schema>.<model>/<version>`). |
| Table data and table ACLs | The exporter doesn't create external locations or Unity Catalog grants, and it doesn't convert Hive metastore tables to Unity Catalog. See stage 4 in the [migration approach](../../README.md#migration-approach). |
| Git credentials | Users and service principals have to add their Git credentials in the new workspace. See [Common changes](#common-changes). |
| Paused job schedules | The export doesn't keep the paused state of a schedule. See [Common changes](#common-changes). |
