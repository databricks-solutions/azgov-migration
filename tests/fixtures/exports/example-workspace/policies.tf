resource "databricks_cluster_policy" "example_policy" {
  name       = "example_policy"
  definition = "{\"spark_version\":{\"type\":\"regex\",\"pattern\":\"^15\\\\.4.*\"},\"node_type_id\":{\"type\":\"fixed\",\"value\":\"Standard_DS3_v2\"}}"
}
resource "databricks_instance_pool" "example_pool" {
  instance_pool_name       = "example_pool"
  node_type_id             = "Standard_DS3_v2"
  preloaded_spark_versions = [
    "13.3.x-scala2.12",
    "11.3.x-scala2.12",
  ]
}
