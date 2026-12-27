# Paper Research Assistant (`paper-research-skill`)

### Give your agent a researcher's soul.

Most paper tools are search boxes. This skill turns your coding agent into a
**research assistant**: it walks into your project, looks around, understands
your topic and what is missing, and proactively proposes the next step in
plain language — find papers, download and verify them, rank them against
your profile, extract numbers you can defend, and build slides where every
claim traces back to an exact page.

![The research-assistant soul in a real live test](examples/readme/soul.png)

> **Live test, topic only:** given nothing but a broad research topic, the
> agent ran a multi-angle open-access search, found **216 strictly relevant
> papers**, downloaded, verified and stored **78 full texts (1,776 pages)**,
> and honestly reported the rest: 43 abstract-only, 59 paywalled, 34 failed
> downloads, 2 quarantined fakes. No hallucinated counts — every number
> reconciles.

## The Soul: How It Greets You

When the skill activates in a project directory, the agent does not dump
commands. It:

1. **Inspects your project read-only** — topic, existing papers, database,
   visible gaps, likely goals.
2. **Proposes tailored next actions in plain language** — search & download,
   store & organize, rank, extract verified evidence, or present.
3. **Asks one clear question**, then routes itself to the right sub-skill.

And when you ask for thorough coverage, it switches to **broad coverage
(adversarial) mode**: many query angles, short arXiv queries, strict
relevance screening, verified downloads, reconciled counts, and a
self-audit of its own weak spots.

## Workflow

![Workflow from topic to verified evidence](examples/readme/workflow.png)

## Slides Built From Verified Evidence

Every numeric claim in a deck carries its source, or the build fails closed.

![Showcase slide deck](examples/readme/slides.gif)

## Install

```bash
npx github:Artyomza312/paper-research-skill
```

Five skills install together: `paper-search`, `paper-research`,
`research-visualize`, `paper-visuals`, `paper-slides` — plus vendored tools
under `vendor/`. Works with Antigravity, Claude Code, Codex, Gemini and any
agent that reads `SKILL.md` skills. English-first; Persian papers are
supported too.

---

## Multi-Tool Suite & Routing

| Tool | Skill File | Implementation / Delegate | Responsibility |
| --- | --- | --- | --- |
| **`paper-search`** | [`skills/paper-search/SKILL.md`](skills/paper-search/SKILL.md) | `search_bridge.py` | OA-first multi-source search, DOI resolution, deduplication, conflict flagging, resumable download queue, fail-closed PDF verification, manifests, and gated handoff to `pra.py`. |
| **`paper-research`** | [`skills/paper-research/SKILL.md`](skills/paper-research/SKILL.md) | `pra.py`, `ranking.py`, `figures.py` | Ingest, agent-embed, store, search, rank, extract PDF figures, and mechanically verify papers in SQLite. |
| **`research-visualize`** | [`skills/research-visualize/SKILL.md`](skills/research-visualize/SKILL.md) | Delegates to [`vendor/demolab/skills/research-visuals/SKILL.md`](vendor/demolab/skills/research-visuals/SKILL.md) | Read stored/verified papers from `paper-research` and delegate subtractive visual/slide design directly to Google Gemini's vendored `research-visuals` skill (exact HTML/SVG, native tables, Nano Banana only for non-numeric cutouts/illustrations/maps). |
| **`paper-visuals`** | [`skills/paper-visuals/SKILL.md`](skills/paper-visuals/SKILL.md) | `visuals.py` | Turn verified evidence into exact standalone HTML/SVG charts and native HTML/Markdown tables programmatically. |
| **`paper-slides`** | [`skills/paper-slides/SKILL.md`](skills/paper-slides/SKILL.md) | `slides.py` | Build self-contained HTML slide decks (keyboard navigation, slide counter, print CSS, inline SVG) from JSON specs where every numeric claim carries a `source` (fail-closed on missing `source`). |

## Phase 2: Search, Download & Bridge (`v0.5.0`)

### Assistant Soul (How It Greets You)

When activated in a project directory, [`SKILL.md`](SKILL.md) acts as a calm, plain-language research assistant:

1. **Inspects your project read-only** — topic, existing papers/PDFs/SQLite DB, visible gaps, and likely goals.
2. **Proactively offers tailored next actions in plain language** — find & download open-access papers, store/organize locally, rank against a profile, extract verified numbers/figures, or build clean visuals/slides. No tool internals dumped up front.
3. **Asks one clear question to start**, then routes to the right sub-skill via [`skills/ROUTING.md`](skills/ROUTING.md).

### OA-First Search, Download & Bridge (`search_bridge.py`)

- **Default OA-first sources:** `openalex`, `semantic_scholar`, `crossref`, `arxiv`. Fallback-only: `unpaywall` (needs `UNPAYWALL_EMAIL`) and `core` (optional, needs `CORE_API_KEY`).
- **Local env only for keys/email:** `OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`, `CORE_API_KEY`, `UNPAYWALL_EMAIL`, `CROSSREF_MAILTO` — automatically redacted from URLs, errors, SQLite rows, and manifests.
- **Deterministic dedup & conflict flags:** merges exact IDs only (DOI -> bare arXiv ID -> Semantic Scholar ID -> OpenAlex ID), never auto-merges on title/year/author similarity, and keeps/flags metadata conflicts (`title`, `year`, `doi`, `venue`).
- **Resumable SQLite queue & fail-closed PDF verification:** rate-limited, retries with backoff/`Retry-After`, atomic `.part` -> rename staging, checks `%PDF-` magic, HTML/login/CAPTCHA gates, PyMuPDF open, title/DOI match, and SHA-256 deduplication. Only `verified` papers are handed to `pra.py` with `access_level="full"`; `abstract_only`, `metadata_only`, and `paywalled_no_oa` stay strictly labelled and blocked from full-text claims.
- **Optional Sci-Hub & Google Scholar (OFF by default):** Sci-Hub is an unofficial third-party site that serves paywalled papers without publisher authorization (carrying legal/copyright risks, and its vendored `sci_hub.py` disables TLS verification with `verify=False`). Both Sci-Hub and Google Scholar are isolated into `optional-scihub/` and `optional-scholar/` folders, never imported or invoked unless the user explicitly sets `PAPER_SEARCH_ENABLE_SCIHUB=1` / `PAPER_SEARCH_ENABLE_SCHOLAR=1` (or `PAPER_SEARCH_MCP_ENABLE_*=1` for direct vendor use). Deleting those folders breaks nothing.

### Vendored Tools Summary

All third-party code stays strictly separate inside `vendor/` (full audit, commits, and local isolation details in [`vendor/README.md`](vendor/README.md)):

| Directory | Upstream | License | Role in Suite |
| --- | --- | --- | --- |
| `vendor/demolab/` | `google-gemini/demolab` | Apache-2.0 | Unmodified visual skill library; `research-visualize` delegates to `research-visuals`. |
| `vendor/paper-lookup/` | `K-Dense-AI/scientific-agent-skills` (`skills/paper-lookup/`) | MIT | `search_bridge.py` drives pure-stdlib `arxiv_atom.py` and `openalex_abstract.py` via subprocess JSON exchange (with built-in fallbacks). |
| `vendor/paper-search-mcp/` | `openags/paper-search-mcp` | MIT | Reference vendored repo (Sci-Hub & Google Scholar isolated and off by default); not imported on normal paths. |
| `vendor/arxiv-mcp-server/` | `blazickjp/arxiv-mcp-server` | Apache-2.0 | Unmodified reference vendored repo; not imported on normal paths. |
| `vendor/paperdl/` | `CharlesPikachu/paperdl` | Apache-2.0 | Reference vendored repo (empty Sci-Hub stub isolated); not imported on normal paths. |

### One-Command Installer & `paper-search` Usage

```bash
# Install all 5 skills, search_bridge.py, pra.py, and vendor/ (reinstall-safe)
npx paper-research-skill --target agents
# Or from a local checkout:
node bin/install.js --dir ~/.agents/skills/paper-research-skill

# Search OA-first sources for a topic (or use --doi "10.1234/example")
.venv/bin/python search_bridge.py search \
  --query "low-data CFD surrogate data center cooling" \
  --limit 10 --db papers.db --out candidates.json

# Download, verify, and hand off verified full-text PDFs to pra.py
.venv/bin/python search_bridge.py download \
  --db papers.db --staging-dir staging/ \
  --candidates-json candidates.json --manifest manifest.json

# Check queue status and export provenance manifest
.venv/bin/python search_bridge.py status --db papers.db
.venv/bin/python search_bridge.py manifest --db papers.db --out manifest.json
```

### Showcase Benchmark

- **Low-data CFD surrogate deck:** [`examples/showcase/index.html`](examples/showcase/index.html) (built from [`examples/showcase/data.json`](examples/showcase/data.json) via [`examples/showcase/build_deck.py`](examples/showcase/build_deck.py) following [`vendor/demolab/skills/research-visuals/SKILL.md`](vendor/demolab/skills/research-visuals/SKILL.md)). Uses a pure `#FFFFFF` subtractive canvas (replacing the earlier dark neon deck), compares Chen 2023, Manaserh 2022, Tang 2025, Wang 2023, Dogan 2022, and contrast Jin 2023 with verified values only, aligned linear run-budget SVG bars, a log-scale runs-vs-error SVG scatter plot, a native HTML comparison table, and all six DOIs. Rendered slide screenshots and contact sheet live in `examples/showcase/screenshots/`.

```bash
# Rebuild the subtractive showcase deck following vendor/demolab research-visuals
.venv/bin/python examples/showcase/build_deck.py \
  --illustration examples/showcase/assets/rack-airflow-cutaway.png \
  --out examples/showcase/index.html

# Generate a standalone SVG bar chart from verified JSON data
.venv/bin/python visuals.py --input bars.json --out chart.svg --title "Comparison" --theme light

# Build a fail-closed HTML deck directly from a JSON spec via slides.py
.venv/bin/python slides.py --spec examples/showcase/data.json --out /tmp/spec-deck.html
```

---

## `paper-research` CLI (`pra.py`)

A local, provenance-tracked academic paper research CLI (`pra.py`). On paper arrival, **the agent itself reads and embeds every chunk** into a local SQLite vector store (`agent_embeddings`) with full provenance, and only then serves search, grounded answers, 16-column English Markdown extraction templates, and mechanical anti-hallucination verification.

> **Fail-Closed Design (NOT a Zero-Hallucination Guarantee):** An absolute mathematical zero-hallucination guarantee for an LLM is impossible. This tool instead enforces a **fail-closed** contract: every numeric claim and factual sentence must either be mechanically traceable to a stored source chunk and page range, or be explicitly refused as `Not stated in the paper`. Stage 1 mechanical verification (`pra.py verify`) catches uncited claims, nonexistent chunk IDs, page mismatches, invented numbers, intra-chunk split/metric label swaps, unit mismatches (`C`/`K`/`F`/`%`), and numbers sourced solely from prompt-injection spans — it cannot catch every subtle semantic distortion or synonym-level misinterpretation, so Stage 2 human/agent review remains mandatory. No paywall bypass, no credentials, no external embedding APIs. Every report should include verification output, access level, DOI verification status, agent embedding provenance, and retrieval mode.

## Owner Embedding Rule (Honest Status)

- **Active embedder (mandatory):** **Antigravity agent** (currently **Gemini Helium medium**) producing per-chunk `summary`, `tags`, `entities`, and 60-dimension concept scores aligned to `cfd-datacenter-surrogate-v1` (scores in `[0, 1]`), stored with provenance (`embedder`, `model`, `embedded_at`, `vocab_name`) in SQLite table `agent_embeddings`.
- **Deprecated optional fallback (NOT approved as final):** `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim dense vectors) remains in the codebase solely as a deprecated, explicitly requested fallback (`--embedder fastembed` / `--mode vector`). It is **no longer the default** and is **never silently used** by `search` or `hybrid` mode.
- **Last-resort lexical baseline:** `--embedder hashing` uses signed BLAKE2b feature hashing (512 dims) and is explicitly labelled `hashing-baseline` (NOT semantic).

### Concept Vocabulary (`cfd-datacenter-surrogate-v1`, 60 dimensions)

- **CFD Physics & Flow (12):** `airflow_velocity`, `temperature_field`, `heat_transfer`, `pressure_drop`, `turbulence_modeling`, `porous_media`, `buoyancy_stratification`, `recirculation_bypass`, `boundary_conditions`, `governing_equations`, `steady_transient`, `fluid_properties`
- **Data Center & Geometry (10):** `datacenter_room`, `rack_inlet_temperature`, `crac_crah_cooling`, `containment`, `server_component`, `fan_power_energy`, `cooling_hole_turbine`, `geometry_parametrization`, `thermal_management`, `digital_twin`
- **Numerical Simulation & Mesh (6):** `cfd_solver`, `mesh_grid`, `grid_independence`, `convergence_numerics`, `computational_cost`, `dimensionless_scaling`
- **Surrogate Modeling & ML (12):** `surrogate_model`, `gaussian_process_kriging`, `neural_network_ann`, `cnn_spatial_field`, `hybrid_physics_ml`, `pod_dimensionality_reduction`, `multi_fidelity`, `model_calibration`, `regression_other_ml`, `model_architecture_hyperparams`, `training_procedure`, `feature_input_output`
- **Sampling, UQ & Optimization (8):** `doe_fixed_sampling`, `adaptive_active_learning`, `dataset_size_split`, `optimization`, `sensitivity_analysis`, `uncertainty_quantification`, `out_of_distribution`, `control_operation`
- **Validation, Error & Experiment (6):** `experimental_validation`, `error_metrics`, `validation_comparison`, `error_analysis_bias`, `data_preprocessing`, `baseline_comparison`
- **Paper Context & Limitations (6):** `literature_review`, `problem_motivation`, `assumptions_simplifications`, `limitations_future_work`, `conclusions_findings`, `references_metadata`

## Installation

Python 3.12+ is recommended. Create a local virtual environment and install dependencies from official PyPI:

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install pypdf pymupdf numpy pytest
# Optional real vector index (recommended; automatic brute-force cosine fallback if omitted):
.venv/bin/pip install sqlite-vec
# Optional deprecated fallback only: fastembed
```

## Quick Start & Usage

```bash
# 1. Ingest a local PDF or text file (default --embedder none; awaits agent embedding)
.venv/bin/python pra.py ingest \
  --db papers.db \
  --source paper.pdf \
  --title "Exact Paper Title" \
  --doi "10.1234/example" \
  --access-level full \
  --doi-verified

# 2. Export chunks for agent-performed semantic embedding
.venv/bin/python pra.py embed-export \
  --db papers.db \
  --paper "10.1234/example" \
  --out chunks.jsonl

# 3. (Agent reads every chunk and writes embedded.jsonl with summary, tags, entities,
#     concept_scores, embedder="antigravity-agent", model="gemini-helium-medium")
#     Validate and import atomically into SQLite:
.venv/bin/python pra.py embed-import \
  --db papers.db \
  --paper "10.1234/example" \
  --file embedded.jsonl

# 4. List ingested papers (shows agent embedding coverage)
.venv/bin/python pra.py list --db papers.db

# 5. Search in agent mode (BM25 + cosine over agent concept vectors)
.venv/bin/python pra.py search \
  --db papers.db \
  --paper "10.1234/example" \
  --query "validation RMSE test error" \
  --mode agent \
  --top-k 5

# 6. Export the 16-column English Markdown extraction template (alias: template)
.venv/bin/python pra.py export \
  --db papers.db \
  --paper "10.1234/example" \
  --out extraction.md

# 7. Mechanically verify a draft Markdown file (exits nonzero on violations)
.venv/bin/python pra.py verify \
  --db papers.db \
  --paper "10.1234/example" \
  --draft extraction.md

# 8. Extract figures & table captions from the paper PDF (mandatory before readable Doc output)
#    Figures are extracted ONLY from the paper PDF (never generated); manifest.json is provenance.
.venv/bin/python pra.py figures \
  --paper "10.1234/example" \
  --db papers.db \
  --out figures/example/

# 9. Rank papers against ANY configurable target profile JSON (domain-agnostic)
.venv/bin/python pra.py rank \
  --db papers.db \
  --profile ranking/profiles/abby-datacenter.json \
  --out-csv ranking/out.csv \
  --out-json ranking/out.json

# 10. (Optional) Build/sync sqlite-vec vec0 vector indexes for an existing DB
#     Idempotent and safe to re-run; original embedding tables stay untouched as source of truth.
.venv/bin/python pra.py migrate-vectors --db papers.db
```

## Generic Paper Ranking (`ranking.py` / `pra.py rank`)

`ranking.py` turns paper ranking into a reusable, domain-agnostic CLI capability powered by user-defined JSON profiles. It reads **all stored chunks** for every paper (not just the abstract), excludes `References`/`Acknowledgments`/`Funding` boilerplate, prefers full-text body chunks over abstract claims whenever they contradict (logging every conflict), strips lines matching `pra.INJECTION_LINE_RE`, and attaches `[Cxxxx p.N]` citations and agent-embedding provenance to every result. It uses **no external APIs and no local ML fallback models**.

### Key Safeguards & Rubric Fixes

- **Access-level caps & uncertainty flags:** `abstract`-only papers are capped at `70.0` (`uncertainty="medium"`) and `metadata`-only papers at `45.0` (`uncertainty="high"`). Unstated fields are marked `Not stated in the paper` with conservative scores rather than guessed.
- **Total actual run/sample budget:** Counts total executions (including `HF + LF` pairs, `train + test` splits, `N runs per level`, factorial products, and number-word counts such as `"sixty CFD simulations"`) while ignoring `% reduction` savings, mesh cell counts, and journal article IDs.
- **Domain-distance scaling:** Applies a configurable off-domain multiplier proportional to `weights.domain` so distant-domain papers with strong methods do not outrank in-domain papers (while allowing custom user weights to override cleanly).
- **Output mismatch caps:** Penalizes mixed or mismatched outputs relative to `output.preferred` (`scalar`, `vector`, `field`, or `any`).
- **Missing-method penalty cap:** In-domain, low-budget, validated papers without a preferred ML method (e.g., physics/experimental baselines) have their method penalty capped (`method_penalty_cap`) so they are not buried below distant-domain papers.

### Profile Examples

- **Data center cooling (`ranking/profiles/abby-datacenter.json`):**

```bash
.venv/bin/python pra.py rank \
  --db pilot/pilot.db \
  --profile ranking/profiles/abby-datacenter.json \
  --out-csv ranking/ranking-60-v2.csv \
  --out-json ranking/ranking-60-v2.json
```

- **Biology / gene expression (`ranking/profiles/biology-gene-expression.json`):**

```bash
.venv/bin/python pra.py rank \
  --db bio_papers.db \
  --profile ranking/profiles/biology-gene-expression.json \
  --out-csv bio_ranking.csv \
  --out-json bio_ranking.json
```

- **Custom weight override (without editing the JSON):**

```bash
.venv/bin/python pra.py rank \
  --db papers.db \
  --profile ranking/profiles/abby-datacenter.json \
  --weight domain=10 --weight method=60 \
  --top-k 10
```

## Figure Extraction (`figures.py`)

Before assembling readable per-paper output (such as a Google Doc), run `pra.py figures` to extract figures directly from the paper PDF:

- **Source & caching:** Reuses `pra.py` public URL safety checks (50 MB cap, 30 s timeout, SSRF blocking) and caches PDFs at `<db_dir>/pdfs/<paper_id>.pdf` (e.g. `pilot/pdfs/<paper_id>.pdf`).
- **One image per captioned figure:** Renders column-aware 300 DPI regions (`source: "rendered_region"`, `rendered_region: true`) for vector and composite multi-image figures, excluding caption text, body prose above, and repeated page headers. Keeps a native embedded PNG only when exactly one kept image matches the caption, spans ≥60% of column width, and shares the region with no other kept image. Logs `embedded_alternatives` and `region_fallback` in `manifest.json`.
- **Caption trimming & table rendering:** Uses line/font metadata to trim captions cleanly before following body prose (plus a 400-char sentence-boundary guard). Also renders each `Table N` region as `table-<n>-p<page>.png` at 300 DPI via PyMuPDF `find_tables()` with a text-cluster fallback (`confidence`: `high`/`low`).
- **Junk filtering:** Filters images `<150×150 px`, tiny rendered areas, identical images repeated across pages (logos/headers), banner/header strips (aspect >4), sub-images of captioned figures, and unmatched images (unless the page has no caption and the image is large); all rejections are logged in `manifest.json` with reasons.

## Limitations (Honest Summary)

- **No zero-hallucination guarantee:** Stage 1 `verify` is deterministic and fail-closed, not a semantic theorem prover. Subtle paraphrases, negation inversion in free-form prose, or citing a paper's own prior-work citation as its own result require Stage 2 human/agent review.
- **Intra-chunk label-swap & unit heuristics:** `verify` catches clear conflicting split labels (`train` vs `test`/`validation`), metric labels (`MAE`/`RMSE`/`MSE`/`R2`/`MAPE`/`max error`), and explicit unit mismatches (`C`/`K`/`F`/`%`) inside the same chunk, but cannot parse arbitrary multi-sentence tables or implicit unit conversions.
- **Prompt-injection guard:** `verify` rejects numbers appearing *only* inside lines/sentences matching recognizable prompt-injection patterns (`INJECTION_LINE_RE`), and `answer` sets `injection_detected: true`. Novel or paraphrased adversarial instructions still require treating all paper text strictly as untrusted data.
- **Lexical retrieval & overlap threshold:** `answer_question()` requires `overlap >= 0.6` on content tokens to prevent disclaimer false positives. Synonym-heavy queries without agent embeddings may conservatively return `Not stated in the paper`.
- **Vector index (`sqlite-vec`) & automatic fallback:** When the optional `sqlite-vec` extension is installed and indexes are up to date (via `embed-import` or `pra.py migrate-vectors`), vector search uses `vec0` virtual tables (`agent_vec_index` for 60-dim agent concept vectors and `vec_embeddings_<dim>` for legacy dense/hashing vectors) with cosine distance and `paper_id` stored as a metadata column (avoiding per-paper `PARTITION KEY` chunk bloat). Original `agent_embeddings` and `embeddings` tables remain the untouched source of truth. When `sqlite-vec` is unavailable or an index is stale/unmigrated, `search` automatically and safely falls back to in-Python brute-force cosine similarity (`vector_backend="brute-force-cosine"`).
  - *Measured 50k-chunk benchmark (`benchmarks/vector_bench_results.json`, `recall@10 = 1.0`):*
    - **60-dim (`agent_vec_index`):** `sqlite-vec` KNN averaged **20.74 ms** (median **20.65 ms**) vs brute-force cosine **1,967.59 ms** (median **1,909.39 ms**) — **94.87× mean / 92.46× median speedup** (**89.31× mean / 87.03× median** with chunk hydration). Migration: **2.05 s**; DB size: **25.80 MB → 54.71 MB**.
    - **384-dim (`vec_embeddings_384`):** `sqlite-vec` KNN averaged **61.93 ms** (median **61.28 ms**) vs brute-force cosine **3,950.47 ms** (median **3,883.77 ms**) — **63.79× mean / 63.38× median speedup** (**63.99× mean / 62.70× median** with chunk hydration). Migration: **3.78 s**; DB size: **104.12 MB → 256.39 MB**.
- **Linear BM25 scan:** Keyword/BM25 scoring still performs an in-Python scan over stored chunks (no SQLite FTS5 inverted index yet). At 1,000 papers (1,000 chunks, bm25-only), global search averaged ~422 ms; per-paper `answer` averaged ~6.7 ms.
- **Note on `agent` / `hybrid` fusion:** In `mode="agent"` and `mode="hybrid"`, `sqlite-vec` accelerates vector scoring while BM25 lexical fusion still loads chunks for exact term/number scoring. In `mode="vector"`, `sqlite-vec` performs DB-side KNN and hydrates only the top-`k` chunks.
- **Fixed 60-dim concept taxonomy:** Agent concept vectors capture domain topics transparently, but cannot distinguish rare proper nouns or sub-topic synonyms outside the 60 concepts; BM25 lexical fusion mitigates this for exact terms and numbers.
- **Ingest cost:** Because the agent reads every chunk during ingest, embedding a 60–100 chunk paper takes more agent turns than running a tiny local ONNX model.
- **Other limits:** No OCR for scanned/image-only PDFs; encrypted PDFs are refused cleanly; heuristic section heading detection; `access_level="abstract"` depends on ingest hygiene (only ingesting the abstract); `--doi-verified` is an attestation flag.

## Roadmap

- **Phase 1 — Storage & Easy Access (completed in v0.2.0):** Store papers locally in SQLite with chunk/page provenance, agent-performed concept embeddings, figure extraction, generic ranking, and an optional real `sqlite-vec` (`vec0`) vector database index with automatic brute-force cosine fallback and idempotent migration.
- **v0.3.0 — Multi-Tool Suite (`paper-research`, `paper-visuals`, `paper-slides`):** Modular routing, offline-first SVG chart generation (`visuals.py`), fail-closed self-contained HTML presentations (`slides.py`), and the low-data CFD showcase benchmark (`examples/showcase/`).
- **Phase 2 — OA-First Search, Download & Bridge (completed in v0.5.0):** Vendored scholarly discovery tools (`vendor/paper-search-mcp/`, `vendor/arxiv-mcp-server/`, `vendor/paper-lookup/`, `vendor/paperdl/`) with optional Sci-Hub/Scholar isolation, stdlib-first `search_bridge.py` (OA-first search, deduplication, resumable queue, fail-closed PDF verification, manifests), `skills/paper-search/SKILL.md`, and research-assistant soul entry point.
- **Phase 3 — Memory & Cross-Paper Validation:** Cross-paper claim validation grounded in the stored corpus, plus persistent memory and reusable skills learned from researcher workflows.
- **Phase 4 — Writing Assistance:** Evolve into an all-in-one local research and paper-writing tool grounded in verified citations.

## Running Tests & Benchmark

All tests use synthetic fixtures with known ground truth and require no network access or external API keys.

```bash
# Run full suite (unit + vector index + figure extraction + phase 1 & phase 2 adversarial tests)
.venv/bin/python -m pytest -v

# By tier / file
.venv/bin/python -m pytest tests/ -v
.venv/bin/python -m pytest tests/test_vector_index.py -v
.venv/bin/python -m pytest adversarial/test_adversarial.py -v
.venv/bin/python -m pytest adversarial/test_adversarial_phase2.py -v
.venv/bin/python -m pytest adversarial/test_ranking.py -v

# Vector index benchmark (50,000 synthetic chunks: sqlite-vec vec0 vs brute-force cosine)
.venv/bin/python benchmarks/vector_bench.py --chunks 50000 --queries 20 --bf-queries 5 --top-k 10 --out benchmarks/vector_bench_results.json

# Reproducible scale benchmark (synthetic papers, bm25-only, no local ML model)
.venv/bin/python adversarial/scale_bench.py --papers 1000 --queries 25
```

### Dependencies

- **Required:** Python 3.12+, `pymupdf` (or `pypdf`), `numpy` (optional for vector packing, installed by default)
- **Optional (recommended) vector index:** `sqlite-vec` (`pip install sqlite-vec`) — enables `vec0` cosine vector index; core runs seamlessly without it via automatic brute-force cosine fallback
- **Testing & benchmark only:** `pytest`, `psutil`
- **Deprecated optional fallback (NOT approved as default):** `fastembed`

No hidden services, cloud keys, or license is selected yet in this repository (see `adversarial/REPORT2.md` for open-source license options).

## Attribution & Vendored Skills

- **Vendored third-party components (`vendor/`):** `vendor/demolab/` (`google-gemini/demolab`, Apache-2.0), `vendor/paper-lookup/` (`K-Dense-AI/scientific-agent-skills` `skills/paper-lookup/`, MIT), `vendor/paper-search-mcp/` (`openags/paper-search-mcp`, MIT), `vendor/arxiv-mcp-server/` (`blazickjp/arxiv-mcp-server`, Apache-2.0), and `vendor/paperdl/` (`CharlesPikachu/paperdl`, Apache-2.0). Kept strictly separate from our own code; see [`vendor/README.md`](vendor/README.md) and [`NOTICE`](NOTICE) for exact commits, licenses, audit notes, and local isolation changes.
- **`research-visualize` (`skills/research-visualize/SKILL.md`):** Delegates visual and slide design directly to `vendor/demolab/skills/research-visuals/SKILL.md` (Google Gemini, Apache-2.0).
- **`paper-visuals` (`skills/paper-visuals/SKILL.md` and `visuals.py`):** Inspired by `research-visuals` in `google-gemini/demolab` (Apache-2.0). Original implementation; no text or code copied verbatim. See [`NOTICE`](NOTICE) for full details.
