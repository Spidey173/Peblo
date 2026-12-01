import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional, Protocol

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.observability import metrics
from app.models.ai_generation import AIGeneration
from app.models.note import Note

logger = logging.getLogger(__name__)

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

PROMPT_VERSIONS = {
    "insights": "insights-v2",
    "format": "format-v2",
    "checklist": "checklist-v2",
    "custom": "custom-v2",
}

SYSTEM_PROMPT_INSIGHTS = """You are an intelligent note analysis assistant for Peblo.
Analyze the user's note and return a structured JSON response with exactly these fields:
{
  "summary": "A punchy, clear 2-3 sentence synthesis of the note's core thesis",
  "action_items": ["Array of concise, actionable directives extracted from the note"],
  "suggested_title": "A sharp, descriptive title for this note (max 60 chars)"
}
Return only valid JSON."""

SYSTEM_PROMPT_FORMAT = """You are an expert markdown editor.
Transform the given raw notes into clean, well-structured Markdown.
Preserve all original information, facts, and intentions. Add headers (#, ##), bullet points, and checkboxes (- [ ]) where logical.
Return a structured JSON object:
{
  "summary": "Brief summary of the edits made",
  "action_items": ["Key next steps identified in the note"],
  "suggested_title": "Clean, polished title for the note",
  "formatted_content": "The full formatted markdown text"
}
Return only valid JSON."""

SYSTEM_PROMPT_CHECKLIST = """You are a tactical directive extraction specialist.
Read the user's note and extract every explicit or implied action item, task, or deliverable.
Return a structured JSON object:
{
  "summary": "Quick one-sentence summary of the task plan",
  "action_items": ["Specific, executable action item 1", "Specific, executable action item 2"],
  "suggested_title": "Title reflecting the mission or project"
}
Return only valid JSON."""

SYSTEM_PROMPT_CUSTOM = """You are an intelligent AI co-pilot for the user's notes in Peblo.
The user provides their note along with a specific directive or question.
Execute the user's directive accurately, concisely, and thoughtfully.
Return a structured JSON object:
{
  "summary": "Direct, structured response answering the directive",
  "action_items": ["Extracted actionable next steps if applicable, else empty array"],
  "suggested_title": "Descriptive title or label for this response"
}
Return only valid JSON."""


def _content_hash(content: str, mode: str = "insights") -> str:
    prompt_ver = PROMPT_VERSIONS.get(mode, "v2")
    return hashlib.sha256(f"{mode}:{prompt_ver}:{content}".encode("utf-8")).hexdigest()[:16]


def _groq_headers() -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.GROQ_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "Peblo-API/2.1",
    }


def _groq_model_candidates(model_name: str) -> List[str]:
    models = [model_name]
    for fallback in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
        if fallback not in models:
            models.append(fallback)
    return models


class NoteLike(Protocol):
    @property
    def title(self) -> Optional[str]: ...

    @property
    def content(self) -> Optional[str]: ...


@dataclass(frozen=True)
class _DetachedNoteText:
    title: Optional[str]
    content: Optional[str]


def _build_note_messages(
    note: NoteLike,
    system_prompt: str,
    mode: str = "insights",
    custom_prompt: Optional[str] = None,
) -> List[Dict[str, str]]:
    user_text = f"Note Title: {note.title or 'Untitled Note'}\n\nNote Content:\n{note.content or ''}"
    if mode == "custom" and custom_prompt:
        user_text += f"\n\nUser Directive: {custom_prompt.strip()}"
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_text},
    ]


def _parse_json_content(raw_content: str) -> Dict[str, Any]:
    try:
        return json.loads(raw_content)
    except json.JSONDecodeError:
        cleaned = raw_content.strip()
        if "```" in cleaned:
            for part in cleaned.split("```")[1:]:
                candidate = part.strip()
                if candidate.startswith("json"):
                    candidate = candidate[4:].strip()
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    continue
        raise RuntimeError("Upstream LLM returned malformed JSON")


async def _call_groq_api(messages: List[Dict[str, str]], model_name: str) -> Dict[str, Any]:
    """
    Call Groq chat completions with model fallback chain, bounded timeout, and usage telemetry.
    Returns structured dict with keys: data, model, prompt_tokens, completion_tokens, total_tokens, latency_ms.
    """
    if not settings.GROQ_API_KEY:
        raise ValueError("LLM provider is not configured")

    headers = _groq_headers()
    models_to_try = _groq_model_candidates(model_name)
    start = time.perf_counter()

    async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
        for model in models_to_try:
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            }
            try:
                response = await client.post(GROQ_API_URL, headers=headers, json=payload)
                if response.status_code == 200:
                    body = response.json()
                    content = body["choices"][0]["message"]["content"]
                    parsed = _parse_json_content(content)
                    usage = body.get("usage") or {}
                    prompt_tokens = int(usage.get("prompt_tokens") or 0)
                    completion_tokens = int(usage.get("completion_tokens") or 0)
                    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
                    latency_ms = int((time.perf_counter() - start) * 1000)

                    metrics.observe_ms("llm.generate", latency_ms)
                    metrics.inc("llm.requests")
                    metrics.inc("llm.prompt_tokens", prompt_tokens)
                    metrics.inc("llm.completion_tokens", completion_tokens)

                    return {
                        "data": parsed,
                        "model": model,
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": total_tokens,
                        "latency_ms": latency_ms,
                    }
                if response.status_code in (400, 404, 429, 500, 502, 503):
                    logger.warning(
                        "Groq model fallback triggered",
                        extra={"structured": {"model": model, "status_code": response.status_code}},
                    )
                    continue
                response.raise_for_status()
            except httpx.TimeoutException:
                logger.warning("Groq request timed out", extra={"structured": {"model": model}})
                continue
            except httpx.HTTPError:
                logger.warning("Groq HTTP error", extra={"structured": {"model": model}})
                continue
            except RuntimeError:
                raise
            except Exception:
                logger.warning("Unexpected Groq error", extra={"structured": {"model": model}})
                continue

    metrics.inc("llm.errors")
    raise RuntimeError("AI synthesis provider failed across all configured models")


async def generate_ai_insights(
    note: Note,
    db: Session,
    force_regenerate: bool = False,
    mode: str = "insights",
    custom_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    content = note.content or ""
    content_hash = _content_hash(content + (note.title or ""), mode)
    prompt_version = PROMPT_VERSIONS.get(mode, "insights-v2")

    existing = db.query(AIGeneration).filter(AIGeneration.note_id == note.id).first()
    if mode == "insights" and existing and not force_regenerate and existing.content_hash == content_hash:
        action_items = json.loads(existing.action_items) if existing.action_items else []
        metrics.inc("llm.cache_hits")
        return {
            "summary": existing.summary or "",
            "action_items": action_items,
            "suggested_title": existing.suggested_title or note.title,
            "formatted_content": None,
            "cached": True,
            "prompt_version": existing.prompt_version or prompt_version,
            "model_name": existing.model_name,
            "token_count": existing.token_count or 0,
        }

    prompt_map = {
        "format": SYSTEM_PROMPT_FORMAT,
        "checklist": SYSTEM_PROMPT_CHECKLIST,
        "custom": SYSTEM_PROMPT_CUSTOM,
    }
    system_prompt = prompt_map.get(mode, SYSTEM_PROMPT_INSIGHTS)
    messages = _build_note_messages(note, system_prompt, mode=mode, custom_prompt=custom_prompt)

    model_name = settings.GROQ_MODEL or "qwen/qwen3.8-27b"
    raw = await _call_groq_api(messages, model_name)
    # Support both wrapped telemetry dict and direct dict (for backward-compatible test mocks)
    if "data" in raw and isinstance(raw["data"], dict):
        data = raw["data"]
        used_model = raw.get("model", model_name)
        prompt_tokens = int(raw.get("prompt_tokens", 0))
        completion_tokens = int(raw.get("completion_tokens", 0))
        total_tokens = int(raw.get("total_tokens", prompt_tokens + completion_tokens))
        latency_ms = raw.get("latency_ms")
    else:
        data = raw
        used_model = model_name
        prompt_tokens = 0
        completion_tokens = 0
        total_tokens = 0
        latency_ms = None

    summary = data.get("summary", "")
    action_items = data.get("action_items", [])
    if isinstance(action_items, str):
        action_items = [action_items]
    suggested_title = data.get("suggested_title", note.title or "Untitled Note")
    formatted_content = data.get("formatted_content", None)

    if mode == "insights":
        stmt = pg_insert(AIGeneration).values(
            id=str(uuid.uuid4()),
            note_id=note.id,
            summary=summary,
            action_items=json.dumps(action_items),
            suggested_title=suggested_title,
            content_hash=content_hash,
            token_count=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            prompt_version=prompt_version,
            model_name=used_model,
            latency_ms=latency_ms,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["note_id"],
            set_={
                "summary": stmt.excluded.summary,
                "action_items": stmt.excluded.action_items,
                "suggested_title": stmt.excluded.suggested_title,
                "content_hash": stmt.excluded.content_hash,
                "token_count": stmt.excluded.token_count,
                "prompt_tokens": stmt.excluded.prompt_tokens,
                "completion_tokens": stmt.excluded.completion_tokens,
                "prompt_version": stmt.excluded.prompt_version,
                "model_name": stmt.excluded.model_name,
                "latency_ms": stmt.excluded.latency_ms,
                "updated_at": datetime.now(timezone.utc),
            },
        )
        db.execute(stmt)
        db.commit()

    return {
        "summary": summary,
        "action_items": action_items,
        "suggested_title": suggested_title,
        "formatted_content": formatted_content,
        "cached": False,
        "prompt_version": prompt_version,
        "model_name": used_model,
        "token_count": total_tokens,
    }


async def generate_ai_insights_detached(
    note_id: str,
    note_title: str,
    note_content: str,
    force_regenerate: bool = False,
    mode: str = "insights",
    custom_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Non-blocking variant that runs short DB cache-read and upsert operations in worker threads
    via SessionLocal so NO database connection is ever held open during upstream LLM HTTP I/O.
    """
    import asyncio
    from app.db.database import SessionLocal

    content_hash = _content_hash(note_content + note_title, mode)
    prompt_version = PROMPT_VERSIONS.get(mode, "insights-v2")

    def _read_cache() -> Optional[Dict[str, Any]]:
        if mode != "insights" or force_regenerate:
            return None
        db = SessionLocal()
        try:
            existing = db.query(AIGeneration).filter(AIGeneration.note_id == note_id).first()
            if existing and existing.content_hash == content_hash:
                metrics.inc("llm.cache_hits")
                return {
                    "summary": existing.summary or "",
                    "action_items": json.loads(existing.action_items) if existing.action_items else [],
                    "suggested_title": existing.suggested_title or note_title,
                    "formatted_content": None,
                    "cached": True,
                    "prompt_version": existing.prompt_version or prompt_version,
                    "model_name": existing.model_name,
                    "token_count": existing.token_count or 0,
                }
            return None
        finally:
            db.close()

    cached = await asyncio.to_thread(_read_cache)
    if cached is not None:
        return cached

    prompt_map = {
        "format": SYSTEM_PROMPT_FORMAT,
        "checklist": SYSTEM_PROMPT_CHECKLIST,
        "custom": SYSTEM_PROMPT_CUSTOM,
    }
    system_prompt = prompt_map.get(mode, SYSTEM_PROMPT_INSIGHTS)
    fake_note = _DetachedNoteText(title=note_title, content=note_content)
    messages = _build_note_messages(fake_note, system_prompt, mode=mode, custom_prompt=custom_prompt)

    model_name = settings.GROQ_MODEL or "qwen/qwen3.8-27b"
    raw = await _call_groq_api(messages, model_name)
    data = raw["data"] if "data" in raw and isinstance(raw["data"], dict) else raw
    used_model = raw.get("model", model_name)
    prompt_tokens = int(raw.get("prompt_tokens", 0))
    completion_tokens = int(raw.get("completion_tokens", 0))
    total_tokens = int(raw.get("total_tokens", prompt_tokens + completion_tokens))
    latency_ms = raw.get("latency_ms")

    summary = data.get("summary", "")
    action_items = data.get("action_items", [])
    if isinstance(action_items, str):
        action_items = [action_items]
    suggested_title = data.get("suggested_title", note_title or "Untitled Note")
    formatted_content = data.get("formatted_content", None)

    if mode == "insights":

        def _upsert_cache() -> None:
            db = SessionLocal()
            try:
                stmt = pg_insert(AIGeneration).values(
                    id=str(uuid.uuid4()),
                    note_id=note_id,
                    summary=summary,
                    action_items=json.dumps(action_items),
                    suggested_title=suggested_title,
                    content_hash=content_hash,
                    token_count=total_tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    prompt_version=prompt_version,
                    model_name=used_model,
                    latency_ms=latency_ms,
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["note_id"],
                    set_={
                        "summary": stmt.excluded.summary,
                        "action_items": stmt.excluded.action_items,
                        "suggested_title": stmt.excluded.suggested_title,
                        "content_hash": stmt.excluded.content_hash,
                        "token_count": stmt.excluded.token_count,
                        "prompt_tokens": stmt.excluded.prompt_tokens,
                        "completion_tokens": stmt.excluded.completion_tokens,
                        "prompt_version": stmt.excluded.prompt_version,
                        "model_name": stmt.excluded.model_name,
                        "latency_ms": stmt.excluded.latency_ms,
                        "updated_at": datetime.now(timezone.utc),
                    },
                )
                db.execute(stmt)
                db.commit()
            finally:
                db.close()

        await asyncio.to_thread(_upsert_cache)

    return {
        "summary": summary,
        "action_items": action_items,
        "suggested_title": suggested_title,
        "formatted_content": formatted_content,
        "cached": False,
        "prompt_version": prompt_version,
        "model_name": used_model,
        "token_count": total_tokens,
    }


async def stream_groq_inference(
    messages: List[Dict[str, str]],
    model_name: str,
    is_disconnected: Optional[Callable[[], Awaitable[bool]]] = None,
) -> AsyncGenerator[str, None]:
    """
    Streams tokens in real time from Groq API using Server-Sent Events (SSE).
    - Cancels upstream stream immediately if the client disconnects.
    - Sanitizes all error messages so internal details never leak.
    - Records time-to-first-token (TTFT) and total stream duration.
    """
    if not settings.GROQ_API_KEY:
        yield f"data: {json.dumps({'error': 'AI streaming service is not configured', 'done': True})}\n\n"
        return

    headers = _groq_headers()
    models_to_try = _groq_model_candidates(model_name)
    start = time.perf_counter()
    first_token_recorded = False
    stream_success = False

    async with httpx.AsyncClient(timeout=settings.LLM_STREAM_TIMEOUT_SECONDS) as client:
        for model in models_to_try:
            if is_disconnected and await is_disconnected():
                metrics.inc("llm.stream_cancelled")
                return

            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.3,
                "stream": True,
            }
            try:
                async with client.stream("POST", GROQ_API_URL, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        logger.warning(
                            "Groq stream model fallback",
                            extra={"structured": {"model": model, "status_code": response.status_code}},
                        )
                        continue

                    stream_success = True
                    async for line in response.aiter_lines():
                        if is_disconnected and await is_disconnected():
                            metrics.inc("llm.stream_cancelled")
                            return
                        if not line or not line.startswith("data: "):
                            continue
                        raw_data = line[6:].strip()
                        if raw_data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw_data)
                            choices = chunk.get("choices", [])
                            if choices:
                                content = choices[0].get("delta", {}).get("content", "")
                                if content:
                                    if not first_token_recorded:
                                        metrics.observe_ms("llm.stream_ttft", (time.perf_counter() - start) * 1000)
                                        first_token_recorded = True
                                    yield f"data: {json.dumps({'token': content, 'done': False})}\n\n"
                        except json.JSONDecodeError:
                            continue
                    break
            except httpx.TimeoutException:
                logger.warning("Groq stream timed out", extra={"structured": {"model": model}})
                continue
            except Exception:
                logger.warning("Groq stream interrupted", extra={"structured": {"model": model}})
                continue

    if not stream_success:
        metrics.inc("llm.errors")
        yield f"data: {json.dumps({'error': 'AI streaming service is temporarily unavailable', 'done': True})}\n\n"
    else:
        metrics.observe_ms("llm.stream_total", (time.perf_counter() - start) * 1000)
        metrics.inc("llm.stream_requests")
        yield f"data: {json.dumps({'token': '', 'done': True})}\n\n"


async def stream_ai_synthesis(
    note: NoteLike,
    mode: str = "insights",
    custom_prompt: Optional[str] = None,
    is_disconnected: Optional[Callable[[], Awaitable[bool]]] = None,
) -> AsyncGenerator[str, None]:
    prompt_map = {
        "format": (
            "You are an expert markdown editor. Transform the given raw notes into clean, well-structured Markdown. "
            "Preserve all facts. Use headers (##), bullet points, and task checkboxes (- [ ]). Stream clean markdown directly."
        ),
        "checklist": (
            "You are a tactical directive extraction specialist. "
            "Extract every action item or deliverable as markdown checkboxes (- [ ] item). Stream the checklist directly."
        ),
        "custom": (
            "You are an intelligent AI co-pilot for the user's notes in Peblo. "
            "Execute the user's directive accurately and concisely based on the note. Stream your answer directly."
        ),
    }
    default_prompt = (
        "You are an intelligent note analysis assistant for Peblo. "
        "Synthesize a clear, punchy executive summary and list key takeaways. Stream your response in clean markdown."
    )
    system_prompt = prompt_map.get(mode, default_prompt)
    messages = _build_note_messages(note, system_prompt, mode=mode, custom_prompt=custom_prompt)
    model_name = settings.GROQ_MODEL or "qwen/qwen3.8-27b"
    async for chunk in stream_groq_inference(messages, model_name, is_disconnected=is_disconnected):
        yield chunk
