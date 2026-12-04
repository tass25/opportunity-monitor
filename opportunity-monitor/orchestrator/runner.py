"""
Orchestrator — runs all enabled collectors sequentially, stores results.

Each source runs in isolation. One failure does not affect others.
"""

import asyncio

import structlog

from collector.base import BaseCollector
from core.database import check_source_health, init_db, screen_opportunities, store_results
from core.schemas import CollectionResult
from sources.afdb import AfDBCollector
from sources.gep import GEPCollector
from sources.grantsgov import GrantsGovCollector
from sources.j360 import J360Collector
from sources.undp import UNDPCollector
from sources.ungm import UNGMBrowserCollector
from sources.worldbank import WorldBankCollector

logger = structlog.get_logger()

COLLECTORS: dict[str, type[BaseCollector]] = {
    "worldbank": WorldBankCollector,
    "afdb": AfDBCollector,
    "ungm": UNGMBrowserCollector,
    "grantsgov": GrantsGovCollector,
    "undp": UNDPCollector,
    "j360": J360Collector,
    "gep": GEPCollector,
}


async def run_collection(source_ids: list[str] | None = None) -> list[CollectionResult]:
    """
    Run collection for specified sources (or all if None).
    Returns list of results for reporting.
    """
    init_db()

    targets = source_ids or list(COLLECTORS.keys())
    results: list[CollectionResult] = []

    logger.info("orchestrator_start", sources=targets)

    for source_id in targets:
        if source_id not in COLLECTORS:
            logger.warning("unknown_source", source_id=source_id)
            continue

        collector = COLLECTORS[source_id]()
        logger.info("collecting", source=source_id)

        result = await collector.collect()
        results.append(result)

        if result.status == "success":
            total, new = store_results(result)
            logger.info(
                "stored",
                source=source_id,
                total_found=total,
                new_stored=new,
            )
            # Health monitoring — detect when sources silently break
            health = check_source_health(source_id, len(result.opportunities))
            if health["status"] in ("critical", "degraded"):
                logger.warning("health_alert", **health)
        elif result.status == "failed":
            store_results(result)
            logger.error("collection_failed", source=source_id, error=result.error)

    logger.info(
        "orchestrator_complete",
        total_sources=len(results),
        successful=sum(1 for r in results if r.status == "success"),
        failed=sum(1 for r in results if r.status == "failed"),
        total_opportunities=sum(len(r.opportunities) for r in results),
    )

    # Auto-screen new opportunities after collection
    scored = screen_opportunities()
    logger.info("auto_screening_complete", scored=scored)

    return results


def run_sync(source_ids: list[str] | None = None) -> list[CollectionResult]:
    """Synchronous wrapper for use from CLI or scheduler."""
    return asyncio.run(run_collection(source_ids))


if __name__ == "__main__":
    import sys

    sources = sys.argv[1:] if len(sys.argv) > 1 else None
    results = run_sync(sources)

    print("\n=== Collection Summary ===")
    for r in results:
        status_icon = "OK" if r.status == "success" else "FAIL"
        print(
            f"  [{status_icon}] {r.source_id}: "
            f"{len(r.opportunities)} found, {r.duration_seconds}s"
        )
        if r.error:
            print(f"       Error: {r.error}")
