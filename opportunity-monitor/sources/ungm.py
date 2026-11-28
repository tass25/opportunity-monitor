"""
UNGM (UN Global Marketplace) browser-agent collector.

Source type: BROWSER (Tier 3 — JS-heavy single-page app, requires Playwright + LLM reasoning)
This is the "click and think" autonomous agent that demonstrates
intelligent navigation of a dynamic website.

The page loads tender listings via AJAX after initial render.
The agent waits for content, then reasons about what to do.
"""

import json
import re
from datetime import datetime

import structlog
from openai import AsyncOpenAI
from playwright.async_api import Page, async_playwright

from collector.base import BaseCollector
from config.settings import settings
from core.schemas import RawOpportunity

logger = structlog.get_logger()

UNGM_URL = "https://www.ungm.org/Public/Notice"

SYSTEM_PROMPT = """\
You are a browser navigation agent extracting procurement/tender notices from UNGM.

You receive a snapshot of the current page: the main content area text and interactive elements.
Respond with ONE action as JSON.

Actions:
- {"action": "click", "selector": "<css>", "reason": "why"}
- {"action": "type", "selector": "<css>", "text": "<text>", "reason": "why"}
- {"action": "scroll", "direction": "down", "reason": "why"}
- {"action": "wait", "seconds": 3, "reason": "why"}
- {"action": "extract", "reason": "I can see tender/notice listings, ready to extract"}
- {"action": "next_page", "reason": "extract next page of results"}
- {"action": "done", "reason": "no more data or pages to collect"}

Rules:
- If you see tender titles, deadlines, organizations listed — use "extract" immediately.
- After extraction, use "next_page" if pagination exists, otherwise "done".
- Do NOT keep scrolling if you already see tenders — extract them.
- Never fill login forms or submit credentials.
- If CAPTCHA or access denied, use "done" immediately.
- Maximum efficiency: extract as soon as you see data.
"""

EXTRACT_PROMPT = """\
Extract all tender/procurement notices visible in this page content.
Return a JSON array. Each item must have:
- title: tender title (string, required)
- external_id: reference number if visible (string or null)
- url: full URL to the notice if available (string or null)
- country: beneficiary country (string or null)
- deadline: deadline date as "YYYY-MM-DD" if parseable (string or null)
- buyer: organization name like WHO, UNDP, ILO etc (string or null)
- notice_type: type like "RFQ", "RFP", "ITB", "EOI" etc (string or null)

Page content:
{content}

Return ONLY a valid JSON array. No markdown fences, no explanation.
"""


class UNGMBrowserCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="ungm", source_name="UN Global Marketplace")
        self.max_steps = settings.browser_max_steps
        self.llm = AsyncOpenAI(
            api_key=settings.groq_api_key,
            base_url="https://api.groq.com/openai/v1",
        )
        self.model = settings.llm_model

    async def _collect(self) -> list[RawOpportunity]:
        all_opportunities: list[RawOpportunity] = []

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=settings.browser_headless)
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            )
            page = await context.new_page()

            try:
                logger.info("ungm_navigating", url=UNGM_URL)
                await page.goto(UNGM_URL, wait_until="networkidle", timeout=30000)
                await page.wait_for_timeout(5000)

                # Anti-loop flag: prevents the LLM from re-extracting the same page
                extracted_this_page = False

                # Agent loop: snapshot → ask LLM → execute action → repeat
                for step in range(self.max_steps):
                    snapshot = await self._get_page_snapshot(page)
                    logger.debug("ungm_step", step=step, snapshot_len=len(snapshot))

                    if extracted_this_page:
                        # Already extracted this page — tell LLM to move on
                        snapshot += "\n\n** NOTE: Data on this page was already extracted. Look for pagination/next page, or say done. **"

                    action = await self._ask_llm_for_action(snapshot, step)
                    logger.info(
                        "ungm_action",
                        step=step,
                        action=action.get("action"),
                        reason=action.get("reason", "")[:100],
                    )

                    if action["action"] == "done":
                        break

                    if action["action"] == "extract":
                        if extracted_this_page:
                            logger.info("ungm_skip_duplicate_extract")
                            has_next = await self._go_next_page(page)
                            if not has_next:
                                break
                            await page.wait_for_timeout(3000)
                            extracted_this_page = False
                            continue

                        opps = await self._extract_opportunities(page)
                        all_opportunities.extend(opps)
                        extracted_this_page = True
                        logger.info("ungm_extracted", count=len(opps), total=len(all_opportunities))
                        continue

                    if action["action"] == "next_page":
                        has_next = await self._go_next_page(page)
                        if not has_next:
                            break
                        await page.wait_for_timeout(3000)
                        extracted_this_page = False
                        continue

                    await self._execute_action(page, action)
                    await page.wait_for_timeout(2000)

            except Exception as exc:
                logger.error("ungm_browser_error", error=str(exc))
                if not all_opportunities:
                    raise
            finally:
                await browser.close()

        logger.info("ungm_collected", total=len(all_opportunities))
        return all_opportunities

    async def _get_page_snapshot(self, page: Page) -> str:
        """Extract the main content area — notices, search forms, pagination."""
        snapshot = await page.evaluate("""() => {
            const result = { url: window.location.href, title: document.title, mainText: '', notices: [], elements: [] };

            // Get main content area (skip navigation)
            const main = document.querySelector('#main-center') || document.querySelector('main') || document.body;
            if (main) {
                result.mainText = main.innerText.substring(0, 5000);
            }

            // Extract structured notice data from result rows
            const resultRows = document.querySelectorAll('.resultRow, [class*="resultRow"]');
            for (let i = 0; i < Math.min(resultRows.length, 20); i++) {
                const row = resultRows[i];
                const titleEl = row.querySelector('.resultTitle, [class*="resultTitle"]');
                const deadlineEl = row.querySelector('.deadline, [class*="deadline"]');
                const link = row.querySelector('a[href*="/Notice/"]');
                result.notices.push({
                    title: titleEl ? titleEl.innerText.trim().substring(0, 200) : '',
                    deadline: deadlineEl ? deadlineEl.innerText.trim().substring(0, 100) : '',
                    url: link ? link.href : '',
                });
            }

            // Get interactive elements in main area only
            const interactives = main.querySelectorAll('a[href], button, input:not([type="hidden"]), select');
            for (let i = 0; i < Math.min(interactives.length, 30); i++) {
                const el = interactives[i];
                const rect = el.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0) continue;
                result.elements.push({
                    tag: el.tagName.toLowerCase(),
                    type: el.type || '',
                    text: (el.textContent || '').trim().substring(0, 80),
                    id: el.id || '',
                    cls: el.className ? String(el.className).substring(0, 80) : '',
                    href: el.href || '',
                    placeholder: el.placeholder || '',
                });
            }

            // Check for pagination
            const pagers = document.querySelectorAll('.pagination a, .pager a, [class*="paging"] a, a[class*="page"]');
            result.pagination = Array.from(pagers).slice(0, 5).map(a => ({text: a.textContent.trim(), href: a.href}));

            return result;
        }""")

        lines = [
            f"URL: {snapshot['url']}",
            f"Page: {snapshot['title']}",
        ]

        if snapshot.get("notices") and len(snapshot["notices"]) > 0:
            lines.append(f"\n=== TENDER NOTICES FOUND ({len(snapshot['notices'])}) ===")
            for i, n in enumerate(snapshot["notices"]):
                lines.append(f"  [{i}] {n.get('title', 'N/A')}")
                if n.get("deadline"):
                    lines.append(f"      Deadline: {n['deadline']}")
                if n.get("url"):
                    lines.append(f"      URL: {n['url']}")

        lines.append(f"\n=== MAIN PAGE TEXT (truncated) ===\n{snapshot['mainText'][:3000]}")

        if snapshot.get("elements"):
            lines.append("\n=== INTERACTIVE ELEMENTS ===")
            for i, el in enumerate(snapshot["elements"]):
                sel = f"#{el['id']}" if el["id"] else el["tag"]
                desc = el["text"][:50] or el["placeholder"] or "(empty)"
                lines.append(f"  [{i}] <{el['tag']}> {desc} → {sel}")

        if snapshot.get("pagination"):
            lines.append("\n=== PAGINATION ===")
            for p in snapshot["pagination"]:
                lines.append(f"  {p['text']} → {p['href']}")

        return "\n".join(lines)

    async def _ask_llm_for_action(self, snapshot: str, step: int) -> dict:
        try:
            response = await self.llm.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"Step {step + 1}/{self.max_steps}.\n\n{snapshot}\n\n"
                            "What single action should I take? Respond with JSON only."
                        ),
                    },
                ],
                temperature=settings.llm_temperature,
                max_tokens=200,
            )

            content = response.choices[0].message.content.strip()
            json_match = re.search(r"\{[^{}]*\}", content)
            if json_match:
                return json.loads(json_match.group())

            logger.warning("ungm_llm_no_json", content=content[:200])
            return {"action": "extract", "reason": "Fallback: could not parse LLM, trying extract"}

        except Exception as exc:
            logger.error("ungm_llm_error", error=str(exc))
            return {"action": "done", "reason": f"LLM error: {exc}"}

    async def _execute_action(self, page: Page, action: dict) -> None:
        act = action["action"]
        selector = action.get("selector", "")

        try:
            if act == "click" and selector:
                await page.click(selector, timeout=5000)
            elif act == "type" and selector:
                await page.fill(selector, action.get("text", ""), timeout=5000)
            elif act == "scroll":
                delta = 500 if action.get("direction", "down") == "down" else -500
                await page.mouse.wheel(0, delta)
            elif act == "wait":
                seconds = min(action.get("seconds", 2), 5)
                await page.wait_for_timeout(int(seconds * 1000))
        except Exception as exc:
            logger.warning("ungm_action_failed", action=act, selector=selector, error=str(exc))

    async def _go_next_page(self, page: Page) -> bool:
        """Try to navigate to the next page of results."""
        try:
            next_btn = await page.query_selector(
                'a:has-text("Next"), a:has-text("»"), '
                '[class*="next"], .pagination .next a'
            )
            if next_btn:
                await next_btn.click()
                return True
        except Exception as exc:
            logger.warning("ungm_next_page_failed", error=str(exc))
        return False

    async def _extract_opportunities(self, page: Page) -> list[RawOpportunity]:
        """Extract structured data — first try DOM scraping, then LLM as fallback."""
        # Try direct DOM extraction first (faster, no LLM cost)
        dom_results = await self._extract_from_dom(page)
        if dom_results:
            return dom_results

        # Fallback: use LLM to parse page text
        return await self._extract_with_llm(page)

    async def _extract_from_dom(self, page: Page) -> list[RawOpportunity]:
        """Direct DOM extraction using known UNGM selectors."""
        raw_items = await page.evaluate("""() => {
            const rows = document.querySelectorAll('.resultRow, [class*="resultRow"]');
            if (rows.length === 0) return [];

            return Array.from(rows).slice(0, 50).map(row => {
                const titleEl = row.querySelector('.resultTitle a, [class*="resultTitle"] a');
                const deadlineEl = row.querySelector('.deadline, [class*="deadline"]');
                const orgEl = row.querySelector('[class*="Organization"], [class*="organization"]');
                const typeEl = row.querySelector('[class*="Type"], [class*="type"]');
                const refEl = row.querySelector('[class*="Reference"], [class*="reference"]');
                const countryEl = row.querySelector('[class*="country"], [class*="Country"]');

                const allCells = row.querySelectorAll('.tableCell, [class*="tableCell"]');
                const cellTexts = Array.from(allCells).map(c => c.innerText.trim());

                return {
                    title: titleEl ? titleEl.innerText.trim() : (cellTexts[0] || ''),
                    url: titleEl ? titleEl.href : '',
                    deadline: deadlineEl ? deadlineEl.innerText.trim() : '',
                    org: orgEl ? orgEl.innerText.trim() : '',
                    type: typeEl ? typeEl.innerText.trim() : '',
                    ref: refEl ? refEl.innerText.trim() : '',
                    country: countryEl ? countryEl.innerText.trim() : '',
                    cells: cellTexts,
                };
            });
        }""")

        if not raw_items:
            return []

        opportunities = []
        for item in raw_items:
            title = item.get("title", "").strip()
            if not title or len(title) < 10:
                continue

            deadline = self._parse_deadline(item.get("deadline"))
            url = item.get("url", "")
            notice_id = None
            if url and "/Notice/" in url:
                notice_id = url.split("/Notice/")[-1].split("?")[0]

            opp = RawOpportunity(
                source_id="ungm",
                external_id=notice_id or item.get("ref"),
                title=title[:500],
                description=title,
                url=url if url.startswith("http") else None,
                country=item.get("country") or None,
                deadline=deadline,
                buyer=item.get("org") or self._extract_org_from_cells(item.get("cells", [])),
                notice_type=item.get("type") or None,
                raw_json=json.dumps(item, default=str),
            )
            opportunities.append(opp)

        return opportunities

    def _extract_org_from_cells(self, cells: list) -> str | None:
        un_orgs = ["WHO", "UNDP", "UNICEF", "WFP", "UNHCR", "ILO", "FAO", "UNESCO",
                    "UNOPS", "UNFPA", "IAEA", "IOM", "UNIDO", "WIPO", "IMO", "ICAO",
                    "ITU", "WMO", "IFAD", "PAHO"]
        for cell in cells:
            cell_stripped = cell.strip()
            if cell_stripped in un_orgs:
                return cell_stripped
        return None

    async def _extract_with_llm(self, page: Page) -> list[RawOpportunity]:
        """LLM-based extraction as fallback."""
        content = await page.evaluate("""() => {
            const main = document.querySelector('#main-center') || document.body;
            return main ? main.innerText.substring(0, 6000) : '';
        }""")

        if not content.strip():
            return []

        try:
            response = await self.llm.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": EXTRACT_PROMPT.format(content=content[:5000])}],
                temperature=0.0,
                max_tokens=4000,
            )

            raw = response.choices[0].message.content.strip()
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)

            items = json.loads(raw)
            if not isinstance(items, list):
                items = [items]

            opportunities = []
            for item in items:
                if not item.get("title"):
                    continue
                opp = RawOpportunity(
                    source_id="ungm",
                    external_id=item.get("external_id"),
                    title=item["title"][:500],
                    description=item.get("title"),
                    url=item.get("url"),
                    country=item.get("country"),
                    deadline=self._parse_deadline(item.get("deadline")),
                    buyer=item.get("buyer"),
                    notice_type=item.get("notice_type"),
                    raw_json=json.dumps(item, default=str),
                )
                opportunities.append(opp)
            return opportunities

        except Exception as exc:
            logger.error("ungm_llm_extract_error", error=str(exc))
            return []

    def _parse_deadline(self, deadline_str: str | None) -> datetime | None:
        if not deadline_str:
            return None
        # UNGM format: "27-Nov-2026 00:00 (GMT 0.00) Expires within 24 hours"
        clean = re.sub(r"\s*\(.*?\)", "", str(deadline_str)).strip()
        clean = re.sub(r"\s*Expires.*$", "", clean).strip()

        for fmt in ["%d-%b-%Y %H:%M", "%d-%b-%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y"]:
            try:
                return datetime.strptime(clean[:20], fmt)
            except (ValueError, TypeError):
                continue
        return None
