resource "databricks_job" "example_job" {
  name = "example_job"
  task {
    task_key            = "main"
    existing_cluster_id = "0123-456789-abcdefgh"
    notebook_task {
      notebook_path = "/Shared/example"
    }
  }
  job_cluster {
    job_cluster_key = "main"
    new_cluster {
      spark_version      = "12.2.x-scala2.12"
      node_type_id       = "Standard_DS3_v2"
      num_workers        = 1
      data_security_mode = "LEGACY_SINGLE_USER"
    }
  }
  tags = {
    purpose = "example"
  }
}
