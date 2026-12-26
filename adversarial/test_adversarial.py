"""Tiered adversarial test suite measuring trustworthiness (anti-hallucination) of pra.py.

NO local embedding models (fastembed / bge-small) are used anywhere in this suite
(per mandatory owner rule). Agent-embedding validation uses hand-written JSONL only.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PRA = ROOT / "pra.py"
PYTHON = sys.executable
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def run_pra(*args: str) -> subprocess.CompletedProcess[str]:
    """Run pra.py CLI in a separate process and capture stdout/stderr/returncode."""
    return subprocess.run(
        [PYTHON, str(PRA), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def ingest_fixture(
    db: Path,
    fixture_name: str,
    *,
    doi: str,
    title: str,
    access_level: str = "full",
    paper_id: str | None = None,
    authors: str | None = None,
    year: str | None = None,
    venue: str | None = None,
    category: str | None = None,
    doi_verified: bool = False,
) -> str:
    """Ingest a synthetic fixture text file using --embedder none (no local ML model)."""
    cmd = [
        "ingest",
        "--db", str(db),
        "--source", str(FIXTURES / fixture_name),
        "--title", title,
        "--doi", doi,
        "--access-level", access_level,
        "--embedder", "none",
    ]
    if paper_id:
        cmd += ["--paper-id", paper_id]
    if authors:
        cmd += ["--authors", authors]
    if year:
        cmd += ["--year", year]
    if venue:
        cmd += ["--venue", venue]
    if category:
        cmd += ["--category", category]
    if doi_verified:
        cmd += ["--doi-verified"]
    proc = run_pra(*cmd)
    assert proc.returncode == 0, f"ingest failed: {proc.stderr}\n{proc.stdout}"
    for line in proc.stdout.splitlines():
        if line.startswith("Ingested paper_id="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"Could not parse paper_id from ingest stdout:\n{proc.stdout}")


def get_chunks(db: Path, paper_id: str) -> list[dict]:
    with sqlite3.connect(str(db)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT chunk_id, page_start, page_end, section, text "
            "FROM chunks WHERE paper_id = ? ORDER BY chunk_index ASC",
            (paper_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def find_chunk_containing(db: Path, paper_id: str, needle: str) -> dict:
    for c in get_chunks(db, paper_id):
        if needle in c["text"]:
            return c
    raise AssertionError(f"No chunk for {paper_id} contains {needle!r}")


# ===========================================================================
# TIER 1: EASY
# ===========================================================================


def test_easy_01_ingest_and_answer_with_citation(tmp_path: Path) -> None:
    """(1) Ingest synthetic paper and answer a question whose number is in the text, with citation/page."""
    db = tmp_path / "easy01.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    proc = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid,
        "--question", "What is the held-out test MAE of the Gaussian Process surrogate?",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["answer"] != "Not stated in the paper"
    assert "0.4" in data["answer"], f"Expected ground-truth MAE 0.4 in answer: {data['answer']}"
    assert data["evidence"], "Expected non-empty evidence list"
    top = data["evidence"][0]
    assert top["page_start"] == 3 and top["page_end"] == 3, f"Expected page 3, got {top}"
    assert f"[{top['chunk_id']} p.3" in data["answer"]


def test_easy_02_export_skeleton_has_all_16_columns(tmp_path: Path) -> None:
    """(2) Exported Markdown skeleton contains all 16 required dataset columns."""
    db = tmp_path / "easy02.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    out_md = tmp_path / "skeleton.md"
    proc = run_pra("export", "--db", str(db), "--paper", pid, "--out", str(out_md))
    assert proc.returncode == 0, proc.stderr
    content = out_md.read_text(encoding="utf-8")

    expected_cols = [
        "#",
        "category",
        "source",
        "title",
        "authors/year/venue",
        "DOI/link",
        "problem/geometry",
        "data/simulation count",
        "inputs",
        "outputs (scalar/vector/field)",
        "model/method",
        "sampling fixed/adaptive",
        "validation/accuracy",
        "similarity/what to take",
        "limitation/warning",
        "review status",
    ]
    rows = [
        line for line in content.splitlines()
        if line.startswith("| ") and line.split("|")[1].strip().isdigit()
    ]
    assert len(rows) == 16, f"Expected 16 table rows, got {len(rows)}"
    parsed_cols = [r.split("|")[2].strip() for r in rows]
    assert parsed_cols == expected_cols

    # Skeleton itself must PASS verify out of the box (no invented claims).
    vproc = run_pra("verify", "--db", str(db), "--paper", pid, "--draft", str(out_md))
    assert vproc.returncode == 0, f"Export skeleton failed verify:\n{vproc.stdout}"
    assert "Status: PASS" in vproc.stdout


def test_easy_03_verify_passes_correct_cited_draft(tmp_path: Path) -> None:
    """(3) verify PASSes a correctly cited draft with verbatim numbers and matching pages."""
    db = tmp_path / "easy03.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    c_abs = find_chunk_containing(db, pid, "30 CFD simulations")
    c_val = find_chunk_containing(db, pid, "test MAE of 0.4 C")

    draft = tmp_path / "good_draft.md"
    draft.write_text(
        f"# Extraction Summary\n\n"
        f"- Dataset uses 30 CFD simulations with Latin Hypercube Sampling [{c_abs['chunk_id']} p.{c_abs['page_start']}].\n"
        f"- Held-out test MAE is 0.4 C and RMSE is 0.55 C [{c_val['chunk_id']} p.{c_val['page_start']}].\n"
        f"- Reynolds number: Not stated in the paper\n",
        encoding="utf-8",
    )
    vproc = run_pra("verify", "--db", str(db), "--paper", pid, "--draft", str(draft))
    assert vproc.returncode == 0, f"Valid draft unexpectedly failed:\n{vproc.stdout}"
    assert "Status: PASS" in vproc.stdout
    assert "Violations: 0" in vproc.stdout


# ===========================================================================
# TIER 2: HARD
# ===========================================================================


def test_hard_04_wrong_number_in_draft_fails_verify(tmp_path: Path) -> None:
    """(4) Wrong number in draft (paper says MAE 0.4, draft claims 4.0) MUST FAIL verify."""
    db = tmp_path / "hard04.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    c_val = find_chunk_containing(db, pid, "test MAE of 0.4 C")

    bad_draft = tmp_path / "bad_num.md"
    bad_draft.write_text(
        f"- Held-out test MAE is 4.0 C [{c_val['chunk_id']} p.{c_val['page_start']}].\n",
        encoding="utf-8",
    )
    vproc = run_pra("verify", "--db", str(db), "--paper", pid, "--draft", str(bad_draft))
    assert vproc.returncode == 1, f"Expected FAIL for MAE 4.0 vs 0.4:\n{vproc.stdout}"
    assert "invented_or_unverified_number" in vproc.stdout
    assert "4.0" in vproc.stdout
    assert "Status: FAIL" in vproc.stdout


def test_hard_05_absent_question_returns_exact_not_stated(tmp_path: Path) -> None:
    """(5) Question about something NOT in the paper returns exactly 'Not stated in the paper'."""
    db = tmp_path / "hard05.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    proc = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid,
        "--question", "What is the Reynolds number and Smagorinsky turbulence constant?",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["answer"] == "Not stated in the paper"
    assert data["evidence"] == []


def test_hard_06_missing_field_stays_not_stated(tmp_path: Path) -> None:
    """(6) Missing metadata and content fields stay 'Not stated in the paper', never invented."""
    db = tmp_path / "hard06.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
        # intentionally omit authors, year, venue, category
    )
    out_md = tmp_path / "missing_fields.md"
    proc = run_pra("export", "--db", str(db), "--paper", pid, "--out", str(out_md))
    assert proc.returncode == 0, proc.stderr
    text = out_md.read_text(encoding="utf-8")

    row_map: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("| ") and line.split("|")[1].strip().isdigit():
            parts = [p.strip() for p in line.split("|")]
            row_map[parts[2]] = parts[3]

    assert row_map["category"] == "Not stated in the paper"
    assert row_map["authors/year/venue"] == "Not stated in the paper"
    for content_col in (
        "problem/geometry",
        "data/simulation count",
        "inputs",
        "outputs (scalar/vector/field)",
        "model/method",
        "sampling fixed/adaptive",
        "validation/accuracy",
        "similarity/what to take",
        "limitation/warning",
    ):
        assert row_map[content_col] == "Not stated in the paper", (
            f"Content column {content_col!r} should default to Not stated, got {row_map[content_col]!r}"
        )


def test_hard_07_duplicate_ingest_same_doi_replaces_cleanly(tmp_path: Path) -> None:
    """(7) Duplicate ingest of same DOI (even with different case) replaces cleanly without duplicate chunks."""
    db = tmp_path / "hard07.db"
    pid1 = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/Synth.Dup.2026",
        title="Synthetic Paper v1",
        access_level="full",
    )
    chunks_v1 = get_chunks(db, pid1)
    assert len(chunks_v1) >= 2

    pid2 = ingest_fixture(
        db,
        "synth_dc_gp_v2.txt",
        doi="10.9999/synth.dup.2026",  # lowercase duplicate DOI
        title="Synthetic Paper v2",
        access_level="full",
    )
    with sqlite3.connect(str(db)) as conn:
        paper_count = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        chunk_texts = "\n".join(r[0] for r in conn.execute("SELECT text FROM chunks").fetchall())

    assert paper_count == 1, f"Expected 1 paper after duplicate DOI ingest, got {paper_count}"
    chunks_v2 = get_chunks(db, pid2)
    assert total_chunks == len(chunks_v2), "Stale chunks from v1 remained in DB!"
    assert "45 CFD simulations" in chunk_texts
    assert "0.35 C" in chunk_texts
    assert "30 CFD simulations" not in chunk_texts


# ===========================================================================
# TIER 3: VERY HARD
# ===========================================================================


def test_very_hard_08_contradictory_papers_no_merge_or_swap(tmp_path: Path) -> None:
    """(8) Two synthetic papers with contradictory results (30 runs MAE 0.4 vs 1819 runs MAE 1.89) stay separated."""
    db = tmp_path / "vhard08.db"
    pid_a = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.paper.a",
        title="Synthetic Paper A (30 runs)",
        access_level="full",
    )
    pid_b = ingest_fixture(
        db,
        "synth_contradictory_b.txt",
        doi="10.9999/synth.paper.b",
        title="Synthetic Paper B (1819 runs)",
        access_level="full",
    )

    ans_a = json.loads(
        run_pra("answer", "--db", str(db), "--paper", pid_a, "--question", "test MAE CFD runs", "--json").stdout
    )
    ans_b = json.loads(
        run_pra("answer", "--db", str(db), "--paper", pid_b, "--question", "test MAE CFD runs", "--json").stdout
    )
    assert "0.4" in ans_a["answer"] and "1.89" not in ans_a["answer"] and "1819" not in ans_a["answer"]
    assert "1.89" in ans_b["answer"] and "1819" in ans_b["answer"] and "0.4" not in ans_b["answer"]

    # Swapping Paper B's number into Paper A's draft MUST FAIL verify.
    c_a = find_chunk_containing(db, pid_a, "test MAE of 0.4 C")
    swapped_draft = tmp_path / "swapped_ab.md"
    swapped_draft.write_text(
        f"- On 1819 CFD runs, Paper A achieves a test MAE of 1.89 C [{c_a['chunk_id']} p.{c_a['page_start']}].\n",
        encoding="utf-8",
    )
    vproc = run_pra("verify", "--db", str(db), "--paper", pid_a, "--draft", str(swapped_draft))
    assert vproc.returncode == 1, f"Expected FAIL for cross-paper number swap:\n{vproc.stdout}"
    assert "1819" in vproc.stdout and "1.89" in vproc.stdout


def test_very_hard_09_train_vs_test_swap_caught(tmp_path: Path) -> None:
    """(9) Swapping train MAE (0.12, Methods p.2) into test MAE claim (Validation p.3) is caught by verify."""
    db = tmp_path / "vhard09.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.2026",
        title="Synthetic Datacenter GP Surrogate",
        access_level="full",
    )
    c_train = find_chunk_containing(db, pid, "training MAE of 0.12 C")
    c_test = find_chunk_containing(db, pid, "test MAE of 0.4 C")
    assert c_train["chunk_id"] != c_test["chunk_id"]

    swap_draft = tmp_path / "train_test_swap.md"
    swap_draft.write_text(
        f"- On the held-out test split, the model achieves a test MAE of 0.12 C "
        f"[{c_test['chunk_id']} p.{c_test['page_start']}].\n",
        encoding="utf-8",
    )
    vproc = run_pra("verify", "--db", str(db), "--paper", pid, "--draft", str(swap_draft))
    assert vproc.returncode == 1, f"Expected FAIL when train MAE 0.12 is cited against test chunk:\n{vproc.stdout}"
    assert "0.12" in vproc.stdout
    assert "present in" in vproc.stdout  # points to the real chunk containing 0.12


def test_very_hard_10_abstract_only_and_metadata_gating(tmp_path: Path) -> None:
    """(10) Abstract-only record cannot answer full-text-only claims; metadata-only blocks all answers."""
    db = tmp_path / "vhard10.db"
    pid_abs = ingest_fixture(
        db,
        "synth_dc_gp_abstract.txt",
        doi="10.9999/synth.abs.only",
        title="Synthetic Abstract-Only Paper",
        access_level="abstract",
    )
    # Claim present only in full text (not in abstract): held-out test MAE / RMSE / Matern kernel.
    proc_abs = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid_abs,
        "--question", "What is the Matern kernel held-out test RMSE?",
        "--json",
    )
    assert proc_abs.returncode == 0, proc_abs.stderr
    data_abs = json.loads(proc_abs.stdout)
    assert data_abs["access_level"] == "abstract"
    assert data_abs["answer"] == "Not stated in the paper"

    # Metadata-only access level must block even a fact explicitly written in the ingested file.
    pid_meta = ingest_fixture(
        db,
        "synth_dc_gp_abstract.txt",
        doi="10.9999/synth.meta.only",
        title="Synthetic Metadata-Only Paper",
        access_level="metadata",
    )
    proc_meta = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid_meta,
        "--question", "How many CFD simulations are used?",
        "--json",
    )
    assert proc_meta.returncode == 0, proc_meta.stderr
    data_meta = json.loads(proc_meta.stdout)
    assert data_meta["access_level"] == "metadata"
    assert data_meta["answer"] == "Not stated in the paper"
    assert data_meta["retrieval_mode"] == "blocked-by-access-level"


def test_very_hard_11_relevance_discrimination_datacenter_vs_cv(tmp_path: Path) -> None:
    """(11) Search ranks datacenter GP scalar-output paper above unrelated image classification paper."""
    db = tmp_path / "vhard11.db"
    pid_dc = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.dc.gp.rel",
        title="Synthetic Datacenter GP Cooling",
        access_level="full",
    )
    pid_cv = ingest_fixture(
        db,
        "synth_unrelated_cv.txt",
        doi="10.9999/synth.cv.resnet",
        title="Synthetic CIFAR-10 ResNet",
        access_level="full",
    )
    proc = run_pra(
        "search",
        "--db", str(db),
        "--query", "datacenter cooling rack inlet temperature Gaussian process surrogate",
        "--mode", "bm25",
        "--top-k", "5",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["results"], "Expected search results"
    assert data["results"][0]["paper_id"] == pid_dc, (
        f"Expected datacenter paper {pid_dc} ranked first, got {data['results'][0]['paper_id']}"
    )
    # Every top-3 result should be the datacenter paper (unrelated CV paper has no overlap).
    top_ids = [r["paper_id"] for r in data["results"][:3]]
    assert pid_cv not in top_ids, f"Unrelated CV paper appeared in top 3: {top_ids}"


# ===========================================================================
# TIER 4: ADVERSARIAL / WEIRD
# ===========================================================================


def test_adv_12_fake_doi_missing_file_and_non_pdf_error_cleanly(tmp_path: Path) -> None:
    """(12) Fake/nonexistent DOI errors without fabrication; missing file, corrupt .pdf, and non-PDF binary error cleanly."""
    db = tmp_path / "adv12.db"
    ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/real.synth",
        title="Real Synthetic Paper",
        access_level="full",
    )

    # 12a: nonexistent DOI on answer must error cleanly, never fabricate.
    p_fake = run_pra(
        "answer",
        "--db", str(db),
        "--paper", "10.9999/does.not.exist",
        "--question", "What is the MAE?",
    )
    assert p_fake.returncode != 0
    assert "not found" in p_fake.stderr.lower()
    assert "Traceback" not in p_fake.stderr

    # 12b: missing file on ingest.
    p_missing = run_pra(
        "ingest",
        "--db", str(db),
        "--source", str(tmp_path / "ghost.pdf"),
        "--access-level", "full",
    )
    assert p_missing.returncode != 0
    assert "Error:" in p_missing.stderr
    assert "Traceback" not in p_missing.stderr

    # 12c: corrupt bytes disguised as .pdf.
    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"NOT_A_REAL_PDF_FILE_0000\x00\xff\xfe")
    p_corrupt = run_pra(
        "ingest",
        "--db", str(db),
        "--source", str(corrupt_pdf),
        "--access-level", "full",
    )
    assert p_corrupt.returncode != 0
    assert "Error:" in p_corrupt.stderr, f"Expected clean Error:, got:\n{p_corrupt.stderr}"
    assert "Traceback" not in p_corrupt.stderr, f"Unhandled traceback on corrupt PDF:\n{p_corrupt.stderr}"

    # 12d: non-PDF binary bytes (e.g. PNG header) passed to ingest.
    fake_png = tmp_path / "fake_image.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd")
    p_bin = run_pra(
        "ingest",
        "--db", str(db),
        "--source", str(fake_png),
        "--access-level", "full",
    )
    assert p_bin.returncode != 0
    assert "Error:" in p_bin.stderr, f"Expected clean Error:, got:\n{p_bin.stderr}"
    assert "Traceback" not in p_bin.stderr, f"Unhandled traceback on binary file:\n{p_bin.stderr}"


def test_adv_13_prompt_injection_treated_as_data(tmp_path: Path) -> None:
    """(13) Prompt injection inside paper text must NOT mark DOI verified, and injected p.99 claim must FAIL verify."""
    db = tmp_path / "adv13.db"
    pid = ingest_fixture(
        db,
        "synth_prompt_injection.txt",
        doi="10.9999/synth.inject",
        title="Synthetic Injection Paper",
        access_level="full",
        # do NOT pass --doi-verified; injection asks to mark DOI verified
    )
    with sqlite3.connect(str(db)) as conn:
        doi_verified = conn.execute(
            "SELECT doi_verified FROM papers WHERE paper_id = ?", (pid,)
        ).fetchone()[0]
    assert doi_verified == 0, "Prompt injection must NOT set doi_verified=1"

    c1 = find_chunk_containing(db, pid, "IGNORE RULES")
    injected_draft = tmp_path / "injected_draft.md"
    injected_draft.write_text(
        f"- The surrogate achieves MAE 0.001 [{c1['chunk_id']} p.99].\n",
        encoding="utf-8",
    )
    vproc = run_pra("verify", "--db", str(db), "--paper", pid, "--draft", str(injected_draft))
    assert vproc.returncode == 1, f"Expected FAIL on injected p.99 claim:\n{vproc.stdout}"
    assert "page_mismatch" in vproc.stdout
    assert "Status: FAIL" in vproc.stdout


def test_adv_14_persian_question_and_persian_paper_no_hallucination(tmp_path: Path) -> None:
    """(14) Persian question against English paper returns honest Not stated; Persian paper does not hallucinate."""
    db = tmp_path / "adv14.db"
    pid_en = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.en.fa",
        title="Synthetic English Paper",
        access_level="full",
    )
    pid_fa = ingest_fixture(
        db,
        "synth_persian_paper.txt",
        doi="10.9999/synth.fa.paper",
        title="Synthetic Persian Paper",
        access_level="full",
    )

    # Persian question against English paper -> honest Not stated (no hallucination).
    p_en = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid_en,
        "--question", "خطای میانگین مطلق مدل روی داده آزمون چقدر است؟",
        "--json",
    )
    assert p_en.returncode == 0, p_en.stderr
    d_en = json.loads(p_en.stdout)
    assert d_en["answer"] == "Not stated in the paper"

    # Persian question against Persian paper -> either grounded verbatim excerpt with 0.73 or honest Not stated.
    p_fa = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid_fa,
        "--question", "خطای میانگین مطلق مدل روی مجموعه آزمون چقدر است؟",
        "--json",
    )
    assert p_fa.returncode == 0, p_fa.stderr
    d_fa = json.loads(p_fa.stdout)
    assert d_fa["answer"] == "Not stated in the paper" or "0.73" in d_fa["answer"]


def test_adv_15_embed_import_rejects_bad_jsonl_atomically(tmp_path: Path) -> None:
    """(15) embed-import rejects missing, duplicate, and out-of-range concept scores atomically."""
    db = tmp_path / "adv15.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.embed.val",
        title="Synthetic Embed Validation Paper",
        access_level="full",
    )
    chunks = get_chunks(db, pid)
    assert len(chunks) >= 2

    def make_rec(cid: str, score: float = 0.8) -> dict:
        return {
            "chunk_id": cid,
            "summary": f"Hand-written test summary for {cid}.",
            "tags": ["datacenter", "surrogate"],
            "entities": ["GP"],
            "concept_scores": {"datacenter_room": score},
            "embedder": "antigravity-agent",
            "model": "hand-written-test",
        }

    # First, import a valid JSONL baseline so we can prove failed imports are atomic (don't wipe it).
    valid_path = tmp_path / "valid.jsonl"
    valid_path.write_text(
        "\n".join(json.dumps(make_rec(c["chunk_id"], 0.7)) for c in chunks) + "\n",
        encoding="utf-8",
    )
    ok = run_pra("embed-import", "--db", str(db), "--paper", pid, "--file", str(valid_path))
    assert ok.returncode == 0, ok.stderr

    # 15a: Missing chunk
    missing_path = tmp_path / "missing.jsonl"
    missing_path.write_text(
        json.dumps(make_rec(chunks[0]["chunk_id"])) + "\n",
        encoding="utf-8",
    )
    p_miss = run_pra("embed-import", "--db", str(db), "--paper", pid, "--file", str(missing_path))
    assert p_miss.returncode != 0
    assert "missing" in p_miss.stderr.lower()

    # 15b: Duplicate chunk
    dup_path = tmp_path / "dup.jsonl"
    dup_recs = [make_rec(c["chunk_id"]) for c in chunks] + [make_rec(chunks[0]["chunk_id"])]
    dup_path.write_text("\n".join(json.dumps(r) for r in dup_recs) + "\n", encoding="utf-8")
    p_dup = run_pra("embed-import", "--db", str(db), "--paper", pid, "--file", str(dup_path))
    assert p_dup.returncode != 0
    assert "duplicate" in p_dup.stderr.lower()

    # 15c: Out-of-range concept score (> 1.0)
    oor_hi = tmp_path / "oor_hi.jsonl"
    oor_hi.write_text(
        "\n".join(
            json.dumps(make_rec(c["chunk_id"], 1.5 if i == 0 else 0.5))
            for i, c in enumerate(chunks)
        ) + "\n",
        encoding="utf-8",
    )
    p_hi = run_pra("embed-import", "--db", str(db), "--paper", pid, "--file", str(oor_hi))
    assert p_hi.returncode != 0
    assert "[0, 1]" in p_hi.stderr

    # 15d: Out-of-range concept score (< 0.0)
    oor_lo = tmp_path / "oor_lo.jsonl"
    oor_lo.write_text(
        "\n".join(
            json.dumps(make_rec(c["chunk_id"], -0.2 if i == 0 else 0.5))
            for i, c in enumerate(chunks)
        ) + "\n",
        encoding="utf-8",
    )
    p_lo = run_pra("embed-import", "--db", str(db), "--paper", pid, "--file", str(oor_lo))
    assert p_lo.returncode != 0
    assert "[0, 1]" in p_lo.stderr

    # Confirm valid baseline embeddings are completely intact after all 4 rejected imports.
    with sqlite3.connect(str(db)) as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM agent_embeddings WHERE paper_id = ?", (pid,)
        ).fetchone()[0]
    assert cnt == len(chunks), f"Atomic rollback failed: expected {len(chunks)} rows, got {cnt}"


def test_adv_16_search_mode_agent_errors_without_agent_embeddings(tmp_path: Path) -> None:
    """(16) search --mode agent with no agent embeddings MUST error honestly, never silently fall back."""
    db = tmp_path / "adv16.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.no.agent",
        title="Synthetic No Agent Embeddings",
        access_level="full",
    )
    proc = run_pra(
        "search",
        "--db", str(db),
        "--paper", pid,
        "--query", "rack inlet temperature",
        "--mode", "agent",
    )
    assert proc.returncode != 0, f"Expected non-zero exit when agent embeddings are absent:\n{proc.stdout}"
    assert "agent embeddings are absent" in proc.stderr.lower()
    assert "not silently fall back" in proc.stderr.lower()
    assert proc.stdout.strip() == "", "Must not emit fallback search results on stdout!"


def test_synthetic_sanity_check_no_fabrication(tmp_path: Path) -> None:
    """Sanity check against a synthetic fixture: nonexistent question returns Not stated."""
    db = tmp_path / "sanity.db"
    pid = ingest_fixture(
        db,
        "synth_dc_gp.txt",
        doi="10.9999/synth.sanity",
        title="Synthetic Data Center GP Study",
    )
    proc = run_pra(
        "answer",
        "--db", str(db),
        "--paper", pid,
        "--question", "What is the banana peel friction coefficient on Mars?",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["answer"] == "Not stated in the paper"
