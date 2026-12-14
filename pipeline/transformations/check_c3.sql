-- C3: Unity Catalog access modes. One row for each FAIL or WARN result.
CREATE VIEW check_c3
COMMENT 'C3: Legacy or missing access modes in clusters and cluster policies. One row for each FAIL or WARN result.'
AS
WITH modes AS (
  SELECT array('LEGACY_TABLE_ACL', 'LEGACY_PASSTHROUGH', 'LEGACY_SINGLE_USER', 'LEGACY_SINGLE_USER_STANDARD', 'NONE')
           AS legacy,
         array('USER_ISOLATION', 'SINGLE_USER', 'DATA_SECURITY_MODE_AUTO', 'DATA_SECURITY_MODE_STANDARD',
               'DATA_SECURITY_MODE_DEDICATED') AS uc
)
SELECT c.export_id, 'C3' AS check_id,
       CASE WHEN array_contains(m.legacy, coalesce(c.data_security_mode, '')) THEN 'FAIL' ELSE 'WARN' END AS status,
       c.address, c.block_path, c.file, coalesce(c.data_security_mode_line, c.line) AS line,
       CASE WHEN c.data_security_mode_raw IS NULL
              THEN 'The cluster has no data_security_mode. Set a Unity Catalog access mode.'
            WHEN array_contains(m.legacy, coalesce(c.data_security_mode, ''))
              THEN concat('data_security_mode ', c.data_security_mode, ' is a legacy access mode.')
            ELSE concat('data_security_mode ', c.data_security_mode_raw, ' is not a known Unity Catalog access mode.')
       END AS message
FROM silver_cluster_specs c CROSS JOIN modes m
WHERE c.resource_type <> 'databricks_pipeline'
  AND (c.data_security_mode IS NULL OR NOT array_contains(m.uc, c.data_security_mode))
UNION ALL
SELECT r.export_id, 'C3' AS check_id, 'FAIL' AS status, r.address, '' AS block_path, r.file, r.line,
       concat('policy rule data_security_mode (fixed): ', r.value, ' is a legacy access mode.') AS message
FROM silver_policy_rules r CROSS JOIN modes m
WHERE r.rule_path = 'data_security_mode' AND r.rule_type = 'fixed' AND array_contains(m.legacy, r.value)
UNION ALL
SELECT r.export_id, 'C3' AS check_id, 'FAIL' AS status, r.address, '' AS block_path, r.file, r.line,
       concat('policy rule data_security_mode (default value): ', r.default_value, ' is a legacy access mode.')
         AS message
FROM silver_policy_rules r CROSS JOIN modes m
WHERE r.rule_path = 'data_security_mode' AND array_contains(m.legacy, r.default_value)
UNION ALL
SELECT a.export_id, 'C3' AS check_id,
       CASE WHEN size(a.legacy) = size(a.allow_values) THEN 'FAIL' ELSE 'WARN' END AS status,
       a.address, '' AS block_path, a.file, a.line,
       CASE WHEN size(a.legacy) = size(a.allow_values)
              THEN concat('policy rule data_security_mode (allowlist): the policy allows only legacy access modes: ',
                          array_join(a.legacy, ', '), '.')
            ELSE concat('policy rule data_security_mode (allowlist): the policy also allows legacy access modes: ',
                        array_join(a.legacy, ', '), '.') END AS message
FROM (
  SELECT r.export_id, r.address, r.file, r.line, r.allow_values,
         filter(r.allow_values, x -> array_contains(m.legacy, x)) AS legacy
  FROM silver_policy_rules r CROSS JOIN modes m
  WHERE r.rule_path = 'data_security_mode' AND r.rule_type = 'allowlist'
) a
WHERE size(a.legacy) > 0
UNION ALL
SELECT r.export_id, 'C3' AS check_id, 'WARN' AS status, r.address, '' AS block_path, r.file, r.line,
       concat('policy rule data_security_mode (regex): ', r.pattern, ' allows legacy access modes.') AS message
FROM silver_policy_rules r CROSS JOIN modes m
WHERE r.rule_path = 'data_security_mode' AND r.rule_type = 'regex' AND exists(m.legacy, k -> k RLIKE r.pattern);
