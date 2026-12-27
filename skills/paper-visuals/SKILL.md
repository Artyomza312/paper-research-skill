---
name: paper-visuals
description: Turn verified paper evidence into exact standalone HTML/SVG charts, native HTML/Markdown tables, and (only when an image tool is available) non-numeric illustrative imagery via visuals.py.
---

# `paper-visuals` Tool Skill

> Inspired by `research-visuals` in [`google-gemini/demolab`](https://github.com/google-gemini/demolab) (Apache-2.0). Attribution is recorded in `README.md` and `NOTICE`. Original design and implementation for `paper-research-skill`.

## Routing

- **When to use:** When converting verified numeric values, comparisons, metrics, or timelines from `paper-research` into clean visual artifacts (charts, tables, diagrams) for reports or slide decks.
- **Inputs:**
  - Verified records with `(label, value, unit, source)` tuples (or JSON dicts).
  - Optional qualitative visual brief for illustrative non-numeric scenes when an image-generation tool is available.
- **Outputs:**
  - Standalone inline-safe SVG charts with source caption, XML-escaped text, accessible `<title>`/`<desc>`, and zero external URLs.
  - Native HTML or Markdown tables (never rasterized PNG tables for new evidence summaries).
  - Optional generated illustrations (strictly without embedded numbers).
- **Handoff to other tools:**
  - Receives verified evidence from [`paper-research`](../paper-research/SKILL.md).
  - Supplies inline SVG charts and tables to [`paper-slides`](../paper-slides/SKILL.md).
  - See [`skills/ROUTING.md`](../ROUTING.md) for the full suite overview.

## Visualization Rules

1. **Exact numbers, charts, and timelines -> standalone HTML/SVG.** Use `visuals.py` to render exact values directly from verified data so every bar length, tick, and label is deterministic and auditable.
2. **Tables -> native HTML or Markdown, never PNG.** Native markup stays searchable, accessible, copy-pasteable, and crisp at any zoom level.
3. **Illustrative images -> Nano Banana (image tool) only when available.** Use generated images strictly for conceptual illustrations, transparent cutouts, or stylized maps.
4. **Never put numbers inside generated images.** Quantitative labels, axes, units, error bars, and metrics must live in SVG/HTML text — never baked into raster pixels.
5. **Offline / no-API-key guarantee.** Without an image tool or API key, the HTML/SVG path via `visuals.py` must work completely offline with zero external URLs, CDN scripts, or remote fonts.
6. **Always carry provenance.** Every generated chart requires a non-empty `source` per datum (and optional chart-level caption/footnote). Text must be XML/HTML-escaped to prevent broken markup or injection.
7. **Honest missing values.** When a paper lacks a metric (for example, no temperature error reported), exclude it from that numeric axis or mark it `n/a` explicitly rather than plotting `0`.

## Using `visuals.py`

```python
from visuals import BarDatum, render_bar_chart_svg

data = [
    BarDatum(label="Chen 2023", value=0.4, unit="C", source="DOI: 10.1007/s12273-023-1022-4"),
    BarDatum(label="Tang 2025 (mean)", value=0.4, unit="C", source="DOI: 10.1016/j.applthermaleng.2024.125310"),
]
svg = render_bar_chart_svg(
    data,
    title="Test / Mean Temperature Error (C)",
    unit="C",
    caption="Verified values only.",
    theme="dark",
)
```

CLI usage:

```bash
.venv/bin/python visuals.py --input bars.json --out chart.svg --title "Comparison" --theme light
```

## Illustration routing
- Exact data: HTML/SVG only. Tables: native. Illustrations/cutaways/maps: generated image with no numbers/text inside; overlay labels in HTML/SVG.
- Compress illustrations (WebP, ~1280px) before embedding so decks stay portable.

## Annotated editorial imagery (default)

- Prefer several relevant, text-free editorial illustrations across a deck or report when they clarify the physical system, rather than a single decorative hero image.
- Explain each image directly on the image with HTML labels and quiet leader lines (for example cold aisle, perforated tiles, cooling fans, temperature sensors). Labels are HTML/SVG overlays, never baked into generated pixels.
- Keep the light subtractive surface: white ground, restrained ink and accent, generous white space, no neon, gradients, holograms, or decorative card chrome.
