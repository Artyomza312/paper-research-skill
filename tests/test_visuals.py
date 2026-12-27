"""Unit tests for visuals.py (standalone SVG/HTML chart and table generators)."""

from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

import visuals
from visuals import (
    BarDatum,
    MissingSourceError,
    ScatterPoint,
    VisualsError,
    render_bar_chart_svg,
    render_html_table,
    render_markdown_table,
    render_scatter_chart_svg,
)


def test_bar_chart_svg_valid_xml_and_no_external_urls() -> None:
    data = [
        BarDatum(label="Chen 2023", value=54, unit="runs", source="DOI: 10.1007/s12273-023-1022-4"),
        ("Tang 2025", 32, "runs", "DOI: 10.1016/j.applthermaleng.2024.125310"),
        {"label": "Dogan 2022", "value": 20, "unit": "runs", "source": "DOI: 10.3390/en15176438"},
    ]
    svg = render_bar_chart_svg(
        data,
        title="CFD Run Budget Comparison",
        subtitle="Verified counts only",
        unit="runs",
        caption="Each bar corresponds to reported CFD simulations.",
        theme="dark",
        inline=False,
    )
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "Chen 2023" in svg
    assert "54 runs" in svg
    assert "10.1007/s12273-023-1022-4" in svg
    # No external URLs (only the W3C SVG namespace on standalone files)
    assert "href=" not in svg
    assert "<image" not in svg
    assert "<script" not in svg
    assert "https://" not in svg
    assert "url(" not in svg


def test_bar_chart_inline_omits_all_http_strings() -> None:
    svg = render_bar_chart_svg(
        [("A", 1.5, "C", "Paper A p.4")],
        title="Inline",
        inline=True,
    )
    assert "http://" not in svg
    assert "https://" not in svg
    assert "<svg" in svg
    assert "Paper A p.4" in svg


def test_bar_chart_escapes_special_characters() -> None:
    svg = render_bar_chart_svg(
        [
            BarDatum(
                label='<script>alert("x")</script> & Co',
                value=10,
                unit="C",
                source='DOI "10.1/a&b" <verified>',
            )
        ],
        title='Title <&> "test"',
        caption="Cap <tag> & 'quote'",
        inline=False,
    )
    ET.fromstring(svg)  # must remain well-formed XML
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg
    assert "&amp; Co" in svg
    assert "&lt;verified&gt;" in svg


def test_bar_chart_refuses_missing_or_empty_source() -> None:
    with pytest.raises(MissingSourceError):
        render_bar_chart_svg([("Chen 2023", 0.4, "C", "")])
    with pytest.raises(MissingSourceError):
        render_bar_chart_svg([{"label": "Chen 2023", "value": 0.4, "unit": "C"}])
    with pytest.raises(MissingSourceError):
        render_bar_chart_svg([BarDatum(label="Chen 2023", value=0.4, unit="C", source="   ")])


def test_bar_chart_rejects_empty_and_negative_and_bad_theme() -> None:
    with pytest.raises(VisualsError):
        render_bar_chart_svg([])
    with pytest.raises(VisualsError):
        render_bar_chart_svg([("Bad", -1, "C", "src")])
    with pytest.raises(VisualsError):
        render_bar_chart_svg([("Ok", 1, "C", "src")], theme="neon")


def test_scatter_chart_log_x_and_missing_source() -> None:
    svg = render_scatter_chart_svg(
        [
            ScatterPoint(
                label="Chen 2023",
                x=54,
                y=0.4,
                x_unit="runs",
                y_unit="C",
                source="DOI: 10.1007/s12273-023-1022-4",
            ),
            ScatterPoint(
                label="Jin 2023",
                x=1819,
                y=1.89,
                x_unit="runs",
                y_unit="C",
                group="contrast",
                source="DOI: 10.1016/j.icheatmasstransfer.2023.106645",
            ),
        ],
        title="Runs vs Error",
        x_label="CFD Runs (log scale)",
        y_label="Error (C)",
        log_x=True,
        inline=True,
    )
    assert "http://" not in svg
    assert "Jin 2023" in svg
    assert "1.89" in svg
    assert "10.1016/j.icheatmasstransfer.2023.106645" in svg

    with pytest.raises(MissingSourceError):
        render_scatter_chart_svg([ScatterPoint(label="X", x=10, y=1.0, source="")])


def test_native_tables_escape_and_pipe_safety() -> None:
    html_tbl = render_html_table(["Paper", "Runs"], [["Chen <2023>", "54"]], caption="Summary & Notes")
    assert "<table" in html_tbl
    assert "&lt;2023&gt;" in html_tbl
    assert "Summary &amp; Notes" in html_tbl

    md_tbl = render_markdown_table(["Paper", "Note"], [["A|B", "line1\nline2"]], caption="Caption")
    assert "| A\\|B | line1 line2 |" in md_tbl


def test_visuals_cli_writes_svg(tmp_path: Path) -> None:
    inp = tmp_path / "bars.json"
    out = tmp_path / "chart.svg"
    inp.write_text(
        json.dumps([{"label": "Wang 2023", "value": 25, "unit": "sims", "source": "DOI: 10.1145/3604283"}]),
        encoding="utf-8",
    )
    rc = visuals._cli(["--input", str(inp), "--out", str(out), "--title", "Sims", "--theme", "light"])
    assert rc == 0
    content = out.read_text(encoding="utf-8")
    ET.fromstring(content)
    assert "Wang 2023" in content
    assert "10.1145/3604283" in content
