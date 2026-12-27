# Changelog

All notable changes to `paper-research-skill` are documented in this file.

## [0.5.0] - 2026-12-27

Minor SemVer bump — Phase 2 adds OA-first academic paper search/download/bridge (`search_bridge.py`), four newly vendored reference/helper tools with optional Sci-Hub/Google Scholar isolation, the `paper-search` sub-skill, a plain-language research-assistant soul in root `SKILL.md`, updated `skills/ROUTING.md` and docs, and installer support for all five skills plus `search_bridge.py` and `vendor/`. No breaking changes to `pra.py`, `ranking.py`, `figures.py`, `visuals.py`, or `slides.py`.

### Added
- Vendored four additional third-party repositories cleanly under `vendor/` (excluding `.git/` and caches; full commit SHAs, licenses, and static security audit in `vendor/README.md` and `NOTICE`):
  - `vendor/paper-search-mcp/` (`openags/paper-search-mcp`, MIT) with Sci-Hub and Google Scholar isolated into `optional-scihub/` and `optional-scholar/`, gated off by default behind `PAPER_SEARCH_MCP_ENABLE_SCIHUB=1` / `PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1`.
  - `vendor/arxiv-mcp-server/` (`blazickjp/arxiv-mcp-server`, Apache-2.0, unmodified).
  - `vendor/paper-lookup/` (`K-Dense-AI/scientific-agent-skills` `skills/paper-lookup/` only, MIT, unmodified).
  - `vendor/paperdl/` (`CharlesPikachu/paperdl`, Apache-2.0) with empty upstream Sci-Hub stub isolated into `optional-scihub/`.
- `search_bridge.py` (stdlib-first + PyMuPDF): OA-first search (`openalex`, `semantic_scholar`, `crossref`, `arxiv`; fallback-only `unpaywall`, `core`), deterministic ID deduplication with explicit metadata conflict flagging, resumable SQLite queue, per-source rate limiting with `Retry-After`/backoff, atomic `.part` -> rename staging, fail-closed PDF verification (magic, gate/CAPTCHA scan, PyMuPDF open, title/DOI match, SHA-256 dedup), provenance manifests with secret redaction, and strict access-level handoff to `pra.py`. Drives `vendor/paper-lookup/scripts/arxiv_atom.py` and `openalex_abstract.py` via subprocess JSON exchange when present (with built-in fallbacks).
- `skills/paper-search/SKILL.md` documenting the full search/download/bridge workflow, OA-first rule, plain-language optional-Sci-Hub explanation (off by default), env-only keys/email, all 11 queue status labels and access levels, manifest fields, rate limits, bulk download etiquette, and what to tell the user at each stage.
- Tests in `tests/test_search_bridge.py` (14 offline tests) and `tests/test_installer_and_docs.py` (end-to-end installer execution, reinstall safety, foreign-dir refusal, cache filtering, version and docs consistency).

### Changed
- Rewrote root `SKILL.md` with a clear research-assistant soul: inspect project read-only, propose tailored plain-language next actions, ask one clear starting question, route via `skills/ROUTING.md`, and keep fail-closed rules prominent without dumping tool internals.
- Updated `skills/ROUTING.md` with the `paper-search` route and a `Task -> Sub-Skill -> Entry Command` table covering all five skills.
- Updated `bin/install.js`, `package.json`, and `pyproject.toml` to `0.5.0`: added `search_bridge.py` to `PAYLOAD`/`files`/`py-modules`, added `paper-search` to `SUB_SKILLS` (all five skills installed as siblings), and added a copy filter excluding `.git`, `__pycache__`, and cache/bytecode artifacts from installed trees while keeping reinstalls safe.
- Updated `README.md` with a Phase 2 section (soul behavior, `search_bridge.py` overview, vendor table summary, optional-Sci-Hub note, install/usage examples) and updated `vendor/README.md` to reflect `search_bridge.py`'s `paper-lookup` integration and env-var gates.

## [0.4.0] - 2026-12-26

Minor SemVer bump — adds a new backwards-compatible skill command (`research-visualize`), vendors an unmodified third-party skill library (`vendor/demolab/`, Apache-2.0) in a separate directory, and replaces the showcase benchmark deck (`examples/showcase/`) with a subtractive light editorial deck following `vendor/demolab/skills/research-visuals/SKILL.md`. No breaking changes to `pra.py`, `ranking.py`, `figures.py`, `visuals.py`, or `slides.py`.

### Added
- Vendored `google-gemini/demolab` (commit `19edd061dae1c4d792928177b7b8a16f0de8e7b6`, `plugin.json` `1.3.0`, Apache-2.0) cleanly into `vendor/demolab/` (excluding `.git/`), preserving `vendor/demolab/LICENSE` (no upstream `NOTICE` file). Added `vendor/README.md` documenting source, license, attribution to Google Gemini, and strict separation policy.
- New `research-visualize` command skill at `skills/research-visualize/SKILL.md`, explicitly invoking `vendor/demolab/skills/research-visuals/SKILL.md` so the agent gathers verified data from `paper-research` (SQLite) and delegates visual/slide craft directly to Google Gemini's skill rather than inventing its own design.
- Reproducible showcase builder `examples/showcase/build_deck.py` reading verified records from `examples/showcase/data.json` and producing a subtractive pure `#FFFFFF` 12-slide HTML/SVG deck with native HTML comparison table, aligned linear run-budget SVG bars, log-scale runs-vs-error SVG scatter plot, Tang 2025 mean-vs-max dot range SVG, and all six DOIs.
- Non-numeric, text-free isometric server-rack airflow illustration (`examples/showcase/assets/rack-airflow-cutaway.png`, base64-inlined into Slide 1) generated by the environment's built-in `image-generator` tool (Nano Banana). `GEMINI_API_KEY` was not configured, so `vendor/demolab/skills/research-visuals/scripts/nb3.py` was not used.
- 2x headless Chrome screenshots for all 12 slides plus contact sheet in `examples/showcase/screenshots/`.
- Tests in `tests/test_research_visualize.py` checking `vendor/demolab/` structure/license/no-`.git`, `research-visualize` exact delegation path and routing, and showcase deck provenance/subtractive invariants.

### Changed
- Updated `skills/ROUTING.md`, root `SKILL.md`, `README.md`, and `NOTICE` to reflect the multi-tool suite including `research-visualize` and vendored `vendor/demolab/` attribution.
- Replaced the dark neon `examples/showcase/index.html` deck with the subtractive `#FFFFFF` benchmark deck.
- Updated the npx installer (`bin/install.js`) and package metadata to `0.4.0` so installation includes `vendor/` and all four skills, including `research-visualize`.

## [0.3.0] - 2026-12-26

### Added
- Multi-tool skill suite structure:
  - `skills/ROUTING.md` documenting how tasks route across the three tools.
  - `skills/paper-research/SKILL.md` preserving the full `pra.py` workflow, mandatory agent-embedding rule, concept vocabulary, CLI reference, and anti-hallucination rules with routing metadata.
  - `skills/paper-visuals/SKILL.md` documenting exact standalone HTML/SVG visualization rules (inspired by `research-visuals` in `google-gemini/demolab`, Apache-2.0; original implementation, no verbatim text copied).
  - `skills/paper-slides/SKILL.md` documenting fail-closed self-contained HTML slide deck generation.
- `visuals.py` (stdlib-only, offline-first): generates clean standalone/inline SVG bar charts and scatter plots from verified `(label, value, unit, source)` data with XML escaping, source captions, and zero external URLs, plus native HTML/Markdown table helpers.
- `slides.py`: builds self-contained HTML slide decks with keyboard navigation, live slide counter, progress bar, print CSS, and inline SVG charts from `visuals.py`. Refuses/fails closed (`MissingSourceError`) if any numeric claim, metric, chart datum, scatter point, or numeric table row lacks a non-empty `source`.
- Showcase benchmark deck in `examples/showcase/` (`data.json` + compiled `index.html`): low-data CFD surrogate comparison covering Chen 2023, Manaserh 2022, Tang 2025, Wang 2023, Dogan 2022, and contrast Jin 2023 using verified values and all six DOIs.
- Unit tests in `tests/test_visuals.py` and `tests/test_slides.py` covering SVG validity, XML escaping, no external URLs, native tables, fail-closed missing-source refusal, CLI behavior, and deck rendering.
- `NOTICE` file recording attribution to `google-gemini/demolab` `research-visuals` (Apache-2.0) as inspiration.

### Changed
- Root `SKILL.md` is now the multi-tool suite entry point pointing to all three tools and `skills/ROUTING.md` (with full `paper-research` content preserved in `skills/paper-research/SKILL.md`).
- Updated `README.md` with the three-tool suite, routing overview, showcase link, and `google-gemini/demolab` attribution.
- Bumped `pra.VERSION` to `0.3.0`.

## [0.2.0] - 2026-12-26

### Added
- Optional `sqlite-vec` (`vec0` virtual table) vector index support in `pra.py`:
  - `agent_vec_index` for 60-dim agent concept vectors (`cfd-datacenter-surrogate-v1`).
  - `vec_embeddings_<dim>` for legacy dense/hashing vectors (created per stored dimension).
  - `vec_index_meta` metadata table (standard SQLite) for O(1) index-freshness checks.
  - `paper_id TEXT` stored as a `vec0` metadata column (avoids per-paper `PARTITION KEY` chunk bloat while preserving paper-scoped filtering).
- Safe automatic fallback to existing brute-force Python cosine search whenever `sqlite-vec` is not installed, cannot load, or an index is stale/unmigrated.
- Idempotent migration API and CLI command: `pra.py migrate-vectors --db <path> [--rebuild] [--json]`. Keeps original `agent_embeddings` and `embeddings` tables as untouched source of truth and preserves chunk/page provenance and fail-closed verification.
- Automatic index sync on `embed-import`, `ingest` (for legacy embeddings), and orphan cleanup on re-ingest.
- `search_db_with_meta()` returning `vector_backend` (`sqlite-vec`, `brute-force-cosine`, or `none`) while preserving existing `retrieval_mode` strings for backward compatibility. `pra.py search --json` now includes `vector_backend`.
- Tests in `tests/test_vector_index.py` covering `sqlite-vec` loading, pre-vector DB migration, idempotent re-migration, ranking parity with brute-force cosine, missing-extension fallback, stale-index detection, re-ingest cleanup, and CLI JSON output.
- Synthetic 50,000-chunk benchmark in `benchmarks/vector_bench.py` with measured results in `benchmarks/vector_bench_results.json`:
  - 60-dim (`agent_vec_index`): brute-force mean 1,967.59 ms / median 1,909.39 ms vs `sqlite-vec` KNN mean 20.74 ms / median 20.65 ms (**94.87× mean / 92.46× median speedup**, `recall@10 = 1.0`, migration 2.05 s, DB 25.80 MB → 54.71 MB).
  - 384-dim (`vec_embeddings_384`): brute-force mean 3,950.47 ms / median 3,883.77 ms vs `sqlite-vec` KNN mean 61.93 ms / median 61.28 ms (**63.79× mean / 63.38× median speedup**, `recall@10 = 1.0`, migration 3.78 s, DB 104.12 MB → 256.39 MB).
- Roadmap section (Phases 1–4) and optional `sqlite-vec` install docs in `README.md`; `migrate-vectors` and `vector_backend` documentation in `SKILL.md`.

### Changed
- Bumped `pra.VERSION` to `0.2.0`. (Note: `pyproject.toml`, `package.json`, and release bin installer are not present in this working tree.)

## [0.1.1] - Prior published version
- Local SQLite storage with brute-force cosine search, mandatory agent-performed embeddings, 16-column extraction export, fail-closed mechanical verification (`verify`), figure/table extraction (`figures.py`), and profile-driven ranking (`ranking.py`).
