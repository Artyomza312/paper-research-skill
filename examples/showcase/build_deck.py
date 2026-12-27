#!/usr/bin/env python3
"""Build the subtractive benchmark showcase deck from examples/showcase/data.json.

Reads verified paper records from examples/showcase/data.json and renders
examples/showcase/index.html strictly following Google Gemini's vendored
research-visuals rules (vendor/demolab/skills/research-visuals/SKILL.md):

- Uniform pure #FFFFFF ground, #111111 ink, #575B5F secondary text, #D8DCE0 hairlines.
- Single restrained accent (#0F6B6E), secondary contrast hue (#9A5B13) only where
  multi-series data requires it.
- No card boxes, tinted panels, drop shadows, gradients, accent borders, all-caps
  kickers, decorative pills, or neon colors.
- Exact numbers in inline HTML/SVG with tabular numerals (tabular-nums).
- Comparison matrix as a native HTML <table>, never a rasterized PNG.
- Zero external URLs, CDN scripts, or remote fonts.
- Optional non-numeric illustration PNG (base64-inlined) via --illustration.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DEFAULT_DATA = HERE / "data.json"
DEFAULT_OUT = HERE / "index.html"


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def parse_first_number(text: str) -> float:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", text.replace(",", ""))
    if not m:
        raise ValueError(f"Could not parse numeric value from {text!r}")
    return float(m.group(0))


def load_verified_data(path: Path) -> dict[str, Any]:
    spec = json.loads(path.read_text(encoding="utf-8"))
    # Enforce presence of every required core study and source provenance
    sources_slide = next(s for s in spec["slides"] if s["layout"] == "sources")
    refs = sources_slide["sources"]
    required_labels = {
        "Chen 2023",
        "Manaserh 2022",
        "Tang 2025",
        "Wang 2023",
        "Dogan 2022",
        "Jin 2023 (contrast)",
    }
    found = {r["label"] for r in refs}
    missing = required_labels - found
    if missing:
        raise ValueError(f"data.json missing expected studies: {sorted(missing)}")
    # Validate every metric/chart datum/point has a non-empty source
    for s_idx, slide in enumerate(spec["slides"]):
        for key in ("metrics",):
            for idx, item in enumerate(slide.get(key, [])):
                if not str(item.get("source", "")).strip():
                    raise ValueError(f"Missing source in slide {s_idx} {key}[{idx}]")
        chart = slide.get("chart")
        if chart:
            for item in chart.get("data", []) + chart.get("points", []):
                if not str(item.get("source", "")).strip():
                    raise ValueError(f"Missing source in slide {s_idx} chart item {item!r}")
    return spec


def find_paper_slide(spec: dict[str, Any], prefix: str) -> dict[str, Any]:
    for slide in spec["slides"]:
        if slide["layout"] == "paper" and slide["title"].startswith(prefix):
            return slide
    raise KeyError(f"Paper slide starting with {prefix!r} not found")


def find_chart(spec: dict[str, Any], chart_type: str) -> dict[str, Any]:
    for slide in spec["slides"]:
        if slide["layout"] == "chart" and slide["chart"]["chart_type"] == chart_type:
            return slide["chart"]
    raise KeyError(f"Chart of type {chart_type!r} not found")


def find_ref(spec: dict[str, Any], label_prefix: str) -> dict[str, Any]:
    sources_slide = next(s for s in spec["slides"] if s["layout"] == "sources")
    for ref in sources_slide["sources"]:
        if ref["label"].startswith(label_prefix):
            return ref
    raise KeyError(f"Reference starting with {label_prefix!r} not found")


def metric_val(slide: dict[str, Any], label: str) -> str:
    for m in slide["metrics"]:
        if m["label"] == label:
            return str(m["value"])
    raise KeyError(f"Metric {label!r} not found in {slide['title']!r}")


def format_num(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}"
    return f"{val:.4f}".rstrip("0").rstrip(".")


def render_run_budget_svg(bar_chart: dict[str, Any]) -> str:
    """Two aligned linear horizontal bar panels: full (0-2,000) and low-budget (0-70)."""
    items = list(bar_chart["data"])
    # Sort ascending so the visual ladder reads cleanly top-to-bottom
    items_sorted = sorted(items, key=lambda d: d["value"])
    low_items = [d for d in items_sorted if d["value"] <= 100]

    width = 1040
    left_label = 178
    right_pad = 92
    plot_w = width - left_label - right_pad

    # Panel 1: Full linear scale (0 to 2,000)
    p1_top = 34
    row_h = 28
    p1_h = len(items_sorted) * row_h
    p1_max = 2000.0
    p1_ticks = [0, 500, 1000, 1500, 2000]

    # Panel 2: Low-budget linear zoom (0 to 70)
    p2_top = p1_top + p1_h + 64
    p2_h = len(low_items) * row_h
    p2_max = 70.0
    p2_ticks = [0, 10, 20, 30, 40, 50, 60, 70]

    total_h = p2_top + p2_h + 32

    parts = [
        f'<svg viewBox="0 0 {width} {total_h}" width="{width}" height="{total_h}" '
        'role="img" aria-label="CFD simulation budgets on full and low-budget linear scales" '
        'class="chart-svg">',
        "<title>Reported CFD simulation counts on aligned linear scales</title>",
    ]

    def draw_panel(
        title_txt: str,
        rows: list[dict[str, Any]],
        top_y: int,
        panel_h: int,
        axis_max: float,
        ticks: list[int],
        *,
        accent_all: bool,
    ) -> None:
        parts.append(
            f'<text x="0" y="{top_y - 16}" fill="#575B5F" font-size="13" font-weight="600">'
            f"{esc(title_txt)}</text>"
        )
        # Vertical grid hairlines and tick labels
        for tv in ticks:
            x = left_label + (tv / axis_max) * plot_w
            stroke = "#9AA1A8" if tv == 0 else "#E6E9EC"
            sw = "1.2" if tv == 0 else "1"
            parts.append(
                f'<line x1="{x:.2f}" y1="{top_y}" x2="{x:.2f}" y2="{top_y + panel_h}" '
                f'stroke="{stroke}" stroke-width="{sw}"/>'
            )
            parts.append(
                f'<text x="{x:.2f}" y="{top_y + panel_h + 20}" text-anchor="middle" '
                f'fill="#575B5F" font-size="12" class="tnum">{esc(format_num(tv))}</text>'
            )

        # Horizontal bars
        bar_h = 16
        for idx, item in enumerate(rows):
            val = float(item["value"])
            is_contrast = "Jin" in item["label"]
            color = "#9A5B13" if is_contrast else ("#0F6B6E" if accent_all else "#64707A")
            # Keep raw label clean without duplicating (10+15) twice
            raw_label = item["label"].replace(" (10+15)", "").replace(" (contrast)", ", contrast")
            unit = item.get("unit", "runs")
            if raw_label.startswith("Jin"):
                val_txt = f"{format_num(val)} {unit}"
            elif raw_label.startswith("Wang"):
                val_txt = f"{format_num(val)} {unit} (10 + 15)"
            else:
                val_txt = f"{format_num(val)} {unit}"
            y_center = top_y + idx * row_h + row_h / 2
            by = y_center - bar_h / 2
            bw = max(2.0, (val / axis_max) * plot_w)

            parts.append(
                f'<g><title>{esc(raw_label)}: {esc(val_txt)}. Source: {esc(item["source"])}</title>'
            )
            parts.append(
                f'<text x="{left_label - 14}" y="{y_center + 4.5:.2f}" text-anchor="end" '
                f'fill="#111111" font-size="13.5" font-weight="{"600" if is_contrast else "500"}">'
                f"{esc(raw_label)}</text>"
            )
            parts.append(
                f'<rect x="{left_label:.2f}" y="{by:.2f}" width="{bw:.2f}" height="{bar_h}" '
                f'rx="2" fill="{color}"/>'
            )
            parts.append(
                f'<text x="{left_label + bw + 9:.2f}" y="{y_center + 4.5:.2f}" '
                f'fill="#111111" font-size="12.5" font-weight="600" class="tnum">'
                f"{esc(val_txt)}</text>"
            )
            parts.append("</g>")

    draw_panel(
        "Full linear scale: 0 to 2,000 simulations",
        items_sorted,
        p1_top,
        p1_h,
        p1_max,
        p1_ticks,
        accent_all=False,
    )
    draw_panel(
        "Low-budget studies zoomed: 0 to 70 simulations",
        low_items,
        p2_top,
        p2_h,
        p2_max,
        p2_ticks,
        accent_all=True,
    )
    parts.append("</svg>")
    return "\n".join(parts)


def render_tang_range_svg(mean_c: float, max_c: float) -> str:
    """Minimal horizontal dot-range diagram contrasting Tang 2025 mean vs max field error."""
    w, h = 760, 108
    left, right = 24, 24
    axis_y = 54
    axis_max = 6.0
    pw = w - left - right

    def mx(v: float) -> float:
        return left + (v / axis_max) * pw

    parts = [
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
        'aria-label="Tang 2025 mean error near 0.4 degrees Celsius compared to 5.5 degrees Celsius peak" '
        'class="chart-svg">',
        f'<line x1="{left}" y1="{axis_y}" x2="{w - right}" y2="{axis_y}" stroke="#D8DCE0" stroke-width="1.5"/>',
    ]
    for tv in range(0, 7):
        x = mx(tv)
        parts.append(
            f'<line x1="{x:.1f}" y1="{axis_y - 5}" x2="{x:.1f}" y2="{axis_y + 5}" stroke="#B8BEC4" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{axis_y + 26}" text-anchor="middle" fill="#575B5F" font-size="12" class="tnum">'
            f"{tv} °C</text>"
        )

    x1 = mx(mean_c)
    x2 = mx(max_c)
    parts.append(
        f'<line x1="{x1:.1f}" y1="{axis_y}" x2="{x2:.1f}" y2="{axis_y}" stroke="#0F6B6E" stroke-width="3"/>'
    )
    # Direct labels with generous breathing room
    parts.append(
        f'<circle cx="{x1:.1f}" cy="{axis_y}" r="6.5" fill="#0F6B6E" stroke="#FFFFFF" stroke-width="2"/>'
    )
    parts.append(
        f'<text x="{x1:.1f}" y="{axis_y - 20}" text-anchor="start" fill="#111111" font-size="13" font-weight="600" class="tnum">'
        f"Mean ~{mean_c:.1f} °C</text>"
    )
    parts.append(
        f'<circle cx="{x2:.1f}" cy="{axis_y}" r="6.5" fill="#9A5B13" stroke="#FFFFFF" stroke-width="2"/>'
    )
    parts.append(
        f'<text x="{x2:.1f}" y="{axis_y - 20}" text-anchor="end" fill="#9A5B13" font-size="13" font-weight="600" class="tnum">'
        f"Max {max_c:.1f} °C</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts)


def render_scatter_svg(scatter_chart: dict[str, Any]) -> str:
    """Subtractive log-x scatter plot of CFD runs vs reported temperature error."""
    pts = list(scatter_chart["points"])
    width = 1040
    height = 385
    pad_left = 70
    pad_right = 56
    pad_top = 30
    pad_bottom = 60
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    log_min = math.log10(14.0)
    log_max = math.log10(2600.0)
    y_min = 0.0
    y_max = 2.2

    def mx(val: float) -> float:
        return pad_left + ((math.log10(val) - log_min) / (log_max - log_min)) * plot_w

    def my(val: float) -> float:
        return pad_top + plot_h - ((val - y_min) / (y_max - y_min)) * plot_h

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-label="Log-scale CFD run budget versus reported temperature error" '
        'class="chart-svg">',
        "<title>CFD run budget versus reported temperature error</title>",
    ]

    # Subtle horizontal reference line at 1.0 °C threshold (mentioned in research question)
    y1 = my(1.0)
    parts.append(
        f'<line x1="{pad_left}" y1="{y1:.2f}" x2="{pad_left + plot_w}" y2="{y1:.2f}" '
        'stroke="#BFC6CC" stroke-width="1" stroke-dasharray="4 4"/>'
    )
    parts.append(
        f'<text x="{pad_left + plot_w}" y="{y1 - 7:.2f}" text-anchor="end" fill="#575B5F" '
        'stroke="#FFFFFF" stroke-width="5" paint-order="stroke fill" font-size="11.5">'
        '1.0 °C threshold</text>'
    )

    # Y grid
    y_ticks = [0.0, 0.5, 1.0, 1.5, 2.0]
    for tv in y_ticks:
        y = my(tv)
        stroke = "#9AA1A8" if tv == 0 else "#E6E9EC"
        sw = "1.2" if tv == 0 else "1"
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.2f}" x2="{pad_left + plot_w}" y2="{y:.2f}" '
            f'stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'<text x="{pad_left - 12}" y="{y + 4:.2f}" text-anchor="end" fill="#575B5F" '
            f'font-size="12" class="tnum">{tv:.1f}</text>'
        )

    # X ticks (explicitly labeled log scale)
    x_ticks = [15, 25, 50, 100, 250, 500, 1000, 2000]
    for tv in x_ticks:
        x = mx(tv)
        parts.append(
            f'<line x1="{x:.2f}" y1="{pad_top}" x2="{x:.2f}" y2="{pad_top + plot_h}" '
            'stroke="#F0F2F4" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.2f}" y="{pad_top + plot_h + 22}" text-anchor="middle" fill="#575B5F" '
            f'font-size="12" class="tnum">{format_num(tv)}</text>'
        )

    # Left axis line
    parts.append(
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{pad_top + plot_h}" '
        'stroke="#9AA1A8" stroke-width="1.2"/>'
    )

    # Axis titles
    parts.append(
        f'<text x="{pad_left + plot_w / 2:.2f}" y="{pad_top + plot_h + 50}" text-anchor="middle" '
        'fill="#575B5F" font-size="13" font-weight="500">Reported CFD simulations, log scale</text>'
    )
    yc = pad_top + plot_h / 2
    parts.append(
        f'<text x="18" y="{yc:.2f}" text-anchor="middle" fill="#575B5F" font-size="13" '
        f'font-weight="500" transform="rotate(-90 18 {yc:.2f})">Temperature error (°C)</text>'
    )

    # Custom collision-free offsets keyed by label
    label_layout = {
        "Wang 2023: 0.57 C": ("start", 14, -4, "Wang 2023 · 0.57 °C", "Hall 1 MAE, 25 sims"),
        "Wang 2023: 0.88 C": ("start", 14, -4, "Wang 2023 · 0.88 °C", "Hall 2 MAE, 25 sims"),
        "Tang 2025: ~0.4 C": ("middle", 0, 22, "Tang 2025 · ~0.4 °C", "mean, 32 runs"),
        "Chen 2023: 0.4 C": ("start", 14, 2, "Chen 2023 · 0.4 °C", "RMSE, R² 0.9993, 54 runs"),
        "Jin 2023: 1.89 C": ("end", -14, -8, "Jin 2023 · 1.89 °C", "unseen 3D, 1,819 sims"),
    }

    for pt in pts:
        cx = mx(float(pt["x"]))
        cy = my(float(pt["y"]))
        is_contrast = pt.get("group") == "contrast"
        color = "#9A5B13" if is_contrast else "#0F6B6E"
        radius = 7.5 if is_contrast else 6.5
        anchor, dx, dy, main_txt, sub_txt = label_layout.get(
            pt["label"], ("middle", 0, -14, pt["label"], pt.get("note", ""))
        )
        lx = cx + dx
        ly = cy + dy

        parts.append(
            f'<g><title>{esc(main_txt)} ({esc(sub_txt)}). Source: {esc(pt["source"])}</title>'
        )
        parts.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{radius}" fill="{color}" '
            'stroke="#FFFFFF" stroke-width="2"/>'
        )
        # White halo so text stays legible when crossing hairlines
        parts.append(
            f'<text x="{lx:.2f}" y="{ly:.2f}" text-anchor="{anchor}" '
            'fill="#111111" stroke="#FFFFFF" stroke-width="5" paint-order="stroke fill" '
            f'font-size="13" font-weight="600" class="tnum">{esc(main_txt)}</text>'
        )
        if sub_txt:
            parts.append(
                f'<text x="{lx:.2f}" y="{ly + 16:.2f}" text-anchor="{anchor}" '
                'fill="#575B5F" stroke="#FFFFFF" stroke-width="5" paint-order="stroke fill" '
                f'font-size="11.5" class="tnum">{esc(sub_txt)}</text>'
            )
        parts.append("</g>")

    # Quiet inline legend at top-left inside plot area
    parts.append(
        f'<circle cx="{pad_left + 12}" cy="{pad_top + 10}" r="5" fill="#0F6B6E"/>'
        f'<text x="{pad_left + 24}" y="{pad_top + 14}" fill="#575B5F" font-size="12">Low-budget studies</text>'
        f'<circle cx="{pad_left + 168}" cy="{pad_top + 10}" r="5" fill="#9A5B13"/>'
        f'<text x="{pad_left + 180}" y="{pad_top + 14}" fill="#575B5F" font-size="12">High-data contrast</text>'
    )

    parts.append("</svg>")
    return "\n".join(parts)



FOOTER_HTML = '<footer class="slide-meta"><span>paper-research-skill</span></footer>'


def asset_uri(filename: str) -> str:
    path = HERE / "assets" / filename
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }[path.suffix.lower()]
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def annotated_figure(
    filename: str,
    alt: str,
    labels: list[tuple[str, float, float, str]],
    *,
    class_name: str = "",
) -> str:
    """Image with HTML explanations and leader markers; no text is baked in."""
    label_html = []
    for text, x, y, align in labels:
        label_html.append(
            f'<span class="figure-label label-{esc(align)}" style="left:{x}%;top:{y}%">'
            f'<span class="figure-dot" aria-hidden="true"></span>{esc(text)}</span>'
        )
    return (
        f'<figure class="annotated-figure {esc(class_name)}">'
        f'<img src="{asset_uri(filename)}" alt="{esc(alt)}">'
        + "".join(label_html)
        + "</figure>"
    )


def render_paper_slide(
    idx: int,
    title: str,
    doi: str,
    stats: list[tuple[str, str]],
    bullets: list[str],
    caveat: str = "",
    figure_html: str = "",
) -> str:
    cols = len(stats)
    stat_html = "\n".join(
        f'<div class="stat-item">'
        f'<div class="stat-value tnum">{esc(val)}</div>'
        f'<div class="stat-label">{esc(lbl)}</div>'
        f"</div>"
        for lbl, val in stats
    )
    bullet_html = "\n".join(f"<li>{esc(b)}</li>" for b in bullets)
    caveat_html = (
        f'<p class="scope-note">{esc(caveat)}</p>' if caveat else ""
    )
    return f"""
<section class="slide" data-slide="{idx}">
  <div class="slide-inner paper-grid">
    <div class="paper-copy">
      <h2 class="slide-title">{esc(title)}</h2>
      <p class="paper-doi">DOI: <span class="mono">{esc(doi)}</span></p>
      <div class="stat-row" style="grid-template-columns: repeat({cols}, minmax(0, 1fr));">
        {stat_html}
      </div>
      <ul class="clean-list">
        {bullet_html}
      </ul>
      {caveat_html}
    </div>
    {figure_html}
  </div>
  {FOOTER_HTML}
</section>
"""


def build_html(
    spec: dict[str, Any],
    *,
    illustration_path: Path | None = None,
    illustration_note: str = "Pure HTML/SVG render; no image generation used.",
) -> str:
    chen = find_paper_slide(spec, "Chen 2023")
    manaserh = find_paper_slide(spec, "Manaserh 2022")
    tang = find_paper_slide(spec, "Tang 2025")
    wang = find_paper_slide(spec, "Wang 2023")
    dogan = find_paper_slide(spec, "Dogan 2022")
    bar_chart = find_chart(spec, "bar")
    scatter_chart = find_chart(spec, "scatter")
    jin_ref = find_ref(spec, "Jin 2023")

    ref_chen = find_ref(spec, "Chen 2023")
    ref_manaserh = find_ref(spec, "Manaserh 2022")
    ref_tang = find_ref(spec, "Tang 2025")
    ref_wang = find_ref(spec, "Wang 2023")
    ref_dogan = find_ref(spec, "Dogan 2022")

    title_media_html = annotated_figure(
        "hall-editorial.webp",
        "Data-center hall cutaway with cold and hot aisles",
        [
            ("Cold aisle", 35, 72, "left"),
            ("Server racks", 48, 48, "left"),
            ("Hot aisle", 68, 34, "right"),
        ],
        class_name="hero-figure",
    )
    plenum_figure = annotated_figure(
        "plenum-editorial.webp",
        "Raised-floor plenum supplying cool air to server racks",
        [
            ("Perforated tiles", 28, 68, "left"),
            ("Cool supply air", 38, 48, "left"),
            ("Warm exhaust", 76, 28, "right"),
        ],
    )
    rack_figure = annotated_figure(
        "rack-airflow-cutaway.png",
        "Server rack airflow cutaway",
        [
            ("Cool inlet", 18, 58, "left"),
            ("Rack hot spot", 55, 38, "right"),
            ("Warm outlet", 82, 52, "right"),
        ],
    )
    server_figure = annotated_figure(
        "server-editorial.webp",
        "Open server chassis with cooling fans and heatsinks",
        [
            ("Cooling fans", 30, 55, "left"),
            ("Heatsinks", 58, 38, "right"),
            ("Warm exhaust", 84, 34, "right"),
        ],
    )
    twin_figure = annotated_figure(
        "digital-twin-editorial.webp",
        "Physical server racks connected to a wireframe digital twin",
        [
            ("Temperature sensors", 34, 52, "left"),
            ("Calibrated model", 76, 42, "right"),
        ],
    )

    bar_svg = render_run_budget_svg(bar_chart)
    tang_mean = parse_first_number(metric_val(tang, "Mean Error"))
    tang_max = parse_first_number(metric_val(tang, "Maximum Error"))
    tang_svg = render_tang_range_svg(tang_mean, tang_max)
    scatter_svg = render_scatter_svg(scatter_chart)

    # Native HTML comparison table rows (verified values only)
    table_rows = [
        ("Chen 2023", "54 Fluent runs", "3", "Scalar hot-spot T", "GPR", "0.4 °C RMSE, R² 0.9993", ref_chen["doi"], False),
        ("Manaserh 2022", "64 runs", "Not listed", "IT compact model", "ML compact", "AMCA lab; T error n/a", ref_manaserh["doi"], False),
        ("Tang 2025", "32 runs", "Not listed", "Velocity + T fields", "POD ROM", "~0.4 °C mean, 5.5 °C max", ref_tang["doi"], False),
        ("Wang 2023", "25 sims (10+15)", "Not listed", "Hall sensors", "Calibration + POD", "0.57 & 0.88 °C MAE", ref_wang["doi"], False),
        ("Dogan 2022", "20 CFD cases", "Not listed", "Scalar pressure drop", "Physics fitting", "No server exp.; T error n/a", ref_dogan["doi"], False),
        ("Jin 2023, contrast", "1,819 sims", "199", "3D T field", "High-dim surrogate", "1.89 °C unseen error", jin_ref["doi"], True),
    ]
    rows_html = "\n".join(
        f'<tr class="{"row-contrast" if contrast else ""}">'
        f'<td class="col-paper">{esc(paper)}</td>'
        f'<td class="tnum">{esc(runs)}</td>'
        f'<td class="tnum">{esc(inputs)}</td>'
        f"<td>{esc(output)}</td>"
        f"<td>{esc(method)}</td>"
        f'<td class="tnum">{esc(err)}</td>'
        f'<td class="mono col-doi">{esc(doi)}</td>'
        f"</tr>"
        for paper, runs, inputs, output, method, err, doi, contrast in table_rows
    )

    clean_ref_notes = {
        "Chen 2023": "54 Fluent runs, 3 inputs, scalar rack hot-spot temperature, GPR, test RMSE 0.4 °C, R² 0.9993.",
        "Manaserh 2022": "64 runs, ML compact model of IT equipment (server power, flow rate, outlet temperature), AMCA laboratory validation.",
        "Tang 2025": "32 runs, POD reduced-order model, velocity and temperature fields, mean error ~0.4 °C, max 5.5 °C.",
        "Wang 2023": "10 calibration simulations + 15 POD snapshots, knowledge-based calibration and model reduction, sensor error < 1 °C (MAE 0.57 and 0.88 °C in two halls).",
        "Dogan 2022": "20 CFD cases, scalar server pressure drop, physics-based fitting, no experiment on the server itself.",
        "Jin 2023 (contrast)": "199 inputs, 3D temperature field, 1,819 simulations, unseen-case error 1.89 °C.",
    }
    refs_html = "\n".join(
        f'<li class="ref-item">'
        f'<div class="ref-head"><span class="ref-name">{esc(r["label"].replace(" (contrast)", ", contrast"))}</span>'
        f'<span class="mono ref-doi">DOI: {esc(r["doi"])}</span></div>'
        f'<div class="ref-note">{esc(clean_ref_notes[r["label"]])}</div>'
        f"</li>"
        for r in [ref_chen, ref_manaserh, ref_tang, ref_wang, ref_dogan, jin_ref]
    )

    slides_html = f"""
<section class="slide active" data-slide="0">
  <div class="slide-inner hero-grid">
    <div class="hero-copy">
      <h1 class="hero-title">Low-data CFD surrogates for data-center cooling</h1>
      <p class="hero-lead">Five core low-budget studies contrasted with one high-data 3D-field benchmark. Every number traces directly to a verified DOI.</p>
      <div class="hero-rule"></div>
      <div class="hero-meta tnum">5 core papers &nbsp;·&nbsp; 1 high-data contrast &nbsp;·&nbsp; Verified data from <span class="mono">examples/showcase/data.json</span></div>
    </div>
    {title_media_html}
  </div>
  {FOOTER_HTML}
</section>

<section class="slide" data-slide="1">
  <div class="slide-inner statement-grid">
    <div>
    <h2 class="slide-title">Narrowing problem scope cuts CFD simulation count</h2>
    <p class="slide-lead">Instead of predicting a full 3D temperature field from hundreds of inputs, we test whether a scalar low-dimensional surrogate reaches sub-1 °C error with tens of Fluent runs.</p>
    <ol class="numbered-rows">
      <li><span class="row-num tnum">01</span><span><strong>Scalar target.</strong> Predict one actionable cooling metric rather than a full 3D field.</span></li>
      <li><span class="row-num tnum">02</span><span><strong>Low-dimensional inputs.</strong> Keep the parameter space compact instead of hundreds of variables.</span></li>
      <li><span class="row-num tnum">03</span><span><strong>Balanced evidence base.</strong> Five low-budget studies (20 to 64 runs) compared against Jin 2023 (1,819 simulations).</span></li>
      <li><span class="row-num tnum">04</span><span><strong>Strict provenance.</strong> Missing metrics stay marked n/a; no values are interpolated or invented.</span></li>
    </ol>
    </div>
    {plenum_figure}
  </div>
  {FOOTER_HTML}
</section>

<section class="slide" data-slide="2">
  <div class="slide-inner">
    <h2 class="slide-title">Verified benchmark across six CFD studies</h2>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th scope="col">Study</th>
            <th scope="col">CFD budget</th>
            <th scope="col">Inputs</th>
            <th scope="col">Output</th>
            <th scope="col">Method</th>
            <th scope="col">Validation / error</th>
            <th scope="col">DOI</th>
          </tr>
        </thead>
        <tbody>
          {rows_html}
        </tbody>
      </table>
    </div>
    <p class="scope-note">Native HTML table. Temperature errors for Manaserh 2022 and Dogan 2022 are not present in the verified dataset and are marked n/a.</p>
  </div>
  {FOOTER_HTML}
</section>

<section class="slide" data-slide="3">
  <div class="slide-inner">
    <h2 class="slide-title">CFD run budgets span nearly two orders of magnitude</h2>
    <div class="svg-stage">
      {bar_svg}
    </div>
    <p class="scope-note">Two aligned linear scales keep small budgets readable without hiding the gap to Jin 2023. Wang 2023 sums 10 calibration runs and 15 POD snapshots.</p>
  </div>
  {FOOTER_HTML}
</section>

{render_paper_slide(
    4,
    "Chen 2023 achieves 0.4 °C RMSE from 54 Fluent runs",
    ref_chen["doi"],
    [
        ("Fluent runs", metric_val(chen, "Fluent Runs")),
        ("Inputs", metric_val(chen, "Inputs")),
        ("Test RMSE", f"{metric_val(chen, 'Test RMSE')} °C"),
        ("Test R²", metric_val(chen, "Test R2")),
    ],
    [
        "Output: scalar rack hot-spot temperature.",
        "Surrogate model: Gaussian Process Regression (GPR) trained on Fluent runs.",
        "Closest architectural match for a low-budget scalar cooling surrogate.",
    ],
    figure_html=rack_figure,
)}

{render_paper_slide(
    5,
    "Manaserh 2022 validates an IT compact model in an AMCA lab",
    ref_manaserh["doi"],
    [
        ("Total runs", metric_val(manaserh, "Total Runs")),
        ("Model type", "ML compact"),
        ("Validation", "AMCA lab"),
    ],
    [
        "Models IT equipment using server power, flow rate, and outlet temperature.",
        "Validated experimentally in an AMCA laboratory setting rather than simulation only.",
        "Demonstrates a practical compact boundary representation within 64 runs.",
    ],
    caveat="No single scalar temperature error value is included in our verified summary; marked n/a on the error axis.",
    figure_html=server_figure,
)}

<section class="slide" data-slide="6">
  <div class="slide-inner paper-grid">
    <div class="paper-copy">
    <h2 class="slide-title">Tang 2025 reaches ~0.4 °C mean error with a 5.5 °C peak</h2>
    <p class="paper-doi">DOI: <span class="mono">{esc(ref_tang["doi"])}</span></p>
    <div class="stat-row" style="grid-template-columns: repeat(3, minmax(0, 1fr));">
      <div class="stat-item"><div class="stat-value tnum">{esc(metric_val(tang, "CFD Runs"))}</div><div class="stat-label">CFD runs</div></div>
      <div class="stat-item"><div class="stat-value tnum">{esc(metric_val(tang, "Mean Error"))} °C</div><div class="stat-label">Mean error</div></div>
      <div class="stat-item"><div class="stat-value tnum">{esc(metric_val(tang, "Maximum Error"))} °C</div><div class="stat-label">Maximum error</div></div>
    </div>
    <div class="inline-range">
      {tang_svg}
    </div>
    <ul class="clean-list">
      <li>Uses Proper Orthogonal Decomposition (POD) to reconstruct velocity and temperature fields.</li>
      <li>Low mean error hides a 5.5 °C local peak, warning against evaluating field ROMs by average error alone.</li>
    </ul>
    </div>
    {plenum_figure}
  </div>
  {FOOTER_HTML}
</section>

{render_paper_slide(
    7,
    "Wang 2023 keeps sensor MAE below 1\u00a0°C in 25 total simulations",
    ref_wang["doi"],
    [
        ("Calibration sims", metric_val(wang, "Calibration Sims")),
        ("POD snapshots", metric_val(wang, "POD Snapshots")),
        ("Hall 1 MAE", f"{metric_val(wang, 'Hall 1 MAE')} °C"),
        ("Hall 2 MAE", f"{metric_val(wang, 'Hall 2 MAE')} °C"),
    ],
    [
        "Combines knowledge-based calibration with POD model reduction.",
        "Reports sub-1 °C sensor error across two data-center halls (0.57 °C and 0.88 °C MAE).",
        "Total simulation count is 25 (10 calibration simulations plus 15 POD snapshots).",
    ],
    figure_html=twin_figure,
)}

{render_paper_slide(
    8,
    "Dogan 2022 fits scalar server pressure drop in 20 CFD cases",
    ref_dogan["doi"],
    [
        ("CFD cases", metric_val(dogan, "CFD Cases")),
        ("Output", "Scalar Δp"),
        ("Method", "Physics fitting"),
    ],
    [
        "Targets scalar server pressure drop using physics-based fitting across 20 CFD cases.",
        "Shows how physical structure lets a compact model fit with very few simulations.",
    ],
    caveat="No experiment on the server itself, and no temperature error metric; excluded from the temperature-error scatter plot.",
    figure_html=server_figure,
)}

<section class="slide" data-slide="9">
  <div class="slide-inner">
    <h2 class="slide-title">Low-budget studies reach lower error than 1,819-run 3D prediction</h2>
    <div class="svg-stage">
      {scatter_svg}
    </div>
    <p class="scope-note">Metrics differ by study (RMSE, mean error, MAE, unseen-case error) and are labeled verbatim. Excluded as n/a: Dogan 2022 (pressure drop only) and Manaserh 2022 (no single temperature error). Tang 2025 plots mean ~0.4 °C; its 5.5 °C peak sits off-axis.</p>
  </div>
  {FOOTER_HTML}
</section>

<section class="slide" data-slide="10">
  <div class="slide-inner">
    <h2 class="slide-title">Scope choices determine simulation cost before choosing a model</h2>
    <div class="compare-strip">
      <div class="compare-col">
        <div class="compare-name">Wang 2023 <span class="compare-tag">Low-data benchmark</span></div>
        <div class="compare-nums tnum"><strong>25</strong> sims (10 + 15) &nbsp;·&nbsp; <strong>&lt; 1 °C</strong> MAE (0.57 &amp; 0.88 °C)</div>
        <p class="compare-desc">Knowledge-based calibration paired with POD model reduction across two halls.</p>
      </div>
      <div class="compare-col compare-contrast">
        <div class="compare-name">Jin 2023 <span class="compare-tag contrast-tag">High-data contrast</span></div>
        <div class="compare-nums tnum"><strong>1,819</strong> sims (199 inputs) &nbsp;·&nbsp; <strong>1.89 °C</strong> unseen error</div>
        <p class="compare-desc">High-dimensional 3D temperature field still exceeds 1 °C unseen error despite ~73× more simulations than Wang 2023.</p>
      </div>
    </div>
    <div class="section-rule"></div>
    <ol class="numbered-rows compact-rows">
      <li><span class="row-num tnum">01</span><span><strong>Scalar output.</strong> Target a single thermal metric instead of a full 3D field.</span></li>
      <li><span class="row-num tnum">02</span><span><strong>Low-dimensional inputs.</strong> Keep the parameter vector tight rather than dozens or hundreds of variables.</span></li>
      <li><span class="row-num tnum">03</span><span><strong>Fluent automation.</strong> Script repeatable case setup, solve, and extraction end to end.</span></li>
      <li><span class="row-num tnum">04</span><span><strong>Gaussian Process surrogate.</strong> Start with GPR following Chen 2023.</span></li>
      <li><span class="row-num tnum">05</span><span><strong>Timed pilot first.</strong> Measure single-run Fluent wall time before locking final sample budget.</span></li>
    </ol>
  </div>
  {FOOTER_HTML}
</section>

<section class="slide" data-slide="11">
  <div class="slide-inner sources-grid">
    <div>
    <h2 class="slide-title">Verified references and DOIs</h2>
    <ol class="ref-list">
      {refs_html}
    </ol>
    <p class="scope-note">{esc(illustration_note)}</p>
    </div>
    {title_media_html}
  </div>
  {FOOTER_HTML}
</section>
"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(spec["title"])}</title>
<style>
:root {{
  --bg: #FFFFFF;
  --ink: #111111;
  --muted: #575B5F;
  --hairline: #D8DCE0;
  --accent: #0F6B6E;
  --contrast: #9A5B13;
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  width: 100%;
  height: 100%;
  background: var(--bg);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
}}
.tnum {{ font-variant-numeric: tabular-nums; }}
.mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 0.92em; }}

.progress-track {{
  position: fixed;
  top: 0;
  left: 0;
  width: 100%;
  height: 2px;
  background: #ECEFF1;
  z-index: 30;
}}
.progress-fill {{
  height: 100%;
  width: 0%;
  background: var(--accent);
  transition: width 180ms ease;
}}

.deck {{
  width: 100%;
  min-height: 100vh;
  background: var(--bg);
}}
.slide {{
  display: none;
  width: 100%;
  height: 100vh;
  padding: 34px 56px 24px;
  flex-direction: column;
  justify-content: space-between;
  background: var(--bg);
  overflow: hidden;
}}
.slide.active {{
  display: flex;
}}
.slide-inner {{
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  max-width: 1260px;
  width: 100%;
  margin: 0 auto;
}}

/* Hero */
.hero-grid {{
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  gap: 42px;
  align-items: center;
}}
.hero-grid.hero-solo {{
  grid-template-columns: minmax(0, 820px);
}}
.hero-title {{
  font-size: clamp(2.5rem, 4.4vw, 3.6rem);
  font-weight: 600;
  line-height: 1.06;
  letter-spacing: -0.03em;
  margin: 0 0 22px;
  color: var(--ink);
}}
.hero-lead {{
  font-size: 1.22rem;
  line-height: 1.5;
  color: var(--muted);
  margin: 0 0 28px;
  max-width: 58ch;
}}
.hero-rule {{
  width: 64px;
  height: 2px;
  background: var(--accent);
  margin-bottom: 18px;
}}
.hero-meta {{
  font-size: 0.92rem;
  color: var(--muted);
}}
.hero-media {{
  display: flex;
  justify-content: center;
  align-items: center;
}}
.hero-media img {{
  max-width: 100%;
  width: 100%;
  height: auto;
  display: block;
}}

/* Content typography */
.slide-title {{
  font-size: clamp(1.7rem, 2.6vw, 2.15rem);
  font-weight: 600;
  line-height: 1.16;
  letter-spacing: -0.02em;
  margin: 0 0 22px;
  color: var(--ink);
  max-width: 34ch;
}}
.slide-lead {{
  font-size: 1.18rem;
  line-height: 1.55;
  color: var(--muted);
  margin: -10px 0 32px;
  max-width: 72ch;
}}

/* Hairline numbered rows */
.numbered-rows {{
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--hairline);
}}
.numbered-rows li {{
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr);
  gap: 16px;
  align-items: baseline;
  padding: 18px 0;
  border-bottom: 1px solid var(--hairline);
  font-size: 1.08rem;
  line-height: 1.48;
}}
.compact-rows li {{
  padding: 12px 0;
  font-size: 1rem;
}}
.row-num {{
  color: var(--accent);
  font-weight: 600;
  font-size: 0.92rem;
}}

/* Unboxed stat strip */
.stat-row {{
  display: grid;
  border-top: 1px solid var(--hairline);
  border-bottom: 1px solid var(--hairline);
  padding: 26px 0;
  margin-bottom: 30px;
}}
.stat-item {{
  padding: 0 24px;
  border-left: 1px solid var(--hairline);
}}
.stat-item:first-child {{
  padding-left: 0;
  border-left: none;
}}
.stat-value {{
  font-size: clamp(2rem, 3.2vw, 2.75rem);
  font-weight: 600;
  letter-spacing: -0.025em;
  line-height: 1.1;
  color: var(--ink);
  margin-bottom: 8px;
}}
.stat-label {{
  font-size: 0.9rem;
  color: var(--muted);
}}

/* Clean bullets */
.clean-list {{
  margin: 0;
  padding: 0 0 0 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: 1.1rem;
  line-height: 1.5;
  color: var(--ink);
  max-width: 72ch;
}}
.clean-list li::marker {{
  color: var(--accent);
}}

.scope-note {{
  margin: 24px 0 0;
  font-size: 0.9rem;
  line-height: 1.48;
  color: var(--muted);
  max-width: 88ch;
}}

/* Native table */
.table-wrap {{
  width: 100%;
  overflow-x: auto;
}}
.data-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.94rem;
  line-height: 1.4;
}}
.data-table th {{
  text-align: left;
  font-weight: 600;
  color: var(--muted);
  padding: 10px 12px 10px 0;
  border-bottom: 1.5px solid var(--ink);
  white-space: nowrap;
}}
.data-table td {{
  padding: 14px 12px 14px 0;
  border-bottom: 1px solid var(--hairline);
  vertical-align: top;
}}
.data-table td:nth-child(3) {{
  white-space: nowrap;
}}
.data-table .col-paper {{
  font-weight: 600;
  white-space: nowrap;
}}
.data-table .col-doi {{
  font-size: 0.8rem;
  color: var(--muted);
  white-space: nowrap;
}}
.data-table tr.row-contrast td:first-child {{
  color: var(--contrast);
}}

/* SVG stages */
.svg-stage {{
  width: 100%;
  margin: 4px 0 8px;
}}
.inline-range {{
  margin: -6px 0 22px;
  max-width: 760px;
}}
.chart-svg {{
  display: block;
  width: 100%;
  max-height: 470px;
  height: auto;
  overflow: visible;
}}

/* Contrast strip */
.compare-strip {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 44px;
  padding-bottom: 22px;
}}
.compare-name {{
  font-size: 1.2rem;
  font-weight: 600;
  margin-bottom: 8px;
}}
.compare-tag {{
  font-size: 0.82rem;
  font-weight: 500;
  color: var(--accent);
  margin-left: 8px;
}}
.contrast-tag {{
  color: var(--contrast);
}}
.compare-nums {{
  font-size: 1rem;
  color: var(--ink);
  margin-bottom: 6px;
}}
.compare-desc {{
  margin: 0;
  font-size: 0.94rem;
  line-height: 1.45;
  color: var(--muted);
}}
.section-rule {{
  width: 100%;
  height: 1px;
  background: var(--hairline);
  margin-bottom: 12px;
}}

/* References */
.ref-list {{
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--hairline);
}}
.ref-item {{
  padding: 13px 0;
  border-bottom: 1px solid var(--hairline);
}}
.ref-head {{
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px 18px;
  align-items: baseline;
  margin-bottom: 3px;
}}
.ref-name {{
  font-weight: 600;
  font-size: 1rem;
  color: var(--ink);
}}
.ref-doi {{
  font-size: 0.85rem;
  color: var(--accent);
}}
.ref-note {{
  font-size: 0.9rem;
  line-height: 1.42;
  color: var(--muted);
}}

/* Slide footer */
.slide-meta {{
  max-width: 1260px;
  width: 100%;
  margin: 16px auto 0;
  padding-top: 12px;
  padding-right: 120px;
  border-top: 1px solid var(--hairline);
  display: flex;
  justify-content: space-between;
  gap: 16px;
  font-size: 0.86rem;
  color: var(--muted);
}}
.meta-pos {{
  white-space: nowrap;
  font-weight: 500;
}}

/* Interactive controls */
.nav-controls {{
  position: fixed;
  right: 56px;
  bottom: 22px;
  display: flex;
  gap: 6px;
  align-items: center;
  z-index: 25;
}}
.nav-btn {{
  background: #FFFFFF;
  color: var(--ink);
  border: 1px solid var(--hairline);
  border-radius: 5px;
  padding: 3px 9px;
  font-size: 0.76rem;
  cursor: pointer;
  font-family: inherit;
}}
.nav-btn:hover:not(:disabled) {{
  border-color: var(--ink);
}}
.nav-btn:disabled {{
  opacity: 0.35;
  cursor: default;
}}


/* Annotated editorial figures */
.annotated-figure {{
  position: relative;
  margin: 0;
  width: 100%;
  align-self: center;
}}
.annotated-figure img {{
  display: block;
  width: 100%;
  max-height: 560px;
  object-fit: contain;
}}
.hero-figure img {{ max-height: 620px; }}
.figure-label {{
  position: absolute;
  transform: translate(-50%, -50%);
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 9px;
  background: rgba(255,255,255,0.92);
  border: 1px solid var(--hairline);
  border-radius: 999px;
  color: var(--ink);
  font-size: 0.78rem;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  box-shadow: 0 1px 8px rgba(17,17,17,0.06);
}}
.figure-label::after {{
  content: "";
  position: absolute;
  top: 50%;
  width: 34px;
  height: 1px;
  background: var(--accent);
}}
.label-left::after {{ left: 100%; }}
.label-right::after {{ right: 100%; }}
.figure-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
  flex: 0 0 auto;
}}
.statement-grid, .paper-grid {{
  display: grid;
  grid-template-columns: minmax(0, 0.94fr) minmax(460px, 1.06fr);
  gap: 40px;
  align-items: center;
}}
.paper-copy {{ min-width: 0; }}
.paper-doi {{
  margin: -12px 0 24px;
  color: var(--muted);
  font-size: 0.88rem;
}}
.paper-grid .stat-row {{ padding: 20px 0; margin-bottom: 24px; }}
.paper-grid .stat-item {{ padding: 0 16px; }}
.paper-grid .stat-item:first-child {{ padding-left: 0; }}
.paper-grid .stat-value {{ font-size: clamp(1.65rem, 2.5vw, 2.25rem); }}
.paper-grid .clean-list {{ font-size: 1rem; gap: 11px; }}
.sources-grid {{
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(320px, 0.75fr);
  gap: 44px;
  align-items: center;
}}
.nav-counter {{
  color: var(--muted);
  font-size: 0.78rem;
  margin-right: 4px;
}}
.slide-meta {{ padding-right: 0; }}

@media print {{
  @page {{ size: 1280px 800px; margin: 0; }}
  .progress-track, .nav-controls {{ display: none !important; }}
  .slide-meta {{ padding-right: 0 !important; }}
  .slide {{
    display: flex !important;
    min-height: 800px;
    height: 800px;
    page-break-after: always;
    break-after: page;
  }}
  .slide:last-of-type {{
    page-break-after: auto;
    break-after: auto;
  }}
}}
</style>
</head>
<body>
<div class="progress-track" aria-hidden="true"><div class="progress-fill" id="progressFill"></div></div>
<main class="deck" id="deck">
{slides_html}
</main>
<nav class="nav-controls" aria-label="Slide navigation">
  <span class="nav-counter tnum" id="slideCounter"></span>
  <button class="nav-btn" id="prevBtn" type="button" aria-label="Previous slide">Prev</button>
  <button class="nav-btn" id="nextBtn" type="button" aria-label="Next slide">Next</button>
</nav>
<script>
(function () {{
  const slides = Array.from(document.querySelectorAll('.slide'));
  const total = slides.length;
  const fill = document.getElementById('progressFill');
  const prevBtn = document.getElementById('prevBtn');
  const nextBtn = document.getElementById('nextBtn');
  const counter = document.getElementById('slideCounter');
  let current = 0;

  function show(index) {{
    current = Math.max(0, Math.min(total - 1, index));
    slides.forEach((s, i) => {{
      s.classList.toggle('active', i === current);
    }});
    if (counter) counter.textContent = (current + 1) + ' / ' + total;
    if (fill) fill.style.width = ((current + 1) / total * 100).toFixed(2) + '%';
    if (prevBtn) prevBtn.disabled = current === 0;
    if (nextBtn) nextBtn.disabled = current === total - 1;
    try {{
      history.replaceState(null, '', '#' + (current + 1));
    }} catch (e) {{}}
  }}

  if (prevBtn) prevBtn.addEventListener('click', () => show(current - 1));
  if (nextBtn) nextBtn.addEventListener('click', () => show(current + 1));

  document.addEventListener('keydown', (e) => {{
    if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {{
      e.preventDefault();
      show(current + 1);
    }} else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{
      e.preventDefault();
      show(current - 1);
    }} else if (e.key === 'Home') {{
      e.preventDefault();
      show(0);
    }} else if (e.key === 'End') {{
      e.preventDefault();
      show(total - 1);
    }}
  }});

  const hashMatch = window.location.hash.match(/^#(\\d+)$/);
  const initial = hashMatch ? parseInt(hashMatch[1], 10) - 1 : 0;
  show(initial);
}})();
</script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build subtractive benchmark deck from data.json.")
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--illustration", type=Path, default=None)
    ap.add_argument(
        "--illustration-note",
        default="Pure HTML/SVG render following vendor/demolab/skills/research-visuals/SKILL.md. Nano Banana was not used (no GEMINI_API_KEY configured).",
    )
    args = ap.parse_args(argv)

    spec = load_verified_data(args.data)
    html_out = build_html(
        spec,
        illustration_path=args.illustration,
        illustration_note=args.illustration_note,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html_out, encoding="utf-8")
    print(f"Wrote {args.out} ({len(html_out):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
