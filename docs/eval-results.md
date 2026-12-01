# Peblo RAG Retrieval Evaluation Results

Evaluated reproducibly via `backend/evals/evaluate_rag.py` (`k=3`, `RRF k=60`).

## 1. Real Semantic Embeddings (`FastEmbed: BAAI/bge-small-en-v1.5`) on Adversarial Set (`rag_adversarial_dataset.json`)

Compares the **pre-Phase-2 commit (`24c963c`, `hybrid` linear)** against **current (`hybrid_rrf` and `hybrid_rrf_rerank` with `Xenova/ms-marco-MiniLM-L-6-v2`)**:

| Implementation / Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Pre-Phase-2 (`24c963c`, `vector`) | 0.9444 | 1.0000 | 1.0000 | — | 0.0000 | 6.10 |
| Pre-Phase-2 (`24c963c`, `bm25`) | 0.6111 | 0.6111 | 0.6667 | — | 0.6667 | 5.19 |
| Pre-Phase-2 (`24c963c`, `hybrid` linear) | 0.7222 | 1.0000 | 0.8704 | — | 0.0000 | 5.21 |
| Current (`hybrid_linear`) | 0.7222 | 1.0000 | 0.8704 | 0.6667 | 0.0000 | 5.10 |
| Current (`hybrid_rrf`, no reranker) | **0.9444** | 1.0000 | **1.0000** | 0.7037 | 0.0000 | **5.08** |
| Current (`hybrid_rrf_rerank`, MiniLM-L-6-v2) | 0.8333 | 1.0000 | 0.9444 | **0.7778** | 0.0000 | 175.56 |

### Honest Observations (FastEmbed)
- **RRF vs. Linear:** Switching from linear blending to RRF improved `Recall@1` (`0.7222` → `0.9444`) and `MRR` (`0.8704` → `1.0000`) at identical latency (`5.08 ms`).
- **Cross-Encoder Reranker:** Enabling `Xenova/ms-marco-MiniLM-L-6-v2` improved `Citation Precision` (`0.7037` → `0.7778`) by promoting exact-evidence chunks into the top-3 window, at a `+170 ms` CPU latency cost and a slight `Recall@1` drop (`0.9444` → `0.8333`).
- **Negative Rejection Gap:** `Negative Rejection Rate` is `0.0000` under FastEmbed because `BAAI/bge-small-en-v1.5` cosine similarities for unrelated queries still exceed `RAG_MIN_VECTOR_SIMILARITY = 0.25`. Raising that threshold for dense semantic models (e.g. `0.50+`) is required to reject out-of-scope queries in production.

## 2. Deterministic CI Baseline (`EMBEDDING_PROVIDER=test_deterministic`)

| Dataset | Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection | Avg Latency (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `rag_eval_dataset.json` | `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | 0.47 |
| `rag_adversarial_dataset.json` | `hybrid_linear` | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 | 0.53 |
| `rag_adversarial_dataset.json` | `hybrid_rrf` | 0.5000 | 0.6111 | 0.6111 | 0.5741 | 0.6667 | 0.52 |
| `rag_adversarial_dataset.json` | `hybrid_rrf_rerank` | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 | 0.53 |
