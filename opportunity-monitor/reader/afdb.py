"""
AfDB detail page reader.

AfDB document pages may contain:
  - Inline description text
  - Downloadable PDF/DOC attachments (the full TOR)
  - Links to external procurement portals

URL pattern: https://www.afdb.org/en/documents/{slug}-{doc_id}
"""

import re

import structlog
from playwright.async_api import Page

from core.models import Opportunity
from reader.base import BaseReader, DocumentLink, PageReadResult

logger = structlog.get_logger()


class AfDBReader(BaseReader):
    def __init__(self):
        super().__init__(source_id="afdb")

    async def _read_detail_page(self, page: Page, opp: Opportunity) -> PageReadResult:
        await page.goto(opp.url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(6000)

        page_text = await page.evaluate("""() => {
            // AfDB pages often have content in article or main section
            const article = document.querySelector('article, .field--name-body, .node__content');
            if (article) return article.innerText.trim();

            const main = document.querySelector('main, #main-content, .main-content');
            if (main) return main.innerText.trim();

            const body = document.body.innerText || '';
            return body.substring(Math.min(1000, body.length)).trim();
        }""")

        doc_links = await self._find_document_links(page)

        return PageReadResult(page_text=page_text, document_links=doc_links)

    async def _find_document_links(self, page: Page) -> list[DocumentLink]:
        raw_links = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('a[href]'))
                .filter(a => {
                    const h = (a.href || '').toLowerCase();
                    return h.match(/\\.(pdf|docx?)$/i)
                        || h.includes('/fileapi/')
                        || h.includes('download');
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
