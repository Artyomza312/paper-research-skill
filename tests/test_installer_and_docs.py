"""Tests for bin/install.js contents, reinstall safety, version 0.5.0, and docs consistency."""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

import pra
import search_bridge

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_VERSION = "0.5.0"
EXPECTED_SUB_SKILLS = (
    "paper-search",
    "paper-research",
    "paper-visuals",
    "paper-slides",
    "research-visualize",
)
EXPECTED_VENDOR_DIRS = (
    "demolab",
    "paper-search-mcp",
    "arxiv-mcp-server",
    "paper-lookup",
    "paperdl",
)


def test_versions_consistent_at_0_5_0() -> None:
    assert pra.VERSION == EXPECTED_VERSION

    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == EXPECTED_VERSION

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == EXPECTED_VERSION
    assert "search_bridge" in pyproject["tool"]["setuptools"]["py-modules"]

    for rel in ("SKILL.md", "skills/ROUTING.md", "README.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert f"v{EXPECTED_VERSION}" in text, f"Missing v{EXPECTED_VERSION} in {rel}"

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{EXPECTED_VERSION}]" in changelog


def test_package_files_and_installer_lists() -> None:
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    files = set(pkg["files"])
    for required in ("bin/", "SKILL.md", "search_bridge.py", "pra.py", "skills/", "vendor/"):
        assert required in files, f"{required} missing from package.json files"

    install_js = (ROOT / "bin" / "install.js").read_text(encoding="utf-8")
    assert '"search_bridge.py"' in install_js
    assert '"vendor"' in install_js
    assert '"skills"' in install_js
    for sub in EXPECTED_SUB_SKILLS:
        assert f'"{sub}"' in install_js, f"{sub} missing from bin/install.js"


def test_installer_executes_installs_all_skills_and_vendor_reinstall_safe(tmp_path: Path) -> None:
    parent = tmp_path / "skills"
    dest = parent / "paper-research-skill"

    # First install
    res1 = subprocess.run(
        ["node", str(ROOT / "bin" / "install.js"), "--dir", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr or res1.stdout
    assert f"v{EXPECTED_VERSION}" in res1.stdout

    # Core payload inside dest
    for rel in (
        "SKILL.md",
        "search_bridge.py",
        "pra.py",
        "ranking.py",
        "figures.py",
        "visuals.py",
        "slides.py",
        "skills/ROUTING.md",
        "vendor/README.md",
        "LICENSE",
        "NOTICE",
        "README.md",
        ".paper-research-skill.json",
    ):
        assert (dest / rel).is_file(), f"Installed tree missing {rel}"

    marker = json.loads((dest / ".paper-research-skill.json").read_text(encoding="utf-8"))
    assert marker["version"] == EXPECTED_VERSION

    # All five sub-skills inside dest/skills/ AND installed as sibling folders
    for sub in EXPECTED_SUB_SKILLS:
        assert (dest / "skills" / sub / "SKILL.md").is_file(), f"Missing dest/skills/{sub}/SKILL.md"
        sib = parent / sub
        assert (sib / "SKILL.md").is_file(), f"Missing sibling {sib}/SKILL.md"
        sib_marker = json.loads((sib / ".paper-research-skill.json").read_text(encoding="utf-8"))
        assert sib_marker["version"] == EXPECTED_VERSION
        assert sib_marker["name"] == sub
    assert (parent / "paper-research-ROUTING.md").is_file()

    # All five vendor directories present (including optional isolation folders)
    for vdir in EXPECTED_VENDOR_DIRS:
        assert (dest / "vendor" / vdir).is_dir(), f"Missing vendor/{vdir}"
    assert (dest / "vendor" / "paper-search-mcp" / "optional-scihub" / "sci_hub.py").is_file()
    assert (dest / "vendor" / "paper-search-mcp" / "optional-scholar" / "google_scholar.py").is_file()
    assert (dest / "vendor" / "paper-lookup" / "scripts" / "arxiv_atom.py").is_file()
    assert (dest / "vendor" / "paperdl" / "optional-scihub" / "scihub_paper_client.py").is_file()

    # No .git or __pycache__ copied into installed vendor/
    for unwanted in (dest / "vendor").rglob("*"):
        assert unwanted.name not in {".git", "__pycache__", ".pytest_cache"}, f"Unwanted {unwanted}"
        assert not unwanted.name.endswith((".pyc", ".pyo")), f"Unwanted bytecode {unwanted}"

    # Reinstall-safe: unrelated user file survives second run
    user_note = dest / "my-local-notes.txt"
    user_note.write_text("keep me\n", encoding="utf-8")
    res2 = subprocess.run(
        ["node", str(ROOT / "bin" / "install.js"), "--dir", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr or res2.stdout
    assert user_note.read_text(encoding="utf-8") == "keep me\n"

    # Refuses to overwrite non-empty foreign dir without --force
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "existing.txt").write_text("do not overwrite\n", encoding="utf-8")
    res3 = subprocess.run(
        ["node", str(ROOT / "bin" / "install.js"), "--dir", str(foreign)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res3.returncode != 0
    assert "not created by this installer" in res3.stderr


def test_docs_consistency_soul_routing_and_paper_search_skill() -> None:
    root_skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert "skills/ROUTING.md" in root_skill
    assert "Assistant Soul" in root_skill
    assert "Inspect" in root_skill
    assert "one clear question" in root_skill.lower()
    assert "Fail-Closed" in root_skill
    for sub in EXPECTED_SUB_SKILLS:
        assert sub in root_skill, f"Root SKILL.md missing {sub}"

    routing = (ROOT / "skills" / "ROUTING.md").read_text(encoding="utf-8")
    assert "Task -> Sub-Skill -> Entry Command" in routing
    assert "search_bridge.py" in routing
    for sub in EXPECTED_SUB_SKILLS:
        assert sub in routing, f"ROUTING.md missing {sub}"

    ps_skill_path = ROOT / "skills" / "paper-search" / "SKILL.md"
    assert ps_skill_path.is_file()
    ps_skill = ps_skill_path.read_text(encoding="utf-8")
    assert re.search(r"(?im)^name:\s*paper-search\s*$", ps_skill)
    assert "OA" in ps_skill and "open-access" in ps_skill.lower()
    assert "Sci-Hub" in ps_skill
    assert "PAPER_SEARCH_ENABLE_SCIHUB=1" in ps_skill
    assert "PAPER_SEARCH_MCP_ENABLE_SCIHUB=1" in ps_skill
    assert "manifest.json" in ps_skill
    assert "Bulk Download Etiquette" in ps_skill
    assert "Rate Limits" in ps_skill

    for state in search_bridge.QUEUE_STATES:
        assert f"`{state}`" in ps_skill, f"Status state '{state}' missing from paper-search SKILL.md"
    for env_var in search_bridge.SECRET_ENV_VARS:
        assert f"`{env_var}`" in ps_skill, f"Env var '{env_var}' missing from paper-search SKILL.md"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Phase 2" in readme
    assert "search_bridge.py" in readme
    assert "paper-search" in readme
    assert "Sci-Hub" in readme
    for vdir in EXPECTED_VENDOR_DIRS:
        assert f"vendor/{vdir}/" in readme, f"README missing vendor/{vdir}/"

    vendor_readme = (ROOT / "vendor" / "README.md").read_text(encoding="utf-8")
    assert "not yet wired into a bridge" not in vendor_readme
    for vdir in EXPECTED_VENDOR_DIRS:
        assert f"vendor/{vdir}/" in vendor_readme
