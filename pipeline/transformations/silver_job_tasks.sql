-- One row for each task of each job in an export.
CREATE OR REFRESH MATERIALIZED VIEW silver_job_tasks
COMMENT 'One row for each task of each job in an export.'
AS SELECT
  t.export_id,
  t.block_id,
  t.address,
  t.path AS block_path,
  t.file,
  t.line,
  t.attrs_literal['task_key'] AS task_key,
  t.attrs_literal['job_cluster_key'] AS job_cluster_key,
  t.attrs_literal['existing_cluster_id'] AS existing_cluster_id,
  CASE WHEN t.attrs_literal['existing_cluster_id'] IS NULL THEN t.attrs_raw['existing_cluster_id'] END
    AS existing_cluster_ref,
  t.attr_lines['existing_cluster_id'] AS existing_cluster_id_line,
  coalesce(j.is_bundle_job, false) AS is_bundle_job
FROM bronze_blocks t
LEFT JOIN (
  SELECT export_id, address, true AS is_bundle_job
  FROM bronze_blocks
  WHERE kind = 'deployment' AND resource_type = 'databricks_job' AND attrs_literal['kind'] = 'BUNDLE'
  GROUP BY export_id, address
) j ON j.export_id = t.export_id AND j.address = t.address
WHERE t.kind = 'task' AND NOT t.is_map AND t.resource_type = 'databricks_job';
