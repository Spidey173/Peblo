import asyncio
from dataclasses import dataclass
from typing import Callable, List, Optional, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import AuthenticatedUser, get_current_user, get_current_user_detached
from app.core.rate_limit import rate_limiter
from app.db.database import SessionLocal, get_db
from app.models.embedding import NoteEmbedding
from app.models.eval_run import EvalRun
from app.models.indexing_job import IndexingJob
from app.models.note import Note
from app.models.user import User
from app.schemas.ai import (
    AIRequest,
    AIResponse,
    EvalRunOut,
    IndexingJobOut,
    ReindexResponse,
    VaultQueryRequest,
    VaultQueryResponse,
    VaultStatusResponse,
)
from app.services.ai_service import generate_ai_insights, stream_ai_synthesis
from app.services.embedding_service import EmbeddingProviderError
from app.services.indexing_service import enqueue_reindex_for_user
from app.services.rag_service import ask_vault_copilot

router = APIRouter(prefix="/ai", tags=["ai"])

T = TypeVar("T")


@dataclass
class NoteSnapshot:
    """Detached, lightweight note snapshot so DB sessions can close BEFORE SSE/LLM I/O."""

    id: str
    title: str
    content: str


async def _run_short_db_op(request: Request, fn: Callable[[Session], T]) -> T:
    """
    Execute a short-lived synchronous SQLAlchemy operation without blocking the async event
    loop and WITHOUT holding a DB connection open across downstream LLM HTTP calls or SSE streams.
    Respects FastAPI test dependency overrides when present.
    """
    override = request.app.dependency_overrides.get(get_db)
    if override is not None:
        # In pytest SAVEPOINT tests, run on the overridden transactional session directly
        gen = override()
        db = next(gen)
        try:
            return fn(db)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass

    def _exec() -> T:
        db = SessionLocal()
        try:
            return fn(db)
        finally:
            db.close()

    return await asyncio.to_thread(_exec)


@router.post("/generate", response_model=AIResponse)
async def generate_insights(
    payload: AIRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user_detached),
):
    rate_limiter.check_ip_and_user(
        request,
        scope="ai:generate",
        ip_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        user_id=current_user.id,
        user_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        category="ai",
    )

    def _load_note(db: Session) -> Optional[NoteSnapshot]:
        note = db.query(Note).filter(Note.id == payload.note_id, Note.user_id == current_user.id).first()
        if not note:
            return None
        return NoteSnapshot(id=note.id, title=note.title or "", content=note.content or "")

    snap = await _run_short_db_op(request, _load_note)
    if not snap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    if not snap.content or len(snap.content.strip()) < 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Note content too short for AI analysis (min 20 characters)",
        )

    # Check cache and execute LLM without holding a DB session open across the HTTP call
    override = request.app.dependency_overrides.get(get_db)
    if override is not None:
        gen = override()
        db = next(gen)
        try:
            note_obj = db.query(Note).filter(Note.id == snap.id).first()
            result = await generate_ai_insights(
                note_obj,
                db,
                payload.force_regenerate,
                mode=payload.mode or "insights",
                custom_prompt=payload.custom_prompt,
            )
            return AIResponse(**result)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="AI provider is not configured")
        except RuntimeError:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AI synthesis provider failed")
        finally:
            try:
                next(gen)
            except StopIteration:
                pass

    try:
        # Production path: separate short DB read/write sessions around the async LLM call
        from app.services.ai_service import generate_ai_insights_detached

        result = await generate_ai_insights_detached(
            note_id=snap.id,
            note_title=snap.title,
            note_content=snap.content,
            force_regenerate=payload.force_regenerate,
            mode=payload.mode or "insights",
            custom_prompt=payload.custom_prompt,
        )
        return AIResponse(**result)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="AI provider is not configured")
    except RuntimeError:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AI synthesis provider failed")


@router.post("/synthesize-stream")
@router.post("/stream")
async def stream_synthesis(
    payload: AIRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user_detached),
):
    """
    Server-Sent Events (SSE) streaming endpoint.
    - Loads note snapshot in a short-lived DB session and releases the DB connection
      BEFORE returning StreamingResponse (zero pool exhaustion under concurrent streams).
    - Cancels upstream Groq stream immediately on client disconnect.
    """
    rate_limiter.check_ip_and_user(
        request,
        scope="ai:stream",
        ip_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        user_id=current_user.id,
        user_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        category="ai",
    )

    def _load_note(db: Session) -> Optional[NoteSnapshot]:
        note = db.query(Note).filter(Note.id == payload.note_id, Note.user_id == current_user.id).first()
        if not note:
            return None
        return NoteSnapshot(id=note.id, title=note.title or "", content=note.content or "")

    snap = await _run_short_db_op(request, _load_note)
    if not snap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    if not snap.content or len(snap.content.strip()) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Note content too short for AI streaming",
        )

    return StreamingResponse(
        stream_ai_synthesis(
            snap,
            mode=payload.mode or "insights",
            custom_prompt=payload.custom_prompt,
            is_disconnected=request.is_disconnected,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/ask-vault", response_model=VaultQueryResponse)
async def ask_vault(
    payload: VaultQueryRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user_detached),
):
    """
    Semantic RAG Copilot:
    - Runs pgvector + BM25 retrieval in a short-lived thread-offloaded DB session.
    - Releases the DB connection BEFORE calling the upstream LLM API.
    """
    rate_limiter.check_ip_and_user(
        request,
        scope="ai:ask_vault",
        ip_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        user_id=current_user.id,
        user_limit=settings.AI_RATE_LIMIT_PER_MINUTE,
        category="ai",
    )
    if not payload.query or not payload.query.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Query cannot be empty")

    try:
        override = request.app.dependency_overrides.get(get_db)
        if override is not None:
            gen = override()
            db = next(gen)
            try:
                res = await ask_vault_copilot(
                    query=payload.query.strip(),
                    user_id=current_user.id,
                    db=db,
                    top_k=payload.top_k or 5,
                )
                return VaultQueryResponse(**res)
            finally:
                try:
                    next(gen)
                except StopIteration:
                    pass

        from app.services.rag_service import hybrid_search, synthesize_vault_answer

        sources = await _run_short_db_op(
            request,
            lambda db: hybrid_search(
                query=payload.query.strip(),
                user_id=current_user.id,
                db=db,
                top_k=payload.top_k or 5,
            ),
        )
        # DB session is now closed before awaiting LLM synthesis
        res = await synthesize_vault_answer(query=payload.query.strip(), sources=sources)
        return VaultQueryResponse(**res)
    except EmbeddingProviderError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embedding provider is temporarily unavailable",
        )


@router.get("/vault-status", response_model=VaultStatusResponse)
def get_vault_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    chunks_count = (
        db.query(NoteEmbedding)
        .filter(
            NoteEmbedding.user_id == current_user.id,
            NoteEmbedding.embedding_model == settings.EMBEDDING_MODEL,
        )
        .count()
    )
    stale_model_chunks = (
        db.query(NoteEmbedding)
        .filter(
            NoteEmbedding.user_id == current_user.id,
            NoteEmbedding.embedding_model != settings.EMBEDDING_MODEL,
        )
        .count()
    )
    notes_count = db.query(Note).filter(Note.user_id == current_user.id, Note.is_archived == False).count()
    pending_jobs = (
        db.query(IndexingJob)
        .filter(IndexingJob.user_id == current_user.id, IndexingJob.status.in_(["pending", "processing"]))
        .count()
    )
    failed_jobs = (
        db.query(IndexingJob).filter(IndexingJob.user_id == current_user.id, IndexingJob.status == "failed").count()
    )
    return VaultStatusResponse(
        indexed_chunks=chunks_count,
        total_notes=notes_count,
        embedding_model=settings.EMBEDDING_MODEL,
        embedding_provider=settings.EMBEDDING_PROVIDER,
        stale_model_chunks=stale_model_chunks,
        pending_jobs=pending_jobs,
        failed_jobs=failed_jobs,
    )


@router.get("/indexing-jobs", response_model=List[IndexingJobOut])
def list_indexing_jobs(
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return (
        db.query(IndexingJob)
        .filter(IndexingJob.user_id == current_user.id)
        .order_by(desc(IndexingJob.created_at))
        .limit(limit)
        .all()
    )


@router.post("/reindex", response_model=ReindexResponse, status_code=status.HTTP_202_ACCEPTED)
def trigger_reindex(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rate_limiter.check_ip_and_user(
        request,
        scope="ai:reindex",
        ip_limit=5,
        user_id=current_user.id,
        user_limit=5,
        category="write",
    )
    count = enqueue_reindex_for_user(db, current_user.id)
    return ReindexResponse(enqueued_notes=count, embedding_model=settings.EMBEDDING_MODEL)


@router.get("/evals", response_model=List[EvalRunOut])
def list_eval_runs(
    limit: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ = current_user
    return db.query(EvalRun).order_by(EvalRun.created_at.asc()).limit(limit).all()


@router.post("/evals/run", response_model=EvalRunOut, status_code=status.HTTP_201_CREATED)
def trigger_golden_eval_run(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rate_limiter.check_ip_and_user(
        request,
        scope="ai:evals_run",
        ip_limit=10,
        user_id=current_user.id,
        user_limit=10,
        category="write",
    )
    from pathlib import Path
    from evals.evaluate_rag import run_evaluation

    dataset_path = Path(__file__).resolve().parents[2] / "evals" / "rag_golden_set.json"
    report = run_evaluation(dataset_path, k=3, mode="hybrid", fusion="rrf")
    m = report["metrics"]
    passed = (
        m["recall_at_3"] >= 0.85 and m["mrr"] >= 0.75 and m["faithfulness"] >= 0.80 and m["context_precision"] >= 0.75
    )
    row = EvalRun(
        dataset_name="rag_golden_set.json",
        provider=report["provider"],
        mode="hybrid_rrf",
        faithfulness=float(m["faithfulness"]),
        answer_relevance=float(m["answer_relevance"]),
        context_precision=float(m["context_precision"]),
        recall_at_3=float(m["recall_at_3"]),
        mrr=float(m["mrr"]),
        passed_gate=passed,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
