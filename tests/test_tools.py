"""Tests for the inline script metadata of the tools that users run on their computer with uv."""

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "azgov_migration"
TOOLS = ["assess.py", "aggregate.py", "run_assessments.py"]
# The regular expression of the inline script metadata specification (PEP 723).
METADATA = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$")


def script_metadata(path: Path) -> dict:
    blocks = [m for m in METADATA.finditer(path.read_text()) if m.group("type") == "script"]
    assert len(blocks) == 1, path.name
    lines = blocks[0].group("content").splitlines(keepends=True)
    return tomllib.loads("".join(line[2:] if line.startswith("# ") else line[1:] for line in lines))


def test_each_tool_has_inline_script_metadata():
    requires = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    for name in TOOLS:
        assert script_metadata(PKG / name) == {"requires-python": requires, "dependencies": []}, name


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_uv_runs_each_tool_without_a_package_index():
    for name in TOOLS:
        p = subprocess.run(["uv", "run", "--quiet", "--offline", str(PKG / name), "--help"], cwd=ROOT,
                           capture_output=True, text=True, timeout=300)
        assert p.returncode == 0 and p.stdout.startswith("usage:"), (name, p.stderr)
