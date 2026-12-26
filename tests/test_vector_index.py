"""Tests for sqlite-vec vector index, migration, idempotency, and safe fallback."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import pra


def _make_agent_vec(**scores: float) -> list[float]:
    vec = [0.0] * len(pra.AGENT_CONCEPT_VOCAB)
    for concept, val in scores.items():
        vec[pra.AGENT_CONCEPT_INDEX[concept]] = float(val)
    return vec


def _make_paper_file(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


def _import_agent_embeddings(db_path: Path, paper_id: str, tmp_path: Path, score_fn) -> None:
    chunks_out = tmp_path / f"{paper_id}_chunks.jsonl"
    emb_in = tmp_path / f"{paper_id}_emb.jsonl"
    pra.embed_export(db_path, paper_id, chunks_out)
    rows = []
    for line in chunks_out.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        c_scores = score_fn(rec)
        rows.append(
            json.dumps(
                {
                    "chunk_id": rec["chunk_id"],
                    "summary": f"Summary for {rec['chunk_id']}",
                    "tags": ["test"],
                    "entities": ["CFD"],
                    "concept_scores": c_scores,
                    "embedder": "antigravity-agent",
                    "model": "test-model",
                }
            )
        )
    emb_in.write_text("\n".join(rows) + "\n", encoding="utf-8")
    pra.embed_import(db_path, paper_id, emb_in)


def _create_pre_vector_db(db_path: Path) -> tuple[str, str]:
    """Create a SQLite DB with the exact pre-v0.2.0 schema (no vec0, no vec_index_meta)."""
    legacy_schema = """
    CREATE TABLE papers (
        paper_id TEXT PRIMARY KEY,
        doi TEXT,
        doi_verified INTEGER NOT NULL DEFAULT 0,
        title TEXT NOT NULL,
        authors TEXT,
        year TEXT,
        venue TEXT,
        category TEXT,
        source TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK(source_type IN ('url', 'pdf', 'text')),
        extractor TEXT NOT NULL,
        page_count INTEGER NOT NULL DEFAULT 0,
        access_level TEXT NOT NULL CHECK(access_level IN ('full', 'abstract', 'metadata')),
        review_status TEXT NOT NULL DEFAULT 'draft',
        embedding_model TEXT NOT NULL,
        embedding_kind TEXT NOT NULL CHECK(embedding_kind IN ('semantic', 'none', 'hashing-baseline')),
        embedding_dim INTEGER NOT NULL DEFAULT 0,
        ingested_at TEXT NOT NULL
    );
    CREATE TABLE chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        paper_id TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        page_start INTEGER NOT NULL,
        page_end INTEGER NOT NULL,
        section TEXT NOT NULL,
        text TEXT NOT NULL,
        UNIQUE(paper_id, chunk_id),
        FOREIGN KEY(paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE
    );
    CREATE TABLE embeddings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        paper_id TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        model_name TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('semantic', 'hashing-baseline')),
        dim INTEGER NOT NULL,
        vector BLOB NOT NULL,
        UNIQUE(paper_id, chunk_id),
        FOREIGN KEY(paper_id, chunk_id) REFERENCES chunks(paper_id, chunk_id) ON DELETE CASCADE
    );
    CREATE TABLE agent_embeddings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        paper_id TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        summary TEXT NOT NULL,
        tags_json TEXT NOT NULL,
        entities_json TEXT NOT NULL,
        vocab_name TEXT NOT NULL,
        vocab_dim INTEGER NOT NULL,
        concept_scores_json TEXT NOT NULL,
        vector BLOB NOT NULL,
        embedder TEXT NOT NULL,
        model TEXT NOT NULL,
        embedded_at TEXT NOT NULL,
        UNIQUE(paper_id, chunk_id),
        FOREIGN KEY(paper_id, chunk_id) REFERENCES chunks(paper_id, chunk_id) ON DELETE CASCADE
    );
    """
    conn = sqlite3.connect(str(db_path))
    conn.executescript(legacy_schema)

    hashing = pra.HashingEmbedder(dim=pra.DEFAULT_HASHING_DIM)
    p1 = "paper-alpha"
    p2 = "paper-beta"
    conn.execute(
        "INSERT INTO papers VALUES (?, ?, 1, 'Alpha Thermal Paper', 'A. Author', '2025', 'J. CFD', 'dc', 'alpha.txt', 'text', 'text', 2, 'full', 'draft', ?, 'hashing-baseline', ?, '2026-01-01T00:00:00+00:00')",
        (p1, "10.1000/alpha", hashing.model_name, hashing.dim),
    )
    conn.execute(
        "INSERT INTO papers VALUES (?, ?, 0, 'Beta Mesh Paper', 'B. Author', '2025', 'J. Mesh', 'cfd', 'beta.txt', 'text', 'text', 1, 'full', 'draft', ?, 'hashing-baseline', ?, '2026-01-01T00:00:00+00:00')",
        (p2, "10.1000/beta", hashing.model_name, hashing.dim),
    )

    chunks_data = [
        (p1, "C0001", 0, 1, 1, "Abstract", "Rack inlet temperature RMSE is 0.42 C across 60 CFD simulations.", {"rack_inlet_temperature": 0.95, "error_metrics": 0.85, "datacenter_room": 0.8}),
        (p1, "C0002", 1, 2, 2, "Validation", "Experimental wind-tunnel validation showed MAE of 0.31 C.", {"experimental_validation": 0.9, "error_metrics": 0.75}),
        (p2, "C0001", 0, 1, 1, "Mesh", "Grid independence was tested with 2.4 million cells and zero thermal drift.", {}),  # zero agent vector edge case
    ]
    for pid, cid, idx, ps, pe, sec, text, scores in chunks_data:
        conn.execute(
            "INSERT INTO chunks (paper_id, chunk_id, chunk_index, page_start, page_end, section, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pid, cid, idx, ps, pe, sec, text),
        )
        vec = _make_agent_vec(**scores)
        conn.execute(
            "INSERT INTO agent_embeddings (paper_id, chunk_id, summary, tags_json, entities_json, vocab_name, vocab_dim, concept_scores_json, vector, embedder, model, embedded_at) VALUES (?, ?, ?, '[]', '[]', ?, ?, ?, ?, 'antigravity-agent', 'legacy-model', '2026-01-01T00:00:00+00:00')",
            (pid, cid, f"legacy {cid}", pra.AGENT_EMBED_VOCAB_NAME, len(pra.AGENT_CONCEPT_VOCAB), json.dumps(scores), pra.pack_vector(vec)),
        )
        emb_vec = hashing.embed(f"{sec}\n{text}")
        conn.execute(
            "INSERT INTO embeddings (paper_id, chunk_id, model_name, kind, dim, vector) VALUES (?, ?, ?, 'hashing-baseline', ?, ?)",
            (pid, cid, hashing.model_name, hashing.dim, pra.pack_vector(emb_vec)),
        )
    conn.commit()
    conn.close()
    return p1, p2


def test_sqlite_vec_loads_and_reports_version() -> None:
    assert pra._sqlite_vec is not None, "sqlite-vec should be installed in test environment"
    conn = sqlite3.connect(":memory:")
    assert pra.load_sqlite_vec(conn) is True
    ver = pra.sqlite_vec_version(conn)
    assert ver is not None and ver.startswith("v")
    conn.close()


def test_migration_from_pre_vector_db_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    p1, _p2 = _create_pre_vector_db(db_path)

    # Confirm pre-migration DB has no vec0 or vec_index_meta table
    raw = sqlite3.connect(str(db_path))
    pre_tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "vec_index_meta" not in pre_tables
    assert pra.AGENT_VEC_INDEX_TABLE not in pre_tables
    raw_agent_before = raw.execute("SELECT paper_id, chunk_id, vector, embedder, model FROM agent_embeddings ORDER BY paper_id, chunk_id").fetchall()
    raw_emb_before = raw.execute("SELECT paper_id, chunk_id, vector, dim FROM embeddings ORDER BY paper_id, chunk_id").fetchall()
    raw.close()

    # First migration
    res1 = pra.migrate_vector_index(db_path)
    assert res1["status"] == "ok"
    assert res1["sqlite_vec_available"] is True
    ai1 = res1["agent_index"]
    assert ai1["source_rows"] == 3
    assert ai1["indexed_rows"] == 2  # 1 zero vector excluded cleanly
    assert ai1["zero_rows"] == 1
    assert ai1["added"] == 2
    assert ai1["removed"] == 0
    assert len(res1["embedding_indexes"]) == 1
    ei1 = res1["embedding_indexes"][0]
    assert ei1["table"] == f"vec_embeddings_{pra.DEFAULT_HASHING_DIM}"
    assert ei1["source_rows"] == 3
    assert ei1["indexed_rows"] == 3
    assert ei1["added"] == 3

    # Original source-of-truth tables completely untouched
    raw = sqlite3.connect(str(db_path))
    raw_agent_after = raw.execute("SELECT paper_id, chunk_id, vector, embedder, model FROM agent_embeddings ORDER BY paper_id, chunk_id").fetchall()
    raw_emb_after = raw.execute("SELECT paper_id, chunk_id, vector, dim FROM embeddings ORDER BY paper_id, chunk_id").fetchall()
    raw.close()
    assert raw_agent_after == raw_agent_before
    assert raw_emb_after == raw_emb_before

    # Search answers on migrated data using sqlite-vec backend
    results, eff_mode, _note, backend = pra.search_db_with_meta(
        db_path, "rack inlet temperature RMSE", top_k=3, mode="agent"
    )
    assert backend == pra.VECTOR_BACKEND_SQLITE_VEC
    assert eff_mode == "agent(bm25+concept-cosine)"
    assert results[0].chunk.paper_id == p1
    assert results[0].chunk.chunk_id == "C0001"
    assert results[0].chunk.page_start == 1
    # Zero-vector chunk must not sort above non-zero relevant chunks
    assert results[-1].chunk.chunk_id == "C0001" or results[-1].vector_score == 0.0

    # Vector-only search also uses sqlite-vec backend
    v_res, v_mode, _v_note, v_backend = pra.search_db_with_meta(
        db_path, "wind-tunnel validation MAE", top_k=2, mode="vector"
    )
    assert v_backend == pra.VECTOR_BACKEND_SQLITE_VEC
    assert v_mode == "vector(hashing-baseline)"
    assert v_res[0].chunk.chunk_id == "C0002"

    # Idempotent re-migration makes zero changes
    res2 = pra.migrate_vector_index(db_path)
    assert res2["status"] == "ok"
    assert res2["agent_index"]["added"] == 0
    assert res2["agent_index"]["removed"] == 0
    assert res2["agent_index"]["indexed_rows"] == 2
    assert res2["embedding_indexes"][0]["added"] == 0
    assert res2["embedding_indexes"][0]["removed"] == 0

    # Explicit rebuild succeeds and preserves counts
    res3 = pra.migrate_vector_index(db_path, rebuild=True)
    assert res3["status"] == "ok"
    assert res3["agent_index"]["indexed_rows"] == 2
    assert res3["embedding_indexes"][0]["indexed_rows"] == 3

    # Fail-closed verify still works strictly on migrated DB
    draft_ok = tmp_path / "draft_ok.md"
    draft_ok.write_text("- Rack inlet temperature RMSE is 0.42 C [C0001 p.1].\n", encoding="utf-8")
    _u, viols_ok, _ = pra.verify_draft(db_path, p1, draft_ok)
    assert viols_ok == []

    draft_bad = tmp_path / "draft_bad.md"
    draft_bad.write_text("- Rack inlet temperature RMSE is 9.99 C [C0001 p.1].\n", encoding="utf-8")
    _u, viols_bad, _ = pra.verify_draft(db_path, p1, draft_bad)
    assert any(v.kind == "invented_or_unverified_number" for v in viols_bad)


def test_vector_index_ranking_matches_brute_force_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "parity.db"
    p_a = _make_paper_file(
        tmp_path,
        "a.txt",
        "=== PAGE 1 ===\nThermal\nRack inlet temperature and airflow velocity in datacenter room.\n\n"
        "=== PAGE 2 ===\nMesh\nGrid independence study and mesh convergence analysis.\n",
    )
    p_b = _make_paper_file(
        tmp_path,
        "b.txt",
        "=== PAGE 1 ===\nSurrogate\nGaussian process kriging surrogate model with adaptive active learning.\n",
    )
    pid_a, *_ = pra.ingest_source(db_path, str(p_a), access_level="full", title="A", embedder_choice="hashing")
    pid_b, *_ = pra.ingest_source(db_path, str(p_b), access_level="full", title="B", embedder_choice="hashing")

    _import_agent_embeddings(
        db_path,
        pid_a,
        tmp_path,
        lambda rec: (
            {"rack_inlet_temperature": 0.9, "airflow_velocity": 0.8, "datacenter_room": 0.7}
            if "Rack inlet" in rec["text"]
            else {"mesh_grid": 0.95, "grid_independence": 0.9}
        ),
    )
    _import_agent_embeddings(
        db_path,
        pid_b,
        tmp_path,
        lambda _rec: {"gaussian_process_kriging": 0.95, "surrogate_model": 0.9, "adaptive_active_learning": 0.8},
    )

    for mode, query in [
        ("agent", "rack inlet temperature airflow"),
        ("hybrid", "gaussian process surrogate model"),
        ("vector", "grid independence mesh convergence"),
    ]:
        vec_res, vec_mode, _n1, vec_backend = pra.search_db_with_meta(db_path, query, top_k=5, mode=mode)
        assert vec_backend == pra.VECTOR_BACKEND_SQLITE_VEC

        monkeypatch.setattr(pra, "_sqlite_vec", None)
        bf_res, bf_mode, _n2, bf_backend = pra.search_db_with_meta(db_path, query, top_k=5, mode=mode)
        assert bf_backend == pra.VECTOR_BACKEND_BRUTE_FORCE
        monkeypatch.undo()

        assert vec_mode == bf_mode
        assert [(r.chunk.paper_id, r.chunk.chunk_id) for r in vec_res] == [
            (r.chunk.paper_id, r.chunk.chunk_id) for r in bf_res
        ]
        for rv, rb in zip(vec_res, bf_res):
            assert rv.score == pytest.approx(rb.score, abs=1e-4)
            assert rv.vector_score == pytest.approx(rb.vector_score, abs=1e-4)

    # Paper-scoped partition key filtering
    scoped_res, _sm, _sn, scoped_backend = pra.search_db_with_meta(
        db_path, "gaussian process surrogate", top_k=5, paper_ref=pid_a, mode="agent"
    )
    assert scoped_backend == pra.VECTOR_BACKEND_SQLITE_VEC
    assert all(r.chunk.paper_id == pid_a for r in scoped_res)


def test_fallback_when_sqlite_vec_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "fallback.db"
    src = _make_paper_file(
        tmp_path,
        "paper.txt",
        "=== PAGE 1 ===\nResults\nValidation RMSE is 0.15 C for the thermal surrogate model.\n",
    )

    monkeypatch.setattr(pra, "_sqlite_vec", None)
    pid, *_ = pra.ingest_source(db_path, str(src), access_level="full", title="Fallback Test", embedder_choice="hashing")
    _import_agent_embeddings(
        db_path,
        pid,
        tmp_path,
        lambda _rec: {"validation_comparison": 0.9, "error_metrics": 0.85, "surrogate_model": 0.8},
    )

    # Migration skips safely without error or data loss
    mig = pra.migrate_vector_index(db_path)
    assert mig["status"] == "skipped"
    assert mig["sqlite_vec_available"] is False

    # Search falls back automatically to brute-force cosine
    res, mode, _note, backend = pra.search_db_with_meta(
        db_path, "validation RMSE surrogate", top_k=3, mode="agent"
    )
    assert backend == pra.VECTOR_BACKEND_BRUTE_FORCE
    assert mode == "agent(bm25+concept-cosine)"
    assert len(res) == 1
    assert res[0].chunk.paper_id == pid

    v_res, v_mode, _vn, v_backend = pra.search_db_with_meta(
        db_path, "validation RMSE", top_k=3, mode="vector"
    )
    assert v_backend == pra.VECTOR_BACKEND_BRUTE_FORCE
    assert v_mode == "vector(hashing-baseline)"
    assert len(v_res) == 1


def test_stale_index_falls_back_safely_until_remigrated(tmp_path: Path) -> None:
    db_path = tmp_path / "stale.db"
    p1, p2 = _create_pre_vector_db(db_path)
    pra.migrate_vector_index(db_path)

    # Simulate an out-of-band direct insert bypassing embed_import
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT INTO chunks (paper_id, chunk_id, chunk_index, page_start, page_end, section, text) VALUES (?, 'C0099', 99, 9, 9, 'Extra', 'Extra thermal buoyancy chunk.')",
            (p2,),
        )
        conn.execute(
            "INSERT INTO agent_embeddings (paper_id, chunk_id, summary, tags_json, entities_json, vocab_name, vocab_dim, concept_scores_json, vector, embedder, model, embedded_at) VALUES (?, 'C0099', 'extra', '[]', '[]', ?, ?, '{}', ?, 'antigravity-agent', 'm', '2026-01-01T00:00:00+00:00')",
            (p2, pra.AGENT_EMBED_VOCAB_NAME, len(pra.AGENT_CONCEPT_VOCAB), pra.pack_vector(_make_agent_vec(buoyancy_stratification=0.95))),
        )
        conn.commit()

    # Stale index detected -> falls back safely to brute-force cosine so new chunk is NOT missed
    res, _mode, _note, backend = pra.search_db_with_meta(db_path, "thermal buoyancy", top_k=5, mode="agent")
    assert backend == pra.VECTOR_BACKEND_BRUTE_FORCE
    assert any(r.chunk.chunk_id == "C0099" for r in res)

    # Re-migrating restores sqlite-vec backend
    mig = pra.migrate_vector_index(db_path)
    assert mig["agent_index"]["added"] == 1
    res2, _m2, _n2, backend2 = pra.search_db_with_meta(db_path, "thermal buoyancy", top_k=5, mode="agent")
    assert backend2 == pra.VECTOR_BACKEND_SQLITE_VEC
    assert any(r.chunk.chunk_id == "C0099" for r in res2)
    assert p1 != p2


def test_reingest_cleans_orphan_vec_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "reingest.db"
    src = _make_paper_file(
        tmp_path,
        "paper.txt",
        "=== PAGE 1 ===\nThermal\nFirst version airflow velocity 1.2 m/s.\n",
    )
    pid, *_ = pra.ingest_source(db_path, str(src), access_level="full", title="Reingest", paper_id="reingest-1", embedder_choice="hashing")
    _import_agent_embeddings(db_path, pid, tmp_path, lambda _r: {"airflow_velocity": 0.9})

    # Re-ingest with same paper_id
    src.write_text("=== PAGE 1 ===\nThermal\nSecond version pressure drop 4.5 Pa.\n", encoding="utf-8")
    pra.ingest_source(db_path, str(src), access_level="full", title="Reingest v2", paper_id="reingest-1", embedder_choice="hashing")

    with pra.connect_db(db_path) as conn:
        agent_vec_cnt = conn.execute(f"SELECT COUNT(*) FROM {pra.AGENT_VEC_INDEX_TABLE}").fetchone()[0]
        emb_vec_cnt = conn.execute(f"SELECT COUNT(*) FROM vec_embeddings_{pra.DEFAULT_HASHING_DIM}").fetchone()[0]
        chunk_cnt = conn.execute("SELECT COUNT(*) FROM chunks WHERE paper_id = ?", (pid,)).fetchone()[0]
    assert agent_vec_cnt == 0
    assert emb_vec_cnt == chunk_cnt


def test_cli_migrate_and_search_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "cli.db"
    _create_pre_vector_db(db_path)

    rc = pra.main(["migrate-vectors", "--db", str(db_path), "--json"])
    assert rc == 0
    mig_out = json.loads(capsys.readouterr().out)
    assert mig_out["status"] == "ok"
    assert mig_out["sqlite_vec_available"] is True

    rc2 = pra.main(["search", "--db", str(db_path), "--query", "rack inlet temperature", "--mode", "agent", "--json"])
    assert rc2 == 0
    search_out = json.loads(capsys.readouterr().out)
    assert search_out["vector_backend"] == pra.VECTOR_BACKEND_SQLITE_VEC
    assert len(search_out["results"]) > 0
