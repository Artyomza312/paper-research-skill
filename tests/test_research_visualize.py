"""Tests for vendored demolab layout, research-visualize skill, and showcase benchmark."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_vendor_demolab_structure_and_attribution() -> None:
    vendor = ROOT / "vendor"
    demolab = vendor / "demolab"
    assert (vendor / "README.md").is_file()
    assert (demolab / "LICENSE").is_file()
    assert not (demolab / ".git").exists(), "vendor/demolab must exclude .git"

    for skill_name in (
        "deep-research",
        "gemini-frontend-design",
        "nano-banana-parallax",
        "research-visuals",
    ):
        assert (demolab / "skills" / skill_name / "SKILL.md").is_file()

    vendor_readme = (vendor / "README.md").read_text(encoding="utf-8")
    assert "https://github.com/google-gemini/demolab" in vendor_readme
    assert "Apache-2.0" in vendor_readme or "Apache License" in vendor_readme
    assert "Google Gemini" in vendor_readme

    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "google-gemini/demolab" in notice
    assert "vendor/demolab/" in notice


def test_research_visualize_skill_and_routing() -> None:
    rv_skill = ROOT / "skills" / "research-visualize" / "SKILL.md"
    assert rv_skill.is_file()
    text = rv_skill.read_text(encoding="utf-8")
    assert "vendor/demolab/skills/research-visuals/SKILL.md" in text
    assert "Nano Banana" in text

    routing = (ROOT / "skills" / "ROUTING.md").read_text(encoding="utf-8")
    assert "research-visualize" in routing
    assert "vendor/demolab/skills/research-visuals/SKILL.md" in routing

    root_skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert "research-visualize" in root_skill
    assert "vendor/demolab/skills/research-visuals/SKILL.md" in root_skill


def test_showcase_deck_matches_verified_data_and_subtractive_rules() -> None:
    data = json.loads((ROOT / "examples" / "showcase" / "data.json").read_text(encoding="utf-8"))
    html_path = ROOT / "examples" / "showcase" / "index.html"
    assert html_path.is_file()
    html_out = html_path.read_text(encoding="utf-8")

    # Self-contained: no external URLs
    assert "http://" not in html_out
    assert "https://" not in html_out

    # Light subtractive surface (no old dark neon deck)
    assert "--bg: #FFFFFF;" in html_out
    assert "#070d18" not in html_out
    assert "#2dd4bf" not in html_out

    # Native HTML table + inline SVG
    assert "<table" in html_out
    assert "<svg" in html_out

    # Every study & DOI from data.json appears
    sources_slide = next(s for s in data["slides"] if s["layout"] == "sources")
    for ref in sources_slide["sources"]:
        short_name = ref["label"].replace(" (contrast)", "")
        assert short_name in html_out
        assert ref["doi"] in html_out


def test_showcase_annotated_images_and_exact_footer() -> None:
    html_out = (ROOT / "examples" / "showcase" / "index.html").read_text(encoding="utf-8")
    assert html_out.count('class="annotated-figure') >= 8
    assert html_out.count('class="figure-label') >= 20
    for label in (
        "Cold aisle",
        "Hot aisle",
        "Perforated tiles",
        "Cooling fans",
        "Temperature sensors",
        "Calibrated model",
    ):
        assert label in html_out
    footer = '<footer class="slide-meta"><span>paper-research-skill</span></footer>'
    assert html_out.count(footer) == 12
    assert html_out.count("<footer") == 12
