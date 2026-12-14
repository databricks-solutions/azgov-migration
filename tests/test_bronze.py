"""Tests for the bronze rows. They use the synthetic export in tests/fixtures/exports."""
import json
import os

from azgov_migration import bronze, cli

ROOT = os.path.join(os.path.dirname(__file__), "fixtures", "exports")
LISTS = (
    {"versions": [{"key": "13.3.x-scala2.12", "name": "13.3 LTS"}, {"key": "15.4.x-scala2.12", "name": "15.4 LTS"}]},
    {"node_types": [{"node_type_id": "Standard_D4ads_v6", "num_cores": 4.0, "memory_mb": 16384},
                    {"node_type_id": "Standard_D4ads_v5", "node_info": {"status": ["NotEnabledOnSubscription"]}}]},
)


def build():
    return bronze.build(ROOT, "load-1", "2026-12-11T00:00:00+00:00", *LISTS)


def test_one_export_for_each_subfolder():
    assert bronze.find_exports(ROOT) == [("example-workspace", os.path.join(ROOT, "example-workspace"))]


def test_rows_have_all_columns_of_the_schema():
    for table, rows in build().items():
        assert rows, table
        for r in rows:
            assert set(r) == set(bronze.columns(table)), table


def test_job_cluster_row():
    rows = build()["bronze_blocks"]
    nc = next(r for r in rows if r["kind"] == "new_cluster")
    assert nc["resource_type"] == "databricks_job"
    assert nc["path"] == "job_cluster[main].new_cluster"
    assert nc["attrs_literal"]["spark_version"] == "12.2.x-scala2.12"
    assert nc["attr_lines"]["spark_version"] == 13
    assert "num_workers" not in nc["attrs_literal"]  # not a string literal
    assert nc["attrs_raw"]["num_workers"] == "1"


def test_map_value_and_task():
    rows = build()["bronze_blocks"]
    tags = next(r for r in rows if r["kind"] == "tags")
    assert tags["is_map"] and tags["attrs_literal"] == {"purpose": "example"}
    task = next(r for r in rows if r["kind"] == "task")
    assert task["attrs_literal"]["existing_cluster_id"] == "0123-456789-abcdefgh"


def test_policy_definition_is_decoded_json():
    rows = build()["bronze_blocks"]
    pol = next(r for r in rows if r["resource_type"] == "databricks_cluster_policy")
    rules = json.loads(pol["attrs_literal"]["definition"])
    assert rules["spark_version"]["pattern"] == "^15\\.4.*"


def test_multi_line_list():
    rows = build()["bronze_blocks"]
    pool = next(r for r in rows if r["resource_type"] == "databricks_instance_pool")
    assert pool["attrs_list"]["preloaded_spark_versions"] == ["13.3.x-scala2.12", "11.3.x-scala2.12"]


def test_scope_list_and_reference_lists():
    t = build()
    kv = next(r for r in t["bronze_legacy_scopes"] if r["backend_type"] == "AZURE_KEYVAULT")
    assert kv["keyvault_dns_name"].startswith("https://example.vault")
    assert [r["key"] for r in t["bronze_spark_versions"]] == ["13.3.x-scala2.12", "15.4.x-scala2.12"]
    assert next(r for r in t["bronze_node_types"] if r["status"])["node_type_id"] == "Standard_D4ads_v5"


def test_tfvars_are_never_read(tmp_path):
    assert cli.main(["bronze", "--export-root", ROOT, "--out", str(tmp_path)]) == 0
    for f in tmp_path.iterdir():
        assert "SECRET-VALUE-MUST-NOT-BE-READ" not in f.read_text()
