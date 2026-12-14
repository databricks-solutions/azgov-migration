-- One row for each secret scope in an export, with the blocks that refer to it.
CREATE OR REFRESH MATERIALIZED VIEW silver_secret_scopes
COMMENT 'One row for each secret scope in an export, with the number of secrets and the blocks that refer to it.'
AS
WITH scopes AS (
  SELECT export_id, block_id, address, labels[1] AS resource_name, file, line, attrs_literal['name'] AS name
  FROM bronze_blocks
  WHERE depth = 0 AND kind = 'resource' AND resource_type = 'databricks_secret_scope'
),
refs AS (
  SELECT export_id, resource_type, address,
         regexp_extract(attrs_raw['scope'], '^databricks_secret_scope\\.([\\w-]+)\\.', 1) AS scope_resource
  FROM bronze_blocks
  WHERE depth = 0 AND kind = 'resource' AND attrs_raw['scope'] LIKE 'databricks_secret_scope.%'
),
kv AS (
  SELECT DISTINCT export_id, parent_id FROM bronze_blocks WHERE kind = 'keyvault_metadata'
),
ref_counts AS (
  SELECT export_id, scope_resource,
         count_if(resource_type = 'databricks_secret') AS secret_count,
         collect_list(CASE WHEN resource_type <> 'databricks_secret' THEN address END) AS dependent_addresses
  FROM refs
  GROUP BY export_id, scope_resource
)
SELECT s.export_id, s.block_id, s.address, s.name, s.file, s.line,
       kv.parent_id IS NOT NULL AS has_keyvault_metadata,
       coalesce(r.secret_count, 0) AS secret_count,
       coalesce(r.dependent_addresses, CAST(array() AS ARRAY<STRING>)) AS dependent_addresses
FROM scopes s
LEFT JOIN kv ON kv.export_id = s.export_id AND kv.parent_id = s.block_id
LEFT JOIN ref_counts r ON r.export_id = s.export_id AND r.scope_resource = s.resource_name;
