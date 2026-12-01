from sqlalchemy import Column, String, Text, Integer, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from pgvector.sqlalchemy import Vector
import uuid
from app.db.database import Base

EMBEDDING_DIMENSIONS = 384


class NoteEmbedding(Base):
    __tablename__ = "note_embeddings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    note_id = Column(String, ForeignKey("notes.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index = Column(Integer, nullable=False, default=0)
    chunk_text = Column(Text, nullable=False)
    heading_path = Column(String, nullable=True)
    embedding_model = Column(String, nullable=False, default="BAAI/bge-small-en-v1.5")
    embedding_dim = Column(Integer, nullable=False, default=EMBEDDING_DIMENSIONS)
    note_version = Column(Integer, nullable=False, default=1)
    embedding = Column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    note = relationship("Note", back_populates="embeddings")
    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("note_id", "chunk_index", name="uq_note_embeddings_note_chunk"),
        Index("ix_embeddings_user_note", "user_id", "note_id"),
        Index("ix_note_embeddings_user_model", "user_id", "embedding_model"),
        Index(
            "ix_note_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
