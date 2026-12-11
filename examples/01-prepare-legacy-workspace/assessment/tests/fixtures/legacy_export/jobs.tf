resource "databricks_job" "nightly_etl_111" {
  name = "Nightly ETL"
  job_cluster {
    job_cluster_key = "main"
    new_cluster {
      spark_version = "12.2.x-scala2.12"
      node_type_id  = "Standard_E8s_v3"
      num_workers   = 4
    }
  }
  task {
    task_key        = "ingest"
    job_cluster_key = "main"
    notebook_task {
      notebook_path = databricks_notebook.users_analyst_ingest.id
    }
  }
  task {
    task_key            = "report"
    existing_cluster_id = databricks_cluster.shared_autoscaling_0123_456789.id
    notebook_task {
      notebook_path = databricks_notebook.users_analyst_ingest.id
    }
  }
  schedule {
    quartz_cron_expression = "0 0 1 * * ?"
    timezone_id            = "UTC"
  }
  run_as {
    service_principal_name = "11111111-2222-3333-4444-555555555555"
  }
}

resource "databricks_job" "paused_222" {
  name = "Paused"
  task {
    task_key = "submit"
    new_cluster {
      spark_version      = "13.3.x-scala2.12"
      node_type_id       = "Standard_D4ds_v5"
      data_security_mode = "USER_ISOLATION"
      num_workers        = 1
    }
    spark_submit_task {
      parameters = ["--class", "Main", "dbfs:/FileStore/jars/app.jar"]
    }
  }
  schedule {
    quartz_cron_expression = "0 0 2 * * ?"
    timezone_id            = "UTC"
    pause_status           = "PAUSED"
  }
}
