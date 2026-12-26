# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.1] - 2026-12-26

### Added

- One-command skill installer: `npx github:Artyomza312/paper-research-skill`
  copies the skill into `~/.agents/skills/paper-research-skill/` (presets for
  Claude, Codex, and Gemini skill directories, plus `--dir` for a custom
  path). Re-running refreshes the installation in place.

## [0.1.0] - 2026-12-26

### Added

- Local SQLite paper store and provenance-tracked CLI (`pra.py`) supporting `ingest`, `embed-export`, `embed-import`, `list`, `search`, `answer`, `export` (`template`), `verify`, `figures`, and `rank`.
- Mandatory agent-performed embedding workflow (`agent_embeddings` table) with 60-dimension concept vocabulary (`cfd-datacenter-surrogate-v1`), strict validation, and explicit provenance metadata (`embedder`, `model`, `embedded_at`).
- Fail-closed Stage 1 mechanical verification (`pra.py verify`) checking citations, chunk ID existence, page bounds, verbatim numeric grounding, intra-chunk split/metric label swaps, unit mismatches (`C`/`K`/`F`/`%`), and prompt-injection spans.
- Domain-agnostic, JSON-profile-driven paper ranking engine (`ranking.py`) with access-level caps, total run/sample counting, domain-distance scaling, output mismatch caps, missing-method penalty caps, conflict logging, and CLI weight overrides.
- Example ranking profiles at `examples/profiles/datacenter-cooling.json` and `examples/profiles/biology-gene-expression.json`.
- PDF figure and table extraction module (`figures.py`) with public-URL SSRF checks, PDF caching, column-aware 300 DPI region rendering, caption trimming, junk filtering, table region detection, and `manifest.json` provenance logging.
- Agent skill specification (`SKILL.md`).
- Synthetic unit tests (`tests/`), Phase 1 and Phase 2 adversarial test suites (`adversarial/`), ranking regression tests (`adversarial/test_ranking.py`), and reproducible scale benchmark (`adversarial/scale_bench.py`).
