# Peblo RAG Retrieval & Verification Evaluation Results

Evaluated reproducibly via [`backend/evals/evaluate_rag.py`](../backend/evals/evaluate_rag.py) (`k=3`, `RRF k=60`).

## Metric Definitions
- **`Precision@3` (Note-Level):** Fraction of unique retrieved notes in the top-3 note list that belong to `expected_note_ids` (`|retrieved_notes[:3] ∩ expected| / |retrieved_notes[:3]|`).
- **`Citation Precision` (Chunk-Level):** Fraction of the top-3 retrieved chunks whose parent `note_id` belongs to `expected_note_ids` (`|retrieved_chunks[:3] from expected| / |retrieved_chunks[:3]|`).
- **`Negative Rejection Rate`:** Fraction of unanswerable queries (`expected_note_ids == []`) that return `0` chunks (refuse to answer).

## 1. Real Semantic Embeddings (`FastEmbed: BAAI/bge-small-en-v1.5`) on Adversarial Set (`rag_adversarial_dataset.json`)

Compares the **pre-Phase-2 commit (`24c963c`, `min_similarity=0.25`, no FTS gate)** against **current (`min_similarity=0.60`, `RAG_REQUIRE_FTS_FOR_ANSWER=true`, `Xenova/ms-marco-MiniLM-L-6-v2` reranker)**. Both `Precision@3` and `Citation Precision` were recomputed on `24c963c` using identical definitions:

| Implementation / Mode | Recall@1 | Recall@3 | MRR | Precision@3 (Note) | Citation Precision (Chunk) | Neg. Rejection | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Pre-Phase-2 (`24c963c`, `vector`, `min_sim=0.25`) | 0.9444 | 1.0000 | 1.0000 | 0.3704 | 0.7407 | 0.0000 | 6.10 |
| Pre-Phase-2 (`24c963c`, `bm25`) | 0.6111 | 0.6111 | 0.6667 | 0.6111 | 0.6111 | 0.6667 | 5.19 |
| Pre-Phase-2 (`24c963c`, `hybrid` linear, `min_sim=0.25`) | 0.7222 | 1.0000 | 0.8704 | 0.3704 | 0.6667 | 0.0000 | 5.21 |
| Current (`vector`, `min_sim=0.60`) | **0.9444** | **1.0000** | **1.0000** | 0.5370 | **0.7778** | 0.3333 | 5.59 |
| Current (`hybrid_linear`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.3889 | 0.5556 | **0.6667** | 5.22 |
| Current (`hybrid_rrf`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.3889 | 0.5556 | **0.6667** | **5.08** |
| Current (`hybrid_rrf_rerank`, `min_sim=0.60`, FTS gate) | 0.7222 | 0.7778 | 0.7778 | 0.3889 | 0.5926 | **0.6667** | 63.65 |

## 2. `min_similarity` Sweep & FTS-Match Gate on Golden Set (`rag_golden_set.json`, `BAAI/bge-small-en-v1.5`)

Sweeping `min_similarity` on `rag_golden_set.json` (28 positive queries, 8 unanswerable queries `q29-neg`–`q36-neg`) for binary answer/refuse F1:

| `min_similarity` | FTS Gate (`RAG_REQUIRE_FTS_FOR_ANSWER`) | Answer/Refuse F1 | Neg. Rejection | Recall@3 |
| :---: | :---: | :---: | :---: | :---: |
| 0.25 (Before) | `false` | 0.8750 | 0.0000 | 1.0000 |
| 0.50 | `false` | 0.9180 | 0.3750 | 1.0000 |
| 0.55 | `false` | 0.9825 | 0.8750 | 0.9821 |
| 0.65 | `false` | 1.0000 | 1.0000 | 0.9821 |
| **0.60 (Selected)** | **`true` (After)** | **1.0000** | **1.0000** | **0.9821** |
| 0.65 | `true` | 1.0000 | 1.0000 | 0.9464 |

- **Before (`min_similarity=0.25`, no FTS gate):** `Negative Rejection Rate = 0.0000`, `Citation Precision = 0.3571`.
- **After (`min_similarity=0.60`, `RAG_REQUIRE_FTS_FOR_ANSWER=true`):** `Negative Rejection Rate = 1.0000`, `Citation Precision = 0.5060`, `Recall@3 = 0.9821`, `MRR = 0.9643`.
- **Trade-off:** Requiring an FTS match eliminates false-positive answers on out-of-scope queries (`0.0000` → `1.0000` on the golden set, `0.0000` → `0.6667` on the adversarial set), but drops `Recall@3` from `1.0000` to `0.7778` on pure-synonym adversarial queries with zero lexical overlap.

## 3. Claim Verifier Evaluation (`cv01`–`cv12` in `rag_golden_set.json`)

Evaluated on 12 planted claim-verification cases (6 supported, 6 unsupported):

| Verifier | Model / Heuristic | TP | FP | FN | TN | Precision | Recall | F1 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `LexicalNLIClaimVerifier` | Token overlap (`0.30`) + numeric + citation ID | 4 | 0 | 2 | 6 | 1.0000 | 0.6667 | 0.8000 |
| `LLMJudgeClaimVerifier` | Groq `qwen/qwen3.8-27b` + lexical pre-check | 4 | 0 | 2 | 6 | 1.0000 | 0.6667 | 0.8000 |

Both verifiers missed `cv02` (ZooKeeper substituted for SQL OCC) and `cv05` (Apache Kafka 900s substituted for `SKIP LOCKED` 120s) where shared subject/verb phrasing masked the entity substitution.

## 4. Deterministic CI Baseline (`EMBEDDING_PROVIDER=test_deterministic`, `min_sim=0.25`, FTS gate)

| Dataset | Mode | Recall@1 | Recall@3 | MRR | Precision@3 | Citation Precision | Neg. Rejection |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `rag_eval_dataset.json` | `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | — | 0.9524 | 1.0000 |
| `rag_golden_set.json` (48 cases) | `hybrid_rrf` | 0.9107 | 0.9821 | 0.9821 | 0.8274 | 0.8274 | 1.0000 |
