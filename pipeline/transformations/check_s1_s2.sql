-- S1: Azure Key Vault-backed secret scopes. One row for each FAIL or WARN result.
CREATE VIEW check_s1
COMMENT 'S1: Azure Key Vault-backed secret scopes in the export. One row for each FAIL or WARN result.'
AS
SELECT s.export_id, 'S1' AS check_id, 'FAIL' AS status, s.address, '' AS block_path, s.file, s.line,
       concat('The scope ', s.name, ' is Azure Key Vault-backed in the legacy workspace. The export has it as a ',
              'Databricks-backed scope without secrets. Key Vault: ', coalesce(l.keyvault_dns_name, 'unknown'),
              ' (resource ID ', coalesce(l.keyvault_resource_id, 'unknown'), ').',
              CASE WHEN size(s.dependent_addresses) > 0 OR s.secret_count > 0
                     THEN concat(' Blocks that refer to it: ',
                                 array_join(concat(s.dependent_addresses,
                                                   CASE WHEN s.secret_count > 0
                                                          THEN array(concat(s.secret_count, ' databricks_secret blocks'))
                                                        ELSE CAST(array() AS ARRAY<STRING>) END), ', '), '.')
                   ELSE '' END) AS message
FROM silver_secret_scopes s
JOIN bronze_legacy_scopes l ON l.export_id = s.export_id AND l.name = s.name AND l.backend_type = 'AZURE_KEYVAULT'
UNION ALL
SELECT export_id, 'S1' AS check_id, 'FAIL' AS status, address, '' AS block_path, file, line,
       'The scope is Azure Key Vault-backed (keyvault_metadata). To create it, the apply needs a Microsoft Entra ID token.'
         AS message
FROM silver_secret_scopes
WHERE has_keyvault_metadata
UNION ALL
SELECT e.export_id, 'S1' AS check_id, 'WARN' AS status, CAST(NULL AS STRING) AS address, '' AS block_path,
       CAST(NULL AS STRING) AS file, CAST(NULL AS INT) AS line,
       concat('No scope list (legacy-secret-scopes.json), so the check cannot find Azure Key Vault-backed scopes. ',
              'Save the list of secret scopes of the legacy workspace with the export.',
              CASE WHEN size(x.empty_scopes) > 0
                     THEN concat(' Scopes with no secrets in the export (they can be Key Vault-backed): ',
                                 array_join(sort_array(x.empty_scopes), ', '), '.')
                   ELSE '' END) AS message
FROM bronze_exports e
LEFT JOIN (
  SELECT export_id, collect_list(CASE WHEN secret_count = 0 THEN name END) AS empty_scopes
  FROM silver_secret_scopes GROUP BY export_id
) x ON x.export_id = e.export_id
WHERE NOT e.has_scope_list;

-- S2: Values for secret variables. One WARN result for each export with variables that need a value.
-- The bundle never uploads .tfvars files, so the view cannot see the values that the apply gets.
CREATE VIEW check_s2
COMMENT 'S2: Secret variables that need a value at the apply. One WARN result for each export.'
AS
SELECT export_id, 'S2' AS check_id, 'WARN' AS status, CAST(NULL AS STRING) AS address, '' AS block_path,
       min_by(file, variable) AS file, min_by(line, variable) AS line,
       concat('The apply needs a value for ', count(*), ' secret variables: ',
              array_join(sort_array(collect_list(variable)), ', '), '.') AS message
FROM silver_secret_variables
WHERE NOT has_default
GROUP BY export_id;
