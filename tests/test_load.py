import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))

from azgov_migration import assess, load  # noqa: E402

FIXTURE = HERE / "fixtures" / "legacy_export"


def assess_into(out: Path, name: str):
    assert assess.main(["--export-dir", str(FIXTURE), "--workspace-name", name, "--out", str(out / name)]) == 0


def test_read_rows_of_each_workspace(tmp_path):
    assess_into(tmp_path, "finance")
    assess_into(tmp_path, "hr")
    rows = load.read_rows(str(tmp_path), "rules")
    assert {r["workspace"] for r in rows} == {"finance", "hr"}
    assert len(rows) == 2 * len(assess.Rules(ROOT / "src" / "azgov_migration" / "rules.toml", None).by_id)


def test_the_columns_of_assess_and_load_are_the_same(tmp_path):
    assess_into(tmp_path, "finance")
    for name, columns in load.TABLES.items():
        rows = load.read_rows(str(tmp_path), name)
        assert rows, name
        assert {tuple(r) for r in rows} == {tuple(c for c, _ in columns)}, name


def test_to_tuple_types():
    columns = [("a", "string"), ("b", "int"), ("c", "double"), ("d", "boolean"), ("e", "string"), ("f", "string")]
    assert load.to_tuple({"a": "x", "b": "3", "c": 0, "d": 1, "e": ["v"], "f": None}, columns) == \
        ("x", 3, 0.0, True, '["v"]', None)


def test_the_dashboard_uses_loaded_columns():
    dash = json.loads((ROOT / "dashboards" / "status.lvdash.json").read_text())
    tables = {}
    for ds in dash["datasets"]:
        query = "".join(ds["queryLines"])
        table = re.search(r"FROM assessment_(\w+)", query).group(1)
        assert table in load.TABLES, ds["name"]
        tables[ds["name"]] = {c for c, _ in load.TABLES[table]} | {"result"}  # result is computed in ds_rules
    for item in dash["pages"][0]["layout"]:
        for q in item["widget"].get("queries", []):
            for f in q["query"]["fields"]:
                names = re.findall(r"`(\w+)`", f["expression"])
                assert all(n in tables[q["query"]["datasetName"]] for n in names if n != "*"), f
