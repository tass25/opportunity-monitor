"""
World Bank detail page reader.

The World Bank procurement detail pages are JS-rendered Angular apps.
Content is inline (no downloadable PDFs) — the full TOR/notice text
is embedded in the page under the "Details" section.

URL pattern: https://projects.worldbank.org/en/projects-operations/procurement-detail/{notice_id}
"""

import re

import structlog
from playwright.async_api import Page

from core.models import Opportunity
from reader.base import BaseReader, DocumentLink, PageReadResult

logger = structlog.get_logger()


class WorldBankReader(BaseReader):
    def __init__(self):
        super().__init__(source_id="worldbank")

    async def _read_detail_page(self, page: Page, opp: Opportunity) -> PageReadResult:
        await page.goto(opp.url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(8000)

        page_text = await page.evaluate("""() => {
            const body = document.body.innerText || '';
            const detailsIdx = body.indexOf('Details');
            if (detailsIdx > -1) {
                // Get from "Details" to the footer area
                const footerIdx = body.indexOf('IBRD', detailsIdx);
                if (footerIdx > detailsIdx + 100) {
                    return body.substring(detailsIdx, footerIdx).trim();
                }
                return body.substring(detailsIdx).trim();
            }
            // Fallback: get the NOTICE AT-A-GLANCE section and everything after
            const noticeIdx = body.indexOf('NOTICE AT-A-GLANCE');
            if (noticeIdx > -1) {
                return body.substring(noticeIdx).trim();
            }
            return body.trim();
        }""")

        doc_links = await self._find_document_links(page)

        return PageReadResult(page_text=page_text, document_links=doc_links)

    async def _find_document_links(self, page: Page) -> list[DocumentLink]:
        """Find any downloadable document links on the page."""
        raw_links = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('a[href]'))
                .filter(a => {
                    const h = (a.href || '').toLowerCase();
                    return h.match(/\\.(pdf|docx?|xlsx?)$/i)
                        || h.includes('download')
                        || h.includes('attachment');
                })
                .map(a => ({
                    text: (a.innerText || '').trim().substring(0, 200),
                    href: a.href,
                }));
        }""")

        links = []
        for item in raw_links:
            href = item["href"]
            name = item["text"] or href.split("/")[-1][:80]
            ext = "pdf"
            if re.search(r"\.docx?$", href, re.I):
                ext = "docx"
            links.append(DocumentLink(url=href, filename=name, doc_type=ext))

        return links
