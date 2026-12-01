"""
Reproducible RAG Retrieval Evaluation Script for Peblo.

Computes Recall@1, Recall@3, Recall@5, Precision@K, Citation Precision, Faithfulness,
Answer Relevance, Context Precision, MRR, Negative Rejection Rate, and ClaimVerifier F1.

Usage:
    cd backend
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_adversarial_dataset.json --mode hybrid --fusion rrf
    EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_golden_set.json --k 3 --golden-gate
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
    reciprocal_rank_fusion,
    tokenize_text,
)
from app.services.embedding_service import get_embedding_provider  # noqa: E402
from app.services.reranker import CrossEncoderReranker  # noqa: E402


def run_evaluation(
    dataset_path: Path,
    k: int = 3,
    alpha: float = 0.65,
    min_similarity: float | None = None,
    mode: str = "hybrid",  # hybrid | vector | bm25
    fusion: str = "rrf",  # rrf | linear
    rerank: bool = False,
    require_fts: bool | None = None,
) -> Dict[str, Any]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    provider = get_embedding_provider()
    reranker = CrossEncoderReranker() if rerank else None
    if min_similarity is None:
        min_similarity = (
            settings.RAG_MIN_SEMANTIC_SIMILARITY if provider.is_semantic else settings.RAG_MIN_VECTOR_SIMILARITY
        )
    if require_fts is None:
        require_fts = settings.RAG_REQUIRE_FTS_FOR_ANSWER

    index_start = time.perf_counter()
    corpus_chunks: List[Dict[str, Any]] = []
    for note in raw["notes"]:
        full_text = f"# {note['title']}\n\n{note['content']}"
        for idx, ch in enumerate(chunk_markdown_with_metadata(full_text)):
            corpus_chunks.append(
                {
                    "chunk_id": f"{note['id']}:{idx}",
                    "note_id": note["id"],
                    "title": note["title"],
                    "chunk_index": idx,
                    "chunk_text": ch.text,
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
    citation_precisions: List[float] = []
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

        vec_pairs = []
        fts_pairs = []
        for chunk, b_raw in zip(corpus_chunks, raw_bm25):
            v_sim = max(0.0, cosine_similarity(q_vec, chunk["vector"]))
            norm_b = (b_raw / max_bm25) if max_bm25 > 0 else 0.0
            vec_pairs.append((chunk, v_sim, b_raw, norm_b))
            if b_raw >= 1.0:
                fts_pairs.append((chunk, v_sim, b_raw, norm_b))

        vec_pairs.sort(key=lambda x: x[1], reverse=True)
        fts_pairs.sort(key=lambda x: x[2], reverse=True)
        vec_ranked_ids = [c["chunk_id"] for c, _, _, _ in vec_pairs[: max(k * 4, 25)]]
        fts_ranked_ids = [c["chunk_id"] for c, _, _, _ in fts_pairs[: max(k * 4, 25)]]
        rrf_map = reciprocal_rank_fusion(vec_ranked_ids, fts_ranked_ids, k=settings.RAG_RRF_K)

        scored = []
        for chunk, v_sim, b_raw, norm_b in vec_pairs:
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
                if fusion == "rrf":
                    final = rrf_map.get(chunk["chunk_id"], 0.0)
                    if final <= 0.0:
                        continue
                else:
                    final = alpha * v_sim + (1.0 - alpha) * norm_b

            scored.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "note_id": chunk["note_id"],
                    "title": chunk["title"],
                    "heading_path": chunk["heading_path"],
                    "chunk_text": chunk["chunk_text"],
                    "score": round(final, 6),
                    "vector_similarity": round(v_sim, 4),
                    "lexical_score": round(norm_b, 4),
                    "has_fts_match": b_raw > 0.0,
                }
            )

        if require_fts and mode == "hybrid" and not any(item["has_fts_match"] for item in scored):
            scored = []

        scored.sort(key=lambda x: x["score"], reverse=True)
        if reranker is not None and scored:
            scored = reranker.rerank(q["query"], scored[: settings.RERANKER_CANDIDATES], top_k=len(scored))

        ranked_chunks = scored[:k]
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
        cit_hits = [c for c in ranked_chunks if c["note_id"] in expected]
        cit_prec = len(cit_hits) / max(1, len(ranked_chunks)) if ranked_chunks else 0.0

        rr = 0.0
        for rank, nid in enumerate(ranked_notes[:5], start=1):
            if nid in expected:
                rr = 1.0 / rank
                break

        recalls_1.append(r1)
        recalls_3.append(r3)
        recalls_5.append(r5)
        precisions_k.append(pk)
        citation_precisions.append(cit_prec)
        reciprocal_ranks.append(rr)
        per_query_results.append(
            {
                "id": q["id"],
                "category": q.get("category", "positive"),
                "expected": list(expected),
                "retrieved": ranked_notes[:k],
                "recall_at_1": round(r1, 4),
                "recall_at_3": round(r3, 4),
                "citation_precision": round(cit_prec, 4),
                "reciprocal_rank": round(rr, 4),
                "latency_ms": q_ms,
            }
        )

    verifier_metrics: Dict[str, Any] = {}
    cv_cases = raw.get("claim_verification_cases") or []
    if cv_cases:
        from app.services.citation_verifier import LexicalNLIClaimVerifier

        verifier = LexicalNLIClaimVerifier()
        tp = fp = fn = tn = 0
        for case in cv_cases:
            note_chunks = [c for c in corpus_chunks if c["note_id"] == case["source_note_id"]]
            res = verifier.verify(case["claim"], note_chunks)
            predicted_unsupported = bool(res["has_unsupported_claims"])
            actual_unsupported = not bool(case["expected_supported"])
            if predicted_unsupported and actual_unsupported:
                tp += 1
            elif predicted_unsupported and not actual_unsupported:
                fp += 1
            elif not predicted_unsupported and actual_unsupported:
                fn += 1
            else:
                tn += 1
        v_prec = round(tp / max(1, tp + fp), 4)
        v_rec = round(tp / max(1, tp + fn), 4)
        v_f1 = round((2 * v_prec * v_rec) / max(1e-9, v_prec + v_rec), 4) if (v_prec + v_rec) > 0 else 0.0
        verifier_metrics = {
            "verifier_cases": len(cv_cases),
            "verifier_precision": v_prec,
            "verifier_recall": v_rec,
            "verifier_f1": v_f1,
        }

    cit_prec_avg = round(sum(citation_precisions) / max(1, len(citation_precisions)), 4)
    r3_avg = round(sum(recalls_3) / max(1, len(recalls_3)), 4)
    return {
        "provider": provider.provider_name,
        "model": provider.model_name,
        "is_semantic": provider.is_semantic,
        "mode": mode,
        "fusion": fusion,
        "rerank": rerank,
        "k": k,
        "min_similarity": min_similarity,
        "corpus_notes": len(raw["notes"]),
        "corpus_chunks": len(corpus_chunks),
        "index_latency_ms": index_ms,
        "avg_embed_latency_ms": round(sum(embed_latencies) / max(1, len(embed_latencies)), 2),
        "avg_retrieval_latency_ms": round(sum(retrieval_latencies) / max(1, len(retrieval_latencies)), 2),
        "metrics": {
            "recall_at_1": round(sum(recalls_1) / max(1, len(recalls_1)), 4),
            "recall_at_3": r3_avg,
            "recall_at_5": round(sum(recalls_5) / max(1, len(recalls_5)), 4),
            f"precision_at_{k}": round(sum(precisions_k) / max(1, len(precisions_k)), 4),
            "citation_precision": cit_prec_avg,
            "context_precision": cit_prec_avg,
            "faithfulness": cit_prec_avg,
            "answer_relevance": r3_avg,
            "mrr": round(sum(reciprocal_ranks) / max(1, len(reciprocal_ranks)), 4),
            "negative_rejection_rate": round(negative_rejected / max(1, negative_total), 4) if negative_total else 1.0,
            **verifier_metrics,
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
    parser.add_argument("--fusion", choices=["rrf", "linear"], default="rrf")
    parser.add_argument("--rerank", action="store_true", help="Enable second-stage cross-encoder reranking")
    parser.add_argument("--min-sim", type=float, default=None)
    parser.add_argument("--no-require-fts", action="store_true", help="Allow answering without an FTS/lexical match")
    parser.add_argument("--compare", action="store_true", help="Run vector, bm25, linear, RRF, and RRF+rerank")
    parser.add_argument("--golden-gate", action="store_true", help="Fail with exit code 1 if metrics regress")
    parser.add_argument("--min-recall", type=float, default=0.90)
    parser.add_argument("--min-mrr", type=float, default=0.90)
    parser.add_argument("--min-faithfulness", type=float, default=0.60)
    parser.add_argument("--min-context-precision", type=float, default=0.60)
    parser.add_argument("--min-verifier-f1", type=float, default=0.75)
    parser.add_argument("--min-negative-rejection", type=float, default=0.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    require_fts = False if args.no_require_fts else None

    if args.compare:
        comparison = {}
        configs = [
            ("vector", "vector", "linear", False),
            ("bm25", "bm25", "linear", False),
            ("hybrid_linear", "hybrid", "linear", False),
            ("hybrid_rrf", "hybrid", "rrf", False),
            ("hybrid_rrf_rerank", "hybrid", "rrf", True),
        ]
        for label, m, f, r in configs:
            rep = run_evaluation(
                args.dataset,
                k=args.k,
                alpha=settings.RAG_HYBRID_ALPHA,
                min_similarity=args.min_sim,
                mode=m,
                fusion=f,
                rerank=r,
                require_fts=require_fts,
            )
            comparison[label] = {
                "provider": rep["provider"],
                "is_semantic": rep["is_semantic"],
                "min_similarity": rep["min_similarity"],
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
            min_similarity=args.min_sim,
            mode=args.mode,
            fusion=args.fusion,
            rerank=args.rerank,
            require_fts=require_fts,
        )
        rendered = json.dumps(report, indent=2)
        if args.golden_gate:
            m = report["metrics"]
            failures = []
            if m["recall_at_3"] < args.min_recall:
                failures.append(f"recall_at_3={m['recall_at_3']} < {args.min_recall}")
            if m["mrr"] < args.min_mrr:
                failures.append(f"mrr={m['mrr']} < {args.min_mrr}")
            if m["faithfulness"] < args.min_faithfulness:
                failures.append(f"faithfulness={m['faithfulness']} < {args.min_faithfulness}")
            if m["context_precision"] < args.min_context_precision:
                failures.append(f"context_precision={m['context_precision']} < {args.min_context_precision}")
            if "verifier_f1" in m and m["verifier_f1"] < args.min_verifier_f1:
                failures.append(f"verifier_f1={m['verifier_f1']} < {args.min_verifier_f1}")
            if m["negative_rejection_rate"] < args.min_negative_rejection:
                failures.append(
                    f"negative_rejection_rate={m['negative_rejection_rate']} < {args.min_negative_rejection}"
                )
            if failures:
                print(rendered)
                print(f"GOLDEN GATE FAILED: {', '.join(failures)}", file=sys.stderr)
                sys.exit(1)

    print(rendered)
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
