# ADR-004: HttpOnly Refresh Cookies, CSRF Trade-offs, and Multi-Instance Observability

## Status
Accepted / Migration Guidance Documented (2026-12-01)

## 1. Refresh Token Storage: `localStorage` vs. `HttpOnly` Cookies
Currently, Peblo stores rotating refresh tokens in `localStorage` (`frontend/src/services/api.ts`) so the SPA can communicate across origins when deployed separately from the API (e.g., Vercel frontend + external API domain).

### Security Trade-off
- **`localStorage` risk**: Any XSS vulnerability can read `peblo_refresh_token` and exfiltrate it. Even with token-family reuse detection (`auth.py`), an attacker can steal a session until the legitimate user rotates.
- **`HttpOnly; Secure; SameSite=Lax` Cookie migration path**:
  1. Serve frontend and API under a shared parent domain (e.g., `app.peblo.dev` and `api.peblo.dev`).
  2. Set `refresh_token` via `Set-Cookie: peblo_rt=<token>; HttpOnly; Secure; SameSite=Lax; Path=/api/auth` in `/api/auth/login`, `/api/auth/signup`, and `/api/auth/refresh`.
  3. Enable `withCredentials: true` on `apiClient` and remove `peblo_refresh_token` from `localStorage`.
  4. **CSRF defense**: Because `SameSite=Lax` blocks cross-site `POST` requests in modern browsers, pair it with an explicit `Origin`/`Referer` header check (or double-submit CSRF token header `X-CSRF-Token`) on `/api/auth/refresh` and `/api/auth/logout`.

## 2. Multi-Instance State & Observability Audit
Process-local state identified in the current backend:
1. **`SlidingWindowRateLimiter` (`backend/app/core/rate_limit.py`)**: Stores per-IP/user timestamps in Python memory. Effective on a single instance, but resets on restarts and scales linearly with replica count (`N * limit`). **Production upgrade**: swap to Redis `INCR` + `EXPIRE` (or sliding-window Lua script) behind the same `RateLimiter` interface when running > 1 replica.
2. **`MetricsRegistry` (`backend/app/core/observability.py`)**: Stores counters and latency ring-buffers in process memory, now protected behind `X-Metrics-Key` (`METRICS_API_KEY`) on `GET /api/metrics`, alongside DB connection-pool stats and PostgreSQL `indexing_queue.oldest_pending_age_seconds`. **Production upgrade**: emit OpenTelemetry traces (`opentelemetry-instrumentation-fastapi`, `opentelemetry-instrumentation-sqlalchemy`, `opentelemetry-instrumentation-httpx`) and Prometheus metrics scraped per replica.
3. **PostgreSQL Outbox (`indexing_jobs`)**: Already multi-instance safe via `SELECT ... FOR UPDATE SKIP LOCKED` + expiring `locked_until` leases + `recover_abandoned_jobs()`.
