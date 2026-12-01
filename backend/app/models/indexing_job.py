import uuid
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.database import Base


class IndexingJob(Base):
    """Durable PostgreSQL transactional-outbox job with fenced worker leases."""

    __tablename__ = "indexing_jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    note_id = Column(String, ForeignKey("notes.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    target_version = Column(Integer, nullable=False)
    embedding_model = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=5)
    next_run_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    locked_until = Column(DateTime(timezone=True), nullable=True)
    worker_id = Column(String, nullable=True)
    lease_token = Column(String, nullable=True)
    lease_generation = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    note = relationship("Note", back_populates="indexing_jobs")
    user = relationship("User")

    __table_args__ = (
        Index("ix_indexing_jobs_status_next_run", "status", "next_run_at"),
        Index("ix_indexing_jobs_user_note_status", "user_id", "note_id", "status"),
        Index("ix_indexing_jobs_processing_lease", "status", "locked_until"),
        Index("ix_indexing_jobs_lease_token", "lease_token"),
    )
