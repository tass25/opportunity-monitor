"""
Grants.gov opportunity collector.

Source type: API (Tier 1 — free REST API, no auth, POST-based search)
Endpoint: https://apply07.grants.gov/grantsws/rest/opportunities/search
"""

import asyncio
import json
from datetime import datetime

import httpx
import structlog

from collector.base import BaseCollector
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

API_URL = "https://apply07.grants.gov/grantsws/rest/opportunities/search"


class GrantsGovCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="grantsgov", source_name="Grants.gov")
        self.timeout = settings.collector_timeout_seconds
        self.delay = settings.collector_politeness_delay

    async def _collect(self) -> list[RawOpportunity]:
        all_opportunities: list[RawOpportunity] = []
        start_record = 0
        page_size = 25
        max_pages = 5

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for page in range(max_pages):
                payload = self._build_payload(start_record, page_size)
                logger.debug("grantsgov_request", page=page, start=start_record)

                response = await client.post(
                    API_URL,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                data = response.json()

                hits = data.get("oppHits", [])
                if not hits:
                    break

                for hit in hits:
                    opp = self._parse_hit(hit)
                    if opp:
                        all_opportunities.append(opp)

                total = data.get("hitCount", 0)
                start_record += page_size
                if start_record >= total:
                    break

                await asyncio.sleep(self.delay)

        logger.info("grantsgov_collected", total=len(all_opportunities))
        return all_opportunities

    def _build_payload(self, start: int, rows: int) -> dict:
        payload: dict = {
            "startRecordNum": start,
            "rows": rows,
            "oppStatuses": "posted",
            "sortBy": "openDate|desc",
        }

        if settings.filter_keywords:
            payload["keyword"] = " ".join(settings.filter_keywords[:3])

        return payload

    def _parse_hit(self, hit: dict) -> RawOpportunity | None:
        title = hit.get("title", "").strip()
        if not title:
            return None

        return RawOpportunity(
            source_id="grantsgov",
            external_id=str(hit.get("id", "")),
            title=title[:500],
            description=title,
            url=f"https://www.grants.gov/search-results-detail/{hit.get('id', '')}",
            country="United States",
            region="North America",
            published_date=self._parse_date(hit.get("openDate")),
            deadline=self._parse_date(hit.get("closeDate")),
            buyer=hit.get("agency"),
            notice_type=hit.get("docType"),
            raw_json=json.dumps(hit, default=str),
        )

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str:
            return None
        for fmt in ["%m/%d/%Y", "%Y-%m-%d", "%m-%d-%Y"]:
            try:
                return datetime.strptime(date_str.strip(), fmt)
            except (ValueError, TypeError):
                continue
        return None
