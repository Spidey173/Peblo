from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import Boolean, DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.database import Base


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    dataset_name: Mapped[str] = mapped_column(String, nullable=False, default="rag_golden_set.json")
    provider: Mapped[str] = mapped_column(String, nullable=False, default="test_deterministic")
    mode: Mapped[str] = mapped_column(String, nullable=False, default="hybrid_rrf")
    faithfulness: Mapped[float] = mapped_column(Float, nullable=False)
    answer_relevance: Mapped[float] = mapped_column(Float, nullable=False)
    context_precision: Mapped[float] = mapped_column(Float, nullable=False)
    recall_at_3: Mapped[float] = mapped_column(Float, nullable=False)
    mrr: Mapped[float] = mapped_column(Float, nullable=False)
    passed_gate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), server_default=func.now())
