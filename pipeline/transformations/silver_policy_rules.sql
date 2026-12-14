-- One row for each rule in the definition of each cluster policy in an export.
CREATE OR REFRESH MATERIALIZED VIEW silver_policy_rules
COMMENT 'One row for each rule in the definition of each cluster policy in an export.'
AS SELECT
  b.export_id,
  b.block_id,
  b.address,
  b.file,
  coalesce(b.attr_lines['definition'], b.line) AS line,
  b.attrs_literal['name'] AS policy_name,
  t.rule_path,
  t.rule.type AS rule_type,
  t.rule.value AS value,
  t.rule.defaultValue AS default_value,
  coalesce(t.rule.values, CAST(array() AS ARRAY<STRING>)) AS allow_values,
  t.rule.pattern AS pattern
FROM bronze_blocks b
LATERAL VIEW explode(
  from_json(
    b.attrs_literal['definition'],
    'MAP<STRING, STRUCT<type: STRING, value: STRING, defaultValue: STRING, values: ARRAY<STRING>, pattern: STRING>>'
  )
) t AS rule_path, rule
WHERE b.depth = 0 AND b.kind = 'resource' AND b.resource_type = 'databricks_cluster_policy'
  AND b.attrs_literal['definition'] IS NOT NULL;
