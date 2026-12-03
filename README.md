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

Measured reproducibly via `backend/evals/evaluate_rag.py` (`k=3`, `RRF k=60`, `RAG_REQUIRE_FTS_FOR_ANSWER=true`; see [`docs/eval-results.md`](docs/eval-results.md) for full details and metric definitions):

| Dataset | Provider / Mode | Recall@1 | Recall@3 | MRR | Citation Precision | Neg. Rejection |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Standard (`rag_eval_dataset.json`) | `test_deterministic` / `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 |
| Adversarial (`rag_adversarial_dataset.json`) | `fastembed` / `24c963c hybrid` | 0.7222 | 1.0000 | 0.8704 | 0.6667 | 0.0000 |
| Adversarial (`rag_adversarial_dataset.json`) | `fastembed` / `hybrid_rrf` | 0.7222 | 0.7778 | 0.7778 | 0.5556 | 0.6667 |
| Adversarial (`rag_adversarial_dataset.json`) | `fastembed` / `hybrid_rrf_rerank` | 0.7222 | 0.7778 | 0.7778 | 0.5926 | 0.6667 |
| Golden Gate (`rag_golden_set.json`, 48 cases) | `test_deterministic` / `hybrid_rrf` | 0.9107 | 0.9821 | 0.9821 | 0.8274 | 1.0000 |
| Golden Gate (`rag_golden_set.json`, 48 cases) | `fastembed` / `hybrid_rrf` | 0.8929 | 0.9821 | 0.9643 | 0.5060 | 1.0000 |

## Known Limitations

- **Offline Retrieval Harness:** `evaluate_rag.py` benchmarks in-memory Python BM25 + cosine similarity rather than live PostgreSQL `pgvector` HNSW + `tsvector` GIN queries at scale.
- **Gate Trade-Off & Held-Out Performance:** On [`rag_heldout_set.json`](backend/evals/rag_heldout_set.json) (`20` queries: `6` normal, `6` zero-overlap paraphrases, `8` unanswerable), the current `sim >= 0.60 AND fts hit` gate scored `Answer/Refuse F1 = 0.8182`, `Recall@3 = 0.7500`, `Neg. Rejection = 0.8750` (vs. `F1 = 0.8571`, `Recall@3 = 0.7500`, `Neg. Rejection = 1.0000` for `sim >= 0.70 OR (sim >= 0.60 AND fts hit)`). Requiring an FTS hit blocks out-of-scope false positives but drops `Recall@3` on zero-overlap synonym/paraphrase queries (`0.7500` held-out, `0.7778` adversarial).
- **Claim Verifier Trade-Off:** `LexicalNLIClaimVerifier` measured `Precision = 1.0000`, `Recall = 0.6667`, `F1 = 0.8000` on `cv01`–`cv12` (missing entity substitutions `cv02`, `cv05`). Tightening `LLMJudgeClaimVerifier` (`qwen/qwen3.8-27b`, [`docs/judge-raw.md`](docs/judge-raw.md)) raised `cv01`–`cv12` to `Precision = 1.0000`, `Recall = 1.0000`, `F1 = 1.0000` at `+600–1100 ms` Groq latency.
- **In-Process Load Benchmarks:** Numbers in [`LOAD_TEST.md`](LOAD_TEST.md) were measured in-process via `httpx.ASGITransport` + SQLite `QueuePool` (`pool_size=2, max_overflow=2`) rather than against live PostgreSQL + Groq SSE via `k6`.

## Localhost Setup (macOS, Linux, Windows)

Peblo is configured to run exclusively on `localhost` (`http://localhost:5173` for the frontend, `http://localhost:8000` for the FastAPI backend, and `http://localhost:8000/api` for API endpoints).

### Prerequisites
- **Node.js** `>= 20.0.0` (see `.nvmrc`; `npm >= 10`)
- **Python** `3.11–3.13` (see `.python-version`; `fastembed`/`onnxruntime` wheels do not yet support Python 3.14)
- **Docker** & **Docker Compose** (for local PostgreSQL 16 + `pgvector` and Redis 7)

### Option A: Docker Compose (Backend + DB + Redis) + Local Frontend

```bash
git clone <your-repo-url>
cd Peblo
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
# Edit .env and set GROQ_API_KEY
docker compose up -d --build
```

Then start the frontend:
```bash
cd frontend
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
npm ci
npm run dev
```

Open `http://localhost:5173` (backend runs on `http://localhost:8000`, API at `http://localhost:8000/api`).

### Option B: Local Native Backend + Frontend

1. **Start PostgreSQL (`pgvector`) & Redis:**
   ```bash
   docker compose up -d db redis
   ```
2. **Create a Python virtual environment, install dependencies, and migrate:**
   - **macOS / Linux:**
     ```bash
     cd backend
     python3.11 -m venv .venv
     source .venv/bin/activate
     pip install -r requirements.txt
     alembic upgrade head
     uvicorn app.main:app --reload --port 8000
     ```
   - **Windows (PowerShell):**
     ```powershell
     cd backend
     py -3.11 -m venv .venv
     .\.venv\Scripts\Activate.ps1
     pip install -r requirements.txt
     alembic upgrade head
     uvicorn app.main:app --reload --port 8000
     ```
3. **Optional — run the standalone outbox indexing worker** (in a second terminal from `backend/` with `.venv` active):
   - **macOS / Linux:** `PYTHONPATH=. python -m app.worker`
   - **Windows (PowerShell):** `$env:PYTHONPATH="."; python -m app.worker`
4. **Install and run the frontend** (in a separate terminal):
   ```bash
   cd frontend
   npm ci
   npm run dev
   ```

### Tests, Linting & Builds

- **Frontend (all OSes):**
  ```bash
  cd frontend
  npm run lint && npm run typecheck && npm test && npm run build
  ```
- **Backend unit tests (no Postgres required):**
  - **macOS / Linux:** `make test-unit`
  - **Windows (PowerShell):** `cd backend; $env:EMBEDDING_PROVIDER="test_deterministic"; $env:PYTHONPATH="."; pytest --noconftest tests/test_unit_core.py -v`
- **Full backend integration suite (requires Docker Postgres):** `make test`
- **Playwright E2E tests** (install browser binaries once per OS):
  ```bash
  cd e2e
  npm ci
  npx playwright install
  npm test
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
