"""
Shared LLM-based extraction — the resilient fallback when CSS selectors break.

Any scraper collector can call this when its DOM-based extraction returns 0 results
but the page clearly has content. The LLM reads semantic meaning, not HTML structure,
so it survives layout changes.
"""

import json
import re
from datetime import datetime

import structlog
from openai import AsyncOpenAI

from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

EXTRACTION_PROMPT = """\
You are a procurement data extractor. Extract ALL tender/procurement opportunities
visible in the page content below.

Return a JSON array. Each item MUST have:
- title: tender title (string, required)
- external_id: reference number if visible (string or null)
- url: full URL to the notice if visible (string or null)
- country: beneficiary country (string or null)
- deadline: deadline date as "YYYY-MM-DD" if parseable (string or null)
- buyer: issuing organization (string or null)
- notice_type: type like "RFP", "RFQ", "ITB", "EOI", "Marché" etc (string or null)
- description: short description if available (string or null)

Page content:
{content}

Return ONLY a valid JSON array. No markdown fences, no explanation, no commentary.
"""


class LLMExtractor:
    """Shared LLM extraction utility for fallback when CSS selectors fail."""

    def __init__(self):
        self._client = AsyncOpenAI(
            api_key=settings.groq_api_key,
            base_url="https://api.groq.com/openai/v1",
        )
        self._model = settings.llm_model

    async def extract_opportunities(
        self,
        page_text: str,
        source_id: str,
        source_url: str | None = None,
    ) -> list[RawOpportunity]:
        if not page_text.strip():
            return []

        if not settings.groq_api_key:
            logger.warning("llm_extractor_no_api_key", source=source_id)
            return []

        # Truncate to avoid token limits — 6000 chars is ~1500 tokens
        content = page_text[:6000]

        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "user", "content": EXTRACTION_PROMPT.format(content=content)},
                ],
                temperature=0.0,
                max_tokens=4000,
            )

            raw = response.choices[0].message.content.strip()
            # Strip markdown fences if present
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)

            items = json.loads(raw)
            if not isinstance(items, list):
                items = [items]

            opportunities = []
            for item in items:
                title = (item.get("title") or "").strip()
                if not title or len(title) < 10:
                    continue

                opp = RawOpportunity(
                    source_id=source_id,
                    external_id=item.get("external_id"),
                    title=title[:500],
                    description=item.get("description", title)[:1000],
                    url=item.get("url"),
                    country=item.get("country"),
                    deadline=self._parse_date(item.get("deadline")),
                    buyer=item.get("buyer"),
                    notice_type=item.get("notice_type"),
                    raw_json=json.dumps(item, default=str),
                )
                opportunities.append(opp)

            logger.info(
                "llm_extraction_complete",
                source=source_id,
                extracted=len(opportunities),
            )
            return opportunities

        except Exception as exc:
            logger.error("llm_extraction_failed", source=source_id, error=str(exc))
            return []

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str:
            return None
        for fmt in ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y", "%d-%b-%y"]:
            try:
                return datetime.strptime(str(date_str).strip()[:10], fmt)
            except (ValueError, TypeError):
                continue
        return None
