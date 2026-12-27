"""Unit tests for slides.py (self-contained HTML deck builder & fail-closed provenance)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import slides
from slides import (
    MissingSourceError,
    SlidesError,
    build_deck_from_file,
    build_deck_html,
    validate_deck_spec,
)


def _minimal_spec() -> dict:
    return {
        "title": "Test Deck",
        "theme": "dark",
        "footer": "Verified Showcase",
        "slides": [
            {
                "layout": "title",
                "kicker": "Benchmark",
                "title": "Test Deck",
                "subtitle": "Self-contained HTML",
                "meta": ["Offline", "Sourced"],
            },
            {
                "layout": "paper",
                "kicker": "Paper 1",
                "title": "Chen 2023",
                "metrics": [
                    {
                        "label": "Fluent Runs",
                        "value": "54",
                        "unit": "runs",
                        "source": "Chen 2023, DOI: 10.1007/s12273-023-1022-4",
                    }
                ],
                "bullets": ["GPR surrogate for rack hot-spot temperature."],
            },
            {
                "layout": "chart",
                "kicker": "Comparison",
                "title": "Run Budget",
                "chart": {
                    "chart_type": "bar",
                    "title": "CFD Runs",
                    "unit": "runs",
                    "data": [
                        {
                            "label": "Chen 2023",
                            "value": 54,
                            "unit": "runs",
                            "source": "DOI: 10.1007/s12273-023-1022-4",
                        },
                        {
                            "label": "Tang 2025",
                            "value": 32,
                            "unit": "runs",
                            "source": "DOI: 10.1016/j.applthermaleng.2024.125310",
                        },
                    ],
                },
            },
            {
                "layout": "sources",
                "kicker": "References",
                "title": "Sources",
                "sources": [
                    {"label": "Chen 2023", "doi": "10.1007/s12273-023-1022-4"},
                ],
            },
        ],
    }


def test_build_deck_html_contains_nav_counter_print_css_and_inline_svg() -> None:
    html_out = build_deck_html(_minimal_spec())
    assert "<!DOCTYPE html>" in html_out
    assert "ArrowRight" in html_out
    assert "ArrowLeft" in html_out
    assert "slideCounter" in html_out
    assert "1 / 4" in html_out
    assert "@media print" in html_out
    assert "<svg" in html_out
    assert "10.1007/s12273-023-1022-4" in html_out
    assert "http://" not in html_out
    assert "https://" not in html_out


def test_refuses_metric_missing_source() -> None:
    spec = _minimal_spec()
    del spec["slides"][1]["metrics"][0]["source"]
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_refuses_metric_blank_source() -> None:
    spec = _minimal_spec()
    spec["slides"][1]["metrics"][0]["source"] = "   "
    with pytest.raises(MissingSourceError):
        validate_deck_spec(spec)


def test_refuses_claim_missing_source() -> None:
    spec = {
        "title": "Bad Claims",
        "slides": [
            {
                "layout": "statement",
                "title": "Idea",
                "claims": [{"label": "Error", "value": "0.4 C"}],
            }
        ],
    }
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_refuses_chart_datum_missing_source() -> None:
    spec = _minimal_spec()
    spec["slides"][2]["chart"]["data"][1].pop("source")
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_refuses_scatter_point_missing_source() -> None:
    spec = {
        "title": "Scatter Test",
        "slides": [
            {
                "layout": "chart",
                "title": "Runs vs Error",
                "chart": {
                    "chart_type": "scatter",
                    "points": [{"label": "X", "x": 10, "y": 0.5}],
                },
            }
        ],
    }
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_refuses_table_numeric_row_without_source() -> None:
    spec = {
        "title": "Table Test",
        "slides": [
            {
                "layout": "table",
                "title": "Comparison",
                "table": {
                    "headers": ["Paper", "Runs"],
                    "rows": [["Chen 2023", "54"]],
                },
            }
        ],
    }
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_refuses_numeric_bullet_dict_without_source() -> None:
    spec = {
        "title": "Bullet Dict Test",
        "slides": [
            {
                "layout": "statement",
                "title": "Key fact",
                "bullets": [{"text": "Only 54 simulations needed."}],
            }
        ],
    }
    with pytest.raises(MissingSourceError):
        build_deck_html(spec)


def test_escapes_html_and_rejects_bad_layout() -> None:
    spec = {
        "title": "Escape <Test>",
        "theme": "light",
        "slides": [
            {
                "layout": "statement",
                "title": "<script>alert(1)</script>",
                "lead": "A & B < C",
            }
        ],
    }
    out = build_deck_html(spec)
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "A &amp; B &lt; C" in out

    bad = {"title": "Bad", "slides": [{"layout": "unknown", "title": "X"}]}
    with pytest.raises(SlidesError):
        build_deck_html(bad)


def test_cli_builds_output_and_refuses_to_write_on_missing_source(tmp_path: Path) -> None:
    spec_path = tmp_path / "spec.json"
    out_path = tmp_path / "index.html"
    spec_path.write_text(json.dumps(_minimal_spec()), encoding="utf-8")

    rc = slides._cli(["--spec", str(spec_path), "--out", str(out_path)])
    assert rc == 0
    assert out_path.exists()
    assert "Chen 2023" in out_path.read_text(encoding="utf-8")

    bad_spec = _minimal_spec()
    bad_spec["slides"][1]["metrics"][0]["source"] = ""
    bad_spec_path = tmp_path / "bad.json"
    bad_out_path = tmp_path / "bad.html"
    bad_spec_path.write_text(json.dumps(bad_spec), encoding="utf-8")

    with pytest.raises(MissingSourceError):
        build_deck_from_file(bad_spec_path, bad_out_path)
    assert not bad_out_path.exists()
