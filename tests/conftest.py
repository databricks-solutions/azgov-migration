"""Fixtures for more than one test file."""

import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fakes  # noqa: E402

# A separate copy of the notebook module, so that the patches of the fixture do not change the module of a test file.
_spec = importlib.util.spec_from_file_location("conftest_inventory_notebook",
                                               HERE.parent / "src" / "notebooks" / "inventory_notebook.py")
inventory = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = inventory
_spec.loader.exec_module(inventory)


@pytest.fixture
def inventory_dir(tmp_path, monkeypatch):
    """Run the notebook against the fakes: once on a normal cluster, once for grants on a table ACL cluster."""
    monkeypatch.setattr(inventory, "Api", fakes.FakeApi)
    monkeypatch.setattr(inventory.time, "time", lambda: fakes.NOW_MS / 1000)
    out = tmp_path / "inventory"
    out.mkdir()
    inventory.main(fakes.FakeSpark(), fakes.FakeDbutils(out))
    inventory.main(fakes.FakeSpark(table_acl=True), fakes.FakeDbutils(out, {"sections": "grants"}))
    return out
