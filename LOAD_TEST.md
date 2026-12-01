# Peblo Load Testing & Concurrency Benchmarks

## 1. k6 Load Test Script (Full Stack via Docker Compose)
A ready-to-run k6 script is provided at [`scripts/load_test_k6.js`](scripts/load_test_k6.js) ramping up to 50 virtual users:

```bash
docker compose up -d --build
k6 run scripts/load_test_k6.js
```

## 2. Measured Local ASGI Benchmark (In-Process FastAPI + OTel + Prometheus)
Measured on Apple Silicon (macOS) via `httpx.ASGITransport` against `app.main:app` with OpenTelemetry tracing, structured JSON logging (`trace_id`/`span_id`), and Prometheus instrumentation enabled (`500` requests across `20` batches of `25` concurrent requests to `GET /api/health`):

| Metric | Measured Value |
| :--- | :---: |
| Total Requests | 500 |
| Concurrency | 25 |
| Total Duration | 0.343 s |
| Throughput | **1,457.5 req/s** |
| p50 Latency | **12.36 ms** |
| p95 Latency | **40.04 ms** |
| p99 Latency | **44.66 ms** |
| Error Rate | **0.00% (0 / 500)** |

> **Scope note:** This benchmark exercises the FastAPI ASGI pipeline, OTel span creation, JSON logging, and Prometheus counters/histograms in-process. Database-backed endpoints (`/api/notes`, `/api/ai/ask-vault`) depend on PostgreSQL `pgvector` HNSW + GIN query latency and upstream Groq LLM inference time, which should be benchmarked against `docker compose up` using `scripts/load_test_k6.js`.
