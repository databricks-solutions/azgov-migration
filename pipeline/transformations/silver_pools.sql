-- One row for each instance pool in an export.
CREATE OR REFRESH MATERIALIZED VIEW silver_pools
COMMENT 'One row for each instance pool in an export.'
AS SELECT
  export_id,
  block_id,
  address,
  file,
  line,
  attrs_literal['instance_pool_name'] AS pool_name,
  attrs_literal['node_type_id'] AS node_type_id,
  attr_lines['node_type_id'] AS node_type_id_line,
  coalesce(attrs_list['preloaded_spark_versions'], CAST(array() AS ARRAY<STRING>)) AS preloaded_spark_versions,
  attr_lines['preloaded_spark_versions'] AS preloaded_spark_versions_line
FROM bronze_blocks
WHERE depth = 0 AND kind = 'resource' AND resource_type = 'databricks_instance_pool';
