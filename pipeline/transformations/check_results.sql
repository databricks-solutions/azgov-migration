-- All check results. Add each new check view to the UNION ALL, and to check_summary.
CREATE VIEW check_results
COMMENT 'All FAIL and WARN results of all checks, for all exports.'
AS
SELECT * FROM check_c1
UNION ALL SELECT * FROM check_c2
UNION ALL SELECT * FROM check_c3
UNION ALL SELECT * FROM check_c4
UNION ALL SELECT * FROM check_c5
UNION ALL SELECT * FROM check_s1
UNION ALL SELECT * FROM check_s2;

-- The result of each check for each export.
CREATE VIEW check_summary
COMMENT 'The result of each check for each export: PASS, WARN, or FAIL, with the number of FAIL and WARN results.'
AS
SELECT e.export_id, c.check_id, c.title,
       count_if(r.status = 'FAIL') AS fail_count,
       count_if(r.status = 'WARN') AS warn_count,
       CASE WHEN count_if(r.status = 'FAIL') > 0 THEN 'FAIL'
            WHEN count_if(r.status = 'WARN') > 0 THEN 'WARN'
            ELSE 'PASS' END AS result
FROM bronze_exports e
CROSS JOIN (VALUES
  ('C1', 'DBR versions that the new workspace offers'),
  ('C2', 'Node types that the new workspace can start'),
  ('C3', 'Unity Catalog access modes'),
  ('C4', 'Job tasks with a legacy cluster ID'),
  ('C5', 'No all-purpose clusters in the export'),
  ('S1', 'Azure Key Vault-backed secret scopes'),
  ('S2', 'Values for secret variables')
) AS c(check_id, title)
LEFT JOIN check_results r ON r.export_id = e.export_id AND r.check_id = c.check_id
GROUP BY e.export_id, c.check_id, c.title;
