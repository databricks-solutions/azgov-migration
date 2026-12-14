-- C2: Node types that the new workspace can start. One row for each FAIL or WARN result.
CREATE VIEW check_c2
COMMENT 'C2: Node types that the new workspace cannot start. One row for each FAIL or WARN result.'
AS
WITH usable AS (
  SELECT collect_set(node_type_id) AS ids FROM bronze_node_types WHERE size(status) = 0
),
vals AS (
  SELECT export_id, address, block_path, file, coalesce(node_type_id_line, line) AS line,
         'node_type_id' AS what, node_type_id AS v
  FROM silver_cluster_specs WHERE node_type_id IS NOT NULL
  UNION ALL
  SELECT export_id, address, block_path, file, coalesce(driver_node_type_id_line, line) AS line,
         'driver_node_type_id' AS what, driver_node_type_id AS v
  FROM silver_cluster_specs WHERE driver_node_type_id IS NOT NULL
  UNION ALL
  SELECT export_id, address, '' AS block_path, file, coalesce(node_type_id_line, line) AS line,
         'node_type_id' AS what, node_type_id AS v
  FROM silver_pools WHERE node_type_id IS NOT NULL
  UNION ALL
  SELECT export_id, address, '' AS block_path, file, line, concat('policy rule ', rule_path, ' (fixed):') AS what, value AS v
  FROM silver_policy_rules
  WHERE rule_path IN ('node_type_id', 'driver_node_type_id') AND rule_type = 'fixed' AND value IS NOT NULL
  UNION ALL
  SELECT export_id, address, '' AS block_path, file, line, concat('policy rule ', rule_path, ' (default value):') AS what,
         default_value AS v
  FROM silver_policy_rules
  WHERE rule_path IN ('node_type_id', 'driver_node_type_id') AND default_value IS NOT NULL
)
SELECT v.export_id, 'C2' AS check_id,
       CASE WHEN n.node_type_id IS NULL OR size(n.status) > 0 THEN 'FAIL' ELSE 'WARN' END AS status,
       v.address, v.block_path, v.file, v.line,
       CASE WHEN n.node_type_id IS NULL THEN concat(v.what, ' ', v.v, ' is not offered by the new workspace.')
            WHEN size(n.status) > 0 THEN concat(v.what, ' ', v.v, ' is listed, but the new workspace cannot start it ',
                                                '(node_info.status: ', array_join(n.status, ', '), ').')
            ELSE concat(v.what, ' ', v.v, ' is deprecated in the new workspace.') END AS message
FROM vals v
LEFT JOIN bronze_node_types n ON n.node_type_id = v.v
WHERE n.node_type_id IS NULL OR size(n.status) > 0 OR n.is_deprecated
UNION ALL
SELECT a.export_id, 'C2' AS check_id,
       CASE WHEN size(a.bad) = size(a.allow_values) THEN 'FAIL' ELSE 'WARN' END AS status,
       a.address, '' AS block_path, a.file, a.line,
       concat('policy rule ', a.rule_path, ' (allowlist): the new workspace cannot start ',
              CASE WHEN size(a.bad) = size(a.allow_values) THEN 'any' ELSE 'some' END,
              ' of the allowed node types: ', array_join(a.bad, ', '), '.') AS message
FROM (
  SELECT r.export_id, r.address, r.file, r.line, r.rule_path, r.allow_values,
         filter(r.allow_values, x -> NOT array_contains(u.ids, x)) AS bad
  FROM silver_policy_rules r CROSS JOIN usable u
  WHERE r.rule_path IN ('node_type_id', 'driver_node_type_id') AND r.rule_type = 'allowlist'
) a
WHERE size(a.bad) > 0
UNION ALL
SELECT r.export_id, 'C2' AS check_id, 'FAIL' AS status, r.address, '' AS block_path, r.file, r.line,
       concat('policy rule ', r.rule_path, ' (regex): no node type that the new workspace can start matches ',
              r.pattern, '.') AS message
FROM silver_policy_rules r CROSS JOIN usable u
WHERE r.rule_path IN ('node_type_id', 'driver_node_type_id') AND r.rule_type = 'regex'
  AND NOT exists(u.ids, k -> k RLIKE r.pattern);
