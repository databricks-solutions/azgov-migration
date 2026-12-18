# Example workspace settings for a new workspace, managed in code instead of exported from the legacy workspace.
#
# The export command in docs/03-migrate-workspace-assets/02-export.md omits the settings and wsconf services, because
# the legacy values would overwrite the settings of the new workspace. Review each setting below with the customer's
# security requirements, and keep this file with the code that provisions the new workspace (for example, next to
# your Security Reference Architecture configuration), not with the exported assets.
#
# These resources need a workspace-level Databricks provider for the new workspace.

# Turn off DBFS root and DBFS mounts. Migrated code reads artifacts from Unity Catalog volumes instead.
resource "databricks_disable_legacy_dbfs_setting" "this" {
  disable_legacy_dbfs {
    value = true
  }
}

# Turn off direct access to the Hive metastore, fallback mode on external locations, and Databricks Runtime versions
# earlier than 13.3 LTS. Apply this after workloads no longer depend on these features, and set the default namespace
# first.
resource "databricks_default_namespace_setting" "this" {
  namespace {
    value = "main" # Replace with the catalog that the legacy hive_metastore maps to.
  }
}

resource "databricks_disable_legacy_access_setting" "this" {
  disable_legacy_access {
    value = true
  }

  depends_on = [databricks_default_namespace_setting.this]
}

resource "databricks_workspace_conf" "this" {
  custom_config = {
    # Do not allow legacy global and cluster-named init scripts.
    "enableDeprecatedGlobalInitScripts"       = false
    "enableDeprecatedClusterNamedInitScripts" = false

    # Limit the lifetime of personal access tokens, if they are allowed in the new workspace.
    "maxTokenLifetimeDays" = "90"

    # Allow IP access lists, if the workspace uses them.
    "enableIpAccessLists" = true
  }
}
