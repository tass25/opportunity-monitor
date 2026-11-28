"""
Pydantic schemas — the uniform data contract between collectors and storage.

Every collector, regardless of strategy (API, scraper, browser agent),
outputs list[RawOpportunity]. The orchestrator wraps it in CollectionResult.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class RawOpportunity(BaseModel):
    """Normalized schema for a collected opportunity — every collector outputs this."""

    source_id: str
    external_id: str | None = None
    title: str
    description: str | None = None
    url: str | None = None
    country: str | None = None
    region: str | None = None
    sector: str | None = None
    published_date: datetime | None = None
    deadline: datetime | None = None
    buyer: str | None = None
    value_amount: float | None = None
    value_currency: str | None = None
    notice_type: str | None = None
    language: str | None = None
    raw_json: str | None = None


class CollectionResult(BaseModel):
    """Result of a single collector run."""

    source_id: str
    status: str
    opportunities: list[RawOpportunity] = Field(default_factory=list)
    error: str | None = None
    duration_seconds: float = 0.0
