"""Tests for paper-research-assistant (pra.py v1), including adversarial checks."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pra  # noqa: E402


SAMPLE_PAPER_TEXT = """\
=== PAGE 1 ===
Abstract
We present a surrogate model for steady incompressible laminar flow past a circular cylinder.
The dataset comprises 1,200 CFD simulations across Reynolds numbers from 10 to 200.

1. Introduction
Predicting pressure and velocity fields around bluff bodies is computationally expensive.
Traditional finite volume solvers require substantial runtime per geometry variation.

=== PAGE 2 ===
2. Methods
We train a physics-informed neural network with 4 hidden layers and 64 neurons per layer.
Sampling uses Latin Hypercube Sampling (LHS) with fixed design points across the domain.
Inputs are Reynolds number and cylinder diameter. Outputs are scalar drag coefficient and
2D pressure field.

=== PAGE 3 ===
3. Validation and Results
On the held-out test split of 240 cases, the model achieves an RMSE of 0.0145 and an R2 of
0.992 for drag coefficient prediction.

4. Limitations
The current study assumes two-dimensional steady flow and does not model turbulence.
"""


def _build_minimal_pdf(pages: list[str]) -> bytes:
    """Build a valid multi-page PDF with extractable Helvetica text (no external deps)."""

    def _pdf_escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")  # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        stream_parts = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
        for i, line in enumerate(lines):
            esc = _pdf_escape(line)
            if i == 0:
                stream_parts.append(f"({esc}) Tj")
            else:
                stream_parts.append(f"T* ({esc}) Tj")
        stream_parts.append("ET")
        stream = "\n".join(stream_parts).encode("latin-1", errors="replace")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )
    objects[catalog_id - 1] = (
        f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


@pytest.fixture()
def ingested_text_db(tmp_path: Path) -> tuple[Path, str]:
    db_path = tmp_path / "papers.db"
    txt_path = tmp_path / "sample_paper.txt"
    txt_path.write_text(SAMPLE_PAPER_TEXT, encoding="utf-8")
    paper_id, *_ = pra.ingest_source(
        db_path=db_path,
        source=str(txt_path),
        access_level="full",
        doi="10.1234/cylinder.2026",
        title="Surrogate Modeling for Laminar Cylinder Flow",
        authors="Doe et al.",
        year="2026",
        venue="Journal of Test Mechanics",
        category="CFD Surrogate",
        embedder_choice="none",
    )
    return db_path, paper_id


# ---------------------------------------------------------------------------
# Adversarial verification tests
# ---------------------------------------------------------------------------


def test_adversarial_invented_number_flagged(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    results, _, _ = pra.search_db(db_path, "RMSE drag coefficient", paper_ref=paper_id, top_k=1)
    assert results
    c = results[0].chunk

    draft = tmp_path / "draft_invented_num.md"
    draft.write_text(
        f"The model achieves an RMSE of 0.0999 on the held-out test split [{c.chunk_id} p.{c.page_start}].\n",
        encoding="utf-8",
    )
    _, violations, _ = pra.verify_draft(db_path, paper_id, draft)
    kinds = {v.kind for v in violations}
    assert "invented_number" in kinds or "unverified_number" in kinds or any(
        "0.0999" in v.reason for v in violations
    )

    proc = subprocess.run(
        [sys.executable, str(ROOT / "pra.py"), "verify", "--db", str(db_path), "--paper", paper_id, "--draft", str(draft)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "0.0999" in proc.stdout or "0.0999" in proc.stderr


def test_adversarial_uncited_factual_claim_flagged(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    draft = tmp_path / "draft_uncited.md"
    draft.write_text(
        "The neural network converges faster than traditional finite volume solvers.\n",
        encoding="utf-8",
    )
    _, violations, _ = pra.verify_draft(db_path, paper_id, draft)
    assert violations
    assert any("citation" in v.kind or "uncited" in v.kind for v in violations)

    proc = subprocess.run(
        [sys.executable, str(ROOT / "pra.py"), "verify", "--db", str(db_path), "--paper", paper_id, "--draft", str(draft)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0


def test_adversarial_nonexistent_chunk_citation_flagged(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    draft = tmp_path / "draft_bad_cite.md"
    draft.write_text(
        "The model uses a physics-informed neural network [C9999 p.99].\n",
        encoding="utf-8",
    )
    _, violations, _ = pra.verify_draft(db_path, paper_id, draft)
    assert any(v.kind == "nonexistent_citation" and "C9999" in v.reason for v in violations)


def test_page_mismatch_citation_flagged(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    with pra.connect_db(db_path) as conn:
        chunks = pra.load_chunks(conn, paper_id=paper_id)
    first = chunks[0]
    wrong_page = first.page_end + 5

    draft = tmp_path / "draft_wrong_page.md"
    draft.write_text(
        f"This claim references the wrong page [{first.chunk_id} p.{wrong_page}].\n",
        encoding="utf-8",
    )
    _, violations, _ = pra.verify_draft(db_path, paper_id, draft)
    assert any(v.kind == "page_mismatch" for v in violations)


def test_absent_question_returns_not_stated(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    ans = pra.answer_question(
        db_path=db_path,
        paper_ref=paper_id,
        question="What was the GPU model and wall-clock training electricity cost in kWh?",
    )
    assert ans["answer"] == "Not stated in the paper"

    md_text = pra.export_template(db_path=db_path, paper_ref=paper_id)
    assert "Not stated in the paper" in md_text
    # Ensure all 16 dataset column labels appear
    for col_name, _, _ in pra.DATASET_COLUMNS:
        assert col_name in md_text
    # Unmodified skeleton must pass mechanical verification out of the box
    out_md = tmp_path / "export.md"
    out_md.write_text(md_text, encoding="utf-8")
    _, violations, _ = pra.verify_draft(db_path, paper_id, out_md)
    assert violations == []


def test_valid_grounded_draft_and_not_stated_passes(ingested_text_db: tuple[Path, str], tmp_path: Path) -> None:
    db_path, paper_id = ingested_text_db
    with pra.connect_db(db_path) as conn:
        chunks = pra.load_chunks(conn, paper_id=paper_id)
    c1 = next(c for c in chunks if "1,200" in c.text)
    c_val = next(c for c in chunks if "0.0145" in c.text)

    draft = tmp_path / "draft_valid.md"
    draft.write_text(
        f"# Extraction Notes\n\n"
        f"- The dataset comprises 1200 CFD simulations [{c1.chunk_id} p.{c1.page_start}].\n"
        f"- On the held-out test split of 240 cases, RMSE is 0.0145 and R2 is 0.992 [{c_val.chunk_id} p.{c_val.page_start}].\n"
        f"- Not stated in the paper\n",
        encoding="utf-8",
    )
    units_checked, violations, _ = pra.verify_draft(db_path, paper_id, draft)
    assert units_checked >= 2
    assert violations == []


def test_labelled_not_stated_exemption_and_strict_checks(
    ingested_text_db: tuple[Path, str], tmp_path: Path
) -> None:
    db_path, paper_id = ingested_text_db

    # Valid labelled Not-stated variants must pass with 0 violations.
    valid = tmp_path / "labelled_ns_valid.md"
    valid.write_text(
        "# Metadata\n\n"
        "- Year: Not stated in the paper\n"
        "- **Venue:** Not stated in the paper\n"
        "- **DOI**: Not stated in the paper.\n"
        "Code URL: Not stated in the paper\n"
        "* CFD solver details (mesh, residuals): Not stated in the paper\n",
        encoding="utf-8",
    )
    _, violations, _ = pra.verify_draft(db_path, paper_id, valid)
    assert violations == []

    # Broken chunk IDs and extra factual text after it must still be flagged.
    bad = tmp_path / "labelled_ns_bad.md"
    bad.write_text(
        "# Metadata\n\n"
        "- Year: Not stated in the paper [C9999 p.99]\n"
        "- Venue: Not stated in the paper, possibly arXiv preprint\n"
        "- DOI: Not stated in the paper (estimated 2026)\n",
        encoding="utf-8",
    )
    _, bad_violations, _ = pra.verify_draft(db_path, paper_id, bad)
    by_line: dict[int, set[str]] = {}
    for v in bad_violations:
        by_line.setdefault(v.line_no, set()).add(v.kind)

    assert "nonexistent_citation" in by_line.get(3, set())
    assert "uncited_claim" in by_line.get(4, set())
    assert "uncited_claim" in by_line.get(5, set())
    assert "uncited_number" in by_line.get(5, set())


# ---------------------------------------------------------------------------
# Ingest + search round-trips (PDF & text) + embedding modes
# ---------------------------------------------------------------------------


def test_pdf_ingest_and_search_round_trip(tmp_path: Path) -> None:
    pdf_bytes = _build_minimal_pdf(
        [
            "Abstract\nWe simulate turbulent pipe flow across 500 DNS runs at Reynolds number 4000.",
            "2. Validation\nThe surrogate attains a test MAE of 0.023 on wall shear stress.",
        ]
    )
    pdf_path = tmp_path / "pipe_flow.pdf"
    pdf_path.write_bytes(pdf_bytes)
    db_path = tmp_path / "pdf.db"

    paper_id, chunks, extractor, emb_model, emb_kind, _ = pra.ingest_source(
        db_path=db_path,
        source=str(pdf_path),
        access_level="full",
        title="Turbulent Pipe Flow Surrogate",
        embedder_choice="none",
    )
    assert len(chunks) >= 1
    assert extractor in ("pypdf", "pymupdf")
    assert emb_kind == "none"
    assert emb_model == "none (bm25-only)"

    results, mode, _ = pra.search_db(db_path, "test MAE wall shear stress", paper_ref=paper_id, top_k=3)
    assert results
    assert mode == "bm25-only (agent-embeddings-absent)"
    top = results[0].chunk
    assert "0.023" in top.text
    assert top.page_start <= 2 <= top.page_end


def test_fastembed_semantic_round_trip(tmp_path: Path) -> None:
    """Deprecated optional fallback (NOT approved as final): explicit --mode vector only."""
    pytest.importorskip("fastembed")
    txt_path = tmp_path / "semantic.txt"
    txt_path.write_text(SAMPLE_PAPER_TEXT, encoding="utf-8")
    db_path = tmp_path / "semantic.db"

    paper_id, chunks, _, emb_model, emb_kind, _ = pra.ingest_source(
        db_path=db_path,
        source=str(txt_path),
        access_level="full",
        title="Semantic Test Paper",
        embedder_choice="fastembed",
    )
    assert len(chunks) >= 1
    assert emb_model == pra.DEFAULT_FASTEMBED_MODEL
    assert emb_kind == "semantic"

    # Without agent embeddings, default hybrid mode must NOT silently use bge-small.
    _, hybrid_mode, note = pra.search_db(
        db_path, "drag prediction", paper_ref=paper_id, top_k=2, mode="hybrid"
    )
    assert hybrid_mode == "bm25-only (agent-embeddings-absent)"
    assert note and "absent" in note.lower()

    # Legacy fallback works only when explicitly requested via --mode vector.
    results, vec_mode, _ = pra.search_db(
        db_path, "how accurate is the drag prediction on unseen data", paper_ref=paper_id, top_k=2, mode="vector"
    )
    assert results
    assert vec_mode == "vector(semantic)"
    assert any("0.0145" in r.chunk.text or "0.992" in r.chunk.text for r in results)


def test_metadata_only_access_level_gating(tmp_path: Path) -> None:
    txt_path = tmp_path / "meta.txt"
    txt_path.write_text(SAMPLE_PAPER_TEXT, encoding="utf-8")
    db_path = tmp_path / "meta.db"

    paper_id, *_ = pra.ingest_source(
        db_path=db_path,
        source=str(txt_path),
        access_level="metadata",
        title="Metadata Only Paper",
        embedder_choice="none",
    )
    text = pra.export_template(db_path=db_path, paper_ref=paper_id)
    assert "metadata" in text.lower()
    assert "Not stated in the paper" in text
    assert "0.0145" not in text


def test_url_safety_rejects_non_public_and_non_http() -> None:
    with pytest.raises(ValueError):
        pra._validate_public_http_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        pra._validate_public_http_url("http://localhost/paper.pdf")
    with pytest.raises(ValueError):
        pra._validate_public_http_url("http://127.0.0.1/paper.pdf")
    with pytest.raises(ValueError):
        pra._validate_public_http_url("http://192.168.1.10/paper.pdf")


# ---------------------------------------------------------------------------
# Agent-embedding tests (export, import validation, agent-mode search)
# ---------------------------------------------------------------------------


def _make_synthetic_agent_records(export_jsonl: Path) -> list[dict[str, object]]:
    import json

    records: list[dict[str, object]] = []
    for raw in export_jsonl.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        item = json.loads(raw)
        txt = item["text"].lower()
        scores: dict[str, float] = {}
        if "rmse" in txt or "r2" in txt or "test" in txt:
            scores["error_metrics"] = 0.95
            scores["validation_comparison"] = 0.9
            scores["dataset_size_split"] = 0.8
        if "latin hypercube" in txt or "neural network" in txt:
            scores["neural_network_ann"] = 0.9
            scores["doe_fixed_sampling"] = 0.9
            scores["feature_input_output"] = 0.7
        if "limitation" in txt or "turbulence" in txt:
            scores["limitations_future_work"] = 0.95
            scores["turbulence_modeling"] = 0.6
        if not scores:
            scores["problem_motivation"] = 0.8
            scores["surrogate_model"] = 0.7
        records.append(
            {
                "chunk_id": item["chunk_id"],
                "summary": f"Synthetic summary for {item['chunk_id']} ({item['section']}).",
                "tags": ["synthetic-test", item["section"].lower()],
                "entities": ["cylinder", "surrogate"],
                "concept_scores": scores,
                "embedder": "antigravity-agent",
                "model": "gemini-helium-medium",
            }
        )
    return records


def test_agent_embed_export_import_validation_and_search(
    ingested_text_db: tuple[Path, str], tmp_path: Path
) -> None:
    import json

    db_path, paper_id = ingested_text_db

    # 1. Before import, agent mode must refuse and report absence honestly.
    with pytest.raises(RuntimeError, match="absent"):
        pra.search_db(db_path, "RMSE drag", paper_ref=paper_id, mode="agent")

    # Hybrid mode must also report absence honestly and use bm25-only.
    _, eff_mode, note = pra.search_db(db_path, "RMSE drag", paper_ref=paper_id, mode="hybrid")
    assert eff_mode == "bm25-only (agent-embeddings-absent)"
    assert note and "absent" in note.lower()

    # 2. Export chunks.
    export_path = tmp_path / "chunks.jsonl"
    pid, count = pra.embed_export(db_path, paper_id, export_path)
    assert pid == paper_id
    assert count >= 3
    records = _make_synthetic_agent_records(export_path)
    assert len(records) == count

    # 3. Missing chunk rejected.
    missing_file = tmp_path / "missing.jsonl"
    missing_file.write_text(
        "\n".join(json.dumps(r) for r in records[:-1]) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing"):
        pra.embed_import(db_path, paper_id, missing_file)

    # 4. Duplicate chunk rejected.
    dup_file = tmp_path / "dup.jsonl"
    dup_file.write_text(
        "\n".join(json.dumps(r) for r in records + [records[0]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="duplicate"):
        pra.embed_import(db_path, paper_id, dup_file)

    # 5. Out-of-range score rejected.
    bad_score_records = [dict(r) for r in records]
    bad_score_records[0] = dict(bad_score_records[0])
    bad_score_records[0]["concept_scores"] = {"surrogate_model": 1.5}
    bad_score_file = tmp_path / "bad_score.jsonl"
    bad_score_file.write_text(
        "\n".join(json.dumps(r) for r in bad_score_records) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        pra.embed_import(db_path, paper_id, bad_score_file)

    # 6. Wrong vector length rejected.
    bad_vec_records = [dict(r) for r in records]
    bad_vec_records[0] = dict(bad_vec_records[0])
    bad_vec_records[0].pop("concept_scores")
    bad_vec_records[0]["vector"] = [0.5, 0.2]
    bad_vec_file = tmp_path / "bad_vec.jsonl"
    bad_vec_file.write_text(
        "\n".join(json.dumps(r) for r in bad_vec_records) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="vocabulary size"):
        pra.embed_import(db_path, paper_id, bad_vec_file)

    # 7. Unknown concept name rejected.
    bad_concept_records = [dict(r) for r in records]
    bad_concept_records[0] = dict(bad_concept_records[0])
    bad_concept_records[0]["concept_scores"] = {"nonexistent_concept": 0.5}
    bad_concept_file = tmp_path / "bad_concept.jsonl"
    bad_concept_file.write_text(
        "\n".join(json.dumps(r) for r in bad_concept_records) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unknown concept"):
        pra.embed_import(db_path, paper_id, bad_concept_file)

    # 8. Valid import succeeds and agent + hybrid search use concept vectors.
    valid_file = tmp_path / "valid.jsonl"
    valid_file.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )
    summary = pra.embed_import(db_path, paper_id, valid_file)
    assert summary["chunks_imported"] == count
    assert summary["vocab_dim"] == len(pra.AGENT_CONCEPT_VOCAB)

    res_agent, mode_agent, _ = pra.search_db(
        db_path, "validation RMSE accuracy metrics", paper_ref=paper_id, mode="agent", top_k=2
    )
    assert mode_agent == "agent(bm25+concept-cosine)"
    assert res_agent and res_agent[0].vector_score is not None and res_agent[0].vector_score > 0.0
    assert "0.0145" in res_agent[0].chunk.text

    res_hyb, mode_hyb, _ = pra.search_db(
        db_path, "validation RMSE accuracy metrics", paper_ref=paper_id, mode="hybrid", top_k=2
    )
    assert mode_hyb == "hybrid(bm25+agent-concept)"
    assert res_hyb and res_hyb[0].vector_score is not None and res_hyb[0].vector_score > 0.0
