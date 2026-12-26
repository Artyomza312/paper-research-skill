"""Synthetic 50,000-chunk vector search benchmark: sqlite-vec (vec0) vs brute-force cosine.

Compares honest wall-clock latency (including SQLite query/unpack overhead) for:
  1. 60-dim concept vectors (agent_embeddings -> agent_vec_index)
  2. 384-dim dense vectors (embeddings -> vec_embeddings_384)

Saves structured JSON results without touching pilot/ data.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pra  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    s = sorted(vals)
    idx = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return s[idx]


def _stats(vals: list[float]) -> dict[str, float]:
    return {
        "mean_ms": round(statistics.mean(vals), 2),
        "median_ms": round(statistics.median(vals), 2),
        "p95_ms": round(_pct(vals, 95), 2),
        "min_ms": round(min(vals), 2),
        "max_ms": round(max(vals), 2),
    }


def _bench_dim(
    n_chunks: int,
    dim: int,
    n_queries: int,
    n_bf_queries: int,
    top_k: int,
    source_table: str,
    vec_table: str,
    seed: int,
) -> dict[str, object]:
    print(f"Benchmarking {n_chunks} chunks, dim={dim} ({vec_table})...", flush=True)
    rng = np.random.default_rng(seed)
    py_rng = random.Random(seed)

    # Generate normalized float32 vectors in [0, 1] (or signed for dense)
    if source_table == "agent_embeddings":
        raw = rng.uniform(0.0, 1.0, size=(n_chunks, dim)).astype(np.float32)
        # Sparsify ~70% to mimic realistic concept-vector scores
        mask = rng.random(size=(n_chunks, dim)) < 0.30
        raw *= mask
        # Ensure no accidental zero vectors
        zero_rows = np.where(np.linalg.norm(raw, axis=1) == 0.0)[0]
        for zi in zero_rows:
            raw[zi, int(zi % dim)] = 0.5
        q_vecs = rng.uniform(0.0, 1.0, size=(n_queries, dim)).astype(np.float32)
        q_mask = rng.random(size=(n_queries, dim)) < 0.20
        q_vecs *= q_mask
        for qi in range(n_queries):
            if float(np.linalg.norm(q_vecs[qi])) == 0.0:
                q_vecs[qi, qi % dim] = 0.75
    else:
        raw = rng.normal(0.0, 1.0, size=(n_chunks, dim)).astype(np.float32)
        norms = np.linalg.norm(raw, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        raw /= norms
        q_vecs = rng.normal(0.0, 1.0, size=(n_queries, dim)).astype(np.float32)
        q_norms = np.linalg.norm(q_vecs, axis=1, keepdims=True)
        q_norms[q_norms == 0.0] = 1.0
        q_vecs /= q_norms

    with tempfile.TemporaryDirectory(prefix=f"pra_vec_bench_{dim}_") as tmpdir:
        db_path = Path(tmpdir) / "bench.db"
        conn = pra.connect_db(db_path)
        assert pra.load_sqlite_vec(conn), "sqlite-vec must be available for this benchmark"
        vec_ver = pra.sqlite_vec_version(conn)

        n_papers = max(1, n_chunks // 50)
        paper_rows = [
            (
                f"bench-p{p:04d}",
                None,
                0,
                f"Synthetic Bench Paper {p:04d}",
                None,
                "2026",
                None,
                "bench",
                f"synth_{p:04d}.txt",
                "text",
                "text",
                5,
                "full",
                "draft",
                "synthetic",
                "semantic",
                dim,
                "2026-12-26T00:00:00+00:00",
            )
            for p in range(n_papers)
        ]
        conn.executemany(
            """
            INSERT INTO papers (
                paper_id, doi, doi_verified, title, authors, year, venue, category,
                source, source_type, extractor, page_count, access_level, review_status,
                embedding_model, embedding_kind, embedding_dim, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            paper_rows,
        )

        # Insert chunks + source embeddings in batches
        batch_size = 5000
        for start in range(0, n_chunks, batch_size):
            end = min(n_chunks, start + batch_size)
            chunk_batch = []
            emb_batch = []
            for i in range(start, end):
                pid = f"bench-p{(i // 50) % n_papers:04d}"
                cid = f"C{i:06d}"
                chunk_batch.append((pid, cid, i % 50, (i % 5) + 1, (i % 5) + 1, "Results", f"Synthetic chunk {i}"))
                blob = raw[i].tobytes()
                if source_table == "agent_embeddings":
                    emb_batch.append(
                        (
                            pid,
                            cid,
                            "summary",
                            "[]",
                            "[]",
                            pra.AGENT_EMBED_VOCAB_NAME,
                            dim,
                            "{}",
                            blob,
                            "antigravity-agent",
                            "bench-model",
                            "2026-12-26T00:00:00+00:00",
                        )
                    )
                else:
                    emb_batch.append((pid, cid, "bench-dense", "semantic", dim, blob))

            conn.executemany(
                "INSERT INTO chunks (paper_id, chunk_id, chunk_index, page_start, page_end, section, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                chunk_batch,
            )
            if source_table == "agent_embeddings":
                conn.executemany(
                    """
                    INSERT INTO agent_embeddings (
                        paper_id, chunk_id, summary, tags_json, entities_json,
                        vocab_name, vocab_dim, concept_scores_json, vector,
                        embedder, model, embedded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    emb_batch,
                )
            else:
                conn.executemany(
                    "INSERT INTO embeddings (paper_id, chunk_id, model_name, kind, dim, vector) VALUES (?, ?, ?, ?, ?, ?)",
                    emb_batch,
                )
        conn.commit()
        db_size_before_mb = db_path.stat().st_size / (1024 * 1024)
        conn.close()

        # Time idempotent migration into sqlite-vec vec0 table
        t_mig0 = time.perf_counter()
        mig_summary = pra.migrate_vector_index(db_path)
        mig_s = time.perf_counter() - t_mig0
        db_size_after_mb = db_path.stat().st_size / (1024 * 1024)
        wal = db_path.with_name(db_path.name + "-wal")
        if wal.is_file():
            db_size_after_mb += wal.stat().st_size / (1024 * 1024)

        conn = pra.connect_db(db_path)
        # Warm-up 1 query each
        _ = pra.query_vec_index(conn, vec_table, q_vecs[0].tolist(), top_k=top_k)

        # Measure sqlite-vec KNN query latency (DB-side vec0 scan + top-k return)
        vec0_lat_ms: list[float] = []
        vec0_hits: list[list[int]] = []
        for qi in range(n_queries):
            qv = q_vecs[qi].tolist()
            t0 = time.perf_counter()
            hits = pra.query_vec_index(conn, vec_table, qv, top_k=top_k)
            vec0_lat_ms.append((time.perf_counter() - t0) * 1000.0)
            vec0_hits.append([rid for rid, _ in hits])

        # Measure sqlite-vec + chunk hydration (full end-to-end top-k retrieval)
        vec0_hydrated_ms: list[float] = []
        for qi in range(n_queries):
            qv = q_vecs[qi].tolist()
            t0 = time.perf_counter()
            hits = pra.query_vec_index(conn, vec_table, qv, top_k=top_k)
            _ = pra._load_chunks_by_rowids(conn, [rid for rid, _ in hits])
            vec0_hydrated_ms.append((time.perf_counter() - t0) * 1000.0)

        # Measure current brute-force cosine search in Python (load blobs from SQLite + pra.cosine_similarity loop)
        bf_count = min(n_queries, max(1, n_bf_queries))
        bf_lat_ms: list[float] = []
        bf_hits: list[list[int]] = []
        for qi in range(bf_count):
            qv = q_vecs[qi].tolist()
            t0 = time.perf_counter()
            if source_table == "agent_embeddings":
                rows = conn.execute(
                    "SELECT c.id, ae.vector FROM chunks c JOIN agent_embeddings ae ON ae.paper_id = c.paper_id AND ae.chunk_id = c.chunk_id"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT c.id, e.vector FROM chunks c JOIN embeddings e ON e.paper_id = c.paper_id AND e.chunk_id = c.chunk_id WHERE e.dim = ?",
                    (dim,),
                ).fetchall()
            scored = [(int(r[0]), pra.cosine_similarity(qv, pra.unpack_vector(r[1]))) for r in rows]
            scored.sort(key=lambda x: -x[1])
            top = scored[:top_k]
            elapsed = (time.perf_counter() - t0) * 1000.0
            bf_lat_ms.append(elapsed)
            bf_hits.append([rid for rid, _ in top])
            print(f"  dim={dim} bf query {qi + 1}/{bf_count}: {elapsed:.1f} ms", flush=True)

        # Check exact top-k recall parity on evaluated queries
        recalls: list[float] = []
        for vh, bh in zip(vec0_hits[:bf_count], bf_hits):
            if not bh:
                recalls.append(1.0)
            else:
                recalls.append(len(set(vh) & set(bh)) / len(bh))

        conn.close()

    vec0_stats = _stats(vec0_lat_ms)
    vec0_hyd_stats = _stats(vec0_hydrated_ms)
    bf_stats = _stats(bf_lat_ms)
    speedup_mean = round(bf_stats["mean_ms"] / vec0_stats["mean_ms"], 2) if vec0_stats["mean_ms"] > 0 else None
    speedup_median = round(bf_stats["median_ms"] / vec0_stats["median_ms"], 2) if vec0_stats["median_ms"] > 0 else None
    speedup_hyd_mean = round(bf_stats["mean_ms"] / vec0_hyd_stats["mean_ms"], 2) if vec0_hyd_stats["mean_ms"] > 0 else None
    speedup_hyd_median = round(bf_stats["median_ms"] / vec0_hyd_stats["median_ms"], 2) if vec0_hyd_stats["median_ms"] > 0 else None

    _ = py_rng  # keep deterministic seed reference
    return {
        "n_chunks": n_chunks,
        "dim": dim,
        "source_table": source_table,
        "vec_table": vec_table,
        "sqlite_vec_version": vec_ver,
        "n_queries": n_queries,
        "n_bf_queries": bf_count,
        "top_k": top_k,
        "migration_seconds": round(mig_s, 3),
        "db_size_before_mb": round(db_size_before_mb, 2),
        "db_size_after_mb": round(db_size_after_mb, 2),
        "recall_at_k_mean": round(statistics.mean(recalls), 4),
        "brute_force_cosine": bf_stats,
        "sqlite_vec_knn": vec0_stats,
        "sqlite_vec_knn_plus_hydrate": vec0_hyd_stats,
        "speedup_knn_vs_brute_force": {
            "mean": speedup_mean,
            "median": speedup_median,
        },
        "speedup_hydrated_vs_brute_force": {
            "mean": speedup_hyd_mean,
            "median": speedup_hyd_median,
        },
        "migration_status": mig_summary["status"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark sqlite-vec vs brute-force cosine on synthetic chunks.")
    parser.add_argument("--chunks", type=int, default=50000)
    parser.add_argument("--queries", type=int, default=20)
    parser.add_argument("--bf-queries", type=int, default=5, help="Number of brute-force cosine queries (subset of --queries).")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--dims", default="60,384", help="Comma-separated dims to benchmark (e.g. 60 or 60,384).")
    parser.add_argument("--out", default="benchmarks/vector_bench_results.json")
    args = parser.parse_args()

    wanted_dims = {int(d.strip()) for d in args.dims.split(",") if d.strip()}
    scenarios = []
    if len(pra.AGENT_CONCEPT_VOCAB) in wanted_dims:
        scenarios.append(
            _bench_dim(
                n_chunks=args.chunks,
                dim=len(pra.AGENT_CONCEPT_VOCAB),
                n_queries=args.queries,
                n_bf_queries=args.bf_queries,
                top_k=args.top_k,
                source_table="agent_embeddings",
                vec_table=pra.AGENT_VEC_INDEX_TABLE,
                seed=42,
            )
        )
    if 384 in wanted_dims:
        scenarios.append(
            _bench_dim(
                n_chunks=args.chunks,
                dim=384,
                n_queries=args.queries,
                n_bf_queries=args.bf_queries,
                top_k=args.top_k,
                source_table="embeddings",
                vec_table="vec_embeddings_384",
                seed=123,
            )
        )

    results = {
        "benchmark": "sqlite-vec vec0 vs brute-force Python cosine",
        "n_chunks": args.chunks,
        "n_queries": args.queries,
        "n_bf_queries": args.bf_queries,
        "top_k": args.top_k,
        "python_version": sys.version.split()[0],
        "scenarios": scenarios,
    }

    text = json.dumps(results, indent=2)
    print(text)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
