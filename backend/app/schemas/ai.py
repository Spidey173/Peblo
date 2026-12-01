from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class AIRequest(BaseModel):
    note_id: str
    force_regenerate: bool = False
    mode: Optional[str] = "insights"  # "insights" | "format" | "checklist" | "custom"
    custom_prompt: Optional[str] = None


class AIResponse(BaseModel):
    summary: str
    action_items: List[str]
    suggested_title: str
    formatted_content: Optional[str] = None
    cached: bool = False
    prompt_version: Optional[str] = None
    model_name: Optional[str] = None
    token_count: int = 0


class DashboardStats(BaseModel):
    total_notes: int
    archived_notes: int
    public_notes: int
    total_tags: int
    ai_generations_count: int
    notes_this_week: int
    top_tags: List[dict]
    recent_notes: List[dict]
    activity_by_day: List[dict]


class VaultQueryRequest(BaseModel):
    query: str
    top_k: Optional[int] = Field(default=5, ge=1, le=20)


class VaultSourceOut(BaseModel):
    chunk_id: Optional[str] = None
    note_id: str
    title: str
    chunk_index: int
    chunk_text: str
    heading_path: Optional[str] = None
    score: float
    vector_similarity: float
    lexical_score: float


class ClaimVerificationOut(BaseModel):
    text: str
    cited_chunk_ids: List[str] = []
    supported: bool
    confidence: float
    reason: str


class AnswerVerificationOut(BaseModel):
    verifier: str
    faithfulness_score: float
    has_unsupported_claims: bool
    unsupported_claims: List[str] = []
    claims: List[ClaimVerificationOut] = []


class VaultQueryResponse(BaseModel):
    answer: str
    action_items: List[str] = []
    suggested_title: Optional[str] = None
    sources: List[VaultSourceOut] = []
    prompt_version: Optional[str] = None
    verification: Optional[AnswerVerificationOut] = None


class VaultStatusResponse(BaseModel):
    indexed_chunks: int
    total_notes: int
    embedding_model: str
    embedding_provider: str
    stale_model_chunks: int = 0
    pending_jobs: int = 0
    failed_jobs: int = 0


class IndexingJobOut(BaseModel):
    id: str
    note_id: str
    target_version: int
    embedding_model: str
    status: str
    attempts: int
    max_attempts: int
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ReindexResponse(BaseModel):
    enqueued_notes: int
    embedding_model: str


class EvalRunOut(BaseModel):
    id: str
    dataset_name: str
    provider: str
    mode: str
    faithfulness: float
    answer_relevance: float
    context_precision: float
    recall_at_3: float
    mrr: float
    passed_gate: bool
    created_at: datetime

    model_config = {"from_attributes": True}
