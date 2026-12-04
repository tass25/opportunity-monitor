"""
SQLAlchemy ORM models — the database schema.

Tables:
- sources: registered collection sources (worldbank, undp, j360, etc.)
- opportunities: collected tenders with dedup via content_hash (SHA-256)
- collection_runs: metadata per run (counts, timing, errors)
- audit_log: append-only event log for Deloitte compliance
"""

import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, Index, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class SourceType(str, enum.Enum):
    API = "api"
    SCRAPER = "scraper"
    BROWSER = "browser"


class RunStatus(str, enum.Enum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    PARTIAL = "partial"


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(500))
    source_type: Mapped[SourceType] = mapped_column(Enum(SourceType))
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Opportunity(Base):
    __tablename__ = "opportunities"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(50), index=True)
    external_id: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1000))
    country: Mapped[str | None] = mapped_column(String(200))
    region: Mapped[str | None] = mapped_column(String(200))
    sector: Mapped[str | None] = mapped_column(String(200))
    published_date: Mapped[datetime | None] = mapped_column(DateTime)
    deadline: Mapped[datetime | None] = mapped_column(DateTime)
    buyer: Mapped[str | None] = mapped_column(String(500))
    value_amount: Mapped[float | None] = mapped_column(Float)
    value_currency: Mapped[str | None] = mapped_column(String(10))
    notice_type: Mapped[str | None] = mapped_column(String(100))
    language: Mapped[str | None] = mapped_column(String(10))
    raw_json: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    language_group: Mapped[str | None] = mapped_column(String(10))
    sector_tags: Mapped[str | None] = mapped_column(String(500))
    deloitte_relevant: Mapped[bool | None] = mapped_column(default=True)
    screening_score: Mapped[float | None] = mapped_column(Float)
    screening_verdict: Mapped[str | None] = mapped_column(String(20))
    screening_breakdown: Mapped[str | None] = mapped_column(Text)
    reader_status: Mapped[str | None] = mapped_column(String(20))  # pending, done, failed, skipped
    reader_summary: Mapped[str | None] = mapped_column(Text)
    collected_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        Index("ix_opp_source_external", "source_id", "external_id"),
        Index("ix_opp_deadline", "deadline"),
        Index("ix_opp_country", "country"),
        Index("ix_opp_language_group", "language_group"),
        Index("ix_opp_screening_score", "screening_score"),
    )


class CollectionRun(Base):
    __tablename__ = "collection_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    opportunities_found: Mapped[int] = mapped_column(default=0)
    opportunities_new: Mapped[int] = mapped_column(default=0)
    error_message: Mapped[str | None] = mapped_column(Text)


class OpportunityDocument(Base):
    __tablename__ = "opportunity_documents"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    opportunity_id: Mapped[int] = mapped_column(index=True)
    doc_type: Mapped[str] = mapped_column(String(20))  # page, pdf, docx, other
    filename: Mapped[str | None] = mapped_column(String(500))
    extracted_text: Mapped[str | None] = mapped_column(Text)
    doc_url: Mapped[str | None] = mapped_column(String(1000))
    extraction_error: Mapped[str | None] = mapped_column(String(500))
    extracted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        Index("ix_oppdoc_opp_id", "opportunity_id"),
    )


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    source_id: Mapped[str | None] = mapped_column(String(50))
    run_id: Mapped[int | None] = mapped_column()
    event: Mapped[str] = mapped_column(String(100))
    details: Mapped[str | None] = mapped_column(Text)
