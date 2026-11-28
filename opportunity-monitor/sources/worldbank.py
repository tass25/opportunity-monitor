"""
World Bank Procurement API collector.

Source type: API (Tier 1 — stable, free, no auth)
Docs: https://search.worldbank.org/api/v2/procnotices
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

API_BASE = "https://search.worldbank.org/api/v2/procnotices"


class WorldBankCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="worldbank", source_name="World Bank Procurement")
        self.timeout = settings.collector_timeout_seconds
        self.delay = settings.collector_politeness_delay

    async def _collect(self) -> list[RawOpportunity]:
        all_opportunities: list[RawOpportunity] = []
        page = 1
        page_size = 50
        max_pages = 5

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            while page <= max_pages:
                params = self._build_params(page, page_size)
                logger.debug("worldbank_request", page=page, params=params)

                response = await client.get(API_BASE, params=params)
                response.raise_for_status()
                data = response.json()

                notices = self._extract_notices(data)
                if not notices:
                    break

                for notice in notices:
                    opp = self._parse_notice(notice)
                    if opp:
                        all_opportunities.append(opp)

                total = int(data.get("total", 0))
                if page * page_size >= total:
                    break

                page += 1
                await asyncio.sleep(self.delay)

        logger.info("worldbank_collected", total=len(all_opportunities))
        return all_opportunities

    def _build_params(self, page: int, page_size: int) -> dict:
        params: dict = {
            "format": "json",
            "rows": page_size,
            "os": (page - 1) * page_size,
        }

        if settings.filter_regions:
            params["countrycode"] = "AFR"

        if settings.filter_keywords:
            params["qterm"] = " OR ".join(settings.filter_keywords)

        return params

    def _extract_notices(self, data: dict) -> list[dict]:
        procnotices = data.get("procnotices", [])
        if isinstance(procnotices, list):
            return [n for n in procnotices if isinstance(n, dict)]
        if isinstance(procnotices, dict):
            return [v for k, v in procnotices.items() if isinstance(v, dict)]
        return []

    def _parse_notice(self, notice: dict) -> RawOpportunity | None:
        title = notice.get("bid_description") or notice.get("project_name", "")
        if not title:
            return None

        deadline = self._parse_date(
            notice.get("submission_deadline_date") or notice.get("submission_date")
        )
        pub_date = self._parse_date(notice.get("noticedate"))

        return RawOpportunity(
            source_id="worldbank",
            external_id=notice.get("id"),
            title=title.strip()[:500],
            description=notice.get("bid_description", "").strip()[:5000],
            url=notice.get("contact_web_url"),
            country=notice.get("project_ctry_name") or notice.get("contact_ctry_name"),
            region=notice.get("regionname"),
            sector=notice.get("procurement_group"),
            published_date=pub_date,
            deadline=deadline,
            buyer=notice.get("contact_organization"),
            notice_type=notice.get("notice_type"),
            language=notice.get("notice_lang_name"),
            raw_json=json.dumps(notice, default=str),
        )

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str:
            return None
        for fmt in ["%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d", "%d-%b-%Y"]:
            try:
                return datetime.strptime(date_str.strip()[:20], fmt)
            except (ValueError, TypeError):
                continue
        return None
