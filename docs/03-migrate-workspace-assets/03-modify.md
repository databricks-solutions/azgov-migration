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
| Map node types | The new environment can offer different VM types. The apply fails for clusters, job clusters, and instance pools that use a node type that the new workspace doesn't offer. Also update cluster policy definitions that set a node type, because a cluster must match its policy. To find the node types that you can use, see [Find the node types of the new workspace](#find-the-node-types-of-the-new-workspace). |
| Map user names | If a user has a different user name in the new environment, change the user name in the exported code. Don't only rename the exported `databricks_user` resource: it has `force = true` and the legacy `external_id`, so an apply would take over the user in the new workspace. Change it to a `data "databricks_user"` block instead. |
| Use account-level groups | An exported `databricks_group` resource creates a workspace-local group. Unity Catalog grants can't use workspace-local groups. If your groups come from your identity provider, change the exported groups to `data "databricks_group"` blocks. |
| Remove permissions on service principal home folders | The export can contain `data "databricks_directory"` blocks for service principal home folders (`/Users/<application-id>`). These folders don't exist in the new workspace yet, so `terraform plan` fails. The related `databricks_permissions` blocks give each service principal `CAN_MANAGE` on its own home folder, which is the default. |
| Remove the identity for the migration | The export contains the identity that ran it (see [Choose the identity for the migration](01-setup.md#choose-the-identity-for-the-migration)): a `databricks_service_principal` or `databricks_user` resource, its group memberships, such as in `admins`, and its home folder. The home folder contains folders that the workspace creates when the identity signs in, such as `.db_internal` and `.conversations`. Remove these blocks and the blocks that refer to them. If the identity that ran the export had grants, the export doesn't include them. Add them to the `databricks_permissions` blocks before the apply. |
| Recreate Azure Key Vault-backed secret scopes | The export doesn't keep the Key Vault reference of an Azure Key Vault-backed scope. It exports the scope as a Databricks-backed scope with the same name and without secrets. To find these scopes, run `databricks secrets list-scopes --profile legacy` and look for the backend type `AZURE_KEYVAULT`. Remove these scopes and the blocks that refer to them from the export. Then create the scopes in the new environment with a Key Vault that the new environment can reach. To create a Key Vault-backed scope, you need a Microsoft Entra ID token. |
| Review legacy access modes | Clusters, job clusters, and cluster policies keep legacy access modes, such as `LEGACY_TABLE_ACL` and `LEGACY_SINGLE_USER`. Change them to a Unity Catalog access mode (`USER_ISOLATION` or `SINGLE_USER`). |
| Pause job schedules | The export doesn't set `pause_status`, so schedules are active in the new workspace after the apply. Pause them if the legacy jobs still run. |
| Add Git credentials for Git folders | The export contains Git folders as `databricks_repo` resources. To create a Git folder for a private repository, the user who runs the apply must have a Git credential in the new workspace. If there is no credential, the apply fails with "No Git credential configured, but credential required for this repository". Add the Git credential in the new workspace before the apply. |
| Remove objects that you don't need | The export can include cluster logs and Databricks Asset Bundle files from user folders. Redeploy bundle jobs with their bundle instead of with the exported code. |
| Provide secret values | The export doesn't include secret values unless you use `-export-secrets`. Each secret is a variable in `vars.tf`, and the apply needs a value for each one. |

## Find the node types of the new workspace

The new workspace can list a node type that it can't start. To see the status of each node type, run this
command:

```sh
databricks clusters list-node-types --profile new --output json
```

In the output, a node type that you can use has an empty `node_info` value. A node type that the new workspace
can't start has a `node_info.status` value, such as `NotEnabledOnSubscription`. A cluster with such a node type
doesn't start, and the error can look like a capacity error (`CLOUD_PROVIDER_RESOURCE_STOCKOUT`).
