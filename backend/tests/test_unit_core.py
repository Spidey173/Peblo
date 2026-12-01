import json
import logging
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENV", "test")
os.environ.setdefault("EMBEDDING_PROVIDER", "test_deterministic")

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.core.observability import MetricsRegistry, StructuredJsonFormatter  # noqa: E402
from app.core.rate_limit import SlidingWindowRateLimiter  # noqa: E402
from app.core.security import (  # noqa: E402
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    get_password_hash,
    hash_refresh_token,
    verify_password,
)
from app.services.chunking import bm25_score, chunk_markdown_with_metadata, cosine_similarity  # noqa: E402
from app.services.embedding_service import (  # noqa: E402
    EmbeddingDimensionMismatchError,
    EmbeddingProviderError,
    _normalize_and_validate,
    get_embedding_provider,
    reset_embedding_provider,
)
from evals.evaluate_rag import run_evaluation  # noqa: E402


def test_cross_process_embedding_determinism():
    """Verify embeddings are identical across separate processes with different PYTHONHASHSEED."""
    code = (
        "import json, os; "
        "os.environ['EMBEDDING_PROVIDER']='test_deterministic'; "
        "from app.services.embedding_service import get_embedding_provider; "
        "print(json.dumps(get_embedding_provider().embed_text('PostgreSQL pgvector HNSW atomic OCC')))"
    )
    env1 = {**os.environ, "PYTHONHASHSEED": "42", "PYTHONPATH": str(BACKEND_DIR)}
    env2 = {**os.environ, "PYTHONHASHSEED": "987654", "PYTHONPATH": str(BACKEND_DIR)}

    v1 = json.loads(subprocess.check_output([sys.executable, "-c", code], env=env1, text=True).strip())
    v2 = json.loads(subprocess.check_output([sys.executable, "-c", code], env=env2, text=True).strip())
    assert len(v1) == 384
    assert v1 == v2


def test_dimension_mismatch_raises():
    with pytest.raises(EmbeddingDimensionMismatchError):
        _normalize_and_validate([0.2] * 128, expected_dim=384, model_name="bad-dim")


def test_production_blocks_test_deterministic():
    orig_env = settings.ENV
    orig_provider = settings.EMBEDDING_PROVIDER
    try:
        settings.ENV = "production"
        settings.EMBEDDING_PROVIDER = "test_deterministic"
        reset_embedding_provider()
        with pytest.raises(EmbeddingProviderError):
            get_embedding_provider()
    finally:
        settings.ENV = orig_env
        settings.EMBEDDING_PROVIDER = orig_provider
        reset_embedding_provider()


def test_heading_aware_chunking_and_long_paragraph_split():
    md = (
        "# Architecture\n\n## Storage\n\n"
        + ("PostgreSQL pgvector HNSW index accelerates vector search. " * 20)
        + "\n\n## Concurrency\n\nAtomic conditional UPDATE prevents lost updates."
    )
    chunks = chunk_markdown_with_metadata(md, chunk_size=250, overlap=40)
    assert len(chunks) >= 3
    headings = [c.heading_path for c in chunks if c.heading_path]
    assert any("Storage" in h for h in headings)
    assert any("Concurrency" in h for h in headings)


def test_pyjwt_and_bcrypt_and_refresh_hashing():
    token = create_access_token({"sub": "user-123"}, expires_delta=timedelta(minutes=5))
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"

    expired = create_access_token({"sub": "user-123"}, expires_delta=timedelta(seconds=-5))
    assert decode_access_token(expired) is None

    raw_rt = generate_refresh_token()
    assert len(raw_rt) >= 40
    assert hash_refresh_token(raw_rt) == hash_refresh_token(raw_rt)
    assert hash_refresh_token(raw_rt) != raw_rt

    hashed = get_password_hash("StrongPass!123")
    assert verify_password("StrongPass!123", hashed) is True
    assert verify_password("WrongPass", hashed) is False


def test_structured_log_redaction_and_metrics():
    formatter = StructuredJsonFormatter()
    record = logging.LogRecord(
        name="peblo.unit",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Audit test",
        args=(),
        exc_info=None,
    )
    record.structured = {
        "user_id": "u-1",
        "password": "secret",
        "refresh_token": "rt-secret",
        "content": "private note body",
    }
    parsed = json.loads(formatter.format(record))
    assert parsed["user_id"] == "u-1"
    assert parsed["password"] == "[REDACTED]"
    assert parsed["refresh_token"] == "[REDACTED]"
    assert parsed["content"] == "[REDACTED]"

    reg = MetricsRegistry()
    reg.inc("http.requests_total", 3)
    reg.observe_ms("rag.retrieval", 12.5)
    snap = reg.snapshot()
    assert snap["counters"]["http.requests_total"] == 3
    assert snap["latencies"]["rag.retrieval"]["count"] == 1


def test_sliding_window_rate_limiter():
    orig = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = True
    try:
        limiter = SlidingWindowRateLimiter()
        limiter.check("client-1", limit=2, window_seconds=60)
        limiter.check("client-1", limit=2, window_seconds=60)
        with pytest.raises(HTTPException) as exc_info:
            limiter.check("client-1", limit=2, window_seconds=60)
        assert exc_info.value.status_code == 429
    finally:
        settings.RATE_LIMIT_ENABLED = orig


def test_rag_evaluation_metrics_meet_threshold():
    settings.EMBEDDING_PROVIDER = "test_deterministic"
    reset_embedding_provider()
    dataset_path = BACKEND_DIR / "evals" / "rag_eval_dataset.json"
    report = run_evaluation(dataset_path, k=3)
    assert report["metrics"]["recall_at_3"] >= 0.85
    assert report["metrics"]["mrr"] >= 0.75
    assert report["metrics"]["negative_rejection_rate"] == 1.0
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert bm25_score(["pgvector"], ["pgvector", "hnsw"], 2.0) > 0.0
