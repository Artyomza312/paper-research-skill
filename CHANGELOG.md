# Changelog

All notable changes to `paper-research-skill` are documented in this file.

## [0.6.0] - 2026-12-28

Minor SemVer bump — packaging and security cleanup for review: removes all
bundled third-party repositories, removes the Node installer, removes all
unofficial/gated scraper hooks and references, pins exact Python dependency
versions, and adds a read-only optional companion tool detector.

### Added
- `optional_tools.py` — read-only detector (`shutil.which`,
  `importlib.util.find_spec`, and user-space path checks) reporting presence
  and printing user-approved pinned install commands for optional external
  companion tools (`paper-search-mcp`, `arxiv-mcp-server`, `paper-lookup`,
  `paperdl`, `demolab`). Never installs or downloads anything automatically.
- `OPTIONAL_TOOLS.md` documenting exact upstream repositories, pinned commit
  SHAs/versions, licenses, security notes, and manual install commands.
- Packaging and docs verification tests in `tests/test_installer_and_docs.py`.

### Changed
- `pyproject.toml` bumped to `0.6.0` with exact pinned versions:
  `setuptools==80.9.0`, `pymupdf==1.26.7`, `numpy==2.3.5`,
  `sqlite-vec==0.1.6` (`vector` extra), `pytest==8.4.2` and `psutil==7.1.0`
  (`test` extra); added `optional_tools` to `py-modules`.
- `pra.VERSION` bumped to `0.6.0`.
- `search_bridge.py` now uses built-in pure-stdlib XML/JSON parsers only
  (removed external helper subprocess paths) and fails closed with a generic
  `ValueError` for any unknown or unsupported source.
- `skills/research-visualize/SKILL.md` now falls back cleanly to built-in
  `visuals.py` and `slides.py` by default, optionally delegating to a
  user-installed `google-gemini/demolab` `research-visuals` skill when detected.
- Updated `README.md` (git clone + `pip install` with pinned deps),
  `SKILL.md`, `skills/ROUTING.md`, `skills/paper-search/SKILL.md`,
  `skills/paper-slides/SKILL.md`, `NOTICE`, and showcase deck metadata note.
- Updated `tests/test_research_visualize.py` and `tests/test_search_bridge.py`
  to match the unbundled, fail-closed design without weakening verification.

### Removed
- Removed bundled third-party directories and their files completely.
- Removed `bin/install.js` and `package.json`.
- Removed optional gated scraper source definitions and environment flag hooks
  from `search_bridge.py`.

## [0.5.0] - 2026-12-27

Minor SemVer bump — Phase 2 added OA-first academic paper search/download/bridge
(`search_bridge.py`), the `paper-search` sub-skill, a plain-language
research-assistant soul in root `SKILL.md`, and updated `skills/ROUTING.md` and
docs. (Bundled third-party repos and the Node installer introduced in `0.5.0`
were subsequently removed in `0.6.0`.)

### Added
- `search_bridge.py` (stdlib-first + PyMuPDF): OA-first search (`openalex`, `semantic_scholar`, `crossref`, `arxiv`; fallback-only `unpaywall`, `core`), deterministic ID deduplication with explicit metadata conflict flagging, resumable SQLite queue, per-source rate limiting with `Retry-After`/backoff, atomic `.part` -> rename staging, fail-closed PDF verification (magic, gate/CAPTCHA scan, PyMuPDF open, title/DOI match, SHA-256 dedup), provenance manifests with secret redaction, and strict access-level handoff to `pra.py`.
- `skills/paper-search/SKILL.md` documenting the full search/download/bridge workflow, OA-first rule, env-only keys/email, all 11 queue status labels and access levels, manifest fields, rate limits, bulk download etiquette, and what to tell the user at each stage.
- Tests in `tests/test_search_bridge.py` (14 offline tests) and `tests/test_installer_and_docs.py`.

### Changed
- Rewrote root `SKILL.md` with a clear research-assistant soul: inspect project read-only, propose tailored plain-language next actions, ask one clear starting question, route via `skills/ROUTING.md`, and keep fail-closed rules prominent without dumping tool internals.
- Updated `skills/ROUTING.md` with the `paper-search` route and a `Task -> Sub-Skill -> Entry Command` table covering all five skills.
- Updated `pyproject.toml` to `0.5.0` and added `search_bridge.py` to `py-modules`.
- Updated `README.md` with soul behavior, `search_bridge.py` overview, and usage examples.

## [0.4.0] - 2026-12-26

Minor SemVer bump — added a backwards-compatible skill command
(`research-visualize`) and replaced the showcase benchmark deck
(`examples/showcase/`) with a subtractive light editorial deck. No breaking
changes to `pra.py`, `ranking.py`, `figures.py`, `visuals.py`, or `slides.py`.

### Added
- New `research-visualize` command skill at `skills/research-visualize/SKILL.md`, gathering verified data from `paper-research` (SQLite) and applying subtractive visual/slide craft rules. (The bundled copy of `google-gemini/demolab` was later replaced with optional user-installed detection in `0.6.0`.)
- Reproducible showcase builder `examples/showcase/build_deck.py` reading verified records from `examples/showcase/data.json` and producing a subtractive pure `#FFFFFF` 12-slide HTML/SVG deck with native HTML comparison table, aligned linear run-budget SVG bars, log-scale runs-vs-error SVG scatter plot, Tang 2025 mean-vs-max dot range SVG, and all six DOIs.
- Non-numeric, text-free isometric server-rack airflow illustration (`examples/showcase/assets/rack-airflow-cutaway.png`, base64-inlined into Slide 1) generated by the environment's built-in `image-generator` tool (Nano Banana).
- 2x headless Chrome screenshots for all 12 slides plus contact sheet in `examples/showcase/screenshots/`.
- Tests in `tests/test_research_visualize.py`.

### Changed
- Updated `skills/ROUTING.md`, root `SKILL.md`, `README.md`, and `NOTICE` to reflect the multi-tool suite including `research-visualize`.
- Replaced the dark neon `examples/showcase/index.html` deck with the subtractive `#FFFFFF` benchmark deck.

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
- Bumped `pra.VERSION` to `0.2.0`.

## [0.1.1] - Prior published version
- Local SQLite storage with brute-force cosine search, mandatory agent-performed embeddings, 16-column extraction export, fail-closed mechanical verification (`verify`), figure/table extraction (`figures.py`), and profile-driven ranking (`ranking.py`).
