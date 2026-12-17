resource "databricks_cluster_policy" "legacy_policy" {
  name = "Legacy policy"
  definition = jsonencode({
    "node_type_id" : {
      "type" : "allowlist",
      "values" : ["Standard_DS3_v2", "Standard_E8ds_v5"]
    },
    "spark_version" : {
      "type" : "fixed",
      "value" : "11.3.x-scala2.12"
    },
    "data_security_mode" : {
      "type" : "fixed",
      "value" : "LEGACY_TABLE_ACL"
    }
  })
}
