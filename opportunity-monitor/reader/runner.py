"""
Reader runner — reads detail pages for screened opportunities.

Processes High/Medium opportunities, extracts full page text and documents,
stores everything in the opportunity_documents table.

Usage:
    # Read all sources
    python -m reader.runner

    # Single source
    python -m reader.runner worldbank
    python -m reader.runner undp

    # Limit per source
    python -m reader.runner worldbank --limit 5
"""

import asyncio
import sys

import structlog

from core.database import init_db
from reader.afdb import AfDBReader
from reader.base import BaseReader
from reader.undp import UNDPReader
from reader.worldbank import WorldBankReader

logger = structlog.get_logger()

READERS: dict[str, type[BaseReader]] = {
    "worldbank": WorldBankReader,
    "undp": UNDPReader,
    "afdb": AfDBReader,
}


async def run_reader(source_ids: list[str] | None = None, limit: int | None = None) -> dict:
    """Run readers for specified sources. Returns {source: count_processed}."""
    init_db()

    targets = source_ids or list(READERS.keys())
    results = {}

    logger.info("reader_runner_start", sources=targets, limit=limit)

    for source_id in targets:
        if source_id not in READERS:
            logger.warning("reader_unknown_source", source_id=source_id)
            continue

        reader = READERS[source_id]()
        try:
            processed = await reader.read_opportunities(limit=limit)
            results[source_id] = processed
        except Exception as exc:
            logger.error("reader_source_failed", source=source_id, error=str(exc)[:200])
            results[source_id] = 0

    logger.info("reader_runner_complete", results=results)
    return results


if __name__ == "__main__":
    args = sys.argv[1:]
    sources = None
    limit = None

    filtered_args = []
    i = 0
    while i < len(args):
        if args[i] == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])
            i += 2
        else:
            filtered_args.append(args[i])
            i += 1

    if filtered_args:
        sources = filtered_args

    results = asyncio.run(run_reader(sources, limit))

    print("\n=== Reader Summary ===")
    for src, count in results.items():
        print(f"  {src}: {count} opportunities read")
