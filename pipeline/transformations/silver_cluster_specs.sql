-- One row for each cluster spec in an export: job clusters, task clusters, and all-purpose clusters.
CREATE OR REFRESH MATERIALIZED VIEW silver_cluster_specs
COMMENT 'One row for each cluster spec in an export: job clusters, task clusters, and all-purpose clusters.'
AS SELECT
  export_id,
  block_id,
  address,
  resource_type,
  path AS block_path,
  file,
  line,
  attrs_literal['spark_version'] AS spark_version,
  attr_lines['spark_version'] AS spark_version_line,
  attrs_literal['node_type_id'] AS node_type_id,
  attr_lines['node_type_id'] AS node_type_id_line,
  attrs_literal['driver_node_type_id'] AS driver_node_type_id,
  attr_lines['driver_node_type_id'] AS driver_node_type_id_line,
  attrs_raw['instance_pool_id'] AS instance_pool_ref,
  attrs_raw['policy_id'] AS policy_ref,
  attrs_literal['data_security_mode'] AS data_security_mode,
  attrs_raw['data_security_mode'] AS data_security_mode_raw,
  attr_lines['data_security_mode'] AS data_security_mode_line,
  attrs_literal['kind'] AS kind
FROM bronze_blocks
WHERE (kind IN ('new_cluster', 'cluster') AND NOT is_map AND resource_type IN ('databricks_job', 'databricks_pipeline'))
   OR (depth = 0 AND kind = 'resource' AND resource_type = 'databricks_cluster');
