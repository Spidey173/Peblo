# Peblo — AI Markdown Workspace

> **A full-stack AI markdown workspace featuring configurable Hybrid Semantic RAG (`pgvector` + BM25), atomic SQL Optimistic Concurrency Control (OCC), durable PostgreSQL outbox indexing, rotating refresh-token auth, and disconnect-aware SSE streaming.**

## Architecture Overview

```mermaid
flowchart TD
    Client["React 18 + TypeScript SPA (Vite + Tailwind + React Query)"]
    API["FastAPI API (Observability Middleware + Rate Limiting + PyJWT Auth)"]
    OCC["Atomic SQL OCC (UPDATE ... WHERE version = :v RETURNING version)"]
    Outbox["PostgreSQL Transactional Outbox (indexing_jobs + SKIP LOCKED)"]
    Worker["Background Indexing Worker (Retries + Stale-Version Guard)"]
    Embed["EmbeddingProvider (FastEmbed ONNX / OpenAI-Compatible API)"]
    RAG["Hybrid RAG Service (pgvector HNSW + Stopword-Filtered BM25)"]
    Groq["Groq LPU Inference (REST + Disconnect-Aware SSE)"]
    DB[("PostgreSQL 16 + pgvector")]

    Client -- "HTTPS / REST / SSE" --> API
    API --> OCC
    OCC -- "Same TX" --> Outbox
    OCC --> DB
    Outbox --> Worker
    Worker --> Embed
    Worker --> DB
    API --> RAG
    RAG --> Embed
    RAG --> DB
    API --> Groq
```

## Key Engineering Highlights

- **Atomic Optimistic Concurrency Control (OCC):** `PATCH /api/notes/{id}` executes a single atomic conditional `UPDATE notes SET ..., version = version + 1 WHERE id = :id AND user_id = :uid AND version = :expected RETURNING version`. Lost updates are prevented at the database row-lock level; stale writers receive `HTTP 409 Conflict` with the authoritative `server_note`.
- **Durable Transactional-Outbox Indexing:** Note writes never block on embedding inference. Saves atomically enqueue a row in `indexing_jobs` (superseding older pending jobs). The background worker (`app.worker` or FastAPI lifespan loop) claims jobs via `SELECT ... FOR UPDATE SKIP LOCKED`, enforces stale-version guards, retries transient failures with exponential backoff, and exposes job status via `GET /api/notes/{id}/indexing-status` and `GET /api/ai/indexing-jobs`.
- **Configurable Semantic Embeddings & Model Versioning:** Supports local ONNX `FastEmbed` (`BAAI/bge-small-en-v1.5`, 384-d) or any `openai_compatible` `/v1/embeddings` API. Every chunk records `embedding_model`, `embedding_dim`, `note_version`, and `heading_path`. Retrieval strictly filters by the active model and surfaces `stale_model_chunks` in `/api/ai/vault-status` with safe `POST /api/ai/reindex`.
- **Hybrid RAG & Reproducible Evaluation:** Combines `pgvector` HNSW cosine similarity with independent lexical candidate retrieval and stopword-filtered BM25 scoring, guarded by relevance thresholds and a context-window character budget. Evaluated via `backend/evals/evaluate_rag.py` (Recall@K, Precision@K, MRR, and Negative Query Rejection Rate).
- **Hardened Auth & Security:** `PyJWT` 30-minute access tokens + SHA-256 hashed rotating refresh tokens with token-family reuse detection (`POST /api/auth/refresh`, `POST /api/auth/logout`), case-insensitive email normalization, user-scoped queries across all resources, sliding-window rate limiting, and production startup secret validation.
- **Observability:** Structured JSON logs with `X-Request-ID` correlation IDs and automatic secret/content redaction, `GET /api/health` (liveness), `GET /api/ready` (PostgreSQL + `pgvector` readiness), and `GET /api/metrics` (request/LLM/embedding/retrieval latency, token counts, and indexing queue depth).

## Architecture Decision Records (ADRs)

- [ADR-001: Configurable Semantic Embeddings & Vector Model Versioning](docs/adr/001-embedding-provider-and-versioning.md)
- [ADR-002: Atomic SQL OCC & PostgreSQL Outbox Indexing](docs/adr/002-atomic-occ-and-outbox-indexing.md)
- [ADR-003: PyJWT Migration & Rotating Refresh Tokens](docs/adr/003-jwt-refresh-rotation.md)

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 18, TypeScript (incremental strict mode), Vite, Tailwind CSS, TanStack React Query, Axios, Recharts, Vitest, Testing Library |
| **Backend** | Python 3.11, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, Alembic, HTTPX, PyJWT, bcrypt |
| **Database** | PostgreSQL 16 + `pgvector` (HNSW cosine index), `psycopg` v3 |
| **AI / RAG** | Groq API (model fallback chain + disconnect-aware SSE), FastEmbed (`BAAI/bge-small-en-v1.5`) or OpenAI-compatible embeddings, Hybrid BM25 |
| **CI / Tooling** | Pytest, Ruff (lint + format), Mypy, ESLint, `tsc --noEmit`, Vitest, Docker Compose, GitHub Actions |

## Setup & Environment Variables

```bash
cp .env.example .env
```

| Variable | Description | Default |
| :--- | :--- | :--- |
| `ENV` | `development` \| `test` \| `production` | `development` |
| `SECRET_KEY` | JWT signing secret (enforced `>= 32` chars in `production`) | `dev-secret-key-change-in-production` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Short-lived access token TTL | `30` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Rotating refresh token TTL | `7` |
| `DATABASE_URL` | Pooled PostgreSQL URL (`psycopg` v3) | `postgresql+psycopg://peblo:peblo@localhost:5432/peblo` |
| `DIRECT_URL` | Direct PostgreSQL URL for Alembic | `postgresql+psycopg://peblo:peblo@localhost:5432/peblo` |
| `GROQ_API_KEY` | Groq API key | — |
| `GROQ_MODEL` | Primary Groq model | `qwen/qwen3.8-27b` |
| `EMBEDDING_PROVIDER` | `fastembed` \| `openai_compatible` (`test_deterministic` blocked in prod) | `fastembed` |
| `EMBEDDING_MODEL` | Embedding model identifier | `BAAI/bge-small-en-v1.5` |
| `EMBEDDING_DIMENSIONS` | Vector dimension (must match schema `Vector(384)`) | `384` |
| `EMBEDDING_API_URL` | Required when `EMBEDDING_PROVIDER=openai_compatible` | `""` |
| `INDEXING_WORKER_ENABLED` | Run in-process outbox worker loop in FastAPI lifespan | `true` |

## Running Locally

### Docker Compose
```bash
make up
```
Run a standalone background indexing worker if scaling API and worker separately:
```bash
cd backend && PYTHONPATH=. python -m app.worker
```

### Migrations
```bash
cd backend
alembic upgrade head
```

## Testing, Evaluation & CI

```bash
# Backend standalone unit tests (no Postgres required)
cd backend && EMBEDDING_PROVIDER=test_deterministic PYTHONPATH=. pytest --noconftest tests/test_unit_core.py -v

# Full PostgreSQL + pgvector integration suite (via Docker Postgres)
make test

# Reproducible RAG retrieval benchmark (Recall@3, Precision@3, MRR, Noise Rejection)
make eval-rag

# Backend lint, format & typecheck
make lint
cd backend && mypy app/ --ignore-missing-imports --no-strict-optional

# Frontend lint, typecheck, tests & production build
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

## Known Limitations

- **Serverless background worker:** On Vercel serverless functions, `INDEXING_WORKER_ENABLED` is automatically disabled (`is_serverless=True`). Production serverless deployments should run `python -m app.worker` on a lightweight container/cron or trigger periodic job draining, and use `EMBEDDING_PROVIDER=openai_compatible`.
- **Single-node rate limiter:** The built-in sliding-window rate limiter stores counters in memory; multi-replica deployments should back rate limiting with Redis.
- **Frontend incremental TypeScript migration:** Core API types, API client (`services/api.ts`), and refactored editor components (`EditorToolbar.tsx`, `EditorFormattingBar.tsx`, `AICatalystPanel.tsx`) are strict TypeScript; legacy pages remain `.jsx` under `allowJs: true` for incremental migration.
- **Browser token storage:** Tokens are stored in `localStorage` for cross-origin SPA simplicity; same-domain deployments should migrate refresh tokens to `HttpOnly; Secure; SameSite=Lax` cookies.

## License
MIT License — crafted by [Pruthvi R](https://github.com/Spidey173).
