"""Offline unit and integration tests for search_bridge.py."""

from __future__ import annotations

import email.utils
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pymupdf
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pra  # noqa: E402
import search_bridge as sb  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers: synthetic PDFs & mock HTTP transport
# ---------------------------------------------------------------------------


def _make_pdf_bytes(text: str, *, title: str = "", pages: int = 1) -> bytes:
    """Generate a small valid synthetic PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    try:
        for i in range(pages):
            page = doc.new_page(width=595, height=842)
            body = text if i == 0 else f"Page {i + 1} continuation.\n\nResults show steady agreement at 0.042 RMSE."
            page.insert_text((72, 72), body, fontsize=11)
        if title:
            doc.set_metadata({"title": title})
        return doc.tobytes()
    finally:
        doc.close()


def _make_pdf_file(path: Path, text: str, *, title: str = "", pages: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_make_pdf_bytes(text, title=title, pages=pages))
    return path


class _MockTransport:
    """Offline mock transport keyed by URL substring or exact URL."""

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes: dict[str, Any] = dict(routes or {})
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(
        self,
        url: str,
        headers: dict[str, str],
        timeout: float,
        max_bytes: int,
        dest_part_path: Path | None = None,
    ) -> sb.HttpResponse:
        self.calls.append((url, dict(headers)))
        for key, handler in self.routes.items():
            if key in url:
                result = handler(url, headers) if callable(handler) else handler
                if isinstance(result, list):
                    # Pop sequence for retry tests
                    item = result.pop(0) if len(result) > 1 else result[0]
                    result = item(url, headers) if callable(item) else item
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, sb.HttpResponse):
                    body = result.body
                    if dest_part_path is not None and result.status < 400:
                        if len(body) > max_bytes:
                            raise sb.HttpError(f"Download aborted: exceeded size cap ({max_bytes} bytes)")
                        dest_part_path.parent.mkdir(parents=True, exist_ok=True)
                        dest_part_path.write_bytes(body)
                        return sb.HttpResponse(result.url, result.status, result.headers, b"")
                    return result
                if isinstance(result, (bytes, bytearray)):
                    body = bytes(result)
                    if dest_part_path is not None:
                        if len(body) > max_bytes:
                            raise sb.HttpError(f"Download aborted: exceeded size cap ({max_bytes} bytes)")
                        dest_part_path.parent.mkdir(parents=True, exist_ok=True)
                        dest_part_path.write_bytes(body)
                        return sb.HttpResponse(url, 200, {"content-type": "application/pdf"}, b"")
                    return sb.HttpResponse(url, 200, {"content-type": "application/pdf"}, body)
                if isinstance(result, dict):
                    return sb.HttpResponse(
                        url,
                        200,
                        {"content-type": "application/json"},
                        json.dumps(result).encode("utf-8"),
                    )
        raise sb.HttpError(f"Unmocked URL in offline test: {url}", status=404, retryable=False)


def _instant_client(
    routes: dict[str, Any] | None = None,
    *,
    env: dict[str, str] | None = None,
    sleeps: list[float] | None = None,
) -> tuple[sb.HttpClient, _MockTransport]:
    transport = _MockTransport(routes)
    sleep_log = sleeps if sleeps is not None else []
    rl = sb.RateLimiter(
        intervals={k: 0.0 for k in sb.DEFAULT_SOURCE_INTERVALS},
        sleeper=sleep_log.append,
    )
    client = sb.HttpClient(
        rate_limiter=rl,
        transport=transport,
        max_retries=2,
        backoff_base=0.5,
        backoff_cap=10.0,
        sleeper=sleep_log.append,
        rng=lambda: 0.5,
        env=env or {},
    )
    return client, transport


# ---------------------------------------------------------------------------
# 1. Deduplication, normalization, provenance, conflicts
# ---------------------------------------------------------------------------


def test_normalize_doi_and_dedup_variants() -> None:
    assert sb.normalize_doi("HTTPS://DX.DOI.ORG/10.1000/XYZ-123.") == "10.1000/xyz-123"
    assert sb.normalize_doi("doi: 10.1000/XYZ-123") == "10.1000/xyz-123"
    assert sb.normalize_doi("http://doi.org/10.1000%2Fxyz-123") == "10.1000/xyz-123"
    assert sb.normalize_doi("not-a-doi") is None

    c1 = sb.make_candidate(
        source="crossref",
        title="Thermal Surrogate Modeling for Data Centers",
        authors=["Alice Smith"],
        year=2024,
        doi="https://doi.org/10.1000/ABC.123",
        venue="Journal of Heat Transfer",
        retrieved_at="2026-12-27T10:00:00+00:00",
    )
    c2 = sb.make_candidate(
        source="openalex",
        title="Thermal surrogate modeling for data centers",
        authors=["Alice Smith"],
        year=2024,
        doi="doi:10.1000/abc.123.",
        venue="J. Heat Transf.",  # Intentional venue conflict
        openalex_id="https://openalex.org/W123456",
        pdf_urls=[{"url": "https://example.org/paper.pdf", "version_type": "published"}],
        retrieved_at="2026-12-27T10:01:00+00:00",
    )
    c3 = sb.make_candidate(
        source="semantic_scholar",
        title="Thermal Surrogate Modeling for Data Centers: Revised",  # Intentional title conflict
        authors=["Alice Smith"],
        year=2025,  # Intentional year conflict
        doi="10.1000/abc.123",
        s2_id="ABCDEF0123456789ABCDEF01",
        retrieved_at="2026-12-27T10:02:00+00:00",
    )

    deduped, sim_pairs = sb.deduplicate_candidates([c1, c2, c3])
    assert len(deduped) == 1
    assert sim_pairs == []
    merged = deduped[0]
    assert merged["doi"] == "10.1000/abc.123"
    assert set(merged["sources"]) == {"crossref", "openalex", "semantic_scholar"}
    # Conflicts preserved and flagged — never silently merged!
    assert "title" in merged["conflicts"] and len(merged["conflicts"]["title"]) == 2
    assert "year" in merged["conflicts"] and len(merged["conflicts"]["year"]) == 2
    assert "venue" in merged["conflicts"] and len(merged["conflicts"]["venue"]) == 2
    # Per-field provenance retains all 3 source observations + retrieved_at
    assert len(merged["provenance"]["year"]) == 3
    assert all("source" in e and "retrieved_at" in e for e in merged["provenance"]["year"])


def test_dedup_arxiv_versions_and_s2_openalex_ids() -> None:
    a1 = sb.make_candidate(
        source="arxiv",
        title="Attention Mechanics",
        authors=["Bob Lee"],
        year=2023,
        arxiv_id="https://arxiv.org/abs/2301.12345v1",
    )
    a2 = sb.make_candidate(
        source="semantic_scholar",
        title="Attention Mechanics",
        authors=["Bob Lee"],
        year=2023,
        arxiv_id="arXiv:2301.12345v2",
        s2_id="11223344556677889900aabb",
    )
    a3 = sb.make_candidate(
        source="openalex",
        title="Attention Mechanics",
        authors=["Bob Lee"],
        year=2023,
        openalex_id="W99887766",
        s2_id="11223344556677889900aabb",  # Links transitively via S2 ID
    )
    deduped, _ = sb.deduplicate_candidates([a1, a2, a3])
    assert len(deduped) == 1
    m = deduped[0]
    assert m["arxiv_id"] == "2301.12345"
    assert m["arxiv_version"] == "2"
    assert m["arxiv_versions"] == ["1", "2"]
    assert m["arxiv_id_versioned"] == "2301.12345v2"
    assert m["external_ids"]["openalex"] == "W99887766"

    # Legacy category arXiv ID
    bare, ver, ver_id = sb.split_arxiv_id("https://arxiv.org/pdf/hep-th/9901001v3.pdf")
    assert (bare, ver, ver_id) == ("hep-th/9901001", "3", "hep-th/9901001v3")


def test_similarity_flag_without_auto_merge() -> None:
    p1 = sb.make_candidate(
        source="crossref",
        title="Reduced Order Cooling Models",
        authors=["Jane Doe", "John Roe"],
        year=2022,
        doi="10.1111/first",
    )
    p2 = sb.make_candidate(
        source="openalex",
        title="Reduced-order cooling models!",
        authors=["Doe, Jane"],
        year=2022,
        doi="10.2222/second",
    )
    deduped, sim_pairs = sb.deduplicate_candidates([p1, p2])
    assert len(deduped) == 2  # Must NOT auto-merge!
    assert len(sim_pairs) == 1
    assert sim_pairs[0]["auto_merged"] is False
    assert deduped[0]["similarity_flags"][0]["match_type"] == "title_year_first_author"
    assert deduped[1]["similarity_flags"][0]["other_candidate_id"] == deduped[0]["candidate_id"]


# ---------------------------------------------------------------------------
# 2. Vendored pure-stdlib script adapters & offline search_topic / resolve_doi
# ---------------------------------------------------------------------------


def test_search_topic_mocked_multi_source_and_vendor_parsers() -> None:
    atom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom"
      xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
  <title>ArXiv Query: all:cooling</title>
  <link href="https://export.arxiv.org/api/query?search_query=all:cooling"/>
  <opensearch:totalResults>1</opensearch:totalResults>
  <entry>
    <id>https://arxiv.org/abs/2401.00001v2</id>
    <published>2024-01-05T00:00:00Z</published>
    <title>Fast CFD
      Surrogate for Cooling</title>
    <summary>We build a fast surrogate
      model for thermal management.</summary>
    <author><name>Alice Chen</name></author>
    <arxiv:doi>10.1000/cooling.1</arxiv:doi>
    <link rel="alternate" type="text/html" href="https://arxiv.org/abs/2401.00001v2"/>
    <link rel="related" type="application/pdf" href="https://arxiv.org/pdf/2401.00001v2"/>
  </entry>
</feed>"""

    oa_payload = {
        "results": [
            {
                "id": "https://openalex.org/W42",
                "doi": "https://doi.org/10.1000/cooling.1",
                "title": "Fast CFD Surrogate for Cooling",
                "publication_year": 2024,
                "authorships": [{"author": {"display_name": "Alice Chen"}}],
                "ids": {"openalex": "https://openalex.org/W42", "doi": "https://doi.org/10.1000/cooling.1"},
                "open_access": {"is_oa": True, "oa_status": "green"},
                "best_oa_location": {
                    "pdf_url": "https://example.org/cooling.pdf",
                    "version": "accepted",
                    "license": "cc-by",
                },
                "abstract_inverted_index": {"We": [0], "build": [1], "fast": [2], "surrogates.": [3]},
            }
        ]
    }
    s2_payload = {
        "data": [
            {
                "paperId": "aabbccddeeff001122334455",
                "externalIds": {"DOI": "10.1000/cooling.1", "ArXiv": "2401.00001"},
                "title": "Fast CFD Surrogate for Cooling",
                "authors": [{"name": "Alice Chen"}],
                "year": 2024,
                "venue": "Applied Thermal Engineering",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://example.org/s2-cooling.pdf", "status": "GREEN"},
            }
        ]
    }
    cr_payload = {
        "message": {
            "items": [
                {
                    "DOI": "10.1000/cooling.1",
                    "title": ["Fast CFD Surrogate for Cooling"],
                    "author": [{"given": "Alice", "family": "Chen"}],
                    "issued": {"date-parts": [[2024, 3, 1]]},
                    "container-title": ["Applied Thermal Engineering"],
                }
            ]
        }
    }

    secret_key = "SUPER_SECRET_OA_KEY_999"
    env = {"OPENALEX_API_KEY": secret_key, "CROSSREF_MAILTO": "researcher@example.edu"}
    client, transport = _instant_client(
        {
            "api.openalex.org": oa_payload,
            "api.semanticscholar.org": s2_payload,
            "api.crossref.org": cr_payload,
            "export.arxiv.org": sb.HttpResponse("https://export.arxiv.org/api/query", 200, {}, atom_xml),
        },
        env=env,
    )

    report = sb.search_topic_with_report("cooling surrogate", limit=5, client=client, env=env)
    assert report["raw_count"] == 4
    assert report["deduped_count"] == 1
    cand = report["candidates"][0]
    assert cand["doi"] == "10.1000/cooling.1"
    assert cand["arxiv_id"] == "2401.00001"
    assert cand["arxiv_version"] == "2"
    assert "We build fast surrogates." in (cand["abstract"] or "")
    assert set(cand["sources"]) == {"openalex", "semantic_scholar", "crossref", "arxiv"}
    # Secret must never leak into candidate dict or provenance
    dumped = json.dumps(report)
    assert secret_key not in dumped
    assert "researcher@example.edu" not in dumped
    # Confirm outbound OpenAlex request actually carried the key from env
    oa_calls = [u for u, _ in transport.calls if "api.openalex.org" in u]
    assert oa_calls and secret_key in oa_calls[0]


def test_arxiv_atom_error_and_throttle_handling() -> None:
    err_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><title>Error</title><summary>incorrect id format</summary></entry>
</feed>"""
    with pytest.raises(sb.HttpError, match="error feed"):
        sb.parse_arxiv_atom(err_xml)

    with pytest.raises(sb.HttpError, match="Rate exceeded") as exc_info:
        sb.parse_arxiv_atom(b"Rate exceeded.")
    assert exc_info.value.retryable is True
    assert exc_info.value.status == 429


def test_resolve_doi_paywalled_and_unpaywall_fallback() -> None:
    cr_closed = {
        "message": {
            "DOI": "10.5555/paywalled.1",
            "title": ["Closed Access Turbine Study"],
            "author": [{"given": "Dan", "family": "Ray"}],
            "issued": {"date-parts": [[2023]]},
            "container-title": ["Turbo Journal"],
        }
    }
    uw_closed = {
        "doi": "10.5555/paywalled.1",
        "title": "Closed Access Turbine Study",
        "year": 2023,
        "is_oa": False,
        "oa_status": "closed",
        "oa_locations": [],
    }
    env = {"UNPAYWALL_EMAIL": "me@example.edu"}
    client, _ = _instant_client(
        {
            "api.crossref.org": cr_closed,
            "api.openalex.org": sb.HttpResponse("oa", 404, {}, b""),
            "api.semanticscholar.org": sb.HttpResponse("s2", 404, {}, b""),
            "api.unpaywall.org": uw_closed,
        },
        env=env,
    )
    res = sb.resolve_doi("10.5555/paywalled.1", client=client, env=env)
    assert res["status"] == "paywalled_no_oa"
    assert res["is_oa"] is False
    assert "me@example.edu" not in json.dumps(res)


# ---------------------------------------------------------------------------
# 3. Verification quarantine (HTML-as-PDF, wrong-paper, truncated, duplicate SHA)
# ---------------------------------------------------------------------------


def test_verify_pdf_quarantines_bad_files_and_accepts_valid(tmp_path: Path) -> None:
    # HTML-as-PDF (e.g. Cloudflare / CAPTCHA page)
    html_pdf = tmp_path / "html.pdf"
    html_pdf.write_bytes(b"<!DOCTYPE html><html><body>Just a moment... Verify you are human CAPTCHA</body></html>")
    r_html = sb.verify_pdf(html_pdf, expected_title="Thermal Cooling", expected_doi="10.1000/ok")
    assert not r_html.ok and r_html.status == "quarantined"
    assert "html_or_gate_page_not_pdf" in r_html.reason

    # Login/CAPTCHA notice wrapped inside a real PDF
    gate_pdf = _make_pdf_file(tmp_path / "gate.pdf", "Institutional login required. Sign in to view this article.")
    r_gate = sb.verify_pdf(gate_pdf, expected_title="Thermal Cooling", expected_doi="10.1000/ok")
    assert not r_gate.ok and r_gate.status == "quarantined"
    assert "pdf_contains_gate_text" in r_gate.reason

    # Truncated / corrupt PDF
    good_bytes = _make_pdf_bytes("Thermal Cooling Surrogate\nDOI: 10.1000/ok\nMethod: GP regression.")
    trunc_pdf = tmp_path / "trunc.pdf"
    trunc_pdf.write_bytes(good_bytes[:80])  # Starts with %PDF- but truncated before objects/xref
    r_trunc = sb.verify_pdf(trunc_pdf, expected_title="Thermal Cooling Surrogate", expected_doi="10.1000/ok")
    assert not r_trunc.ok and r_trunc.status == "quarantined"

    # Wrong-paper PDF (valid PDF, unrelated content)
    wrong_pdf = _make_pdf_file(
        tmp_path / "wrong.pdf",
        "Quantum Cryptography with Entangled Photons\nDOI: 10.9999/other\nAbstract: Bell states.",
    )
    r_wrong = sb.verify_pdf(wrong_pdf, expected_title="Thermal Cooling Surrogate", expected_doi="10.1000/ok")
    assert not r_wrong.ok and r_wrong.status == "quarantined"
    assert "wrong_paper_mismatch" in r_wrong.reason

    # Valid PDF matching DOI + title
    valid_pdf = _make_pdf_file(
        tmp_path / "valid.pdf",
        "Thermal Cooling Surrogate\nDOI: 10.1000/ok\nResults: RMSE is 0.12 C.",
    )
    r_ok = sb.verify_pdf(valid_pdf, expected_title="Thermal Cooling Surrogate", expected_doi="10.1000/ok")
    assert r_ok.ok and r_ok.status == "verified"
    assert r_ok.matched_by == "doi+title"
    assert r_ok.sha256 and len(r_ok.sha256) == 64
    assert r_ok.page_count == 1

    # Missing expected title AND doi fails closed
    r_missing = sb.verify_pdf(valid_pdf, expected_title=None, expected_doi=None)
    assert not r_missing.ok and r_missing.status == "quarantined"
    assert r_missing.reason == "missing_expected_title_and_doi"


def test_duplicate_sha256_never_ingested_twice(tmp_path: Path) -> None:
    db = tmp_path / "bridge.db"
    staging = tmp_path / "staging"
    pdf = _make_pdf_bytes(
        "Shared Paper Title\nDOI: 10.1000/one\nDOI: 10.1000/two\nResults: error 1.5 percent."
    )
    c1 = sb.make_candidate(
        source="openalex",
        title="Shared Paper Title",
        doi="10.1000/one",
        pdf_urls=[{"url": "https://example.org/p1.pdf", "version_type": "published"}],
    )
    c2 = sb.make_candidate(
        source="openalex",
        title="Shared Paper Title",
        doi="10.1000/two",
        pdf_urls=[{"url": "https://example.org/p2.pdf", "version_type": "published"}],
    )
    client, _ = _instant_client({"p1.pdf": pdf, "p2.pdf": pdf})
    manifest = sb.download_candidates([c1, c2], db, staging, query="dup-sha", client=client)
    assert manifest["counts"]["ingested"] == 1
    assert manifest["counts"]["quarantined"] == 1
    q_items = [p for p in manifest["papers"] if p["status"] == "quarantined"]
    assert "duplicate_sha256" in q_items[0]["why"]

    with pra.connect_db(db) as conn:
        paper_count = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    assert paper_count == 1


# ---------------------------------------------------------------------------
# 4. Resumable queue after simulated crash + download_selected
# ---------------------------------------------------------------------------


def test_queue_resume_after_simulated_crash(tmp_path: Path) -> None:
    db = tmp_path / "resume.db"
    staging = tmp_path / "staging"
    staging.mkdir(parents=True)

    pdf_a = _make_pdf_bytes("Crash Mid Download Paper\nDOI: 10.1000/crash.a\nBody text.")
    pdf_b = _make_pdf_bytes("Crash After Download Paper\nDOI: 10.1000/crash.b\nBody text.")
    pdf_c = _make_pdf_bytes("Crash After Verify Paper\nDOI: 10.1000/crash.c\nBody text.")

    ca = sb.make_candidate(
        source="arxiv",
        title="Crash Mid Download Paper",
        doi="10.1000/crash.a",
        pdf_urls=[{"url": "https://example.org/a.pdf", "version_type": "preprint"}],
    )
    cb = sb.make_candidate(
        source="arxiv",
        title="Crash After Download Paper",
        doi="10.1000/crash.b",
        pdf_urls=[{"url": "https://example.org/b.pdf", "version_type": "preprint"}],
    )
    cc = sb.make_candidate(
        source="arxiv",
        title="Crash After Verify Paper",
        doi="10.1000/crash.c",
        pdf_urls=[{"url": "https://example.org/c.pdf", "version_type": "preprint"}],
    )

    # Seed DB directly simulating crashes at three distinct stages
    path_b = staging / sb._safe_staging_filename(cb["candidate_id"])
    path_b.write_bytes(pdf_b)
    path_c = staging / sb._safe_staging_filename(cc["candidate_id"])
    path_c.write_bytes(pdf_c)
    vr_c = sb.verify_pdf(path_c, expected_title=cc["title"], expected_doi=cc["doi"])
    assert vr_c.ok
    # Stale partial download for ca
    part_a = staging / (sb._safe_staging_filename(ca["candidate_id"]) + ".part")
    part_a.write_bytes(b"%PDF-partial")

    with sb.connect_bridge_db(db) as conn:
        for cand in (ca, cb, cc):
            sb._upsert_candidate(conn, cand, initial_state="queued")
        sb._set_queue_state(conn, ca["candidate_id"], "downloading", attempts=1)
        sb._set_queue_state(conn, cb["candidate_id"], "downloaded", staging_path=str(path_b))
        sb._set_queue_state(
            conn,
            cc["candidate_id"],
            "verified",
            staging_path=str(path_c),
            sha256=vr_c.sha256,
            verification_json=json.dumps(vr_c.as_dict()),
        )

    client, transport = _instant_client({"a.pdf": pdf_a})
    # Re-run queue (no candidates passed — simulates restart resuming persisted SQLite queue)
    manifest = sb._run_queue(db, staging, query="crash-resume", client=client)
    assert manifest["counts"]["ingested"] == 3
    assert manifest["counts"]["failed"] == 0
    assert manifest["counts"]["quarantined"] == 0
    # Only paper A should have been downloaded; B and C resumed from disk!
    assert [u for u, _ in transport.calls] == ["https://example.org/a.pdf"]
    assert not part_a.exists()

    # Re-running again does nothing (terminal states preserved)
    client2, transport2 = _instant_client({})
    manifest2 = sb._run_queue(db, staging, client=client2)
    assert transport2.calls == []
    assert manifest2["counts"]["selected"] == 0


def test_download_selected_filters_targets(tmp_path: Path) -> None:
    db = tmp_path / "sel.db"
    staging = tmp_path / "staging"
    c1 = sb.make_candidate(
        source="openalex",
        title="Selected Paper One",
        doi="10.1000/sel.1",
        pdf_urls=[{"url": "https://example.org/s1.pdf", "version_type": "published"}],
    )
    c2 = sb.make_candidate(
        source="openalex",
        title="Unselected Paper Two",
        doi="10.1000/sel.2",
        pdf_urls=[{"url": "https://example.org/s2.pdf", "version_type": "published"}],
    )
    with sb.connect_bridge_db(db) as conn:
        sb._upsert_candidate(conn, c1, initial_state="discovered")
        sb._upsert_candidate(conn, c2, initial_state="discovered")
        conn.commit()

    pdf1 = _make_pdf_bytes("Selected Paper One\nDOI: 10.1000/sel.1\nContent here.")
    client, transport = _instant_client({"s1.pdf": pdf1})
    manifest = sb.download_selected(
        ["10.1000/sel.1"],
        db,
        staging,
        query="data center cooling surrogate model",
        client=client,
    )
    assert manifest["counts"]["ingested"] == 1
    assert manifest["query"] == "data center cooling surrogate model"
    assert len(transport.calls) == 1
    with sb.connect_bridge_db(db) as conn:
        run_row = conn.execute(
            "SELECT query, manifest_json FROM bridge_runs WHERE run_id = ?",
            (manifest["run_id"],),
        ).fetchone()
    assert run_row is not None
    assert run_row["query"] == "data center cooling surrogate model"
    assert json.loads(run_row["manifest_json"])["query"] == "data center cooling surrogate model"
    st = sb.queue_status(db)
    by_id = {it["candidate_id"]: it["state"] for it in st["items"]}
    assert by_id[c1["candidate_id"]] == "ingested"
    assert by_id[c2["candidate_id"]] == "discovered"


def test_cli_download_ids_propagates_query_to_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "cli_sel.db"
    staging = tmp_path / "staging"
    out_manifest = tmp_path / "manifest.json"
    c1 = sb.make_candidate(
        source="openalex",
        title="CLI Selected Query Paper",
        doi="10.1000/cli.sel.1",
        pdf_urls=[{"url": "https://example.org/cs1.pdf", "version_type": "published"}],
    )
    with sb.connect_bridge_db(db) as conn:
        sb._upsert_candidate(conn, c1, initial_state="discovered")
        conn.commit()

    pdf1 = _make_pdf_bytes("CLI Selected Query Paper\nDOI: 10.1000/cli.sel.1\nContent here.")
    client, _ = _instant_client({"cs1.pdf": pdf1})
    monkeypatch.setattr(sb, "HttpClient", lambda *a, **kw: client)

    rc = sb.main(
        [
            "download",
            "--db",
            str(db),
            "--staging-dir",
            str(staging),
            "--ids",
            "10.1000/cli.sel.1",
            "--query",
            "data center cooling surrogate model",
            "--manifest",
            str(out_manifest),
        ]
    )
    assert rc == 0
    mf = json.loads(out_manifest.read_text(encoding="utf-8"))
    assert mf["query"] == "data center cooling surrogate model"
    assert mf["counts"]["ingested"] == 1


def test_build_arxiv_query_field_scoped_and_url() -> None:
    q = sb.build_arxiv_query("data center cooling surrogate model")
    assert "all:" not in q
    for term in ("data", "center", "cooling", "surrogate", "model"):
        assert f"(ti:{term} OR abs:{term})" in q
    assert " AND " in q

    # Quoted phrases, hyphenated term, and stopwords
    q_phrase = sb.build_arxiv_query('"data center" physics-informed cooling for a surrogate model')
    assert '(ti:"data center" OR abs:"data center")' in q_phrase
    assert '(ti:"physics-informed" OR abs:"physics-informed")' in q_phrase
    assert "(ti:cooling OR abs:cooling)" in q_phrase
    assert "(ti:surrogate OR abs:surrogate)" in q_phrase
    assert "(ti:model OR abs:model)" in q_phrase
    assert "ti:for " not in q_phrase and "ti:a " not in q_phrase

    # Deduplicates repeated terms while preserving order
    q_dedup = sb.build_arxiv_query("Cooling cooling surrogate model!")
    assert q_dedup == "(ti:Cooling OR abs:Cooling) AND (ti:surrogate OR abs:surrogate) AND (ti:model OR abs:model)"

    # Explicit field-scoped query passes through untouched
    explicit = 'ti:"thermal management" AND cat:cs.LG'
    assert sb.build_arxiv_query(explicit) == explicit

    # Stopwords-only fallback keeps tokens rather than emitting empty query
    q_sw = sb.build_arxiv_query("the and")
    assert "(ti:the OR abs:the)" in q_sw and "(ti:and OR abs:and)" in q_sw

    # Empty query raises ValueError
    with pytest.raises(ValueError, match="non-empty"):
        sb.build_arxiv_query("   ")

    # _search_arxiv sends field-scoped search_query (not all:) and sortBy=relevance
    atom_ok = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"></feed>"""
    client, transport = _instant_client(
        {"export.arxiv.org": sb.HttpResponse("https://export.arxiv.org/api/query", 200, {}, atom_ok)}
    )
    sb._search_arxiv(client, "data center cooling surrogate model", 5, env={})
    assert len(transport.calls) == 1
    parsed = sb.urllib.parse.parse_qs(sb.urllib.parse.urlsplit(transport.calls[0][0]).query)
    assert parsed["search_query"] == [q]
    assert parsed["sortBy"] == ["relevance"]
    assert parsed["sortOrder"] == ["descending"]
    # Rate limit stays >= 3s for arXiv
    assert sb.DEFAULT_SOURCE_INTERVALS["arxiv"] >= 3.0


# ---------------------------------------------------------------------------
# 5. Status labels (paywalled_no_oa, abstract_only, metadata_only) & gating
# ---------------------------------------------------------------------------


def test_status_labels_and_fulltext_gating(tmp_path: Path) -> None:
    db = tmp_path / "labels.db"
    staging = tmp_path / "staging"

    c_full = sb.make_candidate(
        source="openalex",
        title="Open Access Full Paper",
        doi="10.1000/full",
        pdf_urls=[{"url": "https://example.org/full.pdf", "version_type": "published"}],
        license_str="cc-by-4.0",
    )
    c_paywall = sb.make_candidate(
        source="openalex",
        title="Paywalled Paper",
        doi="10.1000/paywall",
        is_oa=False,
        oa_status="closed",
        abstract="Short abstract of a closed paper.",
    )
    c_abs = sb.make_candidate(
        source="semantic_scholar",
        title="Abstract Only Preprint",
        abstract="Only the abstract is available from the API; no PDF URL.",
    )
    c_meta = sb.make_candidate(
        source="crossref",
        title="Metadata Only Entry",
    )

    pdf_full = _make_pdf_bytes("Open Access Full Paper\nDOI: 10.1000/full\nMeasured error: 2.3 percent.")
    client, _ = _instant_client({"full.pdf": pdf_full})
    manifest = sb.download_candidates(
        [c_full, c_paywall, c_abs, c_meta],
        db,
        staging,
        query="status-labels",
        sources_queried=["openalex", "semantic_scholar", "crossref"],
        client=client,
        store_abstracts=True,
        store_metadata=True,
    )

    counts = manifest["counts"]
    assert counts["found"] == 4
    assert counts["deduped"] == 4
    assert counts["selected"] == 4
    assert counts["verified"] == 1
    assert counts["ingested"] == 1
    assert counts["paywalled_no_oa"] == 1
    assert counts["abstract_only"] == 1
    assert counts["metadata_only"] == 1
    assert counts["failed"] == 0
    assert counts["quarantined"] == 0
    assert manifest["run_id"].startswith("run-")
    assert manifest["query"] == "status-labels"
    assert set(manifest["sources_queried"]) == {"openalex", "semantic_scholar", "crossref"}

    # Full-text guard: only verified/ingested full-text paper is allowed!
    sb.assert_full_text_allowed(db, c_full["candidate_id"])
    with pytest.raises(PermissionError):
        sb.assert_full_text_allowed(db, c_paywall["candidate_id"])
    with pytest.raises(PermissionError):
        sb.assert_full_text_allowed(db, c_abs["candidate_id"])
    with pytest.raises(PermissionError):
        sb.assert_full_text_allowed(db, c_meta["candidate_id"])

    # Verify pra.py papers table labels strictly match access level
    with pra.connect_db(db) as conn:
        rows = {
            r["paper_id"]: r["access_level"]
            for r in conn.execute("SELECT paper_id, access_level FROM papers").fetchall()
        }
    assert rows[c_full["candidate_id"]] == "full"
    assert rows[c_paywall["candidate_id"]] == "abstract"
    assert rows[c_abs["candidate_id"]] == "abstract"
    assert rows[c_meta["candidate_id"]] == "metadata"

    # Also verify pra.answer_question blocks metadata-only paper
    ans = pra.answer_question(db, c_meta["candidate_id"], "What is the title?", mode="bm25")
    assert ans["answer"] == pra.NOT_STATED
    assert ans["retrieval_mode"] == "blocked-by-access-level"


# ---------------------------------------------------------------------------
# 6. Rate limiting, Retry-After, and exponential backoff with jitter
# ---------------------------------------------------------------------------


def test_rate_limiter_spacing_and_retry_after() -> None:
    now = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(secs: float) -> None:
        sleeps.append(round(secs, 4))
        now[0] += secs

    rl = sb.RateLimiter(clock=fake_clock, sleeper=fake_sleep)
    assert rl.wait("arxiv") == 0.0
    now[0] += 0.5
    assert rl.wait("arxiv") == pytest.approx(2.5)  # arXiv enforces >= 3.0s
    assert rl.wait("semantic_scholar") == 0.0
    now[0] += 0.2
    assert rl.wait("semantic_scholar") == pytest.approx(0.8)  # S2 enforces >= 1.0s
    assert sleeps == [2.5, 0.8]

    # Retry-After integer seconds
    assert sb.compute_backoff_delay(0, retry_after="7") == 7.0
    # Retry-After HTTP-date
    future_date = email.utils.formatdate(time.time() + 5, usegmt=True)
    ra_secs = sb.parse_retry_after(future_date)
    assert ra_secs is not None and 2.0 <= ra_secs <= 6.0
    # Exponential backoff with jitter (deterministic rng)
    d0 = sb.compute_backoff_delay(0, base=1.0, cap=60.0, rng=lambda: 0.0)
    d1 = sb.compute_backoff_delay(1, base=1.0, cap=60.0, rng=lambda: 1.0)
    assert d0 == pytest.approx(0.5)
    assert d1 == pytest.approx(2.0)

    # HttpClient honors 429 Retry-After then succeeds
    retry_sleeps: list[float] = []
    client, transport = _instant_client(
        {
            "example.org/flaky": [
                sb.HttpResponse("https://example.org/flaky", 429, {"Retry-After": "4"}, b""),
                sb.HttpResponse("https://example.org/flaky", 200, {"content-type": "application/json"}, b'{"ok": true}'),
            ]
        },
        sleeps=retry_sleeps,
    )
    data = client.get_json("crossref", "https://example.org/flaky")
    assert data == {"ok": True}
    assert len(transport.calls) == 2
    assert 4.0 in retry_sleeps


# ---------------------------------------------------------------------------
# 7. Optional-scihub / optional-scholar isolation & deletion simulation
# ---------------------------------------------------------------------------


def test_optional_scihub_isolation_and_deletion_simulation(tmp_path: Path) -> None:
    # Normal path never imports sci_hub, google_scholar, paper_search_mcp, or paperdl
    forbidden = ("sci_hub", "google_scholar", "paper_search_mcp", "paperdl", "arxiv_mcp_server")
    for mod_name in list(sys.modules):
        assert not any(f in mod_name for f in forbidden), f"Unexpected module loaded: {mod_name}"

    # Explicitly requesting scihub or scholar fails closed without env var
    with pytest.raises(PermissionError, match="PAPER_SEARCH_ENABLE_SCIHUB"):
        sb.search_topic("cooling", sources=["scihub"], env={})
    with pytest.raises(PermissionError, match="PAPER_SEARCH_ENABLE_SCHOLAR"):
        sb.search_topic("cooling", sources=["google_scholar"], env={})
    # Even with env var set, OA-first bridge refuses automatic invocation
    with pytest.raises(RuntimeError, match="not automatically invoked"):
        sb.search_topic("cooling", sources=["scihub"], env={"PAPER_SEARCH_ENABLE_SCIHUB": "1"})

    # Deletion simulation in a temp copy: delete optional-scihub, optional-scholar, and even vendor/paper-lookup
    temp_repo = tmp_path / "repo_copy"
    temp_repo.mkdir()
    shutil.copy2(REPO_ROOT / "pra.py", temp_repo / "pra.py")
    shutil.copy2(REPO_ROOT / "search_bridge.py", temp_repo / "search_bridge.py")
    shutil.copytree(REPO_ROOT / "vendor" / "paper-search-mcp", temp_repo / "vendor" / "paper-search-mcp")
    shutil.copytree(REPO_ROOT / "vendor" / "paperdl", temp_repo / "vendor" / "paperdl")
    # Also copy paper-lookup then remove it in a second check to verify fallback
    shutil.copytree(REPO_ROOT / "vendor" / "paper-lookup", temp_repo / "vendor" / "paper-lookup")

    # Delete optional folders
    for rel in (
        "vendor/paper-search-mcp/optional-scihub",
        "vendor/paper-search-mcp/optional-scholar",
        "vendor/paperdl/optional-scihub",
    ):
        target = temp_repo / rel
        if target.exists():
            shutil.rmtree(target)

    check_code = (
        "import sys, search_bridge as sb; "
        "xml = b'<feed xmlns=\"http://www.w3.org/2005/Atom\"><entry>"
        "<id>https://arxiv.org/abs/2402.00001v1</id><title>Test</title>"
        "<summary>Abs</summary><author><name>A B</name></author></entry></feed>'; "
        "recs = sb.parse_arxiv_atom(xml); "
        "assert recs[0]['arxiv_id'] == '2402.00001'; "
        "assert not any('sci_hub' in m or 'google_scholar' in m or 'paper_search_mcp' in m for m in sys.modules); "
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", check_code],
        cwd=str(temp_repo),
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "OK"

    # Now delete vendor/paper-lookup too — pure stdlib fallbacks keep working
    shutil.rmtree(temp_repo / "vendor" / "paper-lookup")
    proc2 = subprocess.run(
        [sys.executable, "-c", check_code],
        cwd=str(temp_repo),
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc2.returncode == 0, proc2.stderr
    assert proc2.stdout.strip() == "OK"


# ---------------------------------------------------------------------------
# 8. CLI --help and end-to-end status/manifest commands
# ---------------------------------------------------------------------------


def test_cli_help_and_manifest_secret_redaction(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (
        ["--help"],
        ["search", "--help"],
        ["download", "--help"],
        ["status", "--help"],
        ["manifest", "--help"],
    ):
        with pytest.raises(SystemExit) as exc:
            sb.main(argv)
        assert exc.value.code == 0
    capsys.readouterr()  # clear --help output

    db = tmp_path / "cli.db"
    staging = tmp_path / "staging"
    out_manifest = tmp_path / "manifest.json"
    c = sb.make_candidate(
        source="openalex",
        title="Secret Redaction Paper",
        doi="10.1000/redact",
        pdf_urls=[{"url": "https://example.org/p.pdf?api_key=MYSECRETKEY123&email=user@example.com"}],
    )
    pdf = _make_pdf_bytes("Secret Redaction Paper\nDOI: 10.1000/redact\nClean text.")
    client, _ = _instant_client({"p.pdf": pdf})
    sb.download_candidates([c], db, staging, query="redact", client=client)

    assert sb.main(["status", "--db", str(db), "--json"]) == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["counts"]["ingested"] == 1
    assert "MYSECRETKEY123" not in json.dumps(status_out)
    assert "user@example.com" not in json.dumps(status_out)

    assert sb.main(["manifest", "--db", str(db), "--out", str(out_manifest)]) == 0
    mf = json.loads(out_manifest.read_text(encoding="utf-8"))
    mf_text = json.dumps(mf)
    assert "MYSECRETKEY123" not in mf_text
    assert "user@example.com" not in mf_text
    assert "REDACTED" in mf["papers"][0]["source_url"]
