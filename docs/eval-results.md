# Peblo RAG Retrieval & Verification Evaluation Results

Evaluated reproducibly via [`backend/evals/evaluate_rag.py`](../backend/evals/evaluate_rag.py) (`k=3`, `RRF k=60`).

## Metric Definitions
- **`Citation Precision` (Chunk-Level):** Fraction of the top-3 retrieved chunks whose parent `note_id` belongs to `expected_note_ids` (`|retrieved_chunks[:3] from expected| / |retrieved_chunks[:3]|`).
- **`Negative Rejection`:** Fraction of unanswerable queries (`expected_note_ids == []`) that return `0` chunks (refuse to answer).
- **`Answer/Refuse F1`:** Binary F1 where answering a positive query is `TP`, answering an unanswerable query is `FP`, refusing a positive query is `FN`, and refusing an unanswerable query is `TN`.

## 1. Real Semantic Embeddings (`FastEmbed: BAAI/bge-small-en-v1.5`) on Adversarial Set (`rag_adversarial_dataset.json`)

Compares the **pre-Phase-2 commit (`24c963c`, `min_similarity=0.25`, no FTS gate)** against **current (`min_similarity=0.60`, `RAG_REQUIRE_FTS_FOR_ANSWER=true`, `Xenova/ms-marco-MiniLM-L-6-v2` reranker)** with `Citation Precision` recomputed identically on `24c963c`:

| Implementation / Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Pre-Phase-2 (`24c963c`, `vector`, `min_sim=0.25`) | 0.9444 | 1.0000 | 1.0000 | 0.7407 | 0.0000 | 6.10 |
| Pre-Phase-2 (`24c963c`, `bm25`) | 0.6111 | 0.6111 | 0.6667 | 0.6111 | 0.6667 | 5.19 |
| Pre-Phase-2 (`24c963c`, `hybrid` linear, `min_sim=0.25`) | 0.7222 | 1.0000 | 0.8704 | 0.6667 | 0.0000 | 5.21 |
| Current (`vector`, `min_sim=0.60`) | **0.9444** | **1.0000** | **1.0000** | **0.7778** | 0.3333 | 5.59 |
| Current (`hybrid_linear`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.5556 | **0.6667** | 5.22 |
| Current (`hybrid_rrf`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.5556 | **0.6667** | **5.08** |
| Current (`hybrid_rrf_rerank`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.5926 | **0.6667** | 63.65 |

## 2. Gate Variants: Golden Set (`rag_golden_set.json`) vs. Held-Out Set (`rag_heldout_set.json`)

[`rag_heldout_set.json`](../backend/evals/rag_heldout_set.json) contains `20` new queries (`6` normal, `6` zero-overlap paraphrases, `8` unanswerable) evaluated with frozen `min_similarity=0.60` (`BAAI/bge-small-en-v1.5`):

| Gate Variant | Golden F1 | Golden Recall@3 | Golden Neg. Rej. | Held-Out F1 | Held-Out Recall@3 | Held-Out Neg. Rej. |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **(a) `sim >= 0.60 AND fts hit` (current)** | **1.0000** | **0.9821** | **1.0000** | 0.8182 | **0.7500** | 0.8750 |
| **(b) `sim >= 0.70 OR (sim >= 0.60 AND fts hit)`** | **1.0000** | **0.9821** | **1.0000** | **0.8571** | **0.7500** | **1.0000** |
| **(c) `rerank_score >= -2.0` (best cutoff)** | 0.9818 | 0.9107 | **1.0000** | 0.6667 | 0.5000 | **1.0000** |

## 3. Claim Verifier Evaluation (`cv01`–`cv12` in `rag_golden_set.json`)

Evaluated on 12 planted claim-verification cases (6 supported, 6 unsupported). Raw Groq responses (`12/12` calls, `0` lexical fallbacks) are logged in [`docs/judge-raw.md`](judge-raw.md):

| Verifier | Model / Heuristic | TP | FP | FN | TN | Precision | Recall | F1 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `LexicalNLIClaimVerifier` | Token overlap (`0.30`) + numeric + citation ID | 4 | 0 | 2 | 6 | 1.0000 | 0.6667 | 0.8000 |
| `LLMJudgeClaimVerifier` (tightened) | Groq `qwen/qwen3.8-27b` (`supporting_span` + entity/number/mechanism) | 6 | 0 | 0 | 6 | **1.0000** | **1.0000** | **1.0000** |

## 4. Deterministic CI Baseline (`EMBEDDING_PROVIDER=test_deterministic`, `min_sim=0.25`, FTS gate)

| Dataset | Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `rag_eval_dataset.json` | `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 |
| `rag_golden_set.json` (48 cases) | `hybrid_rrf` | 0.9107 | 0.9821 | 0.9821 | 0.8274 | 1.0000 |
