"""Packaging, docs consistency, optional_tools, and forbidden-string tests (v0.6.0)."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

import optional_tools
import pra
import search_bridge

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_VERSION = "0.6.0"
EXPECTED_SUB_SKILLS = (
    "paper-search",
    "paper-research",
    "paper-visuals",
    "paper-slides",
    "research-visualize",
)
EXPECTED_OPTIONAL_TOOLS = (
    "paper-search-mcp",
    "arxiv-mcp-server",
    "paper-lookup",
    "paperdl",
    "demolab",
)
# Build forbidden patterns dynamically so this test file itself stays clean.
FORBIDDEN_TERMS = (
    "sci" + "-hub",
    "sci" + "hub",
    "sci" + "_hub",
    "np" + "x",
    "vend" + "or/",
)


def _tracked_text_files() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files"], cwd=str(ROOT), text=True)
    text_suffixes = {
        ".py", ".md", ".toml", ".yml", ".yaml", ".json", ".js", ".txt", ".html", ".css", ".svg",
    }
    files: list[Path] = []
    for rel in out.splitlines():
        p = ROOT / rel
        if not p.is_file():
            continue
        if p.name in {"LICENSE", "NOTICE"} or p.suffix.lower() in text_suffixes:
            files.append(p)
    return files


def test_versions_and_pinned_packaging() -> None:
    assert pra.VERSION == EXPECTED_VERSION

    assert not (ROOT / "bin").exists(), "bin/ installer directory must be removed"
    assert not (ROOT / "package.json").exists(), "package.json must be removed"
    assert not (ROOT / ("vend" + "or")).exists(), "bundled third-party directory must be removed"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == EXPECTED_VERSION
    assert pyproject["build-system"]["requires"] == ["setuptools==80.9.0"]
    assert set(pyproject["project"]["dependencies"]) == {
        "pymupdf==1.26.7",
        "numpy==2.3.5",
    }
    assert pyproject["project"]["optional-dependencies"]["vector"] == ["sqlite-vec==0.1.6"]
    assert set(pyproject["project"]["optional-dependencies"]["test"]) == {
        "pytest==8.4.2",
        "psutil==7.1.0",
    }
    py_modules = set(pyproject["tool"]["setuptools"]["py-modules"])
    assert "search_bridge" in py_modules
    assert "optional_tools" in py_modules

    for rel in ("SKILL.md", "skills/ROUTING.md", "README.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert f"v{EXPECTED_VERSION}" in text, f"Missing v{EXPECTED_VERSION} in {rel}"

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{EXPECTED_VERSION}]" in changelog


def test_no_forbidden_strings_in_tracked_text() -> None:
    pat = re.compile("|".join(re.escape(t) for t in FORBIDDEN_TERMS), re.IGNORECASE)
    data_uri_re = re.compile(r"data:image/[^;]+;base64,[A-Za-z0-9+/=]+")
    hits: list[str] = []
    for path in _tracked_text_files():
        content = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix.lower() == ".html":
            content = data_uri_re.sub("<BASE64>", content)
        for lineno, line in enumerate(content.splitlines(), 1):
            m = pat.search(line)
            if m:
                hits.append(f"{path.relative_to(ROOT)}:{lineno}: matched {m.group(0)!r}")
    assert not hits, "Forbidden strings found:\n" + "\n".join(hits)


def test_optional_tools_read_only_detection(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Static check: optional_tools.py must never import subprocess, urllib, requests, pip, or http
    src = (ROOT / "optional_tools.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    disallowed_imports = {"subprocess", "urllib", "requests", "httpx", "http", "pip", "socket"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not (imported & disallowed_imports), f"Unexpected imports: {imported & disallowed_imports}"

    # All five documented tools present with pinned 40-char commit SHAs
    names = tuple(t.name for t in optional_tools.OPTIONAL_TOOLS)
    assert names == EXPECTED_OPTIONAL_TOOLS
    for spec in optional_tools.OPTIONAL_TOOLS:
        assert re.fullmatch(r"[0-9a-f]{40}", spec.pinned_commit), f"Unpinned commit for {spec.name}"
        assert spec.repo_url.startswith("https://github.com/")
        assert spec.install_commands

    # Nothing installed in isolated empty roots/env
    results_empty = optional_tools.detect_all(
        env={"HOME": str(tmp_path), "PATH": ""},
        search_roots=[tmp_path / "empty"],
        which_fn=lambda name, path=None: None,
        find_spec_fn=lambda name: None,
    )
    assert all(not r["installed"] for r in results_empty)

    # Skill path detection via search_roots and env override
    demo_skill = tmp_path / "skills" / "research-visuals" / "SKILL.md"
    demo_skill.parent.mkdir(parents=True)
    demo_skill.write_text("# mock\n", encoding="utf-8")
    res_demo = optional_tools.detect_tool(
        "demolab",
        env={"HOME": str(tmp_path), "PATH": ""},
        search_roots=[tmp_path / "skills"],
        which_fn=lambda name, path=None: None,
        find_spec_fn=lambda name: None,
    )
    assert res_demo["installed"] is True
    assert str(demo_skill) in res_demo["found_paths"]

    lookup_dir = tmp_path / "custom-lookup"
    lookup_dir.mkdir()
    (lookup_dir / "SKILL.md").write_text("# mock\n", encoding="utf-8")
    res_lookup = optional_tools.detect_tool(
        "paper-lookup",
        env={"HOME": str(tmp_path), "PATH": "", "PAPER_LOOKUP_SKILL_PATH": str(lookup_dir)},
        search_roots=[],
        which_fn=lambda name, path=None: None,
        find_spec_fn=lambda name: None,
    )
    assert res_lookup["installed"] is True
    assert str(lookup_dir / "SKILL.md") in res_lookup["found_paths"]

    # Binary and module detection
    res_mcp = optional_tools.detect_tool(
        "paper-search-mcp",
        env={"HOME": str(tmp_path), "PATH": ""},
        search_roots=[],
        which_fn=lambda name, path=None: "/usr/local/bin/paper-search-mcp" if name == "paper-search-mcp" else None,
        find_spec_fn=lambda name: SimpleNamespace(origin="/site/paper_search_mcp/__init__.py") if name == "paper_search_mcp" else None,
    )
    assert res_mcp["installed"] is True
    assert res_mcp["found_binaries"] == {"paper-search-mcp": "/usr/local/bin/paper-search-mcp"}
    assert "paper_search_mcp" in res_mcp["found_modules"]

    # Unknown tool fails closed
    with pytest.raises(ValueError, match="Unknown optional tool"):
        optional_tools.detect_tool("nonexistent-tool")

    # CLI JSON and commands-only modes
    assert optional_tools.main(["--json", "--tool", "demolab"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tools"][0]["name"] == "demolab"

    assert optional_tools.main(["--commands", "--tool", "arxiv-mcp-server"]) == 0
    cmd_out = capsys.readouterr().out
    assert "d9c98930e756db876e6b4ae509f3dc4dd93e9bdd" in cmd_out

    assert optional_tools.main(["--tool", "bad-name"]) == 2
    assert "Unknown optional tool" in capsys.readouterr().err


def test_unknown_source_fails_closed() -> None:
    for bad in ("unknown_source", "not_real", "restricted_site", "private_mirror"):
        with pytest.raises(ValueError, match="Unknown or unsupported source"):
            search_bridge.search_topic("cooling", sources=[bad], env={})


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
    assert "optional_tools.py" in routing
    for sub in EXPECTED_SUB_SKILLS:
        assert sub in routing, f"ROUTING.md missing {sub}"

    ps_skill_path = ROOT / "skills" / "paper-search" / "SKILL.md"
    assert ps_skill_path.is_file()
    ps_skill = ps_skill_path.read_text(encoding="utf-8")
    assert re.search(r"(?im)^name:\s*paper-search\s*$", ps_skill)
    assert "OA" in ps_skill and "open-access" in ps_skill.lower()
    assert "OPTIONAL_TOOLS.md" in ps_skill
    assert "manifest.json" in ps_skill
    assert "Bulk Download Etiquette" in ps_skill
    assert "Rate Limits" in ps_skill

    for state in search_bridge.QUEUE_STATES:
        assert f"`{state}`" in ps_skill, f"Status state '{state}' missing from paper-search SKILL.md"
    for env_var in search_bridge.SECRET_ENV_VARS:
        assert f"`{env_var}`" in ps_skill, f"Env var '{env_var}' missing from paper-search SKILL.md"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "216" in readme and "78" in readme
    assert "examples/readme/soul.png" in readme
    assert "examples/readme/workflow.png" in readme
    assert "examples/readme/slides.gif" in readme
    assert "pip install" in readme
    assert "setuptools==80.9.0" in readme
    assert "pymupdf==1.26.7" in readme
    assert "numpy==2.3.5" in readme
    assert "OPTIONAL_TOOLS.md" in readme
    assert "optional_tools.py" in readme

    opt_doc = (ROOT / "OPTIONAL_TOOLS.md").read_text(encoding="utf-8")
    for spec in optional_tools.OPTIONAL_TOOLS:
        assert spec.repo_url in opt_doc
        assert spec.pinned_commit in opt_doc
