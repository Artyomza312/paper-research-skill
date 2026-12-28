#!/usr/bin/env python3
"""Read-only detector for optional, user-approved, pinned companion tools.

This module NEVER installs, downloads, imports untrusted code, or executes
package managers or shell commands. It only checks whether optional tools are
already present locally (via ``shutil.which``, ``importlib.util.find_spec``,
and user-space path checks) and prints exact pinned install commands for the
user to review and run manually if desired.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence


@dataclasses.dataclass(frozen=True)
class OptionalToolSpec:
    """Metadata and pinned manual install instructions for one optional tool."""

    name: str
    display_name: str
    repo_url: str
    pinned_commit: str
    pinned_version: str | None
    license: str
    attribution: str
    purpose: str
    binaries: tuple[str, ...]
    python_modules: tuple[str, ...]
    skill_env_var: str | None
    skill_rel_paths: tuple[str, ...]
    install_commands: tuple[str, ...]
    notes: tuple[str, ...] = ()


OPTIONAL_TOOLS: tuple[OptionalToolSpec, ...] = (
    OptionalToolSpec(
        name="paper-search-mcp",
        display_name="paper-search-mcp",
        repo_url="https://github.com/openags/paper-search-mcp",
        pinned_commit="cab1b5cc276a0cd004a0044003926a6440088049",
        pinned_version=None,
        license="MIT",
        attribution="Copyright (c) 2025 OPENAGS",
        purpose="Optional MCP server for extra academic search connectors.",
        binaries=("paper-search-mcp",),
        python_modules=("paper_search_mcp",),
        skill_env_var=None,
        skill_rel_paths=(),
        install_commands=(
            "git clone https://github.com/openags/paper-search-mcp.git ~/tools/paper-search-mcp",
            "git -C ~/tools/paper-search-mcp checkout cab1b5cc276a0cd004a0044003926a6440088049",
            "python3 -m pip install ~/tools/paper-search-mcp",
        ),
        notes=(
            "Upstream loads ~/.config/paper-search-mcp/.env at import time; set PAPER_SEARCH_MCP_ENV_FILE=/dev/null to disable.",
            "Review upstream connectors before use; citeseerx.py and openaire.py include verify=False fallbacks on SSLError.",
        ),
    ),
    OptionalToolSpec(
        name="arxiv-mcp-server",
        display_name="arxiv-mcp-server",
        repo_url="https://github.com/blazickjp/arxiv-mcp-server",
        pinned_commit="d9c98930e756db876e6b4ae509f3dc4dd93e9bdd",
        pinned_version="v0.8.3",
        license="Apache-2.0",
        attribution="Copyright 2024 Joseph Blazick",
        purpose="Optional MCP server for arXiv search, download, and citation graphs.",
        binaries=("arxiv-mcp-server",),
        python_modules=("arxiv_mcp_server",),
        skill_env_var=None,
        skill_rel_paths=(),
        install_commands=(
            "git clone https://github.com/blazickjp/arxiv-mcp-server.git ~/tools/arxiv-mcp-server",
            "git -C ~/tools/arxiv-mcp-server checkout d9c98930e756db876e6b4ae509f3dc4dd93e9bdd",
            "python3 -m pip install ~/tools/arxiv-mcp-server",
        ),
        notes=(
            "Optionally reads SEMANTIC_SCHOLAR_API_KEY from environment for citation_graph.py.",
        ),
    ),
    OptionalToolSpec(
        name="paper-lookup",
        display_name="paper-lookup skill (scientific-agent-skills)",
        repo_url="https://github.com/K-Dense-AI/scientific-agent-skills",
        pinned_commit="e4e38c16181e688f379e7fbe287a9fae882b447d",
        pinned_version=None,
        license="MIT",
        attribution="Copyright (c) 2025 K-Dense Inc.",
        purpose="Optional external paper-lookup reference skill (search_bridge.py uses built-in stdlib parsers by default).",
        binaries=(),
        python_modules=(),
        skill_env_var="PAPER_LOOKUP_SKILL_PATH",
        skill_rel_paths=(
            "paper-lookup/SKILL.md",
            "scientific-agent-skills/skills/paper-lookup/SKILL.md",
        ),
        install_commands=(
            "git clone https://github.com/K-Dense-AI/scientific-agent-skills.git ~/tools/scientific-agent-skills",
            "git -C ~/tools/scientific-agent-skills checkout e4e38c16181e688f379e7fbe287a9fae882b447d",
            "export PAPER_LOOKUP_SKILL_PATH=~/tools/scientific-agent-skills/skills/paper-lookup",
        ),
        notes=(
            "Pure stdlib reference scripts and Markdown guides; not required by search_bridge.py.",
        ),
    ),
    OptionalToolSpec(
        name="paperdl",
        display_name="paperdl",
        repo_url="https://github.com/CharlesPikachu/paperdl",
        pinned_commit="ed97d27850eb968db1df5838e7987837755a2188",
        pinned_version="v0.2.0",
        license="Apache-2.0",
        attribution="Copyright 2022-2030 CharlesPikachu (Zhenchao Jin)",
        purpose="Optional CLI/library for additional paper download engines.",
        binaries=("paperdl",),
        python_modules=("paperdl",),
        skill_env_var=None,
        skill_rel_paths=(),
        install_commands=(
            "git clone https://github.com/CharlesPikachu/paperdl.git ~/tools/paperdl",
            "git -C ~/tools/paperdl checkout ed97d27850eb968db1df5838e7987837755a2188",
            "python3 -m pip install ~/tools/paperdl",
        ),
        notes=(
            "Do not execute upstream CI helper scripts such as scripts/g4f_issue_reply.py.",
        ),
    ),
    OptionalToolSpec(
        name="demolab",
        display_name="demolab research-visuals",
        repo_url="https://github.com/google-gemini/demolab",
        pinned_commit="19edd061dae1c4d792928177b7b8a16f0de8e7b6",
        pinned_version="1.3.0",
        license="Apache-2.0",
        attribution="Google Gemini (google-gemini/demolab)",
        purpose="Optional visual/slide design skill used by research-visualize when installed (falls back to built-in visuals.py/slides.py).",
        binaries=(),
        python_modules=(),
        skill_env_var="DEMOLAB_RESEARCH_VISUALS_PATH",
        skill_rel_paths=(
            "research-visuals/SKILL.md",
            "demolab/skills/research-visuals/SKILL.md",
        ),
        install_commands=(
            "git clone https://github.com/google-gemini/demolab.git ~/tools/demolab",
            "git -C ~/tools/demolab checkout 19edd061dae1c4d792928177b7b8a16f0de8e7b6",
            "export DEMOLAB_RESEARCH_VISUALS_PATH=~/tools/demolab/skills/research-visuals",
        ),
        notes=(
            "Without this optional skill, research-visualize falls back cleanly to built-in visuals.py and slides.py.",
        ),
    ),
)

OPTIONAL_TOOLS_BY_NAME: dict[str, OptionalToolSpec] = {
    spec.name: spec for spec in OPTIONAL_TOOLS
}


def default_skill_search_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    """Return standard user-space directories checked for optional installed skills."""
    home = Path(env.get("HOME", str(Path.home()))) if env is not None else Path.home()
    return [
        home / ".agents" / "skills",
        home / ".claude" / "skills",
        home / ".codex" / "skills",
        home / ".gemini" / "skills",
        home / "tools",
    ]


def _check_skill_paths(
    spec: OptionalToolSpec,
    *,
    env: Mapping[str, str] | None = None,
    search_roots: Sequence[Path] | None = None,
) -> list[str]:
    """Return existing user-installed skill paths matching ``spec``."""
    found: list[str] = []
    src_env = os.environ if env is None else env

    if spec.skill_env_var:
        raw = (src_env.get(spec.skill_env_var) or "").strip()
        if raw:
            p = Path(raw).expanduser()
            candidate = p / "SKILL.md" if p.is_dir() else p
            if candidate.is_file():
                found.append(str(candidate))

    if spec.skill_rel_paths:
        roots = list(search_roots) if search_roots is not None else default_skill_search_roots(src_env)
        for root in roots:
            for rel in spec.skill_rel_paths:
                candidate = root / rel
                if candidate.is_file():
                    s = str(candidate)
                    if s not in found:
                        found.append(s)
    return found


def detect_tool(
    name: str,
    *,
    env: Mapping[str, str] | None = None,
    search_roots: Sequence[Path] | None = None,
    which_fn: Any = shutil.which,
    find_spec_fn: Any = importlib.util.find_spec,
) -> dict[str, Any]:
    """Detect whether one optional tool is present without installing or importing it."""
    key = name.strip().lower()
    if key not in OPTIONAL_TOOLS_BY_NAME:
        allowed = ", ".join(OPTIONAL_TOOLS_BY_NAME)
        raise ValueError(f"Unknown optional tool '{name}'. Known tools: {allowed}.")
    spec = OPTIONAL_TOOLS_BY_NAME[key]

    path_arg = env.get("PATH") if env is not None else None
    found_binaries: dict[str, str] = {}
    for binary in spec.binaries:
        resolved = which_fn(binary, path=path_arg) if path_arg is not None else which_fn(binary)
        if resolved:
            found_binaries[binary] = str(resolved)

    found_modules: dict[str, str] = {}
    for mod in spec.python_modules:
        try:
            mod_spec = find_spec_fn(mod)
        except (ImportError, ValueError, ModuleNotFoundError):
            mod_spec = None
        if mod_spec is not None:
            origin = getattr(mod_spec, "origin", None) or "found"
            found_modules[mod] = str(origin)

    found_paths = _check_skill_paths(spec, env=env, search_roots=search_roots)
    installed = bool(found_binaries or found_modules or found_paths)

    return {
        "name": spec.name,
        "display_name": spec.display_name,
        "installed": installed,
        "repo_url": spec.repo_url,
        "pinned_commit": spec.pinned_commit,
        "pinned_version": spec.pinned_version,
        "license": spec.license,
        "attribution": spec.attribution,
        "purpose": spec.purpose,
        "found_binaries": found_binaries,
        "found_modules": found_modules,
        "found_paths": found_paths,
        "install_commands": list(spec.install_commands),
        "notes": list(spec.notes),
    }


def detect_all(
    *,
    env: Mapping[str, str] | None = None,
    search_roots: Sequence[Path] | None = None,
    which_fn: Any = shutil.which,
    find_spec_fn: Any = importlib.util.find_spec,
) -> list[dict[str, Any]]:
    """Detect all documented optional tools (read-only)."""
    return [
        detect_tool(
            spec.name,
            env=env,
            search_roots=search_roots,
            which_fn=which_fn,
            find_spec_fn=find_spec_fn,
        )
        for spec in OPTIONAL_TOOLS
    ]


def format_report(results: Sequence[Mapping[str, Any]], *, commands_only: bool = False) -> str:
    """Format detection results and pinned install commands as plain text."""
    lines: list[str] = []
    if commands_only:
        for item in results:
            ver = f" ({item['pinned_version']})" if item.get("pinned_version") else ""
            lines.append(f"# {item['display_name']} @ {item['pinned_commit']}{ver} [{item['license']}]")
            for cmd in item["install_commands"]:
                lines.append(cmd)
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    lines.append("Optional companion tools (detection only; nothing is installed automatically):")
    lines.append("")
    for item in results:
        status = "INSTALLED" if item["installed"] else "not installed"
        ver = f" ({item['pinned_version']})" if item.get("pinned_version") else ""
        lines.append(f"- {item['display_name']}: {status}")
        lines.append(f"  Upstream: {item['repo_url']} @ {item['pinned_commit']}{ver} ({item['license']})")
        lines.append(f"  Purpose:  {item['purpose']}")
        if item["found_binaries"]:
            lines.append(f"  Binaries: {item['found_binaries']}")
        if item["found_modules"]:
            lines.append(f"  Modules:  {item['found_modules']}")
        if item["found_paths"]:
            lines.append(f"  Paths:    {item['found_paths']}")
        if not item["installed"]:
            lines.append("  Manual pinned install (user-approved):")
            for cmd in item["install_commands"]:
                lines.append(f"    {cmd}")
        for note in item["notes"]:
            lines.append(f"  Note:     {note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="optional_tools.py",
        description=(
            "Detect optional pinned companion tools and print manual install commands. "
            "Never installs or downloads anything automatically."
        ),
    )
    parser.add_argument(
        "--tool",
        default=None,
        help="Check a single tool by name (" + ", ".join(OPTIONAL_TOOLS_BY_NAME) + ").",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument(
        "--commands",
        action="store_true",
        help="Print only the pinned manual install commands.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        results = [detect_tool(args.tool)] if args.tool else detect_all()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"tools": results}, indent=2))
    else:
        print(format_report(results, commands_only=args.commands), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
