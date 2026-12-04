"""
GEP Smart procurement platform collector (EBRD portal).

Source type: BROWSER (Tier 3 — login-required Angular SPA via OAuth2/OIDC)
Target: eu.smart.gep.com (login at idplogin.gep.com)

Navigation flow:
  1. Go to eu.smart.gep.com/Sourcing/Rfx (OAuth redirect to login)
  2. Two-step login: #userId → "mot de passe" → #password → "Se connecter"
  3. Click #homeId (IKBEL'S WORKSPACE)
  4. Click #viewNavMenuItem (MANAGE green button)
  5. Click #button_showAllrfx (SHOW ALL)
  6. Filter: open filter → EVENT STATUS → check All → uncheck "Response closed" → APPLY
  7. Click SHOW MORE until all items loaded
  8. Parse card text for structured data
"""

import json
import re
from datetime import datetime

import structlog
from playwright.async_api import Page, async_playwright

from collector.base import BaseCollector
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

GEP_ENTRY_URL = (
    "https://eu.smart.gep.com/Sourcing/Rfx"
    "?oloc=219"
    "&dd=ZGM9MTAwOTk4JmJwYz03MDAyMTg2OQ2"
    "&c=NzAwMjE4Njk1"
)


class GEPCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="gep", source_name="GEP Smart Procurement")
        self.username = settings.gep_username
        self.password = settings.gep_password

    async def _collect(self) -> list[RawOpportunity]:
        if not self.username or not self.password:
            raise RuntimeError("GEP credentials not configured (GEP_USERNAME / GEP_PASSWORD)")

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
                await self._navigate_to_listing(page)
                await self._apply_status_filter(page)
                await self._load_all_items(page)
                all_opportunities = await self._extract_items(page)
            except Exception as exc:
                logger.error("gep_error", error=str(exc))
                if not all_opportunities:
                    raise
            finally:
                await browser.close()

        logger.info("gep_collected", total=len(all_opportunities))
        return all_opportunities

    async def _login(self, page: Page) -> None:
        logger.info("gep_login_start")
        await page.goto(GEP_ENTRY_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(6000)

        await page.wait_for_selector("#userId", timeout=10000)
        await page.fill("#userId", self.username)
        await page.wait_for_timeout(1000)

        pwd_btn = await page.query_selector('button:has-text("mot de passe")')
        if not pwd_btn:
            pwd_btn = await page.query_selector('button:has-text("password")')
        if not pwd_btn:
            raise RuntimeError("GEP login: cannot find 'password login' button")
        await pwd_btn.click()
        await page.wait_for_timeout(3000)

        await page.wait_for_selector("#password", timeout=10000)
        await page.fill("#password", self.password)
        await page.wait_for_timeout(500)

        submit_btn = await page.query_selector('button:has-text("Se connecter")')
        if not submit_btn:
            submit_btn = await page.query_selector('button:has-text("Sign in")')
        if submit_btn:
            await submit_btn.click()
        else:
            await page.press("#password", "Enter")

        for _ in range(25):
            await page.wait_for_timeout(2000)
            url = page.url
            if "idplogin.gep.com" not in url and "smart-auth.gep.com" not in url:
                logger.info("gep_login_success", url=url[:100])
                return

        error_el = await page.query_selector(".invalidCredentials, .invalid-feedback")
        if error_el:
            error_text = await error_el.inner_text()
            raise RuntimeError(f"GEP login failed: {error_text.strip()[:200]}")

        raise RuntimeError("GEP login failed — timed out waiting for redirect")

    async def _navigate_to_listing(self, page: Page) -> None:
        await page.wait_for_timeout(10000)

        logger.info("gep_nav_workspace")
        await page.click("#homeId")
        await page.wait_for_timeout(10000)

        logger.info("gep_nav_manage")
        await page.click("#viewNavMenuItem")
        await page.wait_for_timeout(8000)

        logger.info("gep_nav_show_all")
        await page.click("#button_showAllrfx")
        await page.wait_for_timeout(10000)

        logger.info("gep_on_listing", url=page.url[:100])

    async def _apply_status_filter(self, page: Page) -> None:
        """Open filter panel, exclude 'Response closed' events."""
        logger.info("gep_applying_filter")

        # Open filter panel
        await page.click("#rightContentToggle")
        await page.wait_for_timeout(2000)

        # Click EVENT STATUS tab
        await page.evaluate("""() => {
            const els = document.querySelectorAll('*');
            for (const el of els) {
                if ((el.innerText || '').trim() === 'EVENT STATUS') { el.click(); return; }
            }
        }""")
        await page.wait_for_timeout(2000)

        # Check All (via label — checkbox is covered by label overlay)
        await page.click('label[for="checkbox-2"]')
        await page.wait_for_timeout(1000)

        # Uncheck "Response closed" (checkbox-6)
        await page.click('label[for="checkbox-6"]')
        await page.wait_for_timeout(1000)

        # Click APPLY
        await page.evaluate("""() => {
            const els = document.querySelectorAll('a, button, span');
            for (const el of els) {
                if ((el.innerText || '').trim() === 'APPLY') { el.click(); return; }
            }
        }""")
        await page.wait_for_timeout(8000)

        logger.info("gep_filter_applied")

    async def _load_all_items(self, page: Page) -> None:
        """Click SHOW MORE repeatedly until all items are loaded."""
        prev_count = await page.evaluate(
            "() => (document.body.innerText.match(/Event Number/g) || []).length"
        )
        stale = 0
        for round_num in range(30):
            show_more_clicked = await page.evaluate("""() => {
                const els = document.querySelectorAll('a, span, div');
                for (const el of els) {
                    const t = (el.innerText || '').trim();
                    if (t === 'SHOW MORE' && el.offsetParent !== null) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }""")
            if not show_more_clicked:
                break
            await page.wait_for_timeout(4000)
            count = await page.evaluate(
                "() => (document.body.innerText.match(/Event Number/g) || []).length"
            )
            if count <= prev_count:
                stale += 1
                if stale >= 2:
                    break
            else:
                stale = 0
                logger.debug("gep_show_more", round=round_num + 1, items=count)
            prev_count = count

        logger.info("gep_items_loaded", total=prev_count)

    async def _extract_items(self, page: Page) -> list[RawOpportunity]:
        items = await page.evaluate(r"""() => {
            const text = document.body.innerText;
            const lines = text.split('\n').map(l => l.trim()).filter(l => l);
            const items = [];
            let current = null;

            for (const line of lines) {
                if (/^PR \d/.test(line)) {
                    if (current && current.title) items.push(current);
                    current = { title: line, status: '', details: '' };
                } else if (current && !current.status &&
                           /^(CLOSED|RESPONSE|AWARDING|AWARDED|GUIDELINES|PENDING|CANCELLED|DRAFT|WITHDRAWN|ON HOLD|COMPLETED)/.test(line)) {
                    current.status = line;
                } else if (current && line.startsWith('Event Number')) {
                    current.details = line;
                }
            }
            if (current && current.title) items.push(current);

            return items.map(item => {
                const d = item.details;
                const get = (key) => (d.match(new RegExp(key + '\\s*:\\s*([^|]+)')) || [])[1]?.trim() || '';
                return {
                    title: item.title,
                    status: item.status,
                    eventNum: get('Event Number'),
                    eventCode: get('Event Code'),
                    eventType: get('Event Type'),
                    eventStatus: get('Event Status'),
                    docNum: get('Document Number'),
                    invitedOn: get('Invited On'),
                };
            });
        }""")

        logger.info("gep_extracted_raw", count=len(items))

        opportunities = []
        for item in items:
            opp = self._parse_item(item)
            if opp:
                opportunities.append(opp)
        return opportunities

    def _parse_item(self, item: dict) -> RawOpportunity | None:
        title = item.get("title", "").strip()
        if not title or len(title) < 10:
            return None

        event_code = item.get("eventCode", "").strip()
        event_num = item.get("eventNum", "").strip()
        external_id = event_code or event_num or None

        url = None
        if event_code:
            url = (
                f"https://eu.smart.gep.com/Sourcing/Rfx"
                f"?oloc=219"
                f"&dd=ZGM9MTAwOTk4JmJwYz03MDAyMTg2OQ2"
                f"&c=NzAwMjE4Njk1"
            )

        event_status = item.get("eventStatus", "").strip()
        event_type = item.get("eventType", "").strip()
        status_badge = item.get("status", "").strip()
        country = self._extract_country(title)
        invited_on = self._parse_date(item.get("invitedOn", ""))
        notice_type = event_type or self._infer_notice_type(title)

        description = f"{title} | Status: {status_badge or event_status}"
        if event_num:
            description += f" | Event: {event_num}"

        return RawOpportunity(
            source_id="gep",
            external_id=external_id,
            title=title[:500],
            description=description[:1000],
            url=url,
            country=country,
            published_date=invited_on,
            deadline=None,
            buyer="EBRD",
            notice_type=notice_type,
            language=self._detect_language(title),
            raw_json=json.dumps(item, default=str),
        )

    def _extract_country(self, title: str) -> str | None:
        m = re.match(r"PR\s+\d+\s*[-–]\s*([A-Za-z\s]+?)(?:\s*[-–:]\s)", title)
        if m:
            candidate = m.group(1).strip()
            if len(candidate) < 30:
                return candidate
        m = re.match(
            r"PR\s+\d+\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*?)(?:\s*[-–:_]|\s+\w{4,})",
            title,
        )
        if m:
            candidate = m.group(1).strip()
            if len(candidate) < 30:
                return candidate
        return None

    def _infer_notice_type(self, title: str) -> str | None:
        lower = title.lower()
        type_map = {
            "rfp": "RFP",
            "rfq": "RFQ",
            "rfi": "RFI",
            "eoi": "EOI",
            "tender": "Tender",
            "bid": "Bid",
            "consultancy": "Consultancy",
            "technical assistance": "Technical Assistance",
            "feasibility": "Feasibility Study",
        }
        for keyword, label in type_map.items():
            if keyword in lower:
                return label
        return "RFP"

    def _detect_language(self, text: str) -> str:
        fr_markers = [
            "appel", "offre", "marché", "fourniture", "recrutement",
            "consultation", "travaux", "avis", "marche", "prestation",
        ]
        if any(m in text.lower() for m in fr_markers):
            return "FR"
        return "EN"

    def _parse_date(self, date_str: str | None) -> datetime | None:
        if not date_str or not date_str.strip():
            return None
        clean = date_str.strip()
        for fmt in [
            "%B %d, %Y %I:%M %p",
            "%B %d, %Y",
            "%b %d, %Y %I:%M %p",
            "%b %d, %Y",
            "%m/%d/%Y %I:%M %p",
            "%m/%d/%Y",
            "%d/%m/%Y",
            "%Y-%m-%d",
        ]:
            try:
                return datetime.strptime(clean[:30].strip(), fmt)
            except (ValueError, TypeError):
                continue
        return None
