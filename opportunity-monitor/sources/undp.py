"""
UNDP Procurement Notices collector.

Source type: SCRAPER (Tier 2 — full server-rendered HTML, all notices in one page)
Target: procurement-notices.undp.org
The page returns ~944KB of HTML with all active notices embedded.
No JavaScript needed — pure HTML parsing.
"""

import json
import re
from datetime import datetime

import httpx
import structlog
from bs4 import BeautifulSoup

from collector.base import BaseCollector
from collector.llm_extractor import LLMExtractor
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

BASE_URL = "https://procurement-notices.undp.org"


class UNDPCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="undp", source_name="UNDP Procurement")
        self.timeout = settings.collector_timeout_seconds

    async def _collect(self) -> list[RawOpportunity]:
        async with httpx.AsyncClient(
            timeout=self.timeout,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            },
            follow_redirects=True,
        ) as client:
            logger.info("undp_fetching", url=BASE_URL)
            response = await client.get(f"{BASE_URL}/")
            response.raise_for_status()

            html = response.text
            opportunities = self._parse_page(html)

            # LLM fallback: if CSS selectors returned nothing but page has content
            if not opportunities and len(html) > 5000:
                logger.warning("undp_css_extraction_empty", html_size=len(html))
                extractor = LLMExtractor()
                soup = BeautifulSoup(html, "lxml")
                page_text = soup.get_text(separator="\n", strip=True)[:6000]
                opportunities = await extractor.extract_opportunities(
                    page_text, source_id="undp", source_url=BASE_URL,
                )
                if opportunities:
                    logger.info("undp_llm_fallback_success", count=len(opportunities))

        logger.info("undp_collected", total=len(opportunities))
        return opportunities

    def _parse_page(self, html: str) -> list[RawOpportunity]:
        soup = BeautifulSoup(html, "lxml")
        opportunities: list[RawOpportunity] = []

        rows = soup.select("a.vacanciesTableLink")
        logger.debug("undp_rows_found", count=len(rows))

        for row in rows:
            opp = self._parse_row(row)
            if opp:
                opportunities.append(opp)

        return opportunities

    def _parse_row(self, row) -> RawOpportunity | None:
        cells = row.select("div.vacanciesTable__cell")
        if len(cells) < 3:
            return None

        # UNDP structure: each cell has a div.vacanciesTable__cell__label + span value
        fields = {}
        for cell in cells:
            label_el = cell.select_one("div.vacanciesTable__cell__label")
            value_el = cell.select_one("span")
            if label_el and value_el:
                label = label_el.get_text(strip=True).rstrip(":")
                value = value_el.get_text(separator=" ", strip=True)
                if label:
                    fields[label.lower()] = value

        title = fields.get("title", "").strip()
        if not title or len(title) < 10:
            return None

        href = row.get("href", "")
        url = f"{BASE_URL}/{href}" if href and not href.startswith("http") else href

        # Extract country from "UNDP Office/Country" field or CSS classes
        office = fields.get("undp office/country", "")
        country = self._extract_country(office)

        # Extract region from CSS classes
        classes = row.get("class", [])
        region = self._extract_region(classes)

        return RawOpportunity(
            source_id="undp",
            external_id=fields.get("ref no"),
            title=title[:500],
            description=title,
            url=url,
            country=country,
            region=region,
            published_date=self._parse_date(fields.get("posted")),
            deadline=self._parse_date(fields.get("deadline")),
            buyer="UNDP",
            notice_type=self._map_process_type(fields.get("process", "")),
            language=self._detect_language(title),
            raw_json=json.dumps(fields, default=str),
        )

    def _extract_country(self, office: str) -> str | None:
        if "/" in office:
            return office.split("/", 1)[1].strip()
        return office.strip() if office else None

    def _extract_region(self, classes: list) -> str | None:
        region_map = {
            "region_RBA": "Africa",
            "region_RBAP": "Asia-Pacific",
            "region_RBAS": "Arab States",
            "region_RBEC": "Europe & CIS",
            "region_RBLAC": "Latin America & Caribbean",
            "region_RER": "Europe",
        }
        for cls in classes:
            if cls in region_map:
                return region_map[cls]
        return None

    def _map_process_type(self, process: str) -> str:
        process_lower = process.lower()
        if "rfp" in process_lower:
            return "RFP"
        if "rfq" in process_lower:
            return "RFQ"
        if "itb" in process_lower:
            return "ITB"
        if "eoi" in process_lower:
            return "EOI"
        if "individual" in process_lower:
            return "IC"
        return process[:50] if process else "Procurement Notice"

    def _detect_language(self, text: str) -> str:
        fr_markers = ["appel", "offre", "marché", "fourniture", "recrutement", "consultation"]
        if any(m in text.lower() for m in fr_markers):
            return "FR"
        return "EN"

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str:
            return None
        # Clean time zone info and extra whitespace
        clean = re.sub(r"\(.*?\)", "", date_str).strip()
        clean = re.sub(r"\d{1,2}:\d{2}\s*(AM|PM)?", "", clean).strip()
        clean = clean.split("\n")[0].strip()
        for fmt in ["%d-%b-%y", "%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d", "%B %d, %Y", "%d %B %Y"]:
            try:
                return datetime.strptime(clean[:20].strip(), fmt)
            except (ValueError, TypeError):
                continue
        return None
