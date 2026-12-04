"""
UNDP detail page reader.

UNDP procurement notice pages contain the full TOR inline.
No downloadable documents — content is embedded in the page.
Some notices redirect to the UNDP Quantum supplier portal.

URL pattern: https://procurement-notices.undp.org/view_negotiation.cfm?nego_id={id}
"""

import structlog
from playwright.async_api import Page

from core.models import Opportunity
from reader.base import BaseReader, PageReadResult

logger = structlog.get_logger()


class UNDPReader(BaseReader):
    def __init__(self):
        super().__init__(source_id="undp")

    async def _read_detail_page(self, page: Page, opp: Opportunity) -> PageReadResult:
        await page.goto(opp.url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(6000)

        page_text = await page.evaluate("""() => {
            const body = document.body.innerText || '';
            // Try to find the main content area after the header
            const introIdx = body.indexOf('Introduction');
            if (introIdx > -1) {
                return body.substring(introIdx).trim();
            }
            // Fallback: get from the reference number section
            const refIdx = body.indexOf('REFERENCE NUMBER');
            if (refIdx > -1) {
                return body.substring(refIdx).trim();
            }
            // Last fallback: skip navigation (first 500 chars are usually nav)
            return body.substring(Math.min(500, body.length)).trim();
        }""")

        return PageReadResult(page_text=page_text, document_links=[])
