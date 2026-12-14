-- One row for each variable that a databricks_secret uses, in an export.
-- The tables do not have .tfvars files (the bundle never uploads them), so they cannot show if a value is given.
CREATE OR REFRESH MATERIALIZED VIEW silver_secret_variables
COMMENT 'One row for each variable that a databricks_secret resource uses, in an export.'
AS
WITH used AS (
  SELECT export_id, address,
         regexp_extract(coalesce(attrs_raw['string_value'], attrs_raw['binary_value'], ''), '^var\\.([\\w-]+)$', 1)
           AS variable
  FROM bronze_blocks
  WHERE depth = 0 AND kind = 'resource' AND resource_type = 'databricks_secret'
),
declared AS (
  SELECT export_id, labels[0] AS variable, file, line, map_contains_key(attrs_raw, 'default') AS has_default
  FROM bronze_blocks
  WHERE depth = 0 AND kind = 'variable'
)
SELECT d.export_id, d.variable, d.file, d.line, d.has_default, collect_list(u.address) AS used_by
FROM declared d
JOIN used u ON u.export_id = d.export_id AND u.variable = d.variable
WHERE u.variable <> ''
GROUP BY d.export_id, d.variable, d.file, d.line, d.has_default;
