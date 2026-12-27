---
name: paper-slides
description: Build self-contained HTML slide decks with keyboard navigation, slide counter, print CSS, and inline SVG charts from JSON specs where every numeric claim carries a mandatory source field (fail-closed) via slides.py.
---

# `paper-slides` Tool Skill

## Routing

- **When to use:** When assembling a polished presentation, literature review deck, or benchmark showcase from stored and verified papers.
- **Inputs:**
  - A JSON deck specification containing deck metadata (`title`, `subtitle`, `theme`, `footer`) and an ordered list of `slides`.
  - Every numeric claim object (`claims[]`, `metrics[]`, `chart.data[]`, `series[].points[]`, `rows[]` numeric cells) **must** include a non-empty `source` string (e.g., citation, DOI, or `[Cxxxx p.N]`).
- **Outputs:**
  - A single self-contained HTML file (`index.html`) with:
    - Embedded CSS (clean light or dark theme, large readable type, responsive layout, `@media print` pagination).
    - Inline JavaScript for keyboard navigation (`ArrowLeft`/`ArrowRight`, `Space`, `Home`/`End`), button controls, and a live slide counter (`1 / N`).
    - Inline SVG charts generated directly by `visuals.py`.
    - Source footers on numeric slides and a structured sources/DOIs slide.
    - Zero external URLs, remote fonts, or CDN dependencies.
- **Handoff to other tools:**
  - Collect verified numbers, paper summaries, and DOIs from [`paper-research`](../paper-research/SKILL.md).
  - Generate standalone charts or custom tables with [`paper-visuals`](../paper-visuals/SKILL.md) (embedded inline by `slides.py`).
  - See [`skills/ROUTING.md`](../ROUTING.md) for the full suite overview.

## Fail-Closed Provenance Contract

`slides.py` enforces strict provenance before rendering HTML:

- Every numeric claim entry in `metrics`, `claims`, `chart.data`, `scatter.points`, or `comparison.rows` (where numeric) must carry a non-empty `source` field.
- If any numeric claim omits `source` or leaves it blank/whitespace, `slides.py` raises `MissingSourceError` and exits non-zero without writing an unverified deck.
- Quantitative data must never be silently fabricated, rounded without label, or converted into raster PNG charts.

## Supported Slide Layouts

- `title` — Cover slide with kicker, large title, subtitle, and optional metadata pills.
- `statement` — Single-idea highlight slide with bullet points or numbered takeaways.
- `paper` — Focused single-paper slide with structured `metrics[]` cards, concise findings, and automatic source footer.
- `chart` — Slide embedding a `visuals.py` inline SVG bar chart (`chart_type: "bar"`) or runs-vs-error scatter chart (`chart_type: "scatter"`), plus optional honest `notes[]` for excluded/n/a papers.
- `contrast` — Side-by-side two-column comparison (e.g., high-data vs. low-data approach) with per-metric sources.
- `table` — Native HTML table with sourced rows.
- `sources` — Formatted reference list with exact DOIs and plain notes.

## CLI Usage

```bash
.venv/bin/python slides.py \
  --spec examples/showcase/data.json \
  --out examples/showcase/index.html
```

## Showcase-grade design (default)
- Use several relevant editorial images across the deck (title, framing, and paper slides), each explained on-image with HTML labels and quiet leader lines.
- Generated illustrations carry NO numbers or text; labels and values are HTML/SVG overlays. Charts stay exact inline SVG and tables stay native HTML.
- Keep the light subtractive style from vendored `research-visuals`: white ground, restrained accent, generous white space, no neon or AI-slop chrome.
- Every slide footer is exactly `paper-research-skill` with no extra footer text; slide counter and navigation stay outside the footer.
- Keyboard navigation, progress bar, print CSS. Render screenshots and inspect every slide before delivery.
- Benchmark deck is generated through the `research-visualize` path from verified data in `examples/showcase/data.json`.
