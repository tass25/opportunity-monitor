"""
African Development Bank procurement scraper.

Source type: BROWSER/SCRAPER (Tier 2 — site blocks plain HTTP requests with 403,
requires Playwright to bypass bot protection)
Uses Playwright for rendering + BeautifulSoup for deterministic parsing (no LLM).
"""

import json
import re
from datetime import datetime
from urllib.parse import urljoin

import structlog
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from collector.base import BaseCollector
from collector.llm_extractor import LLMExtractor
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

BASE_URL = "https://www.afdb.org"
PROCUREMENT_URL = "https://www.afdb.org/en/documents/project-related-procurement"


class AfDBCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="afdb", source_name="African Development Bank")

    async def _collect(self) -> list[RawOpportunity]:
        all_opportunities: list[RawOpportunity] = []

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=settings.browser_headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            )
            page = await context.new_page()
            await page.add_init_script(
                'Object.defineProperty(navigator, "webdriver", { get: () => false });'
            )

            try:
                max_pages = 3
                for pg in range(max_pages):
                    url = f"{PROCUREMENT_URL}?page={pg}" if pg > 0 else PROCUREMENT_URL
                    logger.info("afdb_navigating", url=url, page=pg)

                    try:
                        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(5000)
                    except Exception as nav_exc:
                        logger.warning("afdb_page_timeout", page=pg, error=str(nav_exc))
                        break

                    html = await page.content()
                    opps = self._parse_listing_page(html)

                    # LLM fallback: if CSS selectors returned nothing but page has content
                    if not opps and len(html) > 5000:
                        logger.warning("afdb_css_extraction_empty", page=pg, html_size=len(html))
                        page_text = await page.evaluate("() => document.body.innerText.substring(0, 6000)")
                        extractor = LLMExtractor()
                        opps = await extractor.extract_opportunities(
                            page_text, source_id="afdb", source_url=PROCUREMENT_URL,
                        )
                        if opps:
                            logger.info("afdb_llm_fallback_success", page=pg, count=len(opps))

                    if not opps and pg > 0:
                        break

                    all_opportunities.extend(opps)
                    logger.info("afdb_page_scraped", page=pg, found=len(opps))

            except Exception as exc:
                logger.error("afdb_browser_error", error=str(exc))
                if not all_opportunities:
                    raise
            finally:
                await browser.close()

        logger.info("afdb_collected", total=len(all_opportunities))
        return all_opportunities

    def _parse_listing_page(self, html: str) -> list[RawOpportunity]:
        soup = BeautifulSoup(html, "lxml")
        opportunities: list[RawOpportunity] = []

        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            text = link.get_text(strip=True)

            if not self._is_procurement_link(href, text):
                continue
            if len(text) < 20:
                continue

            opp = self._parse_notice_link(text, href)
            if opp:
                opportunities.append(opp)

        return opportunities

    def _is_procurement_link(self, href: str, text: str) -> bool:
        href_lower = href.lower()
        procurement_patterns = [
            "/en/documents/eoi-",
            "/en/documents/ami-",
            "/en/documents/aoi-",
            "/en/documents/spn-",
            "/en/documents/rfp-",
            "/en/documents/contract-award",
            "/en/documents/attribution-",
            "/en/documents/invitation-",
        ]
        return any(p in href_lower for p in procurement_patterns)

    def _parse_notice_link(self, text: str, href: str) -> RawOpportunity | None:
        url = urljoin(BASE_URL, href)

        notice_type = self._extract_notice_type(text, href)
        country = self._extract_country(text)
        language = self._detect_language(text)

        doc_id = href.rstrip("/").split("-")[-1] if href else None

        return RawOpportunity(
            source_id="afdb",
            external_id=doc_id,
            title=text.strip()[:500],
            description=text.strip(),
            url=url,
            country=country,
            region="Africa",
            notice_type=notice_type,
            language=language,
            raw_json=json.dumps({"title": text, "url": url, "href": href}),
        )

    def _extract_notice_type(self, text: str, href: str) -> str:
        combined = (text + " " + href).lower()
        type_map = {
            "eoi": "Expression of Interest",
            "ami": "Appel a Manifestation d'Interet",
            "aoi": "Appel d'Offres",
            "spn": "Specific Procurement Notice",
            "rfp": "Request for Proposals",
            "contract award": "Contract Award",
            "attribution": "Contract Award",
            "invitation": "Invitation for Bids",
        }
        for key, value in type_map.items():
            if key in combined:
                return value
        return "Procurement Notice"

    def _detect_language(self, text: str) -> str:
        fr_markers = [
            "appel", "offre", "marché", "fourniture", "travaux",
            "consultation", "ami ", "aoi ", "elaboration", "développement",
        ]
        text_lower = text.lower()
        if any(m in text_lower for m in fr_markers):
            return "FR"
        return "EN"

    def _extract_country(self, text: str) -> str | None:
        african_countries = [
            "Algeria", "Angola", "Benin", "Botswana", "Burkina Faso", "Burundi",
            "Cameroon", "Cape Verde", "Central African Republic", "Chad", "Comoros",
            "Congo", "Côte d'Ivoire", "Djibouti", "Egypt", "Equatorial Guinea",
            "Eritrea", "Eswatini", "Ethiopia", "Gabon", "Gambia", "Ghana", "Guinea",
            "Guinea-Bissau", "Kenya", "Lesotho", "Liberia", "Libya", "Madagascar",
            "Malawi", "Mali", "Mauritania", "Mauritius", "Morocco", "Mozambique",
            "Namibia", "Niger", "Nigeria", "Rwanda", "São Tomé", "Senegal",
            "Seychelles", "Sierra Leone", "Somalia", "South Africa", "South Sudan",
            "Sudan", "Tanzania", "Togo", "Tunisia", "Uganda", "Zambia", "Zimbabwe",
            "RDC", "Multinational",
        ]
        for country in african_countries:
            if re.search(rf"\b{re.escape(country)}\b", text, re.IGNORECASE):
                return country
        return None
