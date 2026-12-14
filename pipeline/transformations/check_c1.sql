-- C1: DBR versions that the new workspace offers. One row for each FAIL or WARN result.
-- The view examines job and task clusters, instance pools, and the spark_version rules of cluster policies.
CREATE VIEW check_c1
COMMENT 'C1: DBR versions that the new workspace does not offer. One row for each FAIL or WARN result.'
AS
WITH offered AS (
  SELECT collect_set(key) AS versions FROM bronze_spark_versions
),
vals AS (
  SELECT export_id, address, block_path, file, coalesce(spark_version_line, line) AS line,
         'spark_version' AS what, spark_version AS v
  FROM silver_cluster_specs
  WHERE spark_version IS NOT NULL
  UNION ALL
  SELECT p.export_id, p.address, '' AS block_path, p.file, coalesce(p.preloaded_spark_versions_line, p.line) AS line,
         'preloaded_spark_versions' AS what, t.v
  FROM silver_pools p LATERAL VIEW explode(p.preloaded_spark_versions) t AS v
  UNION ALL
  SELECT r.export_id, r.address, '' AS block_path, r.file, r.line,
         concat('policy rule spark_version (', r.rule_type, ')') AS what, t.v
  FROM silver_policy_rules r LATERAL VIEW explode(filter(array(r.value, r.default_value), x -> x IS NOT NULL)) t AS v
  WHERE r.rule_path = 'spark_version'
)
SELECT vals.export_id, 'C1' AS check_id, 'FAIL' AS status, vals.address, vals.block_path, vals.file, vals.line,
       concat(vals.what, ' ', vals.v, ' is not offered by the new workspace.') AS message
FROM vals CROSS JOIN offered
WHERE vals.v NOT LIKE 'auto:%' AND NOT array_contains(offered.versions, vals.v)
UNION ALL
SELECT a.export_id, 'C1' AS check_id,
       CASE WHEN size(a.bad) = size(a.allow_values) THEN 'FAIL' ELSE 'WARN' END AS status,
       a.address, '' AS block_path, a.file, a.line,
       concat('policy rule spark_version (allowlist): not offered: ', array_join(a.bad, ', '), '.') AS message
FROM (
  SELECT r.export_id, r.address, r.file, r.line, r.allow_values,
         filter(r.allow_values, x -> x NOT LIKE 'auto:%' AND NOT array_contains(o.versions, x)) AS bad
  FROM silver_policy_rules r CROSS JOIN offered o
  WHERE r.rule_path = 'spark_version' AND r.rule_type = 'allowlist'
) a
WHERE size(a.bad) > 0
UNION ALL
SELECT r.export_id, 'C1' AS check_id, 'FAIL' AS status, r.address, '' AS block_path, r.file, r.line,
       concat('policy rule spark_version (regex): no offered version matches ', r.pattern, '.') AS message
FROM silver_policy_rules r CROSS JOIN offered o
WHERE r.rule_path = 'spark_version' AND r.rule_type = 'regex'
  AND NOT exists(o.versions, k -> k RLIKE r.pattern);
