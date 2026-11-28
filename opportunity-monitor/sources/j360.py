"""
J360 login-based browser agent collector.

Source type: BROWSER (Tier 3 — login-required Django/Angular SPA)
Target: app.j360.info
Login flow: fill #id_username + #id_password, press Enter (NOT button submit —
the page has 3 forms and the submit button hits the language switcher).
After login: Angular SPA at /#/my-monitoring → search "Marchés en cours" → extract results.
"""

import json
import re
from datetime import datetime

import structlog
from playwright.async_api import Page, async_playwright

from collector.base import BaseCollector
from collector.llm_extractor import LLMExtractor
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

J360_URL = "https://app.j360.info/"
MAX_PAGES = 3
RESULTS_PER_PAGE = 20

# Francophone African countries — both FR and EN names for matching
FRANCOPHONE_COUNTRIES: set[str] = {
    # French names
    "algérie", "bénin", "burkina faso", "burundi", "cameroun",
    "centrafrique", "comores", "congo", "côte d'ivoire",
    "djibouti", "gabon", "guinée", "guinée équatoriale",
    "madagascar", "mali", "maroc", "maurice", "mauritanie",
    "niger", "rwanda", "sénégal", "seychelles", "tchad",
    "togo", "tunisie",
    "république centrafricaine", "république démocratique du congo",
    "rdc", "rd congo",
    # English names
    "algeria", "benin", "burkina faso", "burundi", "cameroon",
    "central african republic", "comoros", "congo", "ivory coast",
    "cote d'ivoire", "djibouti", "gabon", "guinea",
    "equatorial guinea", "madagascar", "mali", "morocco",
    "mauritius", "mauritania", "niger", "rwanda", "senegal",
    "seychelles", "chad", "togo", "tunisia",
    "democratic republic of congo", "drc",
}


class J360Collector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="j360", source_name="J360 Tenders")
        self.email = settings.j360_email
        self.password = settings.j360_password

    async def _collect(self) -> list[RawOpportunity]:
        if not self.email or not self.password:
            raise RuntimeError("J360 credentials not configured (J360_EMAIL / J360_PASSWORD)")

        all_opportunities: list[RawOpportunity] = []

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=settings.browser_headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 900},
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
                await self._login(page)
                await self._dismiss_cookie_banner(page)
                await self._navigate_to_search(page)
                all_opportunities = await self._extract_all_pages(page)
            except Exception as exc:
                logger.error("j360_error", error=str(exc))
                if not all_opportunities:
                    raise
            finally:
                await browser.close()

        logger.info("j360_collected", total=len(all_opportunities))
        return all_opportunities

    async def _login(self, page: Page) -> None:
        logger.info("j360_login_start")
        await page.goto(J360_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        await page.fill("#id_username", self.email)
        await page.fill("#id_password", self.password)
        # Press Enter instead of clicking submit — the page has 3 forms
        # and the submit button targets the language switcher, not the login form
        await page.press("#id_password", "Enter")

        # Wait for Angular SPA to load after login redirect
        # The page stays at app.j360.info/ but Angular adds #/my-monitoring
        for _ in range(10):
            await page.wait_for_timeout(2000)
            current_url = page.url
            # Check URL hash or look for post-login elements
            if "my-monitoring" in current_url or "#/" in current_url:
                logger.info("j360_login_success", url=current_url)
                return
            # Also check if we see post-login content (Angular rendered)
            has_app = await page.query_selector('[ng-app], [data-ng-app], .angular-app, #search-btn-search')
            if has_app:
                logger.info("j360_login_success_via_element", url=current_url)
                return

        # Last resort: check if login form is still visible
        login_form = await page.query_selector("#id_username")
        if login_form:
            raise RuntimeError(f"J360 login failed — login form still visible at {page.url}")

        logger.info("j360_login_assumed_success", url=page.url)

    async def _dismiss_cookie_banner(self, page: Page) -> None:
        try:
            banner = await page.query_selector("#CookielawBanner")
            if banner and await banner.is_visible():
                # Try clicking accept/close button inside the banner
                close_btn = await banner.query_selector("a, button")
                if close_btn:
                    await close_btn.click(timeout=3000)
                else:
                    # Hide it via JS
                    await page.evaluate('document.getElementById("CookielawBanner").style.display = "none"')
                await page.wait_for_timeout(500)
                logger.debug("j360_cookie_banner_dismissed")
        except Exception:
            # Force-hide if anything fails
            await page.evaluate("""() => {
                const banner = document.getElementById("CookielawBanner");
                if (banner) banner.style.display = "none";
            }""")

    async def _navigate_to_search(self, page: Page) -> None:
        logger.info("j360_navigating_to_search")

        # Click "Marchés en cours" filter
        try:
            await page.click('text="Marchés en cours"', timeout=10000)
            await page.wait_for_timeout(2000)
        except Exception:
            # Fallback: try partial text match
            marches_link = await page.query_selector('a:has-text("Marchés en cours"), span:has-text("Marchés en cours")')
            if marches_link:
                await marches_link.click()
                await page.wait_for_timeout(2000)

        # Click search button
        await page.click("#search-btn-search", timeout=10000)
        await page.wait_for_timeout(5000)

        logger.info("j360_search_executed", url=page.url)

    async def _extract_all_pages(self, page: Page) -> list[RawOpportunity]:
        all_opps: list[RawOpportunity] = []

        for pg in range(MAX_PAGES):
            opps = await self._extract_page_results(page)
            if not opps:
                break

            all_opps.extend(opps)
            logger.info("j360_page_extracted", page=pg + 1, found=len(opps), total=len(all_opps))

            if pg < MAX_PAGES - 1:
                has_next = await self._go_next_page(page)
                if not has_next:
                    break
                await page.wait_for_timeout(3000)

        return all_opps

    async def _extract_page_results(self, page: Page) -> list[RawOpportunity]:
        # Wait for result items to appear
        try:
            await page.wait_for_selector("a.result", timeout=15000)
        except Exception:
            logger.warning("j360_no_results_visible")
            return []

        raw_items = await page.evaluate("""() => {
            const results = document.querySelectorAll('a.result');
            return Array.from(results).slice(0, 30).map(el => {
                const titleEl = el.querySelector('div.title');
                const typeEl = el.querySelector('span.type');
                const descEl = el.querySelector('div.description');
                const countryEl = el.querySelector('span.country > span');
                const flagEl = el.querySelector('span.country > img.icon');
                const amountEl = el.querySelector('div.amounts span.detail-extra-value');
                const dateEl = el.querySelector('div[ng-show="result.extraction_date"] span.detail-extra-value');
                const deadlineEl = el.querySelector('div.pull-right');

                return {
                    title: titleEl ? titleEl.innerText.trim() : '',
                    href: el.getAttribute('href') || '',
                    type: typeEl ? typeEl.innerText.trim() : '',
                    description: descEl ? descEl.innerText.trim() : '',
                    country: countryEl ? countryEl.innerText.trim() : '',
                    country_code: flagEl ? flagEl.getAttribute('code') : '',
                    amount: amountEl ? amountEl.innerText.trim() : '',
                    published_date: dateEl ? dateEl.innerText.trim() : '',
                    deadline: deadlineEl ? deadlineEl.innerText.trim() : '',
                };
            });
        }""")

        opportunities = []

        if raw_items:
            for item in raw_items:
                opp = self._parse_result(item)
                if opp and self._is_francophone_country(opp.country):
                    opportunities.append(opp)
        else:
            # LLM fallback: CSS selectors returned nothing but page has content
            page_text = await page.evaluate("() => document.body.innerText.substring(0, 6000)")
            if page_text and len(page_text) > 500:
                logger.warning("j360_css_extraction_empty")
                extractor = LLMExtractor()
                llm_opps = await extractor.extract_opportunities(
                    page_text, source_id="j360", source_url=J360_URL,
                )
                for opp in llm_opps:
                    if self._is_francophone_country(opp.country):
                        opportunities.append(opp)
                if llm_opps:
                    logger.info("j360_llm_fallback_success", count=len(llm_opps))

        return opportunities

    @staticmethod
    def _is_francophone_country(country: str | None) -> bool:
        # Keep results with unknown country — let the Screening Agent handle them later
        if not country:
            return True
        return country.strip().lower() in FRANCOPHONE_COUNTRIES

    def _parse_result(self, item: dict) -> RawOpportunity | None:
        title = item.get("title", "").strip()
        if not title or len(title) < 10:
            return None

        href = item.get("href", "")
        external_id = None
        url = None
        if href:
            # href format: #/my-monitoring/announce/57805146
            match = re.search(r"/announce/(\d+)", href)
            if match:
                external_id = match.group(1)
            url = f"{J360_URL}{href.lstrip('/')}" if href.startswith("#") else href

        notice_type = item.get("type", "").strip()
        notice_type = self._map_notice_type(notice_type)

        country = item.get("country", "").strip() or None

        # Parse amount
        amount = None
        currency = None
        amount_str = item.get("amount", "").strip()
        if amount_str:
            amount, currency = self._parse_amount(amount_str)

        return RawOpportunity(
            source_id="j360",
            external_id=external_id,
            title=title[:500],
            description=item.get("description", title)[:1000],
            url=url,
            country=country,
            published_date=self._parse_date(item.get("published_date")),
            deadline=self._parse_deadline_text(item.get("deadline")),
            buyer=None,  # buyer only visible to Expert+ subscribers
            notice_type=notice_type,
            value_amount=amount,
            value_currency=currency,
            language=self._detect_language(title),
            raw_json=json.dumps(item, default=str),
        )

    def _map_notice_type(self, raw_type: str) -> str:
        mapping = {
            "marche": "Marché",
            "resultat de marche": "Résultat de marché",
            "marche archive": "Marché archivé",
            "avis de pre-information": "Pré-information",
        }
        lower = raw_type.lower()
        for key, value in mapping.items():
            if key in lower:
                return value
        return raw_type[:50] if raw_type else "Marché"

    def _parse_amount(self, amount_str: str) -> tuple[float | None, str | None]:
        clean = amount_str.replace("\xa0", " ").replace(",", ".").strip()
        # Try to find a numeric value and currency
        match = re.search(r"([\d\s]+(?:\.\d+)?)\s*([A-Z]{3,}|€|\$)?", clean)
        if match:
            try:
                num = float(match.group(1).replace(" ", ""))
                curr = match.group(2) if match.group(2) else None
                return num, curr
            except ValueError:
                pass
        return None, None

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str:
            return None
        clean = date_str.strip()
        # J360 date format: "28 nov. 2026" or "28 novembre 2026"
        fr_months = {
            "janv": "01", "févr": "02", "mars": "03", "avr": "04",
            "mai": "05", "juin": "06", "juil": "07", "août": "08",
            "sept": "09", "oct": "10", "nov": "11", "déc": "12",
            "janvier": "01", "février": "02", "avril": "04",
            "juillet": "07", "septembre": "09", "octobre": "10",
            "novembre": "11", "décembre": "12",
        }
        clean_lower = clean.lower().replace(".", "").strip()
        for month_name, month_num in fr_months.items():
            if month_name in clean_lower:
                match = re.search(r"(\d{1,2})\s+" + re.escape(month_name) + r"\s+(\d{4})", clean_lower)
                if match:
                    try:
                        return datetime(
                            int(match.group(2)),
                            int(month_num),
                            int(match.group(1)),
                        )
                    except ValueError:
                        pass
                break

        for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]:
            try:
                return datetime.strptime(clean[:10], fmt)
            except (ValueError, TypeError):
                continue
        return None

    def _parse_deadline_text(self, text: str | None) -> datetime | None:
        if not text or "il y a" in text.lower():
            # "Cloture il y a X jours" means deadline already passed — still parse if possible
            pass
        return self._parse_date(text)

    def _detect_language(self, text: str) -> str:
        fr_markers = ["appel", "offre", "marché", "fourniture", "recrutement",
                       "consultation", "travaux", "avis", "marche"]
        if any(m in text.lower() for m in fr_markers):
            return "FR"
        return "EN"

    async def _go_next_page(self, page: Page) -> bool:
        try:
            # Ensure cookie banner is hidden before clicking pagination
            await page.evaluate("""() => {
                const banner = document.getElementById("CookielawBanner");
                if (banner) banner.style.display = "none";
            }""")

            # Find the ">" (next) button in uib-pagination that is NOT disabled
            has_next = await page.evaluate("""() => {
                const items = document.querySelectorAll('ul.pagination li');
                for (let i = items.length - 1; i >= 0; i--) {
                    const li = items[i];
                    const a = li.querySelector('a');
                    if (a && a.textContent.trim() === '>' && !li.classList.contains('disabled')) {
                        return true;
                    }
                }
                return false;
            }""")

            if not has_next:
                return False

            # Click via JS to avoid overlay issues
            clicked = await page.evaluate("""() => {
                const items = document.querySelectorAll('ul.pagination li');
                for (let i = items.length - 1; i >= 0; i--) {
                    const li = items[i];
                    const a = li.querySelector('a');
                    if (a && a.textContent.trim() === '>' && !li.classList.contains('disabled')) {
                        a.click();
                        return true;
                    }
                }
                return false;
            }""")

            if clicked:
                await page.wait_for_timeout(3000)
            return clicked
        except Exception as exc:
            logger.warning("j360_next_page_failed", error=str(exc))
            return False
