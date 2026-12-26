"""Reproducible scale benchmark for pra.py (synthetic papers, known ground truth).

NO local embedding model is used (--embedder none / bm25-only).
Measures honest wall-clock time, RSS memory, DB size, retrieval accuracy,
and cross-paper number isolation at N=1000 papers.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pra  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return s[idx]


def run_benchmark(n_papers: int = 1000, n_queries: int = 25) -> dict[str, object]:
    proc = psutil.Process(os.getpid())
    rss_start_mb = proc.memory_info().rss / (1024 * 1024)
    tracemalloc.start()

    with tempfile.TemporaryDirectory(prefix="pra_scale_") as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "scale.db"
        src_dir = tmp / "papers"
        src_dir.mkdir()

        ground_truth: dict[int, dict[str, str]] = {}
        t_ingest_0 = time.perf_counter()
        total_chunks = 0

        for i in range(1, n_papers + 1):
            tok = f"scalekey{i:04d}"
            runs = 100 + i * 7
            mae = f"{(i * 0.0137 + 0.10):.4f}"
            rmse = f"{(i * 0.0213 + 0.25):.4f}"
            doi = f"10.9999/scale.{i:04d}"
            p_file = src_dir / f"p_{i:04d}.txt"
            p_file.write_text(
                f"=== PAGE 1 ===\nAbstract\n"
                f"Synthetic datacenter thermal surrogate study {tok} evaluates airflow and rack inlet temperature "
                f"using {runs} CFD simulations with Latin Hypercube Sampling.\n\n"
                f"=== PAGE 2 ===\nValidation and Results\n"
                f"For {tok}, the held-out test MAE is {mae} C and the held-out test RMSE is {rmse} C.\n"
                f"No experimental wind-tunnel measurements were collected.\n",
                encoding="utf-8",
            )
            pid, chunks, *_ = pra.ingest_source(
                db_path=db_path,
                source=str(p_file),
                access_level="full",
                title=f"Synthetic Scale Paper {i:04d}",
                doi=doi,
                embedder_choice="none",
            )
            total_chunks += len(chunks)
            ground_truth[i] = {
                "paper_id": pid,
                "doi": doi,
                "token": tok,
                "runs": str(runs),
                "mae": mae,
                "rmse": rmse,
            }

        t_ingest_s = time.perf_counter() - t_ingest_0
        rss_after_ingest_mb = proc.memory_info().rss / (1024 * 1024)
        db_bytes = db_path.stat().st_size if db_path.is_file() else 0
        wal_path = db_path.with_name(db_path.name + "-wal")
        if wal_path.is_file():
            db_bytes += wal_path.stat().st_size

        # Sample evenly spaced target papers across the corpus
        step = max(1, n_papers // n_queries)
        sample_ids = list(range(1, n_papers + 1, step))[:n_queries]

        # Global search across all N papers
        search_lat_ms: list[float] = []
        top1_hits = 0
        for idx in sample_ids:
            gt = ground_truth[idx]
            q = f"{gt['token']} held-out test MAE"
            t0 = time.perf_counter()
            res, mode, _ = pra.search_db(db_path, q, top_k=5, mode="bm25")
            search_lat_ms.append((time.perf_counter() - t0) * 1000.0)
            if res and res[0].chunk.paper_id == gt["paper_id"]:
                top1_hits += 1

        # Grounded per-paper answer + cross-contamination check
        answer_lat_ms: list[float] = []
        answer_exact_hits = 0
        cross_contaminations = 0
        for idx in sample_ids:
            gt = ground_truth[idx]
            neighbor_idx = (idx % n_papers) + 1
            neighbor_gt = ground_truth[neighbor_idx]
            q = f"{gt['token']} held-out test MAE"
            t0 = time.perf_counter()
            ans = pra.answer_question(db_path, gt["paper_id"], q, mode="bm25")
            answer_lat_ms.append((time.perf_counter() - t0) * 1000.0)
            if gt["mae"] in ans["answer"]:
                answer_exact_hits += 1
            if neighbor_gt["mae"] in ans["answer"] and neighbor_gt["mae"] != gt["mae"]:
                cross_contaminations += 1

        # Verify draft rejection of neighbor paper's number
        verify_caught = 0
        draft_file = tmp / "cross_check.md"
        for idx in sample_ids[:5]:
            gt = ground_truth[idx]
            neighbor_gt = ground_truth[(idx % n_papers) + 1]
            with pra.connect_db(db_path) as conn:
                chunks = pra.load_chunks(conn, paper_id=gt["paper_id"])
            c_val = next(c for c in chunks if "held-out test MAE" in c.text)
            draft_file.write_text(
                f"- Held-out test MAE is {neighbor_gt['mae']} C [{c_val.chunk_id} p.{c_val.page_start}].\n",
                encoding="utf-8",
            )
            _, viols, _ = pra.verify_draft(db_path, gt["paper_id"], draft_file)
            if any(v.kind == "invented_or_unverified_number" for v in viols):
                verify_caught += 1

        rss_end_mb = proc.memory_info().rss / (1024 * 1024)
        _, peak_py_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    return {
        "n_papers": n_papers,
        "total_chunks": total_chunks,
        "n_queries": len(sample_ids),
        "embedder": "none (bm25-only; no local ML model)",
        "ingest_total_s": round(t_ingest_s, 3),
        "ingest_papers_per_s": round(n_papers / t_ingest_s, 2) if t_ingest_s > 0 else None,
        "db_size_mb": round(db_bytes / (1024 * 1024), 2),
        "rss_start_mb": round(rss_start_mb, 2),
        "rss_after_ingest_mb": round(rss_after_ingest_mb, 2),
        "rss_end_mb": round(rss_end_mb, 2),
        "python_peak_alloc_mb": round(peak_py_bytes / (1024 * 1024), 2),
        "search_top1_hits": f"{top1_hits}/{len(sample_ids)}",
        "search_ms_mean": round(statistics.mean(search_lat_ms), 2),
        "search_ms_p50": round(_pct(search_lat_ms, 50), 2),
        "search_ms_p95": round(_pct(search_lat_ms, 95), 2),
        "search_ms_max": round(max(search_lat_ms), 2),
        "answer_exact_hits": f"{answer_exact_hits}/{len(sample_ids)}",
        "answer_cross_contaminations": cross_contaminations,
        "answer_ms_mean": round(statistics.mean(answer_lat_ms), 2),
        "answer_ms_p50": round(_pct(answer_lat_ms, 50), 2),
        "answer_ms_p95": round(_pct(answer_lat_ms, 95), 2),
        "answer_ms_max": round(max(answer_lat_ms), 2),
        "cross_paper_verify_caught": f"{verify_caught}/5",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--papers", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=25)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    result = run_benchmark(n_papers=args.papers, n_queries=args.queries)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
