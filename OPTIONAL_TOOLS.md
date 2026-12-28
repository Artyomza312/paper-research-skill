# Optional Companion Tools (User-Approved, Pinned Installs)

`paper-research-skill` works out of the box with zero third-party bundled code:

- `search_bridge.py` uses direct HTTPS and built-in pure-stdlib XML/JSON parsers.
- `pra.py`, `ranking.py`, and `figures.py` handle local storage, ranking, verification, and figure extraction.
- `visuals.py` and `slides.py` provide offline standalone HTML/SVG charts, native tables, and fail-closed slide decks.

If you want extra MCP servers or design-skill guidance, you may optionally
install any of the third-party tools below **manually, after your own review**.
Nothing in this repository downloads or installs them automatically.

Run the read-only detector at any time:

```bash
python3 optional_tools.py
python3 optional_tools.py --commands
python3 optional_tools.py --json
```

`optional_tools.py` only inspects local availability (`shutil.which`,
`importlib.util.find_spec`, and standard user skill directories) and prints the
exact pinned commands below.

## Pinned Versions Summary

| Tool | Upstream Repository | Pinned Commit | Version | License | Attribution |
| --- | --- | --- | --- | --- | --- |
| `paper-search-mcp` | <https://github.com/openags/paper-search-mcp> | `cab1b5cc276a0cd004a0044003926a6440088049` | — | MIT | Copyright (c) 2025 OPENAGS |
| `arxiv-mcp-server` | <https://github.com/blazickjp/arxiv-mcp-server> | `d9c98930e756db876e6b4ae509f3dc4dd93e9bdd` | `v0.8.3` | Apache-2.0 | Copyright 2024 Joseph Blazick |
| `paper-lookup` | <https://github.com/K-Dense-AI/scientific-agent-skills> (`skills/paper-lookup/`) | `e4e38c16181e688f379e7fbe287a9fae882b447d` | — | MIT | Copyright (c) 2025 K-Dense Inc. |
| `paperdl` | <https://github.com/CharlesPikachu/paperdl> | `ed97d27850eb968db1df5838e7987837755a2188` | `v0.2.0` | Apache-2.0 | Copyright 2022-2030 CharlesPikachu (Zhenchao Jin) |
| `demolab` (`research-visuals`) | <https://github.com/google-gemini/demolab> | `19edd061dae1c4d792928177b7b8a16f0de8e7b6` | `1.3.0` | Apache-2.0 | Google Gemini |

## Manual Install Commands & Security Notes

### 1. `paper-search-mcp` (MIT)

Optional MCP server providing additional academic search connectors.

```bash
git clone https://github.com/openags/paper-search-mcp.git ~/tools/paper-search-mcp
git -C ~/tools/paper-search-mcp checkout cab1b5cc276a0cd004a0044003926a6440088049
python3 -m pip install ~/tools/paper-search-mcp
```

Notes:
- Upstream calls `load_env_file()` at import time, reading
  `~/.config/paper-search-mcp/.env` (or `$PAPER_SEARCH_MCP_ENV_FILE`). Set
  `PAPER_SEARCH_MCP_ENV_FILE=/dev/null` if you want to disable ambient `.env`
  loading.
- Upstream connectors `citeseerx.py` and `openaire.py` retry with
  `verify=False` on `SSLError`. Review connectors before enabling them.

### 2. `arxiv-mcp-server` (Apache-2.0)

Optional MCP server for arXiv search, download, and citation-graph queries.

```bash
git clone https://github.com/blazickjp/arxiv-mcp-server.git ~/tools/arxiv-mcp-server
git -C ~/tools/arxiv-mcp-server checkout d9c98930e756db876e6b4ae509f3dc4dd93e9bdd
python3 -m pip install ~/tools/arxiv-mcp-server
```

Notes:
- Optionally reads `SEMANTIC_SCHOLAR_API_KEY` from environment variables for
  `citation_graph.py`.

### 3. `paper-lookup` (MIT)

Optional external skill from `K-Dense-AI/scientific-agent-skills`
(`skills/paper-lookup/`). `search_bridge.py` already includes built-in
pure-stdlib parsers for arXiv Atom XML and OpenAlex inverted-index abstracts,
so this skill is strictly optional.

```bash
git clone https://github.com/K-Dense-AI/scientific-agent-skills.git ~/tools/scientific-agent-skills
git -C ~/tools/scientific-agent-skills checkout e4e38c16181e688f379e7fbe287a9fae882b447d
export PAPER_LOOKUP_SKILL_PATH=~/tools/scientific-agent-skills/skills/paper-lookup
```

### 4. `paperdl` (Apache-2.0)

Optional CLI/library offering additional paper download engines.

```bash
git clone https://github.com/CharlesPikachu/paperdl.git ~/tools/paperdl
git -C ~/tools/paperdl checkout ed97d27850eb968db1df5838e7987837755a2188
python3 -m pip install ~/tools/paperdl
```

Notes:
- Do **not** execute upstream CI helper script `scripts/g4f_issue_reply.py`;
  it is unrelated to library usage and calls an external third-party endpoint.

### 5. `demolab` — `research-visuals` (Apache-2.0)

Optional visual and slide design skill by Google Gemini. When installed
locally, `skills/research-visualize/SKILL.md` can delegate craft rules to it;
otherwise, `research-visualize` falls back cleanly to built-in `visuals.py` and
`slides.py`.

```bash
git clone https://github.com/google-gemini/demolab.git ~/tools/demolab
git -C ~/tools/demolab checkout 19edd061dae1c4d792928177b7b8a16f0de8e7b6
export DEMOLAB_RESEARCH_VISUALS_PATH=~/tools/demolab/skills/research-visuals
```

`optional_tools.py` also checks `~/.agents/skills`, `~/.claude/skills`,
`~/.codex/skills`, `~/.gemini/skills`, and `~/tools` automatically.

## Policy

- Keep optional third-party tools outside this repository directory.
- Review upstream code and licenses before running or installing anything.
- API keys and contact emails belong only in local environment variables.
