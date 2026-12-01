# Peblo — Citation-Verified AI Markdown Workspace

**Peblo** is a production-hardened AI Markdown workspace built with **FastAPI, SQLAlchemy 2.0, PostgreSQL 16 (`pgvector` + native FTS), Redis, and strict TypeScript React + CodeMirror 6**. Unlike generic RAG note apps, Peblo enforces **inline chunk-ID citations** on every synthesized answer, verifies each claim against its cited chunk to flag unsupported statements in the UI, and backs note writes with **atomic SQL Optimistic Concurrency Control (OCC)** and a **lease-fenced PostgreSQL transactional outbox**.

## Architecture

```mermaid
flowchart TD
    Client["React 18 + Strict TypeScript + CodeMirror 6 (In-Memory JWT + HttpOnly Cookie)"]
    API["FastAPI API (OTel Tracing + Prometheus + Redis Lua Rate Limiter + CSRF)"]
    OCC["Atomic SQL OCC (UPDATE ... WHERE version = :v RETURNING version)"]
    Outbox["PostgreSQL Outbox (indexing_jobs + SKIP LOCKED + lease_token)"]
    Worker["Background Worker (Stale-Version Guard + Exponential Backoff)"]
    RAG["Hybrid Search (pgvector HNSW + Generated tsvector GIN + RRF + Reranker)"]
    Verifier["Claim Verifier (Inline [Chunk: id] Entailment + /evals Gate)"]
    DB[("PostgreSQL 16 + pgvector")]
    Redis[("Redis 7")]

    Client -- "HTTPS / REST / SSE + X-CSRF-Token" --> API
    API <--> Redis
    API --> OCC
    OCC -- "Same TX" --> Outbox
    OCC --> DB
    Outbox --> Worker
    Worker --> DB
    API --> RAG
    RAG --> DB
    RAG --> Verifier
```

## Hard Problems Solved

- **Atomic Optimistic Concurrency Control (OCC):** `PATCH /api/notes/{id}` executes a single conditional `UPDATE notes SET ..., version = version + 1 WHERE id = :id AND user_id = :uid AND version = :expected RETURNING version`. Concurrent stale writers receive `HTTP 409 Conflict` with the authoritative `server_note` and a three-way resolution modal (`Discard`, `Merge`, `Overwrite`).
- **Lease-Fenced Transactional Outbox:** Note saves never block on embedding inference; writes atomically enqueue an `indexing_jobs` row. Workers claim jobs via `SELECT ... FOR UPDATE SKIP LOCKED` with a unique `lease_token` and `lease_generation`, compute embeddings outside DB row locks, and fence final vector + job-completion commits against expired or split-brain workers.
- **SSE Connection-Pool Safety:** Streaming endpoints (`POST /api/ai/stream`) and `ask-vault` load a detached `NoteSnapshot` in a short-lived `SessionLocal()` off the event loop and close the SQLAlchemy connection *before* awaiting Groq HTTP calls or returning `StreamingResponse`, preventing pool exhaustion under slow clients.
- **Citation Verification & Regression Gate:** Every RAG answer requires inline `[Chunk: <chunk_id>]` citations. `ClaimVerifier` (`backend/app/services/citation_verifier.py`) checks each claim against its cited chunk, surfaces unsupported-claim warnings in the UI, tracks `faithfulness`, `answer_relevance`, and `context_precision` at `/evals`, and gates CI on `backend/evals/rag_golden_set.json`.
- **Hardened Cookie Auth & Distributed Rate Limiting:** Short-lived access tokens live strictly in JS memory; rotating SHA-256 refresh tokens use `HttpOnly; SameSite=Strict` cookies with family reuse detection and double-submit `X-CSRF-Token` validation. `RedisSlidingWindowRateLimiter` enforces atomic Lua sorted-set limits per IP and per user (failing closed on auth, open on reads).

## RAG Evaluation Results

Measured reproducibly via `backend/evals/evaluate_rag.py` (`k=3`, `RRF k=60`, `EMBEDDING_PROVIDER=test_deterministic` offline mode; see [`docs/eval-results.md`](docs/eval-results.md) for full details):

| Dataset | Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Standard (`rag_eval_dataset.json`) | `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 |
| Adversarial (`rag_adversarial_dataset.json`) | `hybrid_linear` (Before) | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 |
| Adversarial (`rag_adversarial_dataset.json`) | `hybrid_rrf` (After) | 0.5000 | 0.6111 | 0.6111 | 0.5741 | 0.6667 |
| Adversarial (`rag_adversarial_dataset.json`) | `hybrid_rrf_rerank` (After) | 0.6111 | 0.6111 | 0.6667 | 0.5741 | 0.6667 |
| Golden Gate (`rag_golden_set.json`) | `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

## One-Command Local Setup

```bash
cp .env.example .env
docker compose up -d --build
```

Run migrations and tests:
```bash
make migrate
make test
```

## Architecture Decision Records & Observability

- [ADR-001: Configurable Embeddings & Model Versioning](docs/adr/001-embedding-provider-and-versioning.md)
- [ADR-002: Atomic SQL OCC & Outbox Indexing](docs/adr/002-atomic-occ-and-outbox-indexing.md)
- [ADR-003: PyJWT & Rotating Refresh Tokens](docs/adr/003-jwt-refresh-rotation.md)
- [ADR-004: HttpOnly SameSite=Strict Cookies, CSRF & Redis Rate Limiting](docs/adr/004-httponly-cookies-and-observability.md)
- [ADR-005: Distributed Worker Lease Fencing & SSE Pool Safety](docs/adr/005-distributed-scaling-and-fencing.md)
- [ADR-006: Native PostgreSQL FTS, RRF & Pluggable Reranker](docs/adr/006-postgres-fts-rrf-and-reranker.md)
- [ADR-007: Inline Chunk Citations, Claim Verification & Golden-Set Gate](docs/adr/007-citation-verification-and-evals.md)
- [ADR-008: OpenTelemetry Tracing & Prometheus Metrics](docs/adr/008-opentelemetry-and-prometheus.md)
- Grafana Dashboard: [`docs/grafana/peblo-dashboard.json`](docs/grafana/peblo-dashboard.json) | Load Testing: [`LOAD_TEST.md`](LOAD_TEST.md)

## License
MIT License — crafted by [Pruthvi R](https://github.com/Spidey173).
