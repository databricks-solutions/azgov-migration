-- C4: Job tasks with a legacy cluster ID. One row for each FAIL or WARN result.
CREATE VIEW check_c4
COMMENT 'C4: Job tasks with a legacy cluster ID as text. One row for each FAIL or WARN result.'
AS
SELECT export_id, 'C4' AS check_id, 'FAIL' AS status, address, block_path, file,
       coalesce(existing_cluster_id_line, line) AS line,
       concat('existing_cluster_id ', existing_cluster_id, ' is a legacy cluster ID.',
              CASE WHEN is_bundle_job THEN ' A bundle deployed this job.' ELSE '' END) AS message
FROM silver_job_tasks
WHERE existing_cluster_id IS NOT NULL
UNION ALL
SELECT export_id, 'C4' AS check_id, 'WARN' AS status, address, block_path, file,
       coalesce(existing_cluster_id_line, line) AS line,
       concat('The task uses the exported all-purpose cluster ', existing_cluster_ref, '. See check C5.') AS message
FROM silver_job_tasks
WHERE existing_cluster_ref LIKE 'databricks_cluster.%';

-- C5: No all-purpose clusters in the export. One row for each WARN result.
CREATE VIEW check_c5
COMMENT 'C5: All-purpose clusters in the export. One row for each WARN result.'
AS
SELECT export_id, 'C5' AS check_id, 'WARN' AS status, address, '' AS block_path, file, line,
       concat('The export contains the all-purpose cluster ', coalesce(attrs_literal['cluster_name'], ''), '.')
         AS message
FROM bronze_blocks
WHERE depth = 0 AND kind = 'resource' AND resource_type = 'databricks_cluster';
