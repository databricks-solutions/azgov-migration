resource "databricks_pipeline" "bronze_333" {
  name    = "Bronze"
  target  = "bronze"
  storage = "dbfs:/pipelines/bronze"
  cluster {
    label        = "default"
    node_type_id = "Standard_DS4_v2"
    num_workers  = 1
  }
}

resource "databricks_repo" "analytics_444" {
  url  = "https://github.com/example/analytics.git"
  path = "/Repos/analyst@example.com/analytics"
}

resource "databricks_group" "data_engineers" {
  display_name = "data-engineers"
}

resource "databricks_group" "admins" {
  display_name = "admins"
}

resource "databricks_service_principal" "etl_sp" {
  application_id = "11111111-2222-3333-4444-555555555555"
  display_name   = "etl-sp"
}

resource "databricks_secret_scope" "lake" {
  name = "lake"
}

resource "databricks_global_init_script" "certs" {
  name    = "certs"
  source  = "${path.module}/files/certs.sh"
  enabled = true
}

resource "databricks_dbfs_file" "_FileStore_jars_legacy_jar" {
  source = "${path.module}/dbfs_files/legacy.jar"
  path   = "/FileStore/jars/legacy.jar"
}

resource "databricks_notebook" "users_analyst_ingest" {
  source = "${path.module}/notebooks/Users/analyst/ingest.py"
  path   = "/Users/analyst@example.com/ingest"
}
