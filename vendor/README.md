# Vendored Third-Party Components

This directory contains third-party tools and agent skills kept strictly
separate from `paper-research-skill`'s own source code and skill definitions.

## Component Summary

| Directory | Upstream URL | Exact Commit | Vendor Date | License | License File | Local Changes |
| --- | --- | --- | --- | --- | --- | --- |
| `vendor/demolab/` | <https://github.com/google-gemini/demolab> | `19edd061dae1c4d792928177b7b8a16f0de8e7b6` (`plugin.json` `1.3.0`) | 2026-12-27 | Apache-2.0 | [`demolab/LICENSE`](demolab/LICENSE) | None (`.git/` excluded). |
| `vendor/paper-search-mcp/` | <https://github.com/openags/paper-search-mcp> | `cab1b5cc276a0cd004a0044003926a6440088049` | 2026-12-27 | MIT | [`paper-search-mcp/LICENSE`](paper-search-mcp/LICENSE) | Isolated Sci-Hub into `optional-scihub/` and Google Scholar into `optional-scholar/`; added `paper_search_mcp/optional_loaders.py`; patched `server.py`, `cli.py`, `search_cache.py`, and `optional-scholar/google_scholar.py` imports (see details below). |
| `vendor/arxiv-mcp-server/` | <https://github.com/blazickjp/arxiv-mcp-server> | `d9c98930e756db876e6b4ae509f3dc4dd93e9bdd` (`v0.8.3`) | 2026-12-27 | Apache-2.0 | [`arxiv-mcp-server/LICENSE`](arxiv-mcp-server/LICENSE) | None (`.git/` and caches excluded). |
| `vendor/paper-lookup/` | <https://github.com/K-Dense-AI/scientific-agent-skills> (`skills/paper-lookup/` only) | `e4e38c16181e688f379e7fbe287a9fae882b447d` | 2026-12-27 | MIT | [`paper-lookup/LICENSE.md`](paper-lookup/LICENSE.md) | Copied only `skills/paper-lookup/` and added upstream root `LICENSE.md`. |
| `vendor/paperdl/` | <https://github.com/CharlesPikachu/paperdl> | `ed97d27850eb968db1df5838e7987837755a2188` (`v0.2.0`) | 2026-12-27 | Apache-2.0 | [`paperdl/LICENSE`](paperdl/LICENSE) | Moved empty 0-byte stub `paperdl/modules/engines/scihub_paper_client.py` into `optional-scihub/` with `README.md`. No Google Scholar module exists upstream. |

None of the vendored upstream repositories contained a separate `NOTICE` file
at their vendored commits.

## Component Details & Local Changes

### `vendor/demolab/`

- **Author / attribution:** Google Gemini (`google-gemini/demolab`)
- **Included skills:** `deep-research`, `gemini-frontend-design`,
  `nano-banana-parallax`, `research-visuals` (including
  `references/nano-banana-3.md` and `scripts/nb3.py`).
- **Why vendored:** `paper-research-skill`'s
  [`research-visualize`](../skills/research-visualize/SKILL.md) command
  delegates visual and slide design directly to
  [`demolab/skills/research-visuals/SKILL.md`](demolab/skills/research-visuals/SKILL.md).

### `vendor/paper-search-mcp/`

- **Upstream commit date:** 2026-10-02 (`Merge pull request #148 from openags/maint/cli-source-deadline-20261002`)
- **Local isolation changes:**
  1. Moved `paper_search_mcp/academic_platforms/sci_hub.py` (unmodified) to
     [`paper-search-mcp/optional-scihub/sci_hub.py`](paper-search-mcp/optional-scihub/sci_hub.py)
     with [`optional-scihub/README.md`](paper-search-mcp/optional-scihub/README.md).
  2. Moved `paper_search_mcp/academic_platforms/google_scholar.py` to
     [`paper-search-mcp/optional-scholar/google_scholar.py`](paper-search-mcp/optional-scholar/google_scholar.py)
     with [`optional-scholar/README.md`](paper-search-mcp/optional-scholar/README.md).
     Rewrote its 4 relative imports (`..paper`, `..utils`, `..config`, `.base`)
     to absolute `paper_search_mcp.*` imports so lazy `importlib` loading works
     when explicitly enabled.
  3. Added `paper_search_mcp/optional_loaders.py` providing opt-in env-var
     gates:
     - `PAPER_SEARCH_MCP_ENABLE_SCIHUB=1` (off by default)
     - `PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1` (off by default)
  4. Patched `paper_search_mcp/server.py`:
     - Removed top-level imports of `SciHubFetcher`, `GoogleScholarSearcher`,
       and `GoogleScholarSearchError`, and removed eager instantiation of
       `google_scholar_searcher`.
     - Removed `"google_scholar"` from default `ALL_SOURCES` (so
       `sources="all"` never queries Google Scholar).
     - Added `_allowed_explicit_sources()` so `"google_scholar"` is accepted as
       an explicit source only when `PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1` and
       `optional-scholar/google_scholar.py` exists.
     - Gated `search_google_scholar`, `download_scihub`, and the Sci-Hub branch
       of `download_with_fallback` (now requires both `use_scihub=True` and
       `PAPER_SEARCH_MCP_ENABLE_SCIHUB=1`).
  5. Patched `paper_search_mcp/cli.py`:
     - Removed top-level import of `GoogleScholarSearcher`, removed
       `"google_scholar"` from `ALL_SOURCES` and `factories`.
     - Exposed `"google_scholar"` in `_available_sources()` and `_get_searcher()`
       only when `PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1` and
       `optional-scholar/google_scholar.py` exists.
  6. Patched `paper_search_mcp/search_cache.py`:
     - Removed `"google_scholar"` from `_PUBLIC_CONNECTORS`.
  7. Upstream tests (`tests/test_sci_hub.py`, `tests/test_google_scholar.py`,
     `tests/test_google_scholar_errors.py`) were left unmodified in place and
     target the original pre-isolation module paths.

### `vendor/arxiv-mcp-server/`

- **Upstream commit date:** 2026-12-24 (`Merge v0.8.3 correctness release candidate (#316)`)
- **Local changes:** None (`.git/` and caches excluded).
- **Sci-Hub / Google Scholar:** None present (only the English word
  "scholarly" in two HTML test fixtures).

### `vendor/paper-lookup/`

- **Upstream commit date:** 2026-12-21 (`chore: update security scan report [skip ci]`)
- **Scope:** Only `skills/paper-lookup/` from `K-Dense-AI/scientific-agent-skills`
  (24 files: `SKILL.md`, 18 `references/*.md`, 5 `scripts/*.py`), plus root
  `LICENSE.md` preserved for MIT compliance.
- **Local changes:** None to skill files.
- **Sci-Hub / Google Scholar:** None present (only the English word
  "scholarly" in prose).

### `vendor/paperdl/`

- **Upstream commit date:** 2026-07-30 (`To prevent individuals from disrupting the online environment and launching irrational attacks.`)
- **Local isolation changes:**
  1. Moved empty 0-byte upstream stub
     `paperdl/modules/engines/scihub_paper_client.py` to
     [`paperdl/optional-scihub/scihub_paper_client.py`](paperdl/optional-scihub/scihub_paper_client.py)
     with [`optional-scihub/README.md`](paperdl/optional-scihub/README.md).
     It was never registered in `paperdl/modules/engines/__init__.py` or
     imported anywhere in `paperdl`.
- **Google Scholar:** No Google Scholar module exists at the vendored commit
  (only a historical mention in `docs/Changelog.md`).

## Security Audit Notes (Static Text Audit Before Running Any Upstream Code)

Audit performed on 2026-12-27 across all four newly vendored trees prior to
executing or importing anything from them. No upstream install scripts were
executed.

- **Git hooks:** None present (only default `.sample` files in fresh clones).
- **Install / build scripts:**
  - `paper-search-mcp`: `Dockerfile`, `dsh/package.json` (no `postinstall` or
    lifecycle scripts; only `@deepseek-ai/dsh-mcp-client` dependency),
    `pyproject.toml` (hatchling).
  - `arxiv-mcp-server`: `.pre-commit-config.yaml`, `Dockerfile`,
    `pyproject.toml` (hatchling), `scripts/build-mcpb.sh` (local MCPB bundler
    using `uv export`, `pip install --target`, and `npx @anthropic-ai/mcpb`),
    `test_mutations.sh`.
  - `paper-lookup`: Pure stdlib Python scripts and Markdown references; no
    install/build files.
  - `paperdl`: `Makefile` (basic pip install/build targets), `docs/Makefile`,
    `pyproject.toml` (setuptools).
- **Dynamic code execution / shell injection patterns:** Zero hits for `eval(`,
  `exec(`, `os.system(`, `os.popen(`, `__import__(`, `b64decode(`, `shell=True`,
  or `curl|sh` / `wget|sh` in non-test source files across all four repos.
- **Import-time network calls:** Zero hits in AST scan of module-level
  statements across all four repos.
- **Import-time side effects & env/credential loading:**
  - **`paper-search-mcp/paper_search_mcp/__init__.py`** calls `load_env_file()`
    at **import time**, which reads `~/.config/paper-search-mcp/.env` (or
    `$PAPER_SEARCH_MCP_ENV_FILE`) and populates `os.environ` via `setdefault`.
    `search_bridge.py` intentionally does not import `paper-search-mcp` on
    normal paths; if invoked directly, set `PAPER_SEARCH_MCP_ENV_FILE=/dev/null`
    (matching upstream's own `sections.py` worker hygiene) when ambient `.env`
    loading is undesired.
  - `paper-search-mcp/paper_search_mcp/http_auth.py` implements optional OAuth
    bearer validation for HTTP transports only (not imported for stdio).
  - `paper-search-mcp/paper_search_mcp/search_cache.py` checks for
    `~/.netrc`/`~/_netrc` (`NETRC` env var) and bypasses caching when present.
  - `paper-search-mcp/paper_search_mcp/academic_platforms/openreview.py` and
    `ssrn.py` explicitly suppress `.netrc` credential pickup.
  - `paper-search-mcp/paper_search_mcp/academic_platforms/` supports optional
    provider API keys/tokens (Semantic Scholar, OpenAlex, CORE, Unpaywall email,
    DOAJ, Zenodo, OpenAIRE, CiteSeerX, IEEE, WOS, Scopus) read at runtime.
  - `arxiv-mcp-server` reads optional `SEMANTIC_SCHOLAR_API_KEY` (via Pydantic
    `Settings`) for `citation_graph.py`.
  - `paper-lookup/scripts/_common.py` documents `OPENALEX_API_KEY` and
    `CROSSREF_MAILTO` and explicitly redacts credential query parameters
    (`api_key`, `apikey`, `key`, `email`, `mailto`, `tool`) in emitted URLs.
  - `paperdl/paperdl/modules/utils/cookies.py` is a pure stdlib `SimpleCookie`
    helper; no credential store or ambient `.env` loading.
- **TLS verification findings:**
  - **`paper-search-mcp/optional-scihub/sci_hub.py`** (lines 55, 87) disables
    TLS certificate verification unconditionally (`verify=False`). Now isolated
    and off by default.
  - **`paper-search-mcp/paper_search_mcp/academic_platforms/citeseerx.py`**
    (lines 51-54) and **`openaire.py`** (lines 156-159) retry with
    `verify=False` and call
    `urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)` on
    `SSLError`. Left unmodified for upstream fidelity; noted here as a risk if
    those two connectors are ever enabled directly (`search_bridge.py` does
    not import or invoke them on normal paths).
- **Subprocess & filesystem operations:**
  - `paper-search-mcp/paper_search_mcp/sections.py` spawns a disposable worker
    subprocess (`_section_worker.py`) with minimal env (`PATH`, `SYSTEMROOT`,
    `PAPER_SEARCH_MCP_ENV_FILE=/dev/null`) and POSIX resource limits.
  - `paper-search-mcp/paper_search_mcp/cli_search.py` uses
    `asyncio.subprocess` to run `cli_search_worker.py` with per-source
    deadlines.
  - `paper-search-mcp/paper_search_mcp/server.py` (line 1942+) uses `ctypes`
    (`WinDLL("kernel32")`) only on Windows code paths.
  - `arxiv-mcp-server/scripts/smoke_installed_wheel.py` uses `subprocess` (dev
    smoke test only, not runtime library code).
  - `paperdl/scripts/clean_pkg_cache.py` calls `shutil.rmtree` strictly on
    `__pycache__` directories (dev utility only, not runtime library code).
- **Suspicious non-runtime script (flagged for awareness):**
  - **`paperdl/scripts/g4f_issue_reply.py`** (GitHub Actions helper invoked by
    `.github/workflows/g4f-issue-reply.yml`; never imported by `paperdl`
    library code): uses `g4f` and `GITHUB_TOKEN` to auto-reply to GitHub issues,
    and defaults `ECYLT_FREE_GPT_ENABLED=true`, sending issue content to a
    third-party endpoint (`https://api.ecylt.top/v1/free_gpt/chat_json.php`). Do
    not execute this script locally.

## Separation Policy

- **Do not mix vendor files into our own folders** (`pra.py`, `ranking.py`,
  `figures.py`, `visuals.py`, `slides.py`, `skills/paper-*`,
  `skills/research-visualize`).
- Keep upstream edits strictly limited to documented isolation changes (and
  leave `demolab`, `arxiv-mcp-server`, and `paper-lookup` completely
  unmodified).
- Reference vendored code explicitly from our own modules/bridge rather than
  copying or renaming upstream files into project directories.

## Update Instructions

1. Fresh-clone the upstream repository into a scratch directory outside this
   repo (e.g., `~/projects/prs-vendor-scratch`) and check out the desired tag or
   commit. Record the full SHA (`git rev-parse HEAD`).
2. Re-run the static text audit (hooks, install/lifecycle scripts, import-time
   network/env side effects, TLS `verify=False`, credentials, Sci-Hub/Scholar
   references) before running or importing anything.
3. Copy the clean tree into `vendor/<name>/` via `rsync`, excluding `.git`,
   `__pycache__`, `.*_cache`, virtualenvs, `node_modules`, `*.pyc`, `*.pyo`,
   `*.pdf`, and large binary blobs. For `paper-lookup`, copy only
   `skills/paper-lookup/` plus root `LICENSE.md`.
4. Re-apply any documented isolation moves/patches (currently
   `paper-search-mcp`'s `optional-scihub/` and `optional-scholar/` and
   `paperdl`'s `optional-scihub/`).
5. Preserve upstream `LICENSE`/`NOTICE` files, update this table and root
   `NOTICE` with the new commit SHA, date, and any new local changes or audit
   findings, and re-run the import-isolation and deletion-simulation checks.

## Removal Instructions

- **Remove an optional isolated module only:** delete
  `vendor/paper-search-mcp/optional-scihub/`,
  `vendor/paper-search-mcp/optional-scholar/`, or
  `vendor/paperdl/optional-scihub/`. Normal imports of the remaining vendored
  code continue to work with no edits required.
- **Remove an entire vendored component:** delete `vendor/<name>/`, remove its
  row and section from `vendor/README.md`, remove its attribution block from
  root `NOTICE`, and remove any references to `vendor/<name>/` in project code
  or skills (for `demolab`, `skills/research-visualize/SKILL.md`; for
  `paper-lookup`, `search_bridge.py` automatically falls back to built-in
  stdlib parsers when `vendor/paper-lookup/` is absent; `paper-search-mcp`,
  `arxiv-mcp-server`, and `paperdl` are not imported on normal runtime paths).
  Bridge-level opt-in env gates are `PAPER_SEARCH_ENABLE_SCIHUB=1` and
  `PAPER_SEARCH_ENABLE_SCHOLAR=1` (distinct from `paper-search-mcp`'s own
  `PAPER_SEARCH_MCP_ENABLE_SCIHUB=1` and `PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1`).
