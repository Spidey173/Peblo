# Peblo RAG Retrieval Evaluation Results

Evaluated reproducibly via `backend/evals/evaluate_rag.py` with `EMBEDDING_PROVIDER=test_deterministic` (`is_semantic=false`, `k=3`, `RRF k=60`).

> **Note on methodology:** Under `test_deterministic`, embeddings are hash-projected vectors without semantic similarity; lexical matching carries most of the signal. Run `EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_adversarial_dataset.json --compare` in an online environment to benchmark semantic `BAAI/bge-small-en-v1.5` + `BAAI/bge-reranker-base`.

## 1. Standard Dataset (`backend/evals/rag_eval_dataset.json`)

| Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `vector` (baseline) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.47 |
| `bm25` (baseline) | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | 0.46 |
| `hybrid_linear` (Before) | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | 0.47 |
| `hybrid_rrf` (After) | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | 0.47 |
| `hybrid_rrf_rerank` (After) | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | 0.49 |

## 2. Adversarial Dataset (`backend/evals/rag_adversarial_dataset.json`)

| Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `vector` (baseline) | 0.2222 | 0.4444 | 0.3333 | 0.3333 | 1.0000 | 0.52 |
| `bm25` (baseline) | 0.6111 | 0.6111 | 0.6667 | 0.6111 | 0.6667 | 0.51 |
| `hybrid_linear` (Before) | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 | 0.53 |
| `hybrid_rrf` (After) | 0.5000 | 0.6111 | 0.6111 | 0.5741 | 0.6667 | 0.52 |
| `hybrid_rrf_rerank` (After) | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 | 0.53 |

## Observations
- **No synthetic inflation:** Under `test_deterministic`, `hybrid_rrf` ties `hybrid_linear` on `Recall@3` (`0.6111`) and `Citation Precision` (`0.5741`), while `MRR` dips slightly (`0.6667` → `0.6111`) because RRF weights uncalibrated hash-vector ranks equally with lexical ranks. Enabling the second-stage reranker (`hybrid_rrf_rerank`) restores `Recall@1` (`0.6111`) and `MRR` (`0.6667`).
- **Production Postgres upgrade:** In PostgreSQL, replacing `ILIKE '%token%'` + Python BM25 with a generated `tsvector` column + GIN index + `websearch_to_tsquery` + `ts_rank_cd` moves lexical candidate generation and stemming into the database index.
