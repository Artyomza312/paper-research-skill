# paper-research-skill

A local, provenance-tracked academic paper research CLI (`pra.py`) and agent skill (`SKILL.md`) for grounded ingestion, agent-performed semantic indexing, chunk-cited extraction, configurable paper ranking, PDF figure extraction, and mechanical anti-hallucination verification.

## What It Does

`paper-research-skill` stores academic papers and their extracted, page-numbered chunks in a local SQLite database (`papers.db`). It is built for workflows where every reported claim and number must remain traceable to its source chunk and page range:

- **Ingestion (`pra.py ingest`):** Extracts text from local PDF/text/Markdown files or public `http(s)` PDF URLs (with SSRF protection, 50 MB cap, 30 s timeout, and no paywall bypass), detects section headings heuristically, and splits content into provenance-tracked chunks (`page_start`, `page_end`, `section`).
- **Agent-performed semantic indexing (`embed-export` / `embed-import`):** Exports chunks as JSONL for the reading agent to analyze and re-imports validated summaries, tags, entities, and 60-dimension concept scores with full provenance in SQLite table `agent_embeddings`.
- **Grounded search & answers (`search`, `answer`):** Serves BM25 and agent concept-vector hybrid search alongside verbatim-cited answers that return `Not stated in the paper` when no sufficiently supported span exists.
- **Real vector index (`sqlite-vec`, optional):** When the optional `sqlite-vec` extension is installed, vector search uses `vec0` virtual tables with cosine distance; otherwise it falls back automatically and safely to brute-force cosine. Existing databases migrate idempotently with `pra.py migrate-vectors`, and the original embedding tables remain the untouched source of truth.
- **Structured extraction (`export` / `template`):** Generates a 16-column English Markdown skeleton with candidate citations and `Not stated in the paper` defaults.
- **Mechanical verification (`verify`):** Deterministically audits draft Markdown files before delivery and exits non-zero on violations.
- **Configurable ranking (`ranking.py` / `pra.py rank`):** Scores all papers in a database against any user-defined JSON profile with evidence citations, access-level caps, and conflict tracking.
- **Figure and table extraction (`figures.py` / `pra.py figures`):** Extracts figures and renders table regions directly from source PDFs with a `manifest.json` provenance record.

## Fail-Closed Contract (Not a Zero-Hallucination Guarantee)

An absolute mathematical zero-hallucination guarantee for an LLM is impossible. This repository instead enforces a **fail-closed** contract: every factual claim and numeric value must either be mechanically traceable to a stored source chunk and page range, or be explicitly refused as `Not stated in the paper`.

- **Stage 1 (Mechanical — `pra.py verify`):** Detects uncited claims, nonexistent chunk IDs, out-of-range page references, invented or altered numbers, intra-chunk train/validation/test split swaps, metric label swaps (`MAE`/`RMSE`/`MSE`/`R2`/`MAPE`/`max error`), explicit unit mismatches (`C`/`K`/`F`/`%`), and numbers sourced solely from recognizable prompt-injection spans.
- **Stage 2 (Semantic / Human-or-Agent Review):** Remains mandatory. Automated verification cannot catch every subtle paraphrase, synonym-level misinterpretation, negation inversion, or misattribution of a cited prior work as the paper's own result.

No paywall bypass, no credentials, and no external embedding APIs are used. Every delivered report should include verification output, recorded `access_level` (`full`, `abstract`, or `metadata`), DOI verification status, agent embedding provenance, and retrieval mode.

## Installation

### As an agent skill (one command)

With Node.js 18 or newer, install the skill straight from GitHub:

```bash
npx github:Artyomza312/paper-research-skill
```

This copies `SKILL.md` and the CLI files into `~/.agents/skills/paper-research-skill/`.
Re-running the command refreshes the installation in place. Other locations:

```bash
npx github:Artyomza312/paper-research-skill --target claude   # ~/.claude/skills/paper-research-skill
npx github:Artyomza312/paper-research-skill --target codex    # $CODEX_HOME/skills/paper-research-skill
npx github:Artyomza312/paper-research-skill --target gemini   # ~/.gemini/skills/paper-research-skill
npx github:Artyomza312/paper-research-skill --dir ./my-skills/paper-research-skill
npx github:Artyomza312/paper-research-skill --help
```

The installer only places the skill files. The skill CLI itself needs
Python 3.12+ with `pymupdf` and `numpy`; installing the optional `sqlite-vec`
package enables the real vector index (see below).

### From source (development)

Python 3.12 or newer is required. Create a virtual environment and install the package with optional test and benchmark dependencies:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[test,vector]"
```

Required runtime dependencies: `pymupdf`, `numpy`.  
Optional `vector` extra: `sqlite-vec` (recommended real vector index; without it, search falls back automatically to brute-force cosine). Optional `test` extra: `pytest`, `psutil` (for running the test suite and `adversarial/scale_bench.py`).

## Quick Start

```bash
# 1. Ingest a local PDF or text file (defaults to --embedder none; awaits agent embedding)
python pra.py ingest \
  --db papers.db \
  --source paper.pdf \
  --title "Exact Paper Title" \
  --doi "10.1234/example" \
  --access-level full \
  --doi-verified

# 2. Export stored chunks for agent-performed semantic embedding
python pra.py embed-export \
  --db papers.db \
  --paper "10.1234/example" \
  --out chunks.jsonl

# 3. After the agent reads every chunk and writes embedded.jsonl, validate and import atomically
python pra.py embed-import \
  --db papers.db \
  --paper "10.1234/example" \
  --file embedded.jsonl

# 4. List ingested papers and embedding coverage
python pra.py list --db papers.db

# 5. Search using agent concept vectors fused with BM25
python pra.py search \
  --db papers.db \
  --paper "10.1234/example" \
  --query "validation RMSE test error" \
  --mode agent \
  --top-k 5

# 6. Ask a grounded question (returns "Not stated in the paper" if unsupported)
python pra.py answer \
  --db papers.db \
  --paper "10.1234/example" \
  --question "What is the held-out test RMSE?"

# 7. Export the 16-column English Markdown extraction template (alias: template)
python pra.py export \
  --db papers.db \
  --paper "10.1234/example" \
  --out extraction.md

# 8. Mechanically verify the draft (exits 0 on PASS, 1 on FAIL)
python pra.py verify \
  --db papers.db \
  --paper "10.1234/example" \
  --draft extraction.md

# 9. Extract figures and table regions from the paper PDF
python pra.py figures \
  --paper "10.1234/example" \
  --db papers.db \
  --out figures/example/

# 10. Rank papers in the database against a JSON profile
python pra.py rank \
  --db papers.db \
  --profile examples/profiles/datacenter-cooling.json \
  --out-csv ranking-out.csv \
  --out-json ranking-out.json
```

## Agent Embedding Rule

- **Required embedder:** The reading agent itself must read every chunk during ingestion and produce per-chunk `summary`, `tags`, `entities`, and 60-dimension `concept_scores` in `[0, 1]` aligned to `cfd-datacenter-surrogate-v1`. Records are validated strictly (exact 1:1 chunk coverage, no missing/duplicate/unknown IDs, valid score range) and stored atomically in SQLite table `agent_embeddings` with provenance (`embedder`, `model`, `embedded_at`, `vocab_name`).
- **Deprecated optional fallback:** `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim dense vectors) remains in the codebase solely as an explicitly requested legacy fallback (`--embedder fastembed` / `--mode vector`). It is never the default and is never used silently by `search` or `hybrid` mode.
- **Lexical baseline:** `--embedder hashing` computes signed BLAKE2b feature hashes (512 dims) and is explicitly labelled `hashing-baseline` (not semantic).

### Concept Vocabulary (`cfd-datacenter-surrogate-v1`, 60 dimensions)

- **CFD Physics & Flow (12):** `airflow_velocity`, `temperature_field`, `heat_transfer`, `pressure_drop`, `turbulence_modeling`, `porous_media`, `buoyancy_stratification`, `recirculation_bypass`, `boundary_conditions`, `governing_equations`, `steady_transient`, `fluid_properties`
- **Data Center & Geometry (10):** `datacenter_room`, `rack_inlet_temperature`, `crac_crah_cooling`, `containment`, `server_component`, `fan_power_energy`, `cooling_hole_turbine`, `geometry_parametrization`, `thermal_management`, `digital_twin`
- **Numerical Simulation & Mesh (6):** `cfd_solver`, `mesh_grid`, `grid_independence`, `convergence_numerics`, `computational_cost`, `dimensionless_scaling`
- **Surrogate Modeling & ML (12):** `surrogate_model`, `gaussian_process_kriging`, `neural_network_ann`, `cnn_spatial_field`, `hybrid_physics_ml`, `pod_dimensionality_reduction`, `multi_fidelity`, `model_calibration`, `regression_other_ml`, `model_architecture_hyperparams`, `training_procedure`, `feature_input_output`
- **Sampling, UQ & Optimization (8):** `doe_fixed_sampling`, `adaptive_active_learning`, `dataset_size_split`, `optimization`, `sensitivity_analysis`, `uncertainty_quantification`, `out_of_distribution`, `control_operation`
- **Validation, Error & Experiment (6):** `experimental_validation`, `error_metrics`, `validation_comparison`, `error_analysis_bias`, `data_preprocessing`, `baseline_comparison`
- **Paper Context & Limitations (6):** `literature_review`, `problem_motivation`, `assumptions_simplifications`, `limitations_future_work`, `conclusions_findings`, `references_metadata`

## Ranking Profiles

`ranking.py` (`pra.py rank`) evaluates **all stored chunks** for every paper (not just abstracts), skips `References`/`Acknowledgments`/`Funding` boilerplate, strips lines matching `pra.INJECTION_LINE_RE`, prefers full-text body chunks over contradictory abstracts (logging every conflict), and attaches `[Cxxxx p.N]` citations and agent-embedding provenance to each subscore. It uses no external APIs and no local ML fallback models.

Key safeguards:

- **Access-level caps & uncertainty bands:** `abstract`-only papers are capped at `70.0` (`uncertainty="medium"`) and `metadata`-only papers at `45.0` (`uncertainty="high"`). Unstated fields are marked `Not stated in the paper` with conservative default scores.
- **Total run/sample counting:** Counts total executions (including `HF + LF` pairs, `train + test` splits, runs per level, factorial products, and spelled-out counts such as `"sixty CFD simulations"`) while ignoring percentage-reduction savings, mesh cell counts, and article IDs.
- **Domain-distance scaling:** Applies a configurable off-domain multiplier proportional to `weights.domain` so distant-domain papers do not outrank in-domain papers under default weights while still honoring custom user overrides.
- **Output mismatch and missing-method caps:** Penalizes mixed or mismatched output types relative to `output.preferred` (`scalar`, `vector`, `field`, or `any`) and caps the missing-method penalty for strong in-domain, low-budget, validated baselines.

### Examples

**Data center cooling** (`examples/profiles/datacenter-cooling.json`):

```bash
python pra.py rank \
  --db papers.db \
  --profile examples/profiles/datacenter-cooling.json \
  --out-csv ranking-out.csv \
  --out-json ranking-out.json
```

**Biology / gene expression** (`examples/profiles/biology-gene-expression.json`):

```bash
python pra.py rank \
  --db bio_papers.db \
  --profile examples/profiles/biology-gene-expression.json \
  --out-csv bio_ranking.csv \
  --out-json bio_ranking.json
```

**CLI weight overrides** (without editing the profile JSON):

```bash
python pra.py rank \
  --db papers.db \
  --profile examples/profiles/datacenter-cooling.json \
  --weight domain=10 \
  --weight method=60 \
  --top-k 10
```

## Figure Extraction

`figures.py` (`pra.py figures`) extracts figures and renders tables directly from the source PDF without generating or synthesizing images:

- **Source & caching:** Reuses `pra.py` public URL safety checks (50 MB cap, 30 s timeout, private/loopback IP blocking) and caches PDFs at `<db_dir>/pdfs/<paper_id>.pdf` (override with `--pdf-dir`).
- **One image per captioned figure:** Renders column-aware 300 DPI regions (`source: "rendered_region"`, `rendered_region: true`) for vector and composite multi-image figures, excluding caption text, body prose above, and repeated headers. Keeps a native embedded PNG only when a single kept image matches the caption, spans at least 60% of column width, and shares the region with no other kept image.
- **Caption trimming & table rendering:** Trims captions using line/font metadata before following body prose (with a character/sentence-boundary guard) and renders each `Table N` region as `table-<n>-p<page>.png` at 300 DPI via PyMuPDF `find_tables()` with a text-cluster fallback (`confidence`: `high`/`low`).
- **Junk filtering & provenance:** Filters images smaller than `150x150 px`, tiny rendered areas, identical images repeated across pages, banner/header strips (aspect ratio > 4), sub-images of captioned figures, and unmatched images on captioned pages. Every kept figure, embedded alternative, fallback flag, table, and rejection reason is recorded in `manifest.json`.

## Limitations

- **No zero-hallucination guarantee:** Stage 1 `verify` is deterministic and fail-closed, not a semantic theorem prover. Subtle paraphrases, negation flips, or misattributed prior-work citations require Stage 2 human/agent review.
- **Label-swap and unit heuristics:** `verify` detects clear intra-chunk split swaps (`train` vs `test`/`validation`), metric label swaps, and explicit unit mismatches (`C`/`K`/`F`/`%`), but cannot parse arbitrary multi-sentence tables or implicit unit conversions.
- **Prompt-injection guard:** Recognizable injection lines matching `INJECTION_LINE_RE` are filtered and flagged, but novel or paraphrased adversarial instructions still require treating all paper text strictly as untrusted data.
- **Lexical retrieval overlap threshold:** `answer_question()` requires `overlap >= 0.6` on content tokens to suppress disclaimer false positives; synonym-heavy queries without agent embeddings may conservatively return `Not stated in the paper`.
- **Vector index is optional:** With `sqlite-vec` installed and indexes migrated (`pra.py migrate-vectors`), vector search uses `vec0` KNN; without it, search falls back to brute-force cosine, which is slower at large scale. BM25 lexical fusion still scans chunks in memory rather than using an SQLite FTS5 inverted index, and the vector index increases database size.
- **Fixed concept vocabulary:** The 60-dimension concept taxonomy captures broad domain topics transparently but cannot distinguish rare proper nouns or narrow sub-topics outside the vocabulary; BM25 fusion compensates for exact terms and numbers.
- **No OCR & encrypted PDFs:** Scanned/image-only PDFs are not OCR-processed, and encrypted PDFs are refused cleanly.
- **Attestation boundaries:** `access_level="abstract"` relies on ingest hygiene (ingesting only the abstract), and `--doi-verified` is an explicit attestation flag that should only be set after independent verification against Crossref, OpenAlex, or the publisher.

## Tests & Scale Benchmark

All tests use synthetic fixtures with known ground truth and require no network access, external APIs, or local ML embedding models.

```bash
# Run the full test suite
pytest -q

# Run by suite
pytest tests/ -v
pytest adversarial/test_adversarial.py -v
pytest adversarial/test_adversarial_phase2.py -v
pytest adversarial/test_ranking.py -v

# Reproducible synthetic scale benchmark (bm25-only, no local ML model)
python adversarial/scale_bench.py --papers 1000 --queries 25

# Vector index benchmark (50,000 synthetic chunks: sqlite-vec vec0 vs brute-force cosine)
python benchmarks/vector_bench.py --chunks 50000 --queries 20 --bf-queries 5 --top-k 10 --out benchmarks/vector_bench_results.json
```

Measured on 50,000 synthetic chunks (`benchmarks/vector_bench_results.json`, `recall@10 = 1.0`): 60-dim `sqlite-vec` KNN averaged 20.74 ms vs 1,967.59 ms brute-force cosine (94.87x mean speedup); 384-dim averaged 61.93 ms vs 3,950.47 ms (63.79x).

## Multi-tool suite (v0.3.0)

One install provides three cooperating agent skills; see [`skills/ROUTING.md`](skills/ROUTING.md) for routing:

- **paper-research** (`skills/paper-research/SKILL.md`) — store, embed, search, extract, rank, and verify papers.
- **paper-visuals** (`skills/paper-visuals/SKILL.md`, `visuals.py`) — exact HTML/SVG charts and native tables from verified evidence; Nano Banana only for non-numeric illustration, transparent cutouts, and maps. Inspired by `research-visuals` in [google-gemini/demolab](https://github.com/google-gemini/demolab) (Apache-2.0); no text or code copied verbatim, see `NOTICE`.
- **paper-slides** (`skills/paper-slides/SKILL.md`, `slides.py`) — fail-closed HTML slide decks from stored papers; every numeric claim must carry a source.

### Showcase benchmark

[`examples/showcase/index.html`](examples/showcase/index.html) is a 12-slide deck built by this tool from [`examples/showcase/data.json`](examples/showcase/data.json): the low-data CFD surrogate idea and five papers (Chen 2023, Manaserh 2022, Tang 2025, Wang 2023, Dogan 2022) with the Jin 2023 contrast, verified values only, inline SVG charts, and all six DOIs.

## Roadmap

- **Phase 1 — Storage & Easy Access (completing now, v0.2.0):** Store papers locally in SQLite with chunk/page provenance, agent-performed concept embeddings, figure extraction, generic ranking, and an optional real `sqlite-vec` (`vec0`) vector database index with automatic brute-force cosine fallback and idempotent migration.
- **Phase 2 — Validation Using Stored Papers:** Cross-paper and claim-level validation grounded in the stored corpus and provenance.
- **Phase 3 — Memory:** Learn from researcher habits and preferences, building persistent memory and reusable skills over time.
- **Phase 4 — Writing Assistance:** Evolve into an all-in-one local research and paper-writing tool grounded in verified citations.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for details.
