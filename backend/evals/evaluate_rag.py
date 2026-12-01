"""
Reproducible RAG Retrieval Evaluation Script for Peblo.

Computes Recall@1, Recall@3, Recall@5, Precision@K, MRR, Negative Rejection Rate,
Embedding Latency, and Retrieval Latency across modes (hybrid, vector, bm25).

Usage:
    cd backend
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_adversarial_dataset.json --mode hybrid
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_adversarial_dataset.json --compare
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.services.chunking import (  # noqa: E402
    bm25_score,
    chunk_markdown_with_metadata,
    cosine_similarity,
    tokenize_text,
)
from app.services.embedding_service import get_embedding_provider  # noqa: E402


def run_evaluation(
    dataset_path: Path,
    k: int = 3,
    alpha: float = 0.65,
    min_similarity: float = 0.25,
    mode: str = "hybrid",  # hybrid | vector | bm25
) -> Dict[str, Any]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    provider = get_embedding_provider()

    index_start = time.perf_counter()
    corpus_chunks: List[Dict[str, Any]] = []
    for note in raw["notes"]:
        full_text = f"# {note['title']}\n\n{note['content']}"
        for idx, ch in enumerate(chunk_markdown_with_metadata(full_text)):
            corpus_chunks.append(
                {
                    "note_id": note["id"],
                    "title": note["title"],
                    "chunk_index": idx,
                    "text": ch.text,
                    "heading_path": ch.heading_path,
                    "tokens": re.findall(r"\w+", ch.text.lower()),
                }
            )

    vectors = provider.embed_texts([c["text"] for c in corpus_chunks])
    for chunk, vec in zip(corpus_chunks, vectors):
        chunk["vector"] = vec
    index_ms = round((time.perf_counter() - index_start) * 1000, 2)

    avg_len = sum(len(c["tokens"]) for c in corpus_chunks) / max(1, len(corpus_chunks))

    recalls_1: List[float] = []
    recalls_3: List[float] = []
    recalls_5: List[float] = []
    precisions_k: List[float] = []
    reciprocal_ranks: List[float] = []
    embed_latencies: List[float] = []
    retrieval_latencies: List[float] = []
    negative_total = 0
    negative_rejected = 0
    per_query_results: List[Dict[str, Any]] = []

    for q in raw["queries"]:
        q_start = time.perf_counter()
        e_start = time.perf_counter()
        q_vec = provider.embed_text(q["query"])
        e_ms = (time.perf_counter() - e_start) * 1000
        embed_latencies.append(e_ms)

        q_tokens = tokenize_text(q["query"], drop_stopwords=True)
        raw_bm25 = [bm25_score(q_tokens, c["tokens"], avg_len) for c in corpus_chunks]
        max_bm25 = max(raw_bm25) if raw_bm25 else 0.0

        scored = []
        for chunk, b_raw in zip(corpus_chunks, raw_bm25):
            v_sim = max(0.0, cosine_similarity(q_vec, chunk["vector"]))
            norm_b = (b_raw / max_bm25) if max_bm25 > 0 else 0.0

            if mode == "vector":
                if v_sim < min_similarity:
                    continue
                final = v_sim
            elif mode == "bm25":
                if b_raw < 1.0:
                    continue
                final = norm_b
            else:
                if v_sim < min_similarity and (b_raw < 1.0 or norm_b < 0.35):
                    continue
                final = alpha * v_sim + (1.0 - alpha) * norm_b

            scored.append(
                {
                    "note_id": chunk["note_id"],
                    "score": round(final, 4),
                    "vector_similarity": round(v_sim, 4),
                    "lexical_score": round(norm_b, 4),
                }
            )

        scored.sort(key=lambda x: x["score"], reverse=True)
        ranked_notes: List[str] = []
        for item in scored:
            if item["note_id"] not in ranked_notes:
                ranked_notes.append(item["note_id"])
            if len(ranked_notes) >= max(5, k):
                break

        q_ms = round((time.perf_counter() - q_start) * 1000, 2)
        retrieval_latencies.append(q_ms)

        expected = set(q["expected_note_ids"])
        if not expected:
            negative_total += 1
            rejected = len(ranked_notes[:k]) == 0
            if rejected:
                negative_rejected += 1
            per_query_results.append(
                {
                    "id": q["id"],
                    "category": q.get("category", "negative"),
                    "expected": [],
                    "retrieved": ranked_notes[:k],
                    "negative_rejected": rejected,
                    "latency_ms": q_ms,
                }
            )
            continue

        r1 = len([n for n in ranked_notes[:1] if n in expected]) / len(expected)
        r3 = len([n for n in ranked_notes[:3] if n in expected]) / len(expected)
        r5 = len([n for n in ranked_notes[:5] if n in expected]) / len(expected)
        hits_k = [n for n in ranked_notes[:k] if n in expected]
        pk = len(hits_k) / max(1, len(ranked_notes[:k])) if ranked_notes[:k] else 0.0

        rr = 0.0
        for rank, nid in enumerate(ranked_notes[:5], start=1):
            if nid in expected:
                rr = 1.0 / rank
                break

        recalls_1.append(r1)
        recalls_3.append(r3)
        recalls_5.append(r5)
        precisions_k.append(pk)
        reciprocal_ranks.append(rr)
        per_query_results.append(
            {
                "id": q["id"],
                "category": q.get("category", "positive"),
                "expected": list(expected),
                "retrieved": ranked_notes[:k],
                "recall_at_1": round(r1, 4),
                "recall_at_3": round(r3, 4),
                "reciprocal_rank": round(rr, 4),
                "latency_ms": q_ms,
            }
        )

    return {
        "provider": provider.provider_name,
        "model": provider.model_name,
        "is_semantic": provider.is_semantic,
        "mode": mode,
        "k": k,
        "min_similarity": min_similarity,
        "corpus_notes": len(raw["notes"]),
        "corpus_chunks": len(corpus_chunks),
        "index_latency_ms": index_ms,
        "avg_embed_latency_ms": round(sum(embed_latencies) / max(1, len(embed_latencies)), 2),
        "avg_retrieval_latency_ms": round(sum(retrieval_latencies) / max(1, len(retrieval_latencies)), 2),
        "metrics": {
            "recall_at_1": round(sum(recalls_1) / max(1, len(recalls_1)), 4),
            "recall_at_3": round(sum(recalls_3) / max(1, len(recalls_3)), 4),
            "recall_at_5": round(sum(recalls_5) / max(1, len(recalls_5)), 4),
            f"precision_at_{k}": round(sum(precisions_k) / max(1, len(precisions_k)), 4),
            "mrr": round(sum(reciprocal_ranks) / max(1, len(reciprocal_ranks)), 4),
            "negative_rejection_rate": round(negative_rejected / max(1, negative_total), 4) if negative_total else 1.0,
        },
        "queries": per_query_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Peblo RAG retrieval quality")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parent / "rag_eval_dataset.json",
    )
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--mode", choices=["hybrid", "vector", "bm25"], default="hybrid")
    parser.add_argument("--min-sim", type=float, default=None)
    parser.add_argument("--compare", action="store_true", help="Run vector, bm25, and hybrid side-by-side")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    min_sim = settings.RAG_MIN_VECTOR_SIMILARITY if args.min_sim is None else args.min_sim

    if args.compare:
        comparison = {}
        for m in ("vector", "bm25", "hybrid"):
            rep = run_evaluation(
                args.dataset, k=args.k, alpha=settings.RAG_HYBRID_ALPHA, min_similarity=min_sim, mode=m
            )
            comparison[m] = {
                "provider": rep["provider"],
                "is_semantic": rep["is_semantic"],
                "avg_embed_latency_ms": rep["avg_embed_latency_ms"],
                "avg_retrieval_latency_ms": rep["avg_retrieval_latency_ms"],
                "metrics": rep["metrics"],
            }
        rendered = json.dumps(comparison, indent=2)
    else:
        report = run_evaluation(
            dataset_path=args.dataset,
            k=args.k,
            alpha=settings.RAG_HYBRID_ALPHA,
            min_similarity=min_sim,
            mode=args.mode,
        )
        rendered = json.dumps(report, indent=2)

    print(rendered)
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
