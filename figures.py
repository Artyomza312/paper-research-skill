#!/usr/bin/env python3
"""Figure & table extraction for paper-research-assistant (pra.py).

Extracts figures (one output image per captioned figure, preferring 300 DPI
rendered regions for composite/vector figures and native embedded images only
when a single image spans >=60% of column width and shares no region with other
kept images), filters junk/banners/sub-images with explicit rejection reasons,
trims captions cleanly from following body prose, renders table regions at 300
DPI, and writes PNG assets plus a provenance ``manifest.json``.

NEVER generates or fabricates figures. Only extracts directly from the paper PDF.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf

import pra

# ---------------------------------------------------------------------------
# Constants & regexes
# ---------------------------------------------------------------------------

DEFAULT_DPI = 300
MIN_IMAGE_PX = 150
MIN_IMAGE_AREA_PX = MIN_IMAGE_PX * MIN_IMAGE_PX  # 22_500 px^2
MIN_BBOX_PT = 18.0
MIN_BBOX_AREA_PT = 1500.0
EXTREME_ASPECT_RATIO = 8.0
BANNER_ASPECT_RATIO = 4.0
STRIP_MAX_HEIGHT_PX = 200
STRIP_MAX_HEIGHT_PT = 50.0
MIN_RENDERED_HEIGHT_PT = 36.0
MIN_RENDERED_WIDTH_PT = 50.0
EMBEDDED_MIN_COL_FRACTION = 0.60
MAX_CAPTION_CHARS = 400
LARGE_UNCAPTIONED_MIN_PX_W = 400
LARGE_UNCAPTIONED_MIN_PX_H = 300
LARGE_UNCAPTIONED_MIN_COL_FRACTION = 0.35
LARGE_UNCAPTIONED_MIN_HEIGHT_PT = 120.0
REGION_PADDING_PT = 3.0
TABLE_PADDING_PT = 3.0

FIGURE_CAPTION_RE = re.compile(
    r"^\s*(Fig\.|Figure)\s*([A-Z]?\d+[a-zA-Z]?)(?:\s*([\.:\-\u2013\u2014])|\s+(?=\S)|\s*$)",
    re.IGNORECASE,
)
TABLE_CAPTION_RE = re.compile(
    r"^\s*(Table)\s*([A-Z]?\d+[a-zA-Z]?)(?:\s*([\.:\-\u2013\u2014])|\s+(?=\S)|\s*$)",
    re.IGNORECASE,
)
STANDALONE_CAPTION_LABEL_RE = re.compile(
    r"^\s*(?:Fig\.|Figure|Table)\s*([A-Z]?\d+[a-zA-Z]?)\s*([\.:\-\u2013\u2014])?\s*$",
    re.IGNORECASE,
)
SECTION_HEADING_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+[A-Z]")

# Words that indicate inline body prose ("Figure 1 shows...") rather than a caption
_PROSE_VERBS = frozenset(
    {
        "show", "shows", "showed", "shown", "showing",
        "illustrate", "illustrates", "illustrated", "illustrating",
        "present", "presents", "presented", "presenting",
        "depict", "depicts", "depicted", "depicting",
        "compare", "compares", "compared", "comparing",
        "display", "displays", "displayed", "displaying",
        "demonstrate", "demonstrates", "demonstrated", "demonstrating",
        "summarize", "summarizes", "summarized", "summarizing",
        "report", "reports", "reported", "reporting",
        "indicate", "indicates", "indicated", "indicating",
        "plot", "plots", "plotted", "plotting",
        "give", "gives", "given",
        "provide", "provides", "provided",
        "list", "lists", "listed",
        "reveal", "reveals", "revealed", "revealing",
        "visualize", "visualizes", "visualized", "visualizing",
        "visualise", "visualises", "visualised", "visualising",
        "suggest", "suggests", "suggested",
        "highlight", "highlights", "highlighted",
        "describe", "describes", "described",
        "represent", "represents", "represented",
        "is", "are", "was", "were", "can", "may", "will", "also", "further",
        "has", "have", "had", "in", "on", "at", "for", "and", "of", "to",
    }
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class TextLine:
    bbox: tuple[float, float, float, float]
    text: str
    is_italic: bool
    is_bold: bool
    font_size: float


@dataclass
class TextBlock:
    page: int  # 1-based
    bbox: tuple[float, float, float, float]
    text: str
    lines: list[TextLine] = field(default_factory=list)


@dataclass
class Caption:
    kind: str  # "figure" or "table"
    number: str  # e.g. "1", "2a"
    label: str  # e.g. "Figure 1", "Table 2"
    text: str
    page: int  # 1-based
    bbox: tuple[float, float, float, float]


@dataclass
class ExtractedImage:
    page: int  # 1-based
    xref: int
    smask: int
    width: int
    height: int
    bbox: tuple[float, float, float, float]
    ext: str
    raw_bytes: bytes
    sha256: str


# ---------------------------------------------------------------------------
# PDF download / cache (reuses pra.py SSRF-safe public download)
# ---------------------------------------------------------------------------


def _is_valid_pdf_file(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        with path.open("rb") as fh:
            return b"%PDF-" in fh.read(1024)
    except OSError:
        return False


def ensure_paper_pdf(
    paper: sqlite3.Row,
    pdf_cache_dir: Path,
    timeout: int = pra.DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = pra.DEFAULT_MAX_PDF_BYTES,
) -> tuple[Path, str, bool]:
    """Ensure the paper PDF is cached locally at ``<pdf_cache_dir>/<paper_id>.pdf``.

    Returns ``(pdf_path, source_url, used_cache)``.
    """
    paper_id = str(paper["paper_id"])
    source = str(paper["source"] or "").strip()
    pdf_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_path = pdf_cache_dir / f"{paper_id}.pdf"

    if _is_valid_pdf_file(cached_path):
        return cached_path, source, True

    if not source:
        raise ValueError(f"Paper '{paper_id}' has no source URL or path in database.")

    if pra.is_url(source):
        pdf_bytes, final_url = pra.download_public_pdf(
            source, timeout=timeout, max_bytes=max_bytes
        )
        tmp_path = cached_path.with_suffix(".pdf.part")
        tmp_path.write_bytes(pdf_bytes)
        tmp_path.replace(cached_path)
        return cached_path, final_url, False

    local_src = Path(source)
    if not local_src.is_file():
        raise FileNotFoundError(f"Local source PDF not found for '{paper_id}': {source}")
    if not _is_valid_pdf_file(local_src):
        raise ValueError(f"Local source file is not a valid PDF: {source}")
    shutil.copy2(local_src, cached_path)
    return cached_path, source, False


# ---------------------------------------------------------------------------
# Caption & text block extraction
# ---------------------------------------------------------------------------


def _clean_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    joined: list[str] = []
    for ln in lines:
        if not ln:
            if joined and joined[-1] != "":
                joined.append("")
            continue
        if (
            joined
            and joined[-1]
            and joined[-1].endswith("-")
            and len(joined[-1]) > 1
            and ln[0].islower()
        ):
            joined[-1] = joined[-1][:-1] + ln
        elif joined and joined[-1]:
            joined[-1] = f"{joined[-1]} {ln}"
        else:
            joined.append(ln)
    return " ".join(part for part in joined if part).strip()


def _extract_page_text_blocks(page: pymupdf.Page, page_num: int) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    raw_dict = page.get_text("dict")
    for b in raw_dict.get("blocks", []):
        if b.get("type") != 0:
            continue
        text_lines: list[TextLine] = []
        raw_texts: list[str] = []
        for ln in b.get("lines", []):
            spans = ln.get("spans", [])
            line_text = "".join(str(s.get("text", "")) for s in spans)
            raw_texts.append(line_text)
            if not line_text.strip():
                continue
            non_empty = [s for s in spans if str(s.get("text", "")).strip()]
            if not non_empty:
                continue
            total_chars = sum(len(str(s.get("text", "")).strip()) for s in non_empty)
            italic_chars = sum(
                len(str(s.get("text", "")).strip())
                for s in non_empty
                if (int(s.get("flags", 0)) & 2) != 0 or "italic" in str(s.get("font", "")).lower()
            )
            bold_chars = sum(
                len(str(s.get("text", "")).strip())
                for s in non_empty
                if (int(s.get("flags", 0)) & 16) != 0 or "bold" in str(s.get("font", "")).lower()
            )
            avg_size = (
                sum(float(s.get("size", 10.0)) * len(str(s.get("text", "")).strip()) for s in non_empty)
                / max(total_chars, 1)
            )
            lb = ln.get("bbox", b.get("bbox", (0.0, 0.0, 0.0, 0.0)))
            text_lines.append(
                TextLine(
                    bbox=(float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3])),
                    text=line_text.strip(),
                    is_italic=(italic_chars / max(total_chars, 1)) >= 0.5,
                    is_bold=(bold_chars / max(total_chars, 1)) >= 0.5,
                    font_size=round(avg_size, 2),
                )
            )
        if not text_lines:
            continue
        # Union bbox of non-blank lines only (avoids leading/trailing space lines)
        bx0 = min(tl.bbox[0] for tl in text_lines)
        by0 = min(tl.bbox[1] for tl in text_lines)
        bx1 = max(tl.bbox[2] for tl in text_lines)
        by1 = max(tl.bbox[3] for tl in text_lines)
        full_text = "\n".join(tl.text for tl in text_lines)
        blocks.append(
            TextBlock(page=page_num, bbox=(bx0, by0, bx1, by1), text=full_text, lines=text_lines)
        )
    blocks.sort(key=lambda blk: (round(blk.bbox[1], 1), round(blk.bbox[0], 1)))
    return blocks


def _looks_like_caption_match(line: str, regex: re.Pattern[str]) -> re.Match[str] | None:
    m = regex.match(line)
    if not m:
        return None
    punct = m.group(3)
    if punct:
        return m
    rest = line[m.end() :].lstrip()
    if not rest:
        return m
    first_word_m = re.match(r"([A-Za-z]+)", rest)
    if first_word_m and first_word_m.group(1).lower() in _PROSE_VERBS:
        return None
    return m


def _horiz_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0]))


def _horiz_overlap_ratio(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ov = _horiz_overlap(a, b)
    if ov <= 0:
        return 0.0
    min_w = min(max(a[2] - a[0], 1.0), max(b[2] - b[0], 1.0))
    return ov / min_w


def _trim_caption_prose(text: str, max_chars: int = MAX_CAPTION_CHARS) -> str:
    """Trim runaway prose only when a sentence-ending period is followed by long extra text."""
    if len(text) <= max_chars:
        return text
    # Look for a sentence boundary before max_chars (or slightly past it)
    best_end = -1
    for m in re.finditer(r"([.!?])\s+(?=[A-Z])", text):
        end_pos = m.end(1)
        if end_pos <= max_chars:
            best_end = end_pos
        elif best_end == -1:
            # First boundary after max_chars if none before
            best_end = end_pos
            break
    if best_end > 20:
        return text[:best_end].strip()
    return text


def _collect_caption_from_block(
    blocks: list[TextBlock], idx: int, start_line_idx: int = 0
) -> tuple[str, tuple[float, float, float, float]]:
    """Collect caption lines from ``blocks[idx]``, stopping at prose style/paragraph transitions."""
    blk = blocks[idx]
    lines = blk.lines
    if not lines or start_line_idx >= len(lines):
        return _clean_text(blk.text), tuple(round(v, 2) for v in blk.bbox)

    first = lines[start_line_idx]
    kept: list[TextLine] = [first]
    first_is_standalone = bool(STANDALONE_CAPTION_LABEL_RE.match(first.text))
    cap_italic = first.is_italic
    cap_size = first.font_size
    prev_line = first

    for ln in lines[start_line_idx + 1 :]:
        if _looks_like_caption_match(ln.text, FIGURE_CAPTION_RE) or _looks_like_caption_match(
            ln.text, TABLE_CAPTION_RE
        ):
            break
        if SECTION_HEADING_RE.match(ln.text) and len(ln.text) >= 12:
            break

        # If first line was a standalone label ("Figure N"), adopt style from the first
        # caption text line that follows it rather than breaking on a label/body style flip.
        if first_is_standalone and len(kept) == 1:
            v_gap = ln.bbox[1] - prev_line.bbox[3]
            if v_gap > max(12.0, cap_size * 1.5):
                break
            cap_italic = ln.is_italic
            cap_size = ln.font_size
            kept.append(ln)
            prev_line = ln
            continue

        # Font-style transition: italic caption line -> non-italic body prose line
        # (catches zorzetto2025 Figure 2, 3, 10 where PyMuPDF merges caption + body into 1 block)
        if cap_italic and not ln.is_italic:
            break

        # Font-size increase: smaller caption font -> larger body font
        if ln.font_size >= cap_size + 0.8:
            break

        # Significant vertical gap + new capitalized sentence after sentence-ending punctuation
        v_gap = ln.bbox[1] - prev_line.bbox[3]
        if (
            v_gap > max(3.5, cap_size * 0.45)
            and re.search(r"[.!?]\s*$", prev_line.text)
            and ln.text
            and ln.text[0].isupper()
        ):
            break

        # Centered short caption followed by noticeably wider left-aligned body prose
        prev_w = prev_line.bbox[2] - prev_line.bbox[0]
        cur_w = ln.bbox[2] - ln.bbox[0]
        if (
            cur_w > prev_w + 35.0
            and ln.bbox[0] < first.bbox[0] - 12.0
            and ln.text
            and ln.text[0].isupper()
            and not ln.is_italic
        ):
            break

        kept.append(ln)
        prev_line = ln

    caption_text = _clean_text("\n".join(tl.text for tl in kept))
    x0 = min(tl.bbox[0] for tl in kept)
    y0 = min(tl.bbox[1] for tl in kept)
    x1 = max(tl.bbox[2] for tl in kept)
    y1 = max(tl.bbox[3] for tl in kept)

    # If block only had a short label (e.g. "Figure 1" / "Figure 1."), join directly following block
    if (first_is_standalone and len(kept) == 1 or len(caption_text) < 25) and idx + 1 < len(blocks):
        nxt = blocks[idx + 1]
        v_gap = nxt.bbox[1] - y1
        if -2.0 <= v_gap <= 16.0 and _horiz_overlap_ratio((x0, y0, x1, y1), nxt.bbox) > 0.2:
            nxt_first = nxt.lines[0].text if nxt.lines else nxt.text.strip().splitlines()[0]
            if not (
                _looks_like_caption_match(nxt_first, FIGURE_CAPTION_RE)
                or _looks_like_caption_match(nxt_first, TABLE_CAPTION_RE)
                or (SECTION_HEADING_RE.match(nxt_first) and len(nxt_first) >= 12)
            ):
                if nxt.lines:
                    nxt_kept: list[TextLine] = [nxt.lines[0]]
                    nxt_italic = nxt.lines[0].is_italic
                    nxt_size = nxt.lines[0].font_size
                    nxt_prev = nxt.lines[0]
                    for nln in nxt.lines[1:]:
                        if _looks_like_caption_match(nln.text, FIGURE_CAPTION_RE) or _looks_like_caption_match(
                            nln.text, TABLE_CAPTION_RE
                        ):
                            break
                        if SECTION_HEADING_RE.match(nln.text) and len(nln.text) >= 12:
                            break
                        if nxt_italic and not nln.is_italic:
                            break
                        if nln.font_size >= nxt_size + 0.8:
                            break
                        nv_gap = nln.bbox[1] - nxt_prev.bbox[3]
                        if (
                            nv_gap > max(3.5, nxt_size * 0.45)
                            and re.search(r"[.!?]\s*$", nxt_prev.text)
                            and nln.text
                            and nln.text[0].isupper()
                        ):
                            break
                        nxt_kept.append(nln)
                        nxt_prev = nln
                    nxt_text = "\n".join(tl.text for tl in nxt_kept)
                    caption_text = _clean_text(f"{caption_text} {nxt_text}")
                    x0 = min(x0, *(tl.bbox[0] for tl in nxt_kept))
                    y0 = min(y0, *(tl.bbox[1] for tl in nxt_kept))
                    x1 = max(x1, *(tl.bbox[2] for tl in nxt_kept))
                    y1 = max(y1, *(tl.bbox[3] for tl in nxt_kept))
                else:
                    caption_text = _clean_text(f"{caption_text} {nxt.text}")
                    x0 = min(x0, nxt.bbox[0])
                    y0 = min(y0, nxt.bbox[1])
                    x1 = max(x1, nxt.bbox[2])
                    y1 = max(y1, nxt.bbox[3])

    # Only trim if caption was merged past max_chars across sentences
    if len(caption_text) > MAX_CAPTION_CHARS:
        caption_text = _trim_caption_prose(caption_text, MAX_CAPTION_CHARS)

    return caption_text, (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))


def detect_captions(blocks: list[TextBlock], page_num: int) -> tuple[list[Caption], list[Caption]]:
    """Detect figure and table captions on a page from extracted text blocks."""
    fig_caps: list[Caption] = []
    table_caps: list[Caption] = []
    seen_fig_keys: set[tuple[str, int]] = set()
    seen_table_keys: set[tuple[str, int]] = set()

    for idx, blk in enumerate(blocks):
        if not blk.lines:
            continue
        first_line = blk.lines[0].text

        m_fig = _looks_like_caption_match(first_line, FIGURE_CAPTION_RE)
        if m_fig:
            num = m_fig.group(2)
            label = f"Figure {num}"
            cap_text, cap_bbox = _collect_caption_from_block(blocks, idx, 0)
            key = (num.lower(), round(cap_bbox[1] / 10))
            if key not in seen_fig_keys:
                seen_fig_keys.add(key)
                fig_caps.append(
                    Caption(
                        kind="figure",
                        number=num,
                        label=label,
                        text=cap_text,
                        page=page_num,
                        bbox=cap_bbox,
                    )
                )
            continue

        m_tab = _looks_like_caption_match(first_line, TABLE_CAPTION_RE)
        if m_tab:
            num = m_tab.group(2)
            label = f"Table {num}"
            cap_text, cap_bbox = _collect_caption_from_block(blocks, idx, 0)
            key = (num.lower(), round(cap_bbox[1] / 10))
            if key not in seen_table_keys:
                seen_table_keys.add(key)
                table_caps.append(
                    Caption(
                        kind="table",
                        number=num,
                        label=label,
                        text=cap_text,
                        page=page_num,
                        bbox=cap_bbox,
                    )
                )

    return fig_caps, table_caps


# ---------------------------------------------------------------------------
# Embedded image extraction, conversion & filtering
# ---------------------------------------------------------------------------


def _extract_png_bytes(doc: pymupdf.Document, xref: int, smask: int, raw_info: dict[str, Any]) -> bytes:
    """Convert an embedded PDF image to lossless PNG bytes (preserving alpha if smask exists)."""
    ext = str(raw_info.get("ext", "")).lower()
    raw_bytes = raw_info.get("image", b"")

    if ext == "png" and smask <= 0:
        return raw_bytes

    try:
        if smask > 0:
            pix_base = pymupdf.Pixmap(doc, xref)
            if pix_base.colorspace and pix_base.colorspace.n > 3:
                pix_base = pymupdf.Pixmap(pymupdf.csRGB, pix_base)
            pix_mask = pymupdf.Pixmap(doc, smask)
            pix = pymupdf.Pixmap(pix_base, pix_mask)
            return pix.tobytes("png")
        pix = pymupdf.Pixmap(raw_bytes)
        if pix.colorspace and pix.colorspace.n not in (1, 3, 4):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if pix.n >= 5 or (pix.colorspace and pix.colorspace.name.lower() == "devicecmyk"):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        return pix.tobytes("png")
    except Exception:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.n - pix.alpha > 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        return pix.tobytes("png")


def _check_junk_reason(
    img: ExtractedImage,
    pages_by_hash: dict[str, set[int]],
    total_pages: int,
    page_height: float,
) -> str | None:
    w, h = img.width, img.height
    bbox_w = max(0.0, img.bbox[2] - img.bbox[0])
    bbox_h = max(0.0, img.bbox[3] - img.bbox[1])

    if w < MIN_IMAGE_PX or h < MIN_IMAGE_PX:
        return f"too_small_px ({w}x{h} < {MIN_IMAGE_PX}x{MIN_IMAGE_PX})"
    if w * h < MIN_IMAGE_AREA_PX:
        return f"tiny_area_px ({w * h} < {MIN_IMAGE_AREA_PX})"
    if bbox_w < MIN_BBOX_PT or bbox_h < MIN_BBOX_PT or (bbox_w * bbox_h) < MIN_BBOX_AREA_PT:
        return f"tiny_rendered_area ({bbox_w:.1f}x{bbox_h:.1f} pt)"

    # Repeated identical image across pages (logos/headers/watermarks)
    if total_pages > 1 and len(pages_by_hash.get(img.sha256, set())) >= 2:
        pages_sorted = sorted(pages_by_hash[img.sha256])
        return f"repeated_across_pages (pages {pages_sorted})"

    # Decorative strips & top-of-page banner/header strips
    if h > 0 and w > 0:
        aspect = w / h
        if aspect > BANNER_ASPECT_RATIO and img.bbox[3] <= page_height * 0.14:
            return f"banner_header_strip (aspect={aspect:.2f}, y1={img.bbox[3]:.1f})"
        if aspect > EXTREME_ASPECT_RATIO and (h < STRIP_MAX_HEIGHT_PX or bbox_h < STRIP_MAX_HEIGHT_PT):
            return f"decorative_horizontal_strip (aspect={aspect:.1f}, h={h}px)"
        if aspect < (1.0 / EXTREME_ASPECT_RATIO) and (w < STRIP_MAX_HEIGHT_PX or bbox_w < STRIP_MAX_HEIGHT_PT):
            return f"decorative_vertical_strip (aspect={aspect:.3f}, w={w}px)"

    return None


# ---------------------------------------------------------------------------
# Column detection, region bounding box & caption matching
# ---------------------------------------------------------------------------


def _column_zone_for_caption(
    page: pymupdf.Page, cap: Caption, blocks: list[TextBlock]
) -> tuple[float, float]:
    """Return column-aware horizontal zone ``(col_x0, col_x1)`` for a caption."""
    rect = page.rect
    page_w = rect.width
    margin_x = min(36.0, page_w * 0.06)
    mid_x = page_w / 2.0
    cap_x0, _y0, cap_x1, _y1 = cap.bbox
    cap_w = cap_x1 - cap_x0

    # Wide caption or straddling page center -> full page width
    if cap_w >= page_w * 0.55 or (cap_x0 < mid_x - 20 and cap_x1 > mid_x + 20):
        return max(rect.x0, margin_x), min(rect.x1, page_w - margin_x)

    # Check if the page actually has two-column body text
    left_body = 0
    right_body = 0
    for blk in blocks:
        bw = blk.bbox[2] - blk.bbox[0]
        if bw > page_w * 0.55:
            continue
        if len(blk.text.strip()) < 40:
            continue
        if blk.bbox[2] <= mid_x + 15:
            left_body += 1
        elif blk.bbox[0] >= mid_x - 15:
            right_body += 1

    is_two_col = left_body >= 1 and right_body >= 1
    if not is_two_col:
        return max(rect.x0, margin_x), min(rect.x1, page_w - margin_x)

    if cap_x1 <= mid_x + 15:
        return max(rect.x0, min(margin_x, cap_x0 - 8)), min(rect.x1, max(mid_x - 4, cap_x1 + 8))
    return max(rect.x0, min(mid_x + 4, cap_x0 - 8)), min(rect.x1, max(page_w - margin_x, cap_x1 + 8))


def _is_running_header(blk: TextBlock, page_h: float) -> bool:
    if blk.bbox[3] > page_h * 0.11:
        return False
    text = _clean_text(blk.text)
    if len(text) <= 90 and len(blk.lines) <= 2:
        return True
    return False


def _is_body_or_boundary_block(blk: TextBlock, region_width: float, page_h: float) -> bool:
    """Return True if a text block is likely body prose/heading/caption/header (not a plot label)."""
    text = _clean_text(blk.text)
    if not text:
        return False
    if _is_running_header(blk, page_h):
        return True
    first_line = blk.lines[0].text if blk.lines else text.splitlines()[0]
    if _looks_like_caption_match(first_line, FIGURE_CAPTION_RE):
        return True
    if _looks_like_caption_match(first_line, TABLE_CAPTION_RE):
        return True
    if SECTION_HEADING_RE.match(first_line) and len(text) >= 12:
        return True
    bw = blk.bbox[2] - blk.bbox[0]
    if len(text) >= 80 and bw >= region_width * 0.45:
        return True
    return False


def _rects_overlap_y(a: tuple[float, float, float, float], y0: float, y1: float) -> bool:
    return a[3] > y0 and a[1] < y1


def _rects_overlap_area(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def _compute_figure_band_and_region(
    page: pymupdf.Page,
    cap: Caption,
    blocks: list[TextBlock],
    all_page_img_rects: list[tuple[float, float, float, float]],
    page_drawings: list[tuple[float, float, float, float]],
    col_x0: float,
    col_x1: float,
    header_floor: float = 0.0,
) -> tuple[pymupdf.Rect | None, tuple[float, float, float, float]]:
    """Compute tight rendered figure region above ``cap`` and the vertical search band.

    Returns ``(clip_rect_or_none, band_bbox)``.
    """
    rect = page.rect
    page_w, page_h = rect.width, rect.height
    region_w = col_x1 - col_x0
    if region_w < MIN_RENDERED_WIDTH_PT:
        return None, (col_x0, rect.y0, col_x1, rect.y0)

    # Strictly above the caption's actual top line (zero caption text inside crop)
    band_y1 = max(rect.y0, cap.bbox[1] - 1.5)
    top_floor = max(rect.y0, min(36.0, page_h * 0.05), header_floor)
    band_y0 = top_floor

    col_box = (col_x0, 0.0, col_x1, page_h)
    for blk in blocks:
        if blk.bbox[3] >= band_y1 - 2.0:
            continue
        if blk.bbox[3] <= top_floor:
            continue
        if _horiz_overlap_ratio(blk.bbox, col_box) < 0.2:
            continue
        if _is_body_or_boundary_block(blk, region_w, page_h):
            candidate_y0 = blk.bbox[3] + 2.0
            if candidate_y0 > band_y0 and candidate_y0 < band_y1 - 12.0:
                band_y0 = candidate_y0

    band_bbox = (col_x0, band_y0, col_x1, band_y1)
    if (band_y1 - band_y0) < MIN_RENDERED_HEIGHT_PT:
        return None, band_bbox

    # Gather union of all image rects, vector drawings, and non-body text labels in the band
    content_rects: list[tuple[float, float, float, float]] = []

    for r in all_page_img_rects:
        if _horiz_overlap_ratio(r, col_box) < 0.15:
            continue
        if r[3] > band_y0 - 2.0 and r[1] < band_y1 + 2.0:
            content_rects.append(r)

    for d in page_drawings:
        dw, dh = d[2] - d[0], d[3] - d[1]
        if dw > page_w * 0.96 and dh > page_h * 0.96:
            continue
        if dw <= 0.2 and dh <= 0.2:
            continue
        if _horiz_overlap(d, col_box) <= 0.5:
            continue
        # Ignore full-width header rule lines sitting just below top_floor
        if dh <= 2.0 and dw >= page_w * 0.65 and d[1] <= top_floor + 12.0:
            continue
        if d[3] > band_y0 and d[1] < band_y1:
            content_rects.append(d)

    # Include non-body diagram/plot text labels inside the band (e.g. axis labels, box labels)
    for blk in blocks:
        if _is_body_or_boundary_block(blk, region_w, page_h):
            continue
        if _horiz_overlap_ratio(blk.bbox, col_box) < 0.2:
            continue
        if blk.bbox[1] >= band_y0 - 2.0 and blk.bbox[3] <= band_y1 + 1.0:
            content_rects.append(blk.bbox)

    if content_rects:
        ux0 = min(r[0] for r in content_rects) - REGION_PADDING_PT
        uy0 = min(r[1] for r in content_rects) - REGION_PADDING_PT
        ux1 = max(r[2] for r in content_rects) + REGION_PADDING_PT
        uy1 = max(r[3] for r in content_rects) + REGION_PADDING_PT
        # Clamp strictly inside band & page so neither body text above nor caption below appears
        cx0 = max(rect.x0, col_x0 - REGION_PADDING_PT, ux0)
        cy0 = max(rect.y0, band_y0, uy0)
        cx1 = min(rect.x1, col_x1 + REGION_PADDING_PT, ux1)
        cy1 = min(rect.y1, band_y1, uy1)
    else:
        cx0, cy0, cx1, cy1 = col_x0, band_y0, col_x1, band_y1

    if (cx1 - cx0) < MIN_RENDERED_WIDTH_PT or (cy1 - cy0) < MIN_RENDERED_HEIGHT_PT:
        return None, band_bbox

    return pymupdf.Rect(cx0, cy0, cx1, cy1), band_bbox


def _extract_page_drawing_rects(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    rects: list[tuple[float, float, float, float]] = []
    try:
        for d in page.get_drawings():
            r = d.get("rect")
            if r is None:
                continue
            rects.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
    except Exception:
        return []
    return rects


def _images_in_region(
    page_imgs: list[ExtractedImage],
    band_bbox: tuple[float, float, float, float],
    cap_bbox: tuple[float, float, float, float],
) -> list[int]:
    """Return indices of kept embedded images belonging to this caption's region."""
    bx0, by0, bx1, by1 = band_bbox
    col_box = (bx0, 0.0, bx1, 1e6)
    hits: list[int] = []
    for ii, img in enumerate(page_imgs):
        ov = _horiz_overlap_ratio(img.bbox, col_box)
        if ov < 0.25:
            continue
        # Image is inside vertical band above caption
        if img.bbox[3] > by0 - 4.0 and img.bbox[1] < by1 + 8.0 and img.bbox[3] <= cap_bbox[1] + 18.0:
            hits.append(ii)
    return hits


def _embedded_alt_entry(img: ExtractedImage) -> dict[str, Any]:
    return {
        "xref": img.xref,
        "width": img.width,
        "height": img.height,
        "bbox": list(img.bbox),
    }


# ---------------------------------------------------------------------------
# Table region detection & rendering
# ---------------------------------------------------------------------------


def _score_table_candidate_blocks(cluster: list[TextBlock], gap: float) -> float:
    if not cluster:
        return -1.0
    total_lines = 0
    short_lines = 0
    num_tokens = 0
    total_tokens = 0
    for blk in cluster:
        for ln in blk.lines:
            total_lines += 1
            t = ln.text.strip()
            if len(t) <= 45:
                short_lines += 1
            toks = t.split()
            total_tokens += len(toks)
            num_tokens += sum(1 for tok in toks if re.search(r"\d", tok))
    if total_lines == 0:
        return -1.0
    short_ratio = short_lines / total_lines
    num_ratio = num_tokens / max(total_tokens, 1)
    return (
        len(cluster) * 1.5
        + total_lines * 0.5
        + short_ratio * 4.0
        + num_ratio * 4.0
        - gap * 0.04
    )


def _find_table_cluster_in_direction(
    blocks: list[TextBlock],
    tc: Caption,
    col_x0: float,
    col_x1: float,
    page_h: float,
    direction: str,
) -> tuple[pymupdf.Rect | None, float]:
    """Find nearest cluster of short/numeric text blocks below or above a Table caption."""
    col_box = (col_x0, 0.0, col_x1, page_h)
    region_w = col_x1 - col_x0

    if direction == "below":
        cands = [
            b
            for b in blocks
            if b.bbox[1] >= tc.bbox[3] - 2.0
            and _horiz_overlap_ratio(b.bbox, col_box) >= 0.2
            and not _is_running_header(b, page_h)
        ]
        cands.sort(key=lambda b: b.bbox[1])
        anchor = tc.bbox[3]
    else:
        cands = [
            b
            for b in blocks
            if b.bbox[3] <= tc.bbox[1] + 2.0
            and _horiz_overlap_ratio(b.bbox, col_box) >= 0.2
            and not _is_running_header(b, page_h)
        ]
        cands.sort(key=lambda b: b.bbox[3], reverse=True)
        anchor = tc.bbox[1]

    cluster: list[TextBlock] = []
    prev_edge = anchor
    first_gap = 999.0

    for blk in cands:
        first_line = blk.lines[0].text if blk.lines else blk.text.splitlines()[0]
        if _looks_like_caption_match(first_line, FIGURE_CAPTION_RE) or _looks_like_caption_match(
            first_line, TABLE_CAPTION_RE
        ):
            break
        if SECTION_HEADING_RE.match(first_line) and len(blk.text) >= 10:
            break
        gap = (blk.bbox[1] - prev_edge) if direction == "below" else (prev_edge - blk.bbox[3])
        max_gap = 55.0 if not cluster else 30.0
        if gap > max_gap:
            break
        # Stop at obvious body prose paragraphs
        bw = blk.bbox[2] - blk.bbox[0]
        if len(blk.text) >= 140 and bw >= region_w * 0.75 and len(blk.lines) >= 3:
            break
        if not cluster:
            first_gap = max(0.0, gap)
        cluster.append(blk)
        prev_edge = blk.bbox[3] if direction == "below" else blk.bbox[1]

    if not cluster:
        return None, -1.0

    score = _score_table_candidate_blocks(cluster, first_gap)
    x0 = min(b.bbox[0] for b in cluster) - TABLE_PADDING_PT
    y0 = min(b.bbox[1] for b in cluster) - TABLE_PADDING_PT
    x1 = max(b.bbox[2] for b in cluster) + TABLE_PADDING_PT
    y1 = max(b.bbox[3] for b in cluster) + TABLE_PADDING_PT
    # Never include the caption itself
    if direction == "below":
        y0 = max(y0, tc.bbox[3] + 0.5)
    else:
        y1 = min(y1, tc.bbox[1] - 0.5)
    if (x1 - x0) < 40.0 or (y1 - y0) < 18.0:
        return None, -1.0
    return pymupdf.Rect(x0, y0, x1, y1), score


def _extract_tables_for_page(
    page: pymupdf.Page,
    tab_caps: list[Caption],
    blocks: list[TextBlock],
    out_dir: Path,
    used_names: set[str],
    dpi: int,
) -> list[dict[str, Any]]:
    if not tab_caps:
        return []

    detected_rects: list[tuple[float, float, float, float]] = []
    try:
        tf = page.find_tables()
        for tbl in tf.tables:
            detected_rects.append(tuple(float(v) for v in tbl.bbox))
    except Exception:
        detected_rects = []

    used_tbl_idxs: set[int] = set()
    results: list[dict[str, Any]] = []
    page_rect = page.rect
    zoom = dpi / 72.0

    for tc in tab_caps:
        col_x0, col_x1 = _column_zone_for_caption(page, tc, blocks)
        col_box = (col_x0, 0.0, col_x1, page_rect.height)

        best_clip: pymupdf.Rect | None = None
        confidence = "low"
        method = "none"

        # 1. Prefer PyMuPDF find_tables() bbox matched to caption
        best_score: float | None = None
        best_idx: int | None = None
        best_dir: str | None = None
        for ti, tr in enumerate(detected_rects):
            if ti in used_tbl_idxs:
                continue
            if _horiz_overlap_ratio(tr, col_box) < 0.2:
                continue
            if tr[1] >= tc.bbox[3] - 6.0:
                gap = max(0.0, tr[1] - tc.bbox[3])
                if gap <= 80.0:
                    score = gap
                    if best_score is None or score < best_score:
                        best_score, best_idx, best_dir = score, ti, "below"
            elif tr[3] <= tc.bbox[1] + 6.0:
                gap = max(0.0, tc.bbox[1] - tr[3])
                if gap <= 80.0:
                    score = gap + 10.0  # slight preference for below when tied
                    if best_score is None or score < best_score:
                        best_score, best_idx, best_dir = score, ti, "above"

        if best_idx is not None:
            used_tbl_idxs.add(best_idx)
            tr = detected_rects[best_idx]
            x0 = max(page_rect.x0, tr[0] - TABLE_PADDING_PT)
            y0 = max(page_rect.y0, tr[1] - TABLE_PADDING_PT)
            x1 = min(page_rect.x1, tr[2] + TABLE_PADDING_PT)
            y1 = min(page_rect.y1, tr[3] + TABLE_PADDING_PT)
            if best_dir == "below":
                y0 = max(y0, tc.bbox[3] + 0.5)
            else:
                y1 = min(y1, tc.bbox[1] - 0.5)
            if (x1 - x0) >= 40.0 and (y1 - y0) >= 18.0:
                best_clip = pymupdf.Rect(x0, y0, x1, y1)
                confidence = "high"
                method = "find_tables"

        # 2. Fallback: nearest text-block cluster with short lines/numbers
        if best_clip is None:
            below_rect, below_score = _find_table_cluster_in_direction(
                blocks, tc, col_x0, col_x1, page_rect.height, "below"
            )
            above_rect, above_score = _find_table_cluster_in_direction(
                blocks, tc, col_x0, col_x1, page_rect.height, "above"
            )
            if below_rect is not None and (above_rect is None or below_score >= above_score):
                best_clip = below_rect & page_rect
                confidence = "high" if below_score >= 6.5 else "low"
                method = "text_cluster"
            elif above_rect is not None:
                best_clip = above_rect & page_rect
                confidence = "high" if above_score >= 6.5 else "low"
                method = "text_cluster"

        if best_clip is not None and best_clip.width >= 30.0 and best_clip.height >= 16.0:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=best_clip, alpha=False)
            fname = _unique_filename(out_dir, f"table-{tc.number}-p{tc.page}", used_names)
            (out_dir / fname).write_bytes(pix.tobytes("png"))
            results.append(
                {
                    "label": tc.label,
                    "caption": tc.text,
                    "page": tc.page,
                    "file": fname,
                    "width": pix.width,
                    "height": pix.height,
                    "bbox": [
                        round(float(best_clip.x0), 2),
                        round(float(best_clip.y0), 2),
                        round(float(best_clip.x1), 2),
                        round(float(best_clip.y1), 2),
                    ],
                    "confidence": confidence,
                    "method": method,
                }
            )
        else:
            results.append(
                {
                    "label": tc.label,
                    "caption": tc.text,
                    "page": tc.page,
                    "file": None,
                    "width": 0,
                    "height": 0,
                    "bbox": None,
                    "confidence": "low",
                    "method": "none",
                }
            )

    return results


def _score_figure_for_dedupe(fig: dict[str, Any]) -> tuple[int, int, int, int, int]:
    """Score a captioned figure entry so real figure captions beat prose false positives."""
    caption = str(fig.get("caption") or "").strip()
    m = FIGURE_CAPTION_RE.match(caption)
    has_punct = 1 if (m and m.group(3)) else 0
    not_prose_verb = 1
    if m and not has_punct:
        rest = caption[m.end() :].lstrip()
        first_word_m = re.match(r"([A-Za-z]+)", rest)
        if first_word_m and first_word_m.group(1).lower() in _PROSE_VERBS:
            not_prose_verb = 0
    has_embedded = 1 if (fig.get("source") == "embedded" or fig.get("embedded_alternatives")) else 0
    not_fallback = 0 if fig.get("region_fallback") else 1
    area = int(fig.get("width", 0)) * int(fig.get("height", 0))
    return (has_punct, not_prose_verb, has_embedded, not_fallback, area)


def _dedupe_figure_labels(
    figures: list[dict[str, Any]],
    rejected: list[dict[str, Any]],
    out_dir: Path,
) -> list[dict[str, Any]]:
    """Deduplicate identical non-empty figure labels across same/different pages.

    Keeps the entry whose region/caption scores highest and rejects the rest
    with reason ``duplicate_label``, removing their emitted PNG files.
    """
    best_by_label: dict[str, int] = {}
    to_reject: set[int] = set()

    for idx, fig in enumerate(figures):
        label = fig.get("figure_label")
        if not label:
            continue
        key = str(label).strip().lower()
        if key not in best_by_label:
            best_by_label[key] = idx
            continue
        prev_idx = best_by_label[key]
        if _score_figure_for_dedupe(fig) > _score_figure_for_dedupe(figures[prev_idx]):
            to_reject.add(prev_idx)
            best_by_label[key] = idx
        else:
            to_reject.add(idx)

    if not to_reject:
        return figures

    kept: list[dict[str, Any]] = []
    for idx, fig in enumerate(figures):
        if idx in to_reject:
            fname = fig.get("file")
            if fname:
                png_path = out_dir / str(fname)
                if png_path.is_file():
                    try:
                        png_path.unlink()
                    except OSError:
                        pass
            rejected.append(
                {
                    "page": fig.get("page"),
                    "xref": None,
                    "width": fig.get("width", 0),
                    "height": fig.get("height", 0),
                    "bbox": fig.get("bbox"),
                    "reason": "duplicate_label",
                    "sha256": None,
                }
            )
        else:
            kept.append(fig)
    return kept


def _unique_filename(out_dir: Path, base: str, used_names: set[str]) -> str:
    candidate = f"{base}.png"
    counter = 2
    while candidate in used_names:
        candidate = f"{base}-{counter}.png"
        counter += 1
    used_names.add(candidate)
    return candidate


# ---------------------------------------------------------------------------
# Main extraction pipeline
# ---------------------------------------------------------------------------


def extract_figures_from_pdf(
    pdf_path: Path,
    out_dir: Path,
    *,
    paper_id: str,
    doi: str | None = None,
    pdf_source: str = "",
    dpi: int = DEFAULT_DPI,
) -> dict[str, Any]:
    """Extract figures, rendered table regions, and captions from ``pdf_path``.

    Writes PNG files and ``manifest.json`` into ``out_dir`` and returns the manifest dict.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    try:
        total_pages = len(doc)
        all_images: list[ExtractedImage] = []
        all_img_rects_by_page: dict[int, list[tuple[float, float, float, float]]] = {}
        pages_by_hash: dict[str, set[int]] = {}
        page_blocks_map: dict[int, list[TextBlock]] = {}
        page_fig_caps: dict[int, list[Caption]] = {}
        page_tab_caps: dict[int, list[Caption]] = {}
        page_heights: dict[int, float] = {}

        # Pass 1: gather embedded images (for cross-page duplicate detection) & captions
        for page_idx in range(total_pages):
            page_num = page_idx + 1
            page = doc[page_idx]
            page_heights[page_num] = float(page.rect.height)

            blocks = _extract_page_text_blocks(page, page_num)
            page_blocks_map[page_num] = blocks
            fig_caps, tab_caps = detect_captions(blocks, page_num)
            page_fig_caps[page_num] = fig_caps
            page_tab_caps[page_num] = tab_caps

            seen_xrefs: set[int] = set()
            page_rects: list[tuple[float, float, float, float]] = []
            for info in page.get_images(full=True):
                xref = int(info[0])
                smask = int(info[1]) if len(info) > 1 else 0
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                try:
                    raw_info = doc.extract_image(xref)
                except Exception:
                    continue
                if not raw_info or not raw_info.get("image"):
                    continue
                raw_bytes = raw_info["image"]
                width = int(raw_info.get("width", 0))
                height = int(raw_info.get("height", 0))
                ext = str(raw_info.get("ext", "")).lower()
                sha256 = hashlib.sha256(raw_bytes).hexdigest()

                rects = page.get_image_rects(xref)
                if rects:
                    best_r = max(rects, key=lambda r: max(0.0, r.width) * max(0.0, r.height))
                    bbox = (
                        round(float(best_r.x0), 2),
                        round(float(best_r.y0), 2),
                        round(float(best_r.x1), 2),
                        round(float(best_r.y1), 2),
                    )
                    for r in rects:
                        rw, rh = float(r.width), float(r.height)
                        if rw >= 4.0 and rh >= 4.0:
                            page_rects.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
                else:
                    bbox = (0.0, 0.0, 0.0, 0.0)

                pages_by_hash.setdefault(sha256, set()).add(page_num)
                all_images.append(
                    ExtractedImage(
                        page=page_num,
                        xref=xref,
                        smask=smask,
                        width=width,
                        height=height,
                        bbox=bbox,
                        ext=ext,
                        raw_bytes=raw_bytes,
                        sha256=sha256,
                    )
                )
            all_img_rects_by_page[page_num] = page_rects

        # Pass 2: filter obvious junk images before matching
        kept_by_page: dict[int, list[ExtractedImage]] = {}
        header_floor_by_page: dict[int, float] = {}
        rejected_header_xrefs_by_page: dict[int, set[int]] = {}
        rejected: list[dict[str, Any]] = []

        for img in all_images:
            reason = _check_junk_reason(img, pages_by_hash, total_pages, page_heights[img.page])
            if reason:
                rejected.append(
                    {
                        "page": img.page,
                        "xref": img.xref,
                        "width": img.width,
                        "height": img.height,
                        "bbox": list(img.bbox),
                        "reason": reason,
                        "sha256": img.sha256,
                    }
                )
                if reason.startswith(("repeated_across_pages", "banner_header_strip")):
                    rejected_header_xrefs_by_page.setdefault(img.page, set()).add(img.xref)
                    if img.bbox[3] > 0 and img.bbox[3] <= page_heights[img.page] * 0.12:
                        header_floor_by_page[img.page] = max(
                            header_floor_by_page.get(img.page, 0.0), img.bbox[3] + 6.0
                        )
            else:
                kept_by_page.setdefault(img.page, []).append(img)

        # Remove repeated/banner header image rects from region bbox computation
        for page_num, bad_xrefs in rejected_header_xrefs_by_page.items():
            page = doc[page_num - 1]
            bad_rects: list[tuple[float, float, float, float]] = []
            for xref in bad_xrefs:
                for r in page.get_image_rects(xref):
                    bad_rects.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1)))
            if bad_rects:
                all_img_rects_by_page[page_num] = [
                    r for r in all_img_rects_by_page.get(page_num, []) if r not in bad_rects
                ]

        figures: list[dict[str, Any]] = []
        all_tables: list[dict[str, Any]] = []
        used_names: set[str] = set()
        seq_counter = 1
        captions_detected = 0
        captions_matched = 0
        rendered_regions = 0
        zoom = dpi / 72.0

        # Pass 3: extract one image per captioned figure + extract tables
        for page_idx in range(total_pages):
            page_num = page_idx + 1
            page = doc[page_idx]
            page_imgs = kept_by_page.get(page_num, [])
            page_caps = page_fig_caps.get(page_num, [])
            tab_caps = page_tab_caps.get(page_num, [])
            blocks = page_blocks_map.get(page_num, [])
            page_drawings = _extract_page_drawing_rects(page) if page_caps else []
            page_all_img_rects = all_img_rects_by_page.get(page_num, [])
            captions_detected += len(page_caps)

            used_img_idxs: set[int] = set()
            sub_image_idxs: set[int] = set()
            captioned_regions: list[tuple[float, float, float, float]] = []

            for cap in page_caps:
                col_x0, col_x1 = _column_zone_for_caption(page, cap, blocks)
                col_w = col_x1 - col_x0

                clip, band_bbox = _compute_figure_band_and_region(
                    page,
                    cap,
                    blocks,
                    page_all_img_rects,
                    page_drawings,
                    col_x0,
                    col_x1,
                    header_floor=header_floor_by_page.get(page_num, 0.0),
                )
                region_img_idxs = _images_in_region(page_imgs, band_bbox, cap.bbox)
                region_imgs = [page_imgs[i] for i in region_img_idxs]
                alts = [_embedded_alt_entry(im) for im in region_imgs]

                # Mark all images in this caption's region as belonging to it (so none emit as duplicates)
                for ii in region_img_idxs:
                    used_img_idxs.add(ii)
                    sub_image_idxs.add(ii)

                # Decision: keep native embedded image ONLY when:
                # 1. exactly one kept embedded image matches the caption region
                # 2. it spans >= 60% of column width
                # 3. no other kept image shares the page region
                use_embedded = False
                if len(region_imgs) == 1:
                    only_img = region_imgs[0]
                    only_w = only_img.bbox[2] - only_img.bbox[0]
                    if only_w >= EMBEDDED_MIN_COL_FRACTION * col_w:
                        # Check no other kept image overlaps this image's bbox/band
                        other_overlap = False
                        for oi, oimg in enumerate(page_imgs):
                            if oi == region_img_idxs[0]:
                                continue
                            if _rects_overlap_area(oimg.bbox, only_img.bbox) > 10.0:
                                other_overlap = True
                                break
                        if not other_overlap:
                            use_embedded = True

                if use_embedded:
                    img = region_imgs[0]
                    captions_matched += 1
                    png_bytes = _extract_png_bytes(
                        doc, img.xref, img.smask, {"ext": img.ext, "image": img.raw_bytes}
                    )
                    fname = _unique_filename(out_dir, f"fig-{cap.number}-p{page_num}", used_names)
                    (out_dir / fname).write_bytes(png_bytes)
                    captioned_regions.append(img.bbox)
                    figures.append(
                        {
                            "file": fname,
                            "figure_label": cap.label,
                            "caption": cap.text,
                            "page": page_num,
                            "width": img.width,
                            "height": img.height,
                            "source": "embedded",
                            "rendered_region": False,
                            "region_fallback": False,
                            "bbox": list(img.bbox),
                            "embedded_alternatives": alts,
                        }
                    )
                elif clip is not None:
                    captions_matched += 1
                    rendered_regions += 1
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
                    fname = _unique_filename(out_dir, f"fig-{cap.number}-p{page_num}", used_names)
                    (out_dir / fname).write_bytes(pix.tobytes("png"))
                    clip_bbox = (
                        round(float(clip.x0), 2),
                        round(float(clip.y0), 2),
                        round(float(clip.x1), 2),
                        round(float(clip.y1), 2),
                    )
                    captioned_regions.append(clip_bbox)
                    figures.append(
                        {
                            "file": fname,
                            "figure_label": cap.label,
                            "caption": cap.text,
                            "page": page_num,
                            "width": pix.width,
                            "height": pix.height,
                            "source": "rendered_region",
                            "rendered_region": True,
                            "region_fallback": False,
                            "bbox": list(clip_bbox),
                            "embedded_alternatives": alts,
                        }
                    )
                elif region_imgs:
                    # Region detection failed: fall back to largest embedded match and flag it
                    img = max(
                        region_imgs,
                        key=lambda im: (im.bbox[2] - im.bbox[0]) * (im.bbox[3] - im.bbox[1]),
                    )
                    captions_matched += 1
                    png_bytes = _extract_png_bytes(
                        doc, img.xref, img.smask, {"ext": img.ext, "image": img.raw_bytes}
                    )
                    fname = _unique_filename(out_dir, f"fig-{cap.number}-p{page_num}", used_names)
                    (out_dir / fname).write_bytes(png_bytes)
                    captioned_regions.append(img.bbox)
                    figures.append(
                        {
                            "file": fname,
                            "figure_label": cap.label,
                            "caption": cap.text,
                            "page": page_num,
                            "width": img.width,
                            "height": img.height,
                            "source": "embedded",
                            "rendered_region": False,
                            "region_fallback": True,
                            "bbox": list(img.bbox),
                            "embedded_alternatives": alts,
                        }
                    )
                else:
                    rejected.append(
                        {
                            "page": page_num,
                            "xref": None,
                            "width": 0,
                            "height": 0,
                            "bbox": list(cap.bbox),
                            "reason": f"rendered_region_too_small ({cap.label})",
                            "sha256": None,
                        }
                    )

            # Log rejected sub-images belonging to captioned figures
            for ii, img in enumerate(page_imgs):
                if ii in sub_image_idxs:
                    # Only log images that were NOT emitted directly as the sole embedded file
                    emitted_as_primary = any(
                        f["page"] == page_num
                        and f["source"] == "embedded"
                        and f["bbox"] == list(img.bbox)
                        and len(f.get("embedded_alternatives", [])) == 1
                        for f in figures
                    )
                    if not emitted_as_primary:
                        rejected.append(
                            {
                                "page": page_num,
                                "xref": img.xref,
                                "width": img.width,
                                "height": img.height,
                                "bbox": list(img.bbox),
                                "reason": "sub_image_of_captioned_figure",
                                "sha256": img.sha256,
                            }
                        )
                    continue

                # Unmatched kept embedded image
                aspect = (img.width / img.height) if img.height > 0 else 0.0
                if aspect > BANNER_ASPECT_RATIO or (aspect > 0 and aspect < (1.0 / BANNER_ASPECT_RATIO)):
                    rejected.append(
                        {
                            "page": page_num,
                            "xref": img.xref,
                            "width": img.width,
                            "height": img.height,
                            "bbox": list(img.bbox),
                            "reason": f"banner_header_strip (aspect={aspect:.2f})",
                            "sha256": img.sha256,
                        }
                    )
                    continue

                if page_caps or tab_caps:
                    # Captions exist on this page -> do not emit unmatched images as figures
                    is_inside_fig = any(_rects_overlap_area(img.bbox, cr) > 10.0 for cr in captioned_regions)
                    rejected.append(
                        {
                            "page": page_num,
                            "xref": img.xref,
                            "width": img.width,
                            "height": img.height,
                            "bbox": list(img.bbox),
                            "reason": "sub_image_of_captioned_figure" if is_inside_fig else "unmatched",
                            "sha256": img.sha256,
                        }
                    )
                    continue

                # No caption on this page: keep ONLY if image is genuinely large
                bbox_w = max(0.0, img.bbox[2] - img.bbox[0])
                bbox_h = max(0.0, img.bbox[3] - img.bbox[1])
                is_large = (
                    img.width >= LARGE_UNCAPTIONED_MIN_PX_W
                    and img.height >= LARGE_UNCAPTIONED_MIN_PX_H
                    and bbox_w >= page.rect.width * LARGE_UNCAPTIONED_MIN_COL_FRACTION
                    and bbox_h >= LARGE_UNCAPTIONED_MIN_HEIGHT_PT
                )
                if is_large:
                    png_bytes = _extract_png_bytes(
                        doc, img.xref, img.smask, {"ext": img.ext, "image": img.raw_bytes}
                    )
                    fname = _unique_filename(out_dir, f"fig-{seq_counter}-p{page_num}", used_names)
                    seq_counter += 1
                    (out_dir / fname).write_bytes(png_bytes)
                    figures.append(
                        {
                            "file": fname,
                            "figure_label": None,
                            "caption": None,
                            "page": page_num,
                            "width": img.width,
                            "height": img.height,
                            "source": "embedded",
                            "rendered_region": False,
                            "region_fallback": False,
                            "bbox": list(img.bbox),
                            "embedded_alternatives": [_embedded_alt_entry(img)],
                        }
                    )
                else:
                    rejected.append(
                        {
                            "page": page_num,
                            "xref": img.xref,
                            "width": img.width,
                            "height": img.height,
                            "bbox": list(img.bbox),
                            "reason": "unmatched",
                            "sha256": img.sha256,
                        }
                    )

            # Extract rendered table regions on this page
            if tab_caps:
                all_tables.extend(
                    _extract_tables_for_page(page, tab_caps, blocks, out_dir, used_names, dpi)
                )

        figures = _dedupe_figure_labels(figures, rejected, out_dir)
        rendered_regions = sum(1 for f in figures if f.get("rendered_region"))

        manifest: dict[str, Any] = {
            "paper_id": paper_id,
            "doi": doi,
            "pdf_source": pdf_source,
            "pdf_cache_path": str(pdf_path),
            "page_count": total_pages,
            "dpi": dpi,
            "extracted_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "figures": figures,
            "rejected": rejected,
            "tables": all_tables,
            "summary": {
                "figures_kept": len(figures),
                "figures_rejected": len(rejected),
                "captions_detected": captions_detected,
                "captions_matched": captions_matched,
                "rendered_regions": rendered_regions,
                "tables_found": len(all_tables),
                "tables_rendered": sum(1 for t in all_tables if t.get("file")),
            },
        }
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return manifest
    finally:
        doc.close()


def extract_paper_figures(
    db_path: str | Path,
    paper_ref: str,
    out_dir: str | Path,
    *,
    pdf_cache_dir: str | Path | None = None,
    timeout: int = pra.DEFAULT_TIMEOUT_SECONDS,
    dpi: int = DEFAULT_DPI,
) -> dict[str, Any]:
    """Lookup paper in SQLite, download/cache PDF safely, extract figures and manifest."""
    db_p = Path(db_path)
    out_p = Path(out_dir)
    cache_p = Path(pdf_cache_dir) if pdf_cache_dir else (db_p.parent / "pdfs")

    conn = pra.connect_db(db_p)
    try:
        paper = pra.find_paper(conn, paper_ref)
        if not paper:
            raise LookupError(f"Paper not found in database: {paper_ref}")
        paper_id = str(paper["paper_id"])
        doi = str(paper["doi"]) if paper["doi"] else None
        pdf_path, final_source, _used_cache = ensure_paper_pdf(
            paper, cache_p, timeout=timeout, max_bytes=pra.DEFAULT_MAX_PDF_BYTES
        )
    finally:
        conn.close()

    return extract_figures_from_pdf(
        pdf_path,
        out_p,
        paper_id=paper_id,
        doi=doi,
        pdf_source=final_source,
        dpi=dpi,
    )
