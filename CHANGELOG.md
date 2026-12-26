# Changelog

All notable changes to `paper-research-skill` are documented in this file.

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
