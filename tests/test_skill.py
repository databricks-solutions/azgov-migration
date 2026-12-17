import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "check-export" / "SKILL.md"
FIXTURE = ROOT / "tests" / "fixtures" / "legacy_export"


def test_skill_frontmatter():
    m = re.match(r"---\nname: (.+)\ndescription: (.+)\n---\n", SKILL.read_text())
    assert m, "SKILL.md starts with a name and a description"
    assert m.group(1) == SKILL.parent.name
    assert len(m.group(2)) <= 1024  # the limit of the Agent Skills specification


def test_skill_uses_only_options_of_assess():
    options = set(re.findall(r'(--[a-z][a-z-]+)', SKILL.read_text())) - {"--profile", "--output"}  # CLI options
    source = (ROOT / "src" / "azgov_migration" / "assess.py").read_text()
    assert options and all(f'"{o}"' in source for o in options), options


def test_skill_command_works(tmp_path):
    folder = tmp_path / "export-check"
    folder.mkdir()
    (folder / "spark-versions-new.json").write_text(json.dumps({"versions": [{"key": "15.4.x-scala2.12"}]}))
    (folder / "node-types-new.json").write_text(json.dumps({"node_types": [{"node_type_id": "Standard_E8ds_v6"}]}))
    p = subprocess.run([sys.executable, str(ROOT / "src" / "azgov_migration" / "assess.py"),
                        "--export-dir", str(FIXTURE),
                        "--new-spark-versions", str(folder / "spark-versions-new.json"),
                        "--new-node-types", str(folder / "node-types-new.json"),
                        "--workspace-name", "test", "--out", str(folder / "report"), "--fail-on", "blocker"],
                       capture_output=True, text=True)
    assert p.returncode == 3, p.stderr  # the fixture has blocker findings
    assert "Readiness check failed" in p.stdout
    assert all((folder / "report" / f).exists() for f in ("report.md", "findings.csv", "summary.json"))
