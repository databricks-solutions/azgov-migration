-- One row for each Terraform resource in an export.
CREATE OR REFRESH MATERIALIZED VIEW silver_resources
COMMENT 'One row for each Terraform resource in an export.'
AS SELECT
  export_id,
  block_id,
  address,
  resource_type,
  try_element_at(labels, 2) AS resource_name,
  file,
  line
FROM bronze_blocks
WHERE depth = 0 AND kind = 'resource';
