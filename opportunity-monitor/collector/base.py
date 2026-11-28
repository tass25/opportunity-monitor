"""
Base collector — abstract interface that every source implements.

Provides the Template Method pattern: collect() handles timing, circuit breaking,
and error wrapping. Subclasses only implement _collect() with their extraction logic.

Circuit breaker: after 3 consecutive failures, the source is auto-skipped
to avoid wasting time on a broken source every run.
"""

import abc
import time

import structlog

from core.schemas import CollectionResult, RawOpportunity

logger = structlog.get_logger()


class CircuitOpen(Exception):
    pass


class BaseCollector(abc.ABC):
    """
    Base class for all collectors.

    Subclasses implement `_collect()` which returns raw opportunities.
    The base class handles circuit breaking, timing, and error wrapping.
    """

    # Circuit breaker: after this many consecutive failures, skip the source
    MAX_CONSECUTIVE_FAILURES = 3

    def __init__(self, source_id: str, source_name: str):
        self.source_id = source_id
        self.source_name = source_name
        self._consecutive_failures = 0

    @abc.abstractmethod
    async def _collect(self) -> list[RawOpportunity]:
        """Fetch opportunities from the source. Implemented by subclasses."""

    async def collect(self) -> CollectionResult:
        """Run collection with circuit breaker and timing."""
        if self._consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
            logger.warning(
                "circuit_open",
                source=self.source_id,
                failures=self._consecutive_failures,
            )
            return CollectionResult(
                source_id=self.source_id,
                status="failed",
                error=f"Circuit open after {self._consecutive_failures} consecutive failures",
            )

        start = time.monotonic()
        try:
            opportunities = await self._collect()
            self._consecutive_failures = 0
            elapsed = time.monotonic() - start
            logger.info(
                "collection_success",
                source=self.source_id,
                count=len(opportunities),
                duration=round(elapsed, 2),
            )
            return CollectionResult(
                source_id=self.source_id,
                status="success",
                opportunities=opportunities,
                duration_seconds=round(elapsed, 2),
            )
        except Exception as exc:
            self._consecutive_failures += 1
            elapsed = time.monotonic() - start
            logger.error(
                "collection_failed",
                source=self.source_id,
                error=str(exc),
                consecutive_failures=self._consecutive_failures,
            )
            return CollectionResult(
                source_id=self.source_id,
                status="failed",
                error=str(exc),
                duration_seconds=round(elapsed, 2),
            )

    def reset_circuit(self) -> None:
        self._consecutive_failures = 0
