"""Tests for figures.py and the `pra.py figures` CLI subcommand."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import figures  # noqa: E402
import pra  # noqa: E402


def _make_solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    r, g, b = rgb
    buf = bytes([r, g, b]) * (width * height)
    pix = pymupdf.Pixmap(pymupdf.csRGB, width, height, buf, False)
    return pix.tobytes("png")


def _build_synthetic_pdf(pdf_path: Path) -> Path:
    doc = pymupdf.open()

    logo_bytes = _make_solid_png(80, 80, (200, 40, 40))
    repeated_banner_bytes = _make_solid_png(220, 180, (40, 180, 40))
    top_banner_bytes = _make_solid_png(1000, 160, (120, 50, 160))  # aspect 6.25
    main_fig_bytes = _make_solid_png(360, 240, (30, 90, 200))
    icon_bytes = _make_solid_png(200, 160, (220, 140, 20))
    tile1_bytes = _make_solid_png(180, 180, (20, 140, 120))
    tile2_bytes = _make_solid_png(180, 180, (80, 120, 180))

    # Page 1: small logo, repeated 220x180 header, aspect>4 banner, main Figure 1 raster (>=60% col) + Table 1
    p1 = doc.new_page(width=612, height=792)
    p1.insert_image(pymupdf.Rect(36, 20, 86, 70), stream=logo_bytes)
    p1.insert_image(pymupdf.Rect(420, 20, 560, 90), stream=repeated_banner_bytes)
    p1.insert_image(pymupdf.Rect(100, 25, 350, 65), stream=top_banner_bytes)
    p1.insert_image(pymupdf.Rect(100, 160, 460, 400), stream=main_fig_bytes)
    p1.insert_text(
        (100, 420),
        "Figure 1. Measured temperature distribution across the server rack inlet.",
        fontsize=10,
    )
    p1.insert_text(
        (100, 480),
        "Table 1. Boundary conditions and inlet velocities used in the CFD simulations.",
        fontsize=10,
    )
    # Draw a simple 2-column table below Table 1 caption so find_tables() detects it
    tshape = p1.new_shape()
    tshape.draw_rect(pymupdf.Rect(100, 492, 460, 540))
    tshape.draw_line(pymupdf.Point(100, 516), pymupdf.Point(460, 516))
    tshape.draw_line(pymupdf.Point(280, 492), pymupdf.Point(280, 540))
    tshape.finish(color=(0, 0, 0), width=1.0)
    tshape.commit()
    p1.insert_text((115, 508), "Parameter", fontsize=9)
    p1.insert_text((295, 508), "Value", fontsize=9)
    p1.insert_text((115, 532), "Inlet velocity", fontsize=9)
    p1.insert_text((295, 532), "2.5 m/s", fontsize=9)

    # Body prose starting with "Figure 1 shows..." should NOT be detected as a caption
    p1.insert_text(
        (100, 575),
        "Figure 1 shows that the rack inlet temperature rises slightly under high load.",
        fontsize=10,
    )

    # Page 2: same logo + repeated header + vector diagram containing a small icon (<60% col)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_image(pymupdf.Rect(36, 20, 86, 70), stream=logo_bytes)
    p2.insert_image(pymupdf.Rect(420, 20, 560, 90), stream=repeated_banner_bytes)

    shape = p2.new_shape()
    shape.draw_rect(pymupdf.Rect(100, 180, 460, 340))
    shape.draw_line(pymupdf.Point(100, 260), pymupdf.Point(460, 260))
    shape.finish(color=(0.1, 0.2, 0.5), width=2.0)
    shape.commit()
    # Small embedded icon inside vector diagram (<60% column width) must NOT replace whole figure
    p2.insert_image(pymupdf.Rect(120, 200, 240, 290), stream=icon_bytes)
    p2.insert_text((280, 250), "Aisle", fontsize=9)
    p2.insert_text(
        (100, 370),
        "Figure 2. Vector schematic of hot-aisle containment geometry.",
        fontsize=10,
    )

    # Page 3: composite 2-tile figure + italic caption followed immediately by normal body prose
    p3 = doc.new_page(width=612, height=792)
    p3.insert_image(pymupdf.Rect(100, 150, 260, 300), stream=tile1_bytes)
    p3.insert_image(pymupdf.Rect(270, 150, 430, 300), stream=tile2_bytes)
    p3.insert_text((100, 325), "Figure 3: Composite tile schematic", fontsize=10, fontname="tiit")
    p3.insert_text(
        (100, 338),
        "As shown in the results, the two tiles differ significantly in porosity and drag.",
        fontsize=10,
        fontname="helv",
    )

    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def test_extract_figures_synthetic_pdf(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(tmp_path / "sample.pdf")
    out_dir = tmp_path / "out"

    figures.extract_figures_from_pdf(
        pdf_path,
        out_dir,
        paper_id="sample2026",
        doi="10.1000/sample2026",
        pdf_source=str(pdf_path),
    )

    manifest_path = out_dir / "manifest.json"
    assert manifest_path.is_file()
    disk_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert disk_manifest["paper_id"] == "sample2026"
    assert disk_manifest["page_count"] == 3
    assert disk_manifest["extracted_at"].endswith("Z")

    figs = disk_manifest["figures"]
    by_label = {f["figure_label"]: f for f in figs}

    # Exactly 1 output image per captioned figure, zero unmatched junk emitted
    assert len(figs) == 3

    # Figure 1: single embedded >=60% column width kept natively
    f1 = by_label["Figure 1"]
    assert f1["file"] == "fig-1-p1.png"
    assert f1["page"] == 1
    assert f1["source"] == "embedded"
    assert f1["rendered_region"] is False
    assert f1["region_fallback"] is False
    assert f1["width"] == 360
    assert f1["height"] == 240
    assert len(f1["embedded_alternatives"]) == 1
    assert "Measured temperature distribution" in f1["caption"]
    assert (out_dir / f1["file"]).is_file()

    # Figure 2: vector diagram containing small icon must be rendered_region (NOT embedded icon)
    f2 = by_label["Figure 2"]
    assert f2["file"] == "fig-2-p2.png"
    assert f2["page"] == 2
    assert f2["source"] == "rendered_region"
    assert f2["rendered_region"] is True
    assert f2["region_fallback"] is False
    assert len(f2["embedded_alternatives"]) == 1
    assert f2["width"] > 200 and f2["height"] > 160
    assert "Vector schematic" in f2["caption"]
    assert (out_dir / f2["file"]).is_file()

    # Figure 3: composite 2-tile figure rendered as one region + italic caption trimmed from prose
    f3 = by_label["Figure 3"]
    assert f3["file"] == "fig-3-p3.png"
    assert f3["page"] == 3
    assert f3["source"] == "rendered_region"
    assert f3["rendered_region"] is True
    assert len(f3["embedded_alternatives"]) == 2
    assert f3["caption"] == "Figure 3: Composite tile schematic"
    assert "porosity and drag" not in f3["caption"]
    assert (out_dir / f3["file"]).is_file()

    # Rejected list must include small logo, repeated banner, aspect>4 banner, and sub-images
    reasons = [r["reason"] for r in disk_manifest["rejected"]]
    assert any("too_small_px" in r for r in reasons), f"Missing small logo rejection: {reasons}"
    assert any("repeated_across_pages" in r for r in reasons), f"Missing repeat rejection: {reasons}"
    assert any("banner_header_strip" in r for r in reasons), f"Missing banner rejection: {reasons}"
    assert any("sub_image_of_captioned_figure" in r for r in reasons), f"Missing sub-image rejection: {reasons}"

    # Table 1 rendered as PNG with high confidence
    tables = disk_manifest["tables"]
    assert len(tables) == 1
    t1 = tables[0]
    assert t1["label"] == "Table 1"
    assert t1["page"] == 1
    assert t1["file"] == "table-1-p1.png"
    assert t1["confidence"] == "high"
    assert t1["width"] > 0 and t1["height"] > 0
    assert (out_dir / t1["file"]).is_file()
    assert "Boundary conditions" in t1["caption"]


def test_pra_figures_cli_and_cache(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(tmp_path / "cli_paper.pdf")
    db_path = tmp_path / "test.db"
    out_dir = tmp_path / "figures_out"
    cache_dir = tmp_path / "pdfs_cache"

    conn = pra.connect_db(db_path)
    conn.execute(
        """
        INSERT INTO papers (
            paper_id, doi, title, source, source_type, extractor, page_count,
            access_level, embedding_model, embedding_kind, embedding_dim, ingested_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "cli2026", "10.1000/cli2026", "CLI Test", str(pdf_path), "pdf",
            "pymupdf", 3, "full", "none", "none", 0, "2026-12-19T00:00:00Z",
        ),
    )
    conn.commit()
    conn.close()

    rc = pra.main(
        [
            "figures",
            "--paper",
            "cli2026",
            "--db",
            str(db_path),
            "--out",
            str(out_dir),
            "--pdf-dir",
            str(cache_dir),
        ]
    )
    assert rc == 0
    assert (cache_dir / "cli2026.pdf").is_file()
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "fig-1-p1.png").is_file()
    assert (out_dir / "fig-2-p2.png").is_file()
    assert (out_dir / "fig-3-p3.png").is_file()
    assert (out_dir / "table-1-p1.png").is_file()


def test_trim_caption_prose_helper() -> None:
    long_merged = (
        "Figure 2: Overview of dataset generation pipeline. "
        + "A" * 380
        + " Another sentence that should be trimmed away."
    )
    trimmed = figures._trim_caption_prose(long_merged, max_chars=400)
    assert trimmed == "Figure 2: Overview of dataset generation pipeline."

    short_single = "Figure 5: Active learning workflow with uncertainty sampling."
    assert figures._trim_caption_prose(short_single, max_chars=400) == short_single


def test_standalone_caption_lines_and_style_stop() -> None:
    blocks = [
        figures.TextBlock(
            page=1,
            bbox=(100.0, 500.0, 320.0, 535.0),
            text="Figure 1\nExample of a typical data center [3].\nBody prose in larger font.",
            lines=[
                figures.TextLine((100.0, 500.0, 140.0, 509.0), "Figure 1", False, False, 8.5),
                figures.TextLine((100.0, 511.0, 290.0, 520.0), "Example of a typical data center [3].", False, False, 8.5),
                figures.TextLine((100.0, 525.0, 320.0, 535.0), "Body prose in larger font.", False, False, 10.0),
            ],
        ),
        figures.TextBlock(
            page=1,
            bbox=(100.0, 560.0, 260.0, 570.0),
            text="Fig. 2",
            lines=[
                figures.TextLine((100.0, 560.0, 128.0, 570.0), "Fig. 2", False, True, 8.5),
            ],
        ),
        figures.TextBlock(
            page=1,
            bbox=(100.0, 573.0, 310.0, 595.0),
            text="Caption text on the next block.\nContinued on second line.",
            lines=[
                figures.TextLine((100.0, 573.0, 280.0, 582.0), "Caption text on the next block.", False, False, 8.5),
                figures.TextLine((100.0, 585.0, 310.0, 595.0), "Continued on second line.", False, False, 8.5),
            ],
        ),
        figures.TextBlock(
            page=1,
            bbox=(100.0, 620.0, 310.0, 642.0),
            text="Table 1\nBoundary conditions for CFD simulation.",
            lines=[
                figures.TextLine((100.0, 620.0, 138.0, 629.0), "Table 1", False, False, 8.5),
                figures.TextLine((100.0, 632.0, 310.0, 642.0), "Boundary conditions for CFD simulation.", False, False, 8.5),
            ],
        ),
    ]

    fig_caps, tab_caps = figures.detect_captions(blocks, page_num=1)
    assert [c.label for c in fig_caps] == ["Figure 1", "Figure 2"]
    assert fig_caps[0].text == "Figure 1 Example of a typical data center [3]."
    assert "Body prose" not in fig_caps[0].text
    assert fig_caps[1].text == "Fig. 2 Caption text on the next block. Continued on second line."

    assert [c.label for c in tab_caps] == ["Table 1"]
    assert tab_caps[0].text == "Table 1 Boundary conditions for CFD simulation."


def test_prose_verbs_and_duplicate_label_dedupe(tmp_path: Path) -> None:
    # Prose references like "Fig. 19 reveals..." and "Figure 3 visualizes..." must be ignored
    blocks = [
        figures.TextBlock(
            page=12,
            bbox=(100.0, 200.0, 400.0, 220.0),
            text="Fig. 19 reveals that the outlet temperature increases.",
            lines=[figures.TextLine((100.0, 200.0, 400.0, 220.0), "Fig. 19 reveals that the outlet temperature increases.", False, False, 8.0)],
        ),
        figures.TextBlock(
            page=9,
            bbox=(100.0, 250.0, 400.0, 270.0),
            text="Figure 3 visualizes a side-by-side comparison.",
            lines=[figures.TextLine((100.0, 250.0, 400.0, 270.0), "Figure 3 visualizes a side-by-side comparison.", False, False, 10.0)],
        ),
    ]
    fig_caps, tab_caps = figures.detect_captions(blocks, page_num=1)
    assert fig_caps == []
    assert tab_caps == []

    # Cross-page dedupe keeps the real punctuated embedded figure and rejects duplicate
    fake_png = tmp_path / "fig-19-p12.png"
    real_png = tmp_path / "fig-19-p14.png"
    fake_png.write_bytes(b"fake")
    real_png.write_bytes(b"real")

    figs = [
        {
            "file": "fig-19-p12.png",
            "figure_label": "Figure 19",
            "caption": "Fig. 19 some ambiguous text without punct",
            "page": 12,
            "width": 1000,
            "height": 600,
            "source": "rendered_region",
            "rendered_region": True,
            "region_fallback": False,
            "bbox": [0, 0, 100, 100],
            "embedded_alternatives": [],
        },
        {
            "file": "fig-19-p14.png",
            "figure_label": "Figure 19",
            "caption": "Fig. 19. Temperature distribution at the outlet.",
            "page": 14,
            "width": 2000,
            "height": 1127,
            "source": "embedded",
            "rendered_region": False,
            "region_fallback": False,
            "bbox": [0, 0, 200, 200],
            "embedded_alternatives": [{"xref": 186, "width": 2000, "height": 1127, "bbox": [0, 0, 200, 200]}],
        },
    ]
    rejected: list[dict] = []
    deduped = figures._dedupe_figure_labels(figs, rejected, tmp_path)
    assert len(deduped) == 1
    assert deduped[0]["file"] == "fig-19-p14.png"
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "duplicate_label"
    assert not fake_png.exists()
    assert real_png.exists()
