resource "databricks_cluster" "shared_autoscaling_0123_456789" {
  spark_version      = "10.4.x-scala2.12"
  node_type_id       = "Standard_DS3_v2"
  data_security_mode = "LEGACY_PASSTHROUGH"
  spark_conf = {
    "spark.databricks.passthrough.enabled" = "true"
    "spark.databricks.repl.allowedLanguages" = "python,sql"
  }
  init_scripts {
    dbfs {
      destination = "dbfs:/init/install-certs.sh"
    }
  }
  library {
    jar = "dbfs:/FileStore/jars/legacy.jar"
  }
  library {
    egg = "dbfs:/FileStore/eggs/old.egg"
  }
  cluster_name            = "Shared Autoscaling"
  autotermination_minutes = 60
  autoscale {
    min_workers = 1
    max_workers = 4
  }
}

resource "databricks_cluster" "analyst_0123_987654" {
  spark_version      = "13.3.x-scala2.12"
  node_type_id       = "Standard_E8ds_v5"
  data_security_mode = "SINGLE_USER"
  single_user_name   = "analyst@example.com"
  spark_conf = {
    "spark.hadoop.fs.azure.account.oauth2.client.secret.lake.dfs.core.usgovcloudapi.net" = "{{secrets/lake/sp-secret}}"
  }
  cluster_name = "Analyst"
  num_workers  = 2
}
