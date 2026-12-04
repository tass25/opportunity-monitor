"""
Database layer — storage, deduplication, and health monitoring.

- store_results(): dedup-inserts opportunities + logs the run + audit trail
- compute_hash(): SHA-256 of (source_id, external_id, title, url) for dedup
- check_source_health(): compares current results vs historical average,
  alerts when a source silently breaks (e.g. website changed its HTML)
"""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import structlog
from sqlalchemy import create_engine, desc, func, select, text
from sqlalchemy.orm import Session, sessionmaker

logger = structlog.get_logger()

from config.settings import settings
from core.classifier import classify_opportunity
from core.models import AuditLog, Base, CollectionRun, Opportunity, RunStatus, Source, SourceType
from core.schemas import CollectionResult, RawOpportunity

_db_path = settings.database_url.replace("sqlite:///", "")
Path(_db_path).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(settings.database_url, echo=False)
SessionLocal = sessionmaker(bind=engine)


def init_db() -> None:
    Base.metadata.create_all(engine)
    _migrate_add_columns()
    _seed_sources()


def _migrate_add_columns() -> None:
    """Add new columns to existing tables (SQLite has no IF NOT EXISTS for columns)."""
    new_columns = [
        ("opportunities", "language_group", "VARCHAR(10)"),
        ("opportunities", "sector_tags", "VARCHAR(500)"),
        ("opportunities", "deloitte_relevant", "BOOLEAN DEFAULT 1"),
        ("opportunities", "screening_score", "FLOAT"),
        ("opportunities", "screening_verdict", "VARCHAR(20)"),
        ("opportunities", "screening_breakdown", "TEXT"),
        ("opportunities", "reader_status", "VARCHAR(20)"),
        ("opportunities", "reader_summary", "TEXT"),
    ]
    with engine.connect() as conn:
        for table, col, col_type in new_columns:
            try:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
                conn.commit()
            except Exception:
                conn.rollback()


def _seed_sources() -> None:
    with SessionLocal() as session:
        existing = session.execute(select(Source.id)).scalars().all()
        defaults = [
            Source(
                id="worldbank",
                name="World Bank Procurement",
                url="https://search.worldbank.org/api/v2/procnotices",
                source_type=SourceType.API,
            ),
            Source(
                id="afdb",
                name="African Development Bank",
                url="https://www.afdb.org/en/documents/procurement-notices",
                source_type=SourceType.SCRAPER,
            ),
            Source(
                id="ungm",
                name="UN Global Marketplace",
                url="https://www.ungm.org/Public/Notice",
                source_type=SourceType.BROWSER,
            ),
            Source(
                id="grantsgov",
                name="Grants.gov",
                url="https://apply07.grants.gov/grantsws/rest/opportunities/search",
                source_type=SourceType.API,
            ),
            Source(
                id="undp",
                name="UNDP Procurement",
                url="https://procurement-notices.undp.org",
                source_type=SourceType.SCRAPER,
            ),
            Source(
                id="j360",
                name="J360 Tenders",
                url="https://app.j360.info/",
                source_type=SourceType.BROWSER,
            ),
            Source(
                id="gep",
                name="GEP Smart Procurement",
                url="https://eu.smart.gep.com",
                source_type=SourceType.BROWSER,
            ),
        ]
        for src in defaults:
            if src.id not in existing:
                session.add(src)
        session.commit()


def compute_hash(opp: RawOpportunity) -> str:
    """SHA-256 of source_id:external_id:title:url — running twice = zero duplicates."""
    key = f"{opp.source_id}:{opp.external_id or ''}:{opp.title}:{opp.url or ''}"
    return hashlib.sha256(key.encode()).hexdigest()


def store_results(result: CollectionResult) -> tuple[int, int]:
    """Store collection results. Returns (total_found, new_inserted)."""
    new_count = 0
    with SessionLocal() as session:
        run = CollectionRun(
            source_id=result.source_id,
            status=RunStatus(result.status),
            opportunities_found=len(result.opportunities),
            finished_at=datetime.now(timezone.utc),
            error_message=result.error,
        )
        session.add(run)
        session.flush()

        for opp in result.opportunities:
            content_hash = compute_hash(opp)
            exists = session.execute(
                select(Opportunity.id).where(Opportunity.content_hash == content_hash)
            ).scalar_one_or_none()

            if exists is None:
                tags = classify_opportunity(opp.country, opp.title, opp.description)
                db_opp = Opportunity(
                    source_id=opp.source_id,
                    external_id=opp.external_id,
                    title=opp.title,
                    description=opp.description,
                    url=opp.url,
                    country=opp.country,
                    region=opp.region,
                    sector=opp.sector,
                    published_date=opp.published_date,
                    deadline=opp.deadline,
                    buyer=opp.buyer,
                    value_amount=opp.value_amount,
                    value_currency=opp.value_currency,
                    notice_type=opp.notice_type,
                    language=opp.language,
                    raw_json=opp.raw_json or json.dumps(opp.model_dump(), default=str),
                    content_hash=content_hash,
                    language_group=tags["language_group"],
                    sector_tags=tags["sector_tags"],
                    deloitte_relevant=tags["deloitte_relevant"],
                )
                session.add(db_opp)
                new_count += 1

        run.opportunities_new = new_count
        session.add(
            AuditLog(
                source_id=result.source_id,
                run_id=run.id,
                event="collection_complete",
                details=f"found={len(result.opportunities)}, new={new_count}, status={result.status}",
            )
        )
        session.commit()

    return len(result.opportunities), new_count


def check_source_health(source_id: str, current_count: int) -> dict:
    """
    Detect when a source silently breaks.

    Compares current result count against the last 5 successful runs.
    If a source that normally returns 500 results suddenly returns 0,
    it's likely the website changed its HTML structure.

    Returns: {"status": "healthy|degraded|critical", "message": "..."}
    """
    with SessionLocal() as session:
        # Get last 5 successful runs for this source
        recent_runs = session.execute(
            select(CollectionRun.opportunities_found)
            .where(
                CollectionRun.source_id == source_id,
                CollectionRun.status == RunStatus.SUCCESS,
            )
            .order_by(desc(CollectionRun.finished_at))
            .limit(5)
        ).scalars().all()

    if len(recent_runs) < 2:
        return {"status": "insufficient_history", "source_id": source_id}

    avg_count = sum(recent_runs) / len(recent_runs)
    min_expected = max(avg_count * 0.1, 1)  # 90% drop threshold

    if current_count == 0 and avg_count > 10:
        logger.error(
            "health_check_critical",
            source=source_id,
            current=current_count,
            historical_avg=round(avg_count),
            message="Source returned 0 results — page structure may have changed",
        )
        return {
            "status": "critical",
            "source_id": source_id,
            "current": current_count,
            "historical_avg": round(avg_count),
            "message": "Source returned 0 results. CSS selectors may be broken — check if the website changed its HTML structure.",
        }

    if current_count < min_expected:
        logger.warning(
            "health_check_degraded",
            source=source_id,
            current=current_count,
            historical_avg=round(avg_count),
            threshold=round(min_expected),
        )
        return {
            "status": "degraded",
            "source_id": source_id,
            "current": current_count,
            "historical_avg": round(avg_count),
            "message": f"Result count dropped >90% (got {current_count}, expected ~{round(avg_count)}). Possible partial failure.",
        }

    return {"status": "healthy", "source_id": source_id, "current": current_count}


def backfill_classifications() -> int:
    """Classify existing opportunities that don't have tags yet."""
    updated = 0
    with SessionLocal() as session:
        untagged = session.execute(
            select(Opportunity).where(Opportunity.sector_tags.is_(None))
        ).scalars().all()

        for opp in untagged:
            tags = classify_opportunity(opp.country, opp.title, opp.description)
            opp.language_group = tags["language_group"]
            opp.sector_tags = tags["sector_tags"]
            opp.deloitte_relevant = tags["deloitte_relevant"]
            updated += 1

        session.commit()
    logger.info("backfill_complete", updated=updated)
    return updated


def screen_opportunities(profile_name: str = "deloitte_tunisie", force: bool = False) -> int:
    """
    Run the screening engine on all unscreened opportunities (or all if force=True).

    Returns the number of opportunities scored.
    """
    from screening.engine import ScreeningEngine

    engine = ScreeningEngine.load(profile_name)
    scored = 0

    with SessionLocal() as session:
        if force:
            opps = session.execute(select(Opportunity)).scalars().all()
        else:
            opps = session.execute(
                select(Opportunity).where(Opportunity.screening_score.is_(None))
            ).scalars().all()

        for opp in opps:
            result = engine.screen(opp)
            opp.screening_score = result.score
            opp.screening_verdict = result.verdict
            opp.screening_breakdown = engine.breakdown_to_json(result.breakdown)
            scored += 1

        session.commit()

    logger.info("screening_complete", scored=scored, profile=profile_name)
    return scored


def refresh_stale_scores(profile_name: str = "deloitte_tunisie") -> int:
    """
    Re-screen opportunities whose deadlines have passed but still carry
    a non-Excluded verdict. The deadline rule will now penalise them,
    pulling their score down or flipping them to Excluded.

    Returns the number of opportunities re-scored.
    """
    from screening.engine import ScreeningEngine

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    eng = ScreeningEngine.load(profile_name)
    refreshed = 0

    with SessionLocal() as session:
        stale = session.execute(
            select(Opportunity).where(
                Opportunity.deadline < now,
                Opportunity.screening_verdict.isnot(None),
                Opportunity.screening_verdict != "Excluded",
            )
        ).scalars().all()

        for opp in stale:
            result = eng.screen(opp)
            opp.screening_score = result.score
            opp.screening_verdict = result.verdict
            opp.screening_breakdown = eng.breakdown_to_json(result.breakdown)
            refreshed += 1

        session.commit()

    if refreshed:
        logger.info("stale_scores_refreshed", count=refreshed)
    return refreshed


def get_session() -> Session:
    return SessionLocal()
