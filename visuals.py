#!/usr/bin/env python3
"""Standalone SVG/HTML visualization helpers for paper-research-skill (v0.3.0).

Inspired by research-visuals in google-gemini/demolab (Apache-2.0);
original implementation with zero external dependencies and no external URLs.

Design rules:
- Exact numbers, charts, and comparisons render as standalone SVG/HTML.
- Tables render as native HTML or Markdown (never rasterized PNG).
- Every numeric datum must carry a non-empty `source` string (fail-closed).
- All text is XML/HTML-escaped to prevent broken markup or XSS.
- Offline-first: works without image-generation tools or API keys.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Sequence

__all__ = [
    "BarDatum",
    "ScatterPoint",
    "VisualsError",
    "MissingSourceError",
    "render_bar_chart_svg",
    "render_scatter_chart_svg",
    "render_html_table",
    "render_markdown_table",
]

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#ffffff",
        "panel": "#f8fafc",
        "ink": "#0f172a",
        "muted": "#475569",
        "grid": "#e2e8f0",
        "axis": "#94a3b8",
        "accent": "#0f766e",
        "accent_alt": "#1d4ed8",
        "accent_warn": "#b45309",
        "caption": "#334155",
        "value_ink": "#0f172a",
        "border": "#cbd5e1",
        "palette_0": "#0f766e",
        "palette_1": "#1d4ed8",
        "palette_2": "#0369a1",
        "palette_3": "#4338ca",
        "palette_4": "#b45309",
        "palette_5": "#64748b",
    },
    "dark": {
        "bg": "#0b1220",
        "panel": "#111a2e",
        "ink": "#f1f5f9",
        "muted": "#94a3b8",
        "grid": "#1e293b",
        "axis": "#475569",
        "accent": "#2dd4bf",
        "accent_alt": "#60a5fa",
        "accent_warn": "#fbbf24",
        "caption": "#cbd5e1",
        "value_ink": "#f8fafc",
        "border": "#26334d",
        "palette_0": "#2dd4bf",
        "palette_1": "#60a5fa",
        "palette_2": "#38bdf8",
        "palette_3": "#a78bfa",
        "palette_4": "#fbbf24",
        "palette_5": "#94a3b8",
    },
}


class VisualsError(ValueError):
    """Base error for invalid visualization input."""


class MissingSourceError(VisualsError):
    """Raised when a numeric datum lacks a non-empty provenance source."""


@dataclass(frozen=True)
class BarDatum:
    """Single verified bar chart datum."""

    label: str
    value: float
    unit: str = ""
    source: str = ""
    color: str | None = None
    note: str = ""


@dataclass(frozen=True)
class ScatterPoint:
    """Single verified scatter plot point."""

    label: str
    x: float
    y: float
    source: str
    x_unit: str = ""
    y_unit: str = ""
    color: str | None = None
    note: str = ""
    group: str = "primary"
    dx: float = 0.0
    dy: float = -12.0
    anchor: str = "middle"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _require_source(source: Any, label: str) -> str:
    if source is None:
        raise MissingSourceError(f"Missing source for datum {label!r}.")
    text = str(source).strip()
    if not text:
        raise MissingSourceError(f"Empty source for datum {label!r}.")
    return text


def _require_finite_number(value: Any, field: str, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VisualsError(f"Expected numeric {field} for {label!r}, got {type(value).__name__}.")
    num = float(value)
    if not math.isfinite(num):
        raise VisualsError(f"Non-finite {field} for {label!r}: {value!r}.")
    return num


def _format_number(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    formatted = f"{value:.4f}".rstrip("0").rstrip(".")
    return formatted


def _coerce_bar_datum(item: BarDatum | dict[str, Any] | Sequence[Any]) -> BarDatum:
    if isinstance(item, BarDatum):
        datum = item
    elif isinstance(item, dict):
        if "label" not in item or "value" not in item:
            raise VisualsError(f"Bar datum dict must contain 'label' and 'value': {item!r}")
        datum = BarDatum(
            label=str(item["label"]),
            value=item["value"],
            unit=str(item.get("unit", "")),
            source=str(item.get("source", "")),
            color=item.get("color"),
            note=str(item.get("note", "")),
        )
    elif isinstance(item, (tuple, list)):
        if len(item) != 4:
            raise VisualsError(
                f"Bar datum tuple must be (label, value, unit, source), got length {len(item)}."
            )
        label, value, unit, source = item
        datum = BarDatum(label=str(label), value=value, unit=str(unit), source=str(source))
    else:
        raise VisualsError(f"Unsupported bar datum type: {type(item).__name__}.")

    label = datum.label.strip()
    if not label:
        raise VisualsError("Bar datum label cannot be empty.")
    value = _require_finite_number(datum.value, "value", label)
    if value < 0:
        raise VisualsError(f"Bar chart values must be non-negative for {label!r}, got {value}.")
    source = _require_source(datum.source, label)
    return BarDatum(
        label=label,
        value=value,
        unit=datum.unit.strip(),
        source=source,
        color=datum.color,
        note=datum.note.strip(),
    )


def _coerce_scatter_point(item: ScatterPoint | dict[str, Any]) -> ScatterPoint:
    if isinstance(item, ScatterPoint):
        pt = item
    elif isinstance(item, dict):
        for key in ("label", "x", "y"):
            if key not in item:
                raise VisualsError(f"Scatter point dict missing {key!r}: {item!r}")
        pt = ScatterPoint(
            label=str(item["label"]),
            x=item["x"],
            y=item["y"],
            source=str(item.get("source", "")),
            x_unit=str(item.get("x_unit", "")),
            y_unit=str(item.get("y_unit", "")),
            color=item.get("color"),
            note=str(item.get("note", "")),
            group=str(item.get("group", "primary")),
            dx=float(item.get("dx", 0.0)),
            dy=float(item.get("dy", -12.0)),
            anchor=str(item.get("anchor", "middle")),
        )
    else:
        raise VisualsError(f"Unsupported scatter point type: {type(item).__name__}.")

    label = pt.label.strip()
    if not label:
        raise VisualsError("Scatter point label cannot be empty.")
    x = _require_finite_number(pt.x, "x", label)
    y = _require_finite_number(pt.y, "y", label)
    source = _require_source(pt.source, label)
    return ScatterPoint(
        label=label,
        x=x,
        y=y,
        source=source,
        x_unit=pt.x_unit.strip(),
        y_unit=pt.y_unit.strip(),
        color=pt.color,
        note=pt.note.strip(),
        group=pt.group.strip() or "primary",
        dx=pt.dx,
        dy=pt.dy,
        anchor=pt.anchor if pt.anchor in {"start", "middle", "end"} else "middle",
    )


def _nice_upper_bound(max_val: float) -> float:
    if max_val <= 0:
        return 1.0
    exp = math.floor(math.log10(max_val))
    base = 10.0**exp
    frac = max_val / base
    if frac <= 1.0:
        nice = 1.0
    elif frac <= 1.5:
        nice = 1.5
    elif frac <= 2.0:
        nice = 2.0
    elif frac <= 2.5:
        nice = 2.5
    elif frac <= 5.0:
        nice = 5.0
    else:
        nice = 10.0
    return nice * base


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        if len(cur) + 1 + len(word) <= max_chars:
            cur = f"{cur} {word}"
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def _dedupe_sources(sources: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for src in sources:
        clean = src.strip()
        if clean and clean not in seen:
            seen.add(clean)
            ordered.append(clean)
    return ordered


def _svg_open(width: int, height: int, *, inline: bool, role_label: str) -> str:
    ns = "" if inline else ' xmlns="http://www.w3.org/2000/svg"'
    return (
        f'<svg{ns} viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'role="img" aria-label="{_esc(role_label)}" '
        f'style="display:block;max-width:100%;height:auto;'
        f'font-family:system-ui,-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif">'
    )


def render_bar_chart_svg(
    data: Sequence[BarDatum | dict[str, Any] | Sequence[Any]],
    *,
    title: str = "",
    subtitle: str = "",
    unit: str = "",
    caption: str = "",
    theme: str = "light",
    width: int = 920,
    height: int = 440,
    y_max: float | None = None,
    inline: bool = False,
) -> str:
    """Render a clean vertical SVG bar chart from verified (label, value, unit, source) data."""
    if not data:
        raise VisualsError("Bar chart requires at least one datum.")
    if theme not in THEMES:
        raise VisualsError(f"Unknown theme {theme!r}; expected one of {sorted(THEMES)}.")

    items = [_coerce_bar_datum(item) for item in data]
    t = THEMES[theme]

    common_unit = unit.strip()
    if not common_unit:
        units = {item.unit for item in items if item.unit}
        if len(units) == 1:
            common_unit = next(iter(units))

    max_value = max(item.value for item in items)
    axis_max = float(y_max) if y_max is not None else _nice_upper_bound(max_value * 1.12)
    if axis_max <= 0:
        axis_max = 1.0

    sources = _dedupe_sources(item.source for item in items)
    source_line = "Sources: " + "; ".join(sources)
    caption_lines: list[str] = []
    if caption.strip():
        caption_lines.extend(_wrap_text(caption.strip(), 110))
    caption_lines.extend(_wrap_text(source_line, 118))

    pad_left = 78
    pad_right = 34
    pad_top = 34
    if title.strip():
        pad_top += 30
    if subtitle.strip():
        pad_top += 20

    label_rows = 2 if any(len(i.label) > 16 for i in items) else 1
    footer_height = max(24, len(caption_lines) * 15 + 12)
    pad_bottom = 36 + label_rows * 17 + footer_height

    plot_w = max(200, width - pad_left - pad_right)
    plot_h = max(140, height - pad_top - pad_bottom)
    total_h = pad_top + plot_h + pad_bottom

    parts: list[str] = []
    role_label = title.strip() or "Verified bar chart"
    parts.append(_svg_open(width, total_h, inline=inline, role_label=role_label))
    parts.append(f"<title>{_esc(role_label)}</title>")
    if subtitle.strip():
        parts.append(f"<desc>{_esc(subtitle.strip())}</desc>")

    # Background card
    parts.append(
        f'<rect x="0" y="0" width="{width}" height="{total_h}" rx="12" '
        f'fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>'
    )

    cur_y = 32
    if title.strip():
        parts.append(
            f'<text x="{pad_left}" y="{cur_y}" fill="{t["ink"]}" font-size="20" '
            f'font-weight="700">{_esc(title.strip())}</text>'
        )
        cur_y += 22
    if subtitle.strip():
        parts.append(
            f'<text x="{pad_left}" y="{cur_y}" fill="{t["muted"]}" font-size="13">'
            f'{_esc(subtitle.strip())}</text>'
        )

    # Grid lines and Y ticks
    ticks = 5
    for idx in range(ticks + 1):
        frac = idx / ticks
        val = axis_max * frac
        y = pad_top + plot_h - frac * plot_h
        stroke = t["axis"] if idx == 0 else t["grid"]
        sw = "1.5" if idx == 0 else "1"
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.2f}" x2="{pad_left + plot_w}" y2="{y:.2f}" '
            f'stroke="{stroke}" stroke-width="{sw}"/>'
        )
        tick_label = _format_number(val)
        parts.append(
            f'<text x="{pad_left - 12}" y="{y + 4:.2f}" text-anchor="end" '
            f'fill="{t["muted"]}" font-size="12">{_esc(tick_label)}</text>'
        )

    if common_unit:
        parts.append(
            f'<text x="20" y="{pad_top + plot_h / 2:.2f}" text-anchor="middle" '
            f'fill="{t["muted"]}" font-size="12" font-weight="600" '
            f'transform="rotate(-90 20 {pad_top + plot_h / 2:.2f})">'
            f'{_esc(common_unit)}</text>'
        )

    # Bars
    n = len(items)
    slot_w = plot_w / n
    bar_w = min(84.0, slot_w * 0.62)
    palette = [t[f"palette_{i}"] for i in range(6)]

    for idx, item in enumerate(items):
        cx = pad_left + slot_w * (idx + 0.5)
        bx = cx - bar_w / 2.0
        bh = (item.value / axis_max) * plot_h
        by = pad_top + plot_h - bh
        color = item.color or palette[idx % len(palette)]
        val_txt = _format_number(item.value)
        if item.unit and not common_unit:
            val_txt = f"{val_txt} {item.unit}"
        elif item.unit and common_unit and item.unit != common_unit:
            val_txt = f"{val_txt} {item.unit}"
        elif common_unit:
            val_txt = f"{val_txt} {common_unit}"

        parts.append(
            f'<g><title>{_esc(item.label)}: {_esc(val_txt)} | Source: {_esc(item.source)}</title>'
            f'<rect x="{bx:.2f}" y="{by:.2f}" width="{bar_w:.2f}" height="{max(bh, 0.0):.2f}" '
            f'rx="5" fill="{_esc(color)}"/>'
            f'<text x="{cx:.2f}" y="{by - 8:.2f}" text-anchor="middle" '
            f'fill="{t["value_ink"]}" font-size="12" font-weight="700">{_esc(val_txt)}</text>'
            f"</g>"
        )

        # X labels (wrap gently if long)
        label_lines = _wrap_text(item.label, 18)[:2]
        for l_idx, line in enumerate(label_lines):
            ly = pad_top + plot_h + 22 + l_idx * 16
            parts.append(
                f'<text x="{cx:.2f}" y="{ly:.2f}" text-anchor="middle" '
                f'fill="{t["ink"]}" font-size="12" font-weight="600">{_esc(line)}</text>'
            )

    # Source caption footer
    cap_start_y = total_h - footer_height + 12
    for c_idx, line in enumerate(caption_lines):
        cy = cap_start_y + c_idx * 15
        parts.append(
            f'<text x="{pad_left}" y="{cy:.2f}" fill="{t["caption"]}" font-size="11">'
            f'{_esc(line)}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def render_scatter_chart_svg(
    points: Sequence[ScatterPoint | dict[str, Any]],
    *,
    title: str = "",
    subtitle: str = "",
    x_label: str = "",
    y_label: str = "",
    caption: str = "",
    theme: str = "light",
    width: int = 960,
    height: int = 470,
    log_x: bool = False,
    x_ticks: Sequence[float] | None = None,
    y_max: float | None = None,
    inline: bool = False,
) -> str:
    """Render a clean SVG scatter plot (e.g. runs vs. error) with exact value labels and sources."""
    if not points:
        raise VisualsError("Scatter chart requires at least one point.")
    if theme not in THEMES:
        raise VisualsError(f"Unknown theme {theme!r}; expected one of {sorted(THEMES)}.")

    pts = [_coerce_scatter_point(p) for p in points]
    t = THEMES[theme]

    if log_x and any(p.x <= 0 for p in pts):
        raise VisualsError("log_x requires all x values to be strictly positive.")

    def tx_raw(x: float) -> float:
        return math.log10(x) if log_x else x

    xs_raw = [tx_raw(p.x) for p in pts]
    ys = [p.y for p in pts]

    if log_x:
        x_min_raw = math.floor(min(xs_raw) * 10) / 10 - 0.12
        x_max_raw = math.ceil(max(xs_raw) * 10) / 10 + 0.12
    else:
        span_x = max(xs_raw) - min(xs_raw) or 1.0
        x_min_raw = max(0.0, min(xs_raw) - span_x * 0.1)
        x_max_raw = max(xs_raw) + span_x * 0.1

    y_min = 0.0
    axis_y_max = float(y_max) if y_max is not None else _nice_upper_bound(max(ys) * 1.15)
    if axis_y_max <= 0:
        axis_y_max = 1.0

    sources = _dedupe_sources(p.source for p in pts)
    caption_lines: list[str] = []
    if caption.strip():
        caption_lines.extend(_wrap_text(caption.strip(), 118))
    caption_lines.extend(_wrap_text("Sources: " + "; ".join(sources), 124))

    pad_left = 82
    pad_right = 46
    pad_top = 34
    if title.strip():
        pad_top += 30
    if subtitle.strip():
        pad_top += 20
    footer_height = max(24, len(caption_lines) * 15 + 12)
    pad_bottom = 60 + footer_height

    plot_w = max(240, width - pad_left - pad_right)
    plot_h = max(180, height - pad_top - pad_bottom)
    total_h = pad_top + plot_h + pad_bottom

    def map_x(val: float) -> float:
        raw = tx_raw(val)
        return pad_left + ((raw - x_min_raw) / (x_max_raw - x_min_raw)) * plot_w

    def map_y(val: float) -> float:
        return pad_top + plot_h - ((val - y_min) / (axis_y_max - y_min)) * plot_h

    parts: list[str] = []
    role_label = title.strip() or "Verified scatter plot"
    parts.append(_svg_open(width, total_h, inline=inline, role_label=role_label))
    parts.append(f"<title>{_esc(role_label)}</title>")
    if subtitle.strip():
        parts.append(f"<desc>{_esc(subtitle.strip())}</desc>")

    parts.append(
        f'<rect x="0" y="0" width="{width}" height="{total_h}" rx="12" '
        f'fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>'
    )

    cur_y = 32
    if title.strip():
        parts.append(
            f'<text x="{pad_left}" y="{cur_y}" fill="{t["ink"]}" font-size="20" '
            f'font-weight="700">{_esc(title.strip())}</text>'
        )
        cur_y += 22
    if subtitle.strip():
        parts.append(
            f'<text x="{pad_left}" y="{cur_y}" fill="{t["muted"]}" font-size="13">'
            f'{_esc(subtitle.strip())}</text>'
        )

    # Y grid
    y_tick_count = 5
    for idx in range(y_tick_count + 1):
        val = axis_y_max * (idx / y_tick_count)
        y = map_y(val)
        stroke = t["axis"] if idx == 0 else t["grid"]
        sw = "1.5" if idx == 0 else "1"
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.2f}" x2="{pad_left + plot_w}" y2="{y:.2f}" '
            f'stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'<text x="{pad_left - 12}" y="{y + 4:.2f}" text-anchor="end" '
            f'fill="{t["muted"]}" font-size="12">{_esc(_format_number(val))}</text>'
        )

    # X grid
    if x_ticks is None:
        if log_x:
            cand = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000]
            ticks_x = [c for c in cand if x_min_raw <= math.log10(c) <= x_max_raw]
            if not ticks_x:
                ticks_x = sorted({p.x for p in pts})
        else:
            ticks_x = [
                x_min_raw + (x_max_raw - x_min_raw) * (i / 4) for i in range(5)
            ]
    else:
        ticks_x = list(x_ticks)

    for tv in ticks_x:
        if log_x and tv <= 0:
            continue
        x = map_x(tv)
        if x < pad_left - 1 or x > pad_left + plot_w + 1:
            continue
        parts.append(
            f'<line x1="{x:.2f}" y1="{pad_top}" x2="{x:.2f}" y2="{pad_top + plot_h}" '
            f'stroke="{t["grid"]}" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.2f}" y="{pad_top + plot_h + 22}" text-anchor="middle" '
            f'fill="{t["muted"]}" font-size="12">{_esc(_format_number(tv))}</text>'
        )

    # Y axis frame
    parts.append(
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{pad_top + plot_h}" '
        f'stroke="{t["axis"]}" stroke-width="1.5"/>'
    )

    if x_label.strip():
        parts.append(
            f'<text x="{pad_left + plot_w / 2:.2f}" y="{pad_top + plot_h + 46}" '
            f'text-anchor="middle" fill="{t["muted"]}" font-size="13" font-weight="600">'
            f'{_esc(x_label.strip())}</text>'
        )
    if y_label.strip():
        yc = pad_top + plot_h / 2
        parts.append(
            f'<text x="22" y="{yc:.2f}" text-anchor="middle" '
            f'fill="{t["muted"]}" font-size="13" font-weight="600" '
            f'transform="rotate(-90 22 {yc:.2f})">{_esc(y_label.strip())}</text>'
        )

    # Points
    group_colors = {
        "primary": t["accent"],
        "contrast": t["accent_warn"],
        "secondary": t["accent_alt"],
    }
    for pt in pts:
        cx = map_x(pt.x)
        cy = map_y(pt.y)
        color = pt.color or group_colors.get(pt.group, t["accent"])
        radius = 8.5 if pt.group == "contrast" else 7.5
        tooltip = (
            f"{pt.label}: {_format_number(pt.x)} {pt.x_unit}, "
            f"{_format_number(pt.y)} {pt.y_unit} | Source: {pt.source}"
        )
        lx = cx + pt.dx
        ly = cy + pt.dy
        parts.append(
            f'<g><title>{_esc(tooltip)}</title>'
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{radius}" fill="{_esc(color)}" '
            f'stroke="{t["bg"]}" stroke-width="2"/>'
            f'<text x="{lx:.2f}" y="{ly:.2f}" text-anchor="{pt.anchor}" '
            f'fill="{t["ink"]}" font-size="12" font-weight="700">{_esc(pt.label)}</text>'
        )
        if pt.note:
            parts.append(
                f'<text x="{lx:.2f}" y="{ly + 14:.2f}" text-anchor="{pt.anchor}" '
                f'fill="{t["muted"]}" font-size="11">{_esc(pt.note)}</text>'
            )
        parts.append("</g>")

    cap_start_y = total_h - footer_height + 12
    for c_idx, line in enumerate(caption_lines):
        cy = cap_start_y + c_idx * 15
        parts.append(
            f'<text x="{pad_left}" y="{cy:.2f}" fill="{t["caption"]}" font-size="11">'
            f'{_esc(line)}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def render_html_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    caption: str = "",
) -> str:
    """Render a native HTML table (never PNG) with escaped cell contents."""
    if not headers:
        raise VisualsError("Table requires at least one header column.")
    parts = ['<table class="data-table">']
    if caption.strip():
        parts.append(f"<caption>{_esc(caption.strip())}</caption>")
    parts.append("<thead><tr>")
    for h in headers:
        parts.append(f'<th scope="col">{_esc(h)}</th>')
    parts.append("</tr></thead><tbody>")
    for row in rows:
        parts.append("<tr>")
        for cell in row:
            parts.append(f"<td>{_esc(cell)}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table>")
    return "\n".join(parts)


def render_markdown_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    caption: str = "",
) -> str:
    """Render a native Markdown table (never PNG)."""
    if not headers:
        raise VisualsError("Table requires at least one header column.")

    def cell(v: Any) -> str:
        return str(v).replace("|", "\\|").replace("\n", " ").strip()

    lines: list[str] = []
    if caption.strip():
        lines.append(f"*{caption.strip()}*")
        lines.append("")
    lines.append("| " + " | ".join(cell(h) for h in headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in rows:
        lines.append("| " + " | ".join(cell(c) for c in row) + " |")
    return "\n".join(lines)


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate standalone SVG charts from verified JSON data."
    )
    parser.add_argument("--input", required=True, help="Input JSON file with list of bar datums.")
    parser.add_argument("--out", required=True, help="Output SVG file path.")
    parser.add_argument("--title", default="", help="Chart title.")
    parser.add_argument("--subtitle", default="", help="Chart subtitle.")
    parser.add_argument("--unit", default="", help="Common unit label.")
    parser.add_argument("--caption", default="", help="Optional chart caption.")
    parser.add_argument("--theme", choices=sorted(THEMES), default="light", help="Color theme.")
    args = parser.parse_args(argv)

    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise VisualsError("Input JSON must be a list of datum objects or 4-element arrays.")
    svg = render_bar_chart_svg(
        raw,
        title=args.title,
        subtitle=args.subtitle,
        unit=args.unit,
        caption=args.caption,
        theme=args.theme,
        inline=False,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(_cli())
    except VisualsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
