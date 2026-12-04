"""
Base reader — visits opportunity detail pages, extracts documents, builds context.

Each source subclasses BaseReader and implements:
  - _read_detail_page(page, opp) → extract page text + find document links
  - _needs_login() → whether this source requires authentication
  - _login(page) → perform login if needed

The base handles: browser lifecycle, document download/parsing, LLM summary, DB storage.
"""

from __future__ import annotations

import io
import time
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone

import structlog
from playwright.async_api import Page, async_playwright

from config.settings import settings
from core.database import SessionLocal
from core.models import Opportunity, OpportunityDocument

logger = structlog.get_logger()

MAX_PDF_PAGES = 80
MAX_TEXT_LENGTH = 50_000


@dataclass
class DocumentLink:
    url: str
    filename: str
    doc_type: str = "pdf"  # pdf, docx, other


@dataclass
class PageReadResult:
    page_text: str = ""
    document_links: list[DocumentLink] = field(default_factory=list)


class BaseReader:
    """Abstract base for source-specific detail page readers."""

    def __init__(self, source_id: str):
        self.source_id = source_id

    def _needs_login(self) -> bool:
        return False

    async def _login(self, page: Page) -> None:
        pass

    @abstractmethod
    async def _read_detail_page(self, page: Page, opp: Opportunity) -> PageReadResult:
        """Visit the opportunity detail page, return page text and document links."""
        ...

    async def read_opportunities(self, limit: int | None = None) -> int:
        """Read detail pages for unread High/Medium opportunities from this source."""
        opps = self._get_pending_opportunities(limit)
        if not opps:
            logger.info("reader_nothing_pending", source=self.source_id)
            return 0

        logger.info("reader_start", source=self.source_id, count=len(opps))
        processed = 0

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

            if self._needs_login():
                await self._login(page)

            for opp_id, opp_url, opp_title in opps:
                try:
                    await self._process_one(page, opp_id, opp_url, opp_title)
                    processed += 1
                except Exception as exc:
                    logger.error("reader_item_error", opp_id=opp_id, error=str(exc)[:200])
                    self._mark_status(opp_id, "failed")

            await browser.close()

        logger.info("reader_complete", source=self.source_id, processed=processed, total=len(opps))
        return processed

    async def _process_one(
        self, page: Page, opp_id: int, opp_url: str, opp_title: str
    ) -> None:
        logger.info("reader_reading", opp_id=opp_id, title=opp_title[:60])

        with SessionLocal() as session:
            opp = session.get(Opportunity, opp_id)
            if not opp:
                return

            result = await self._read_detail_page(page, opp)

            if result.page_text:
                session.add(OpportunityDocument(
                    opportunity_id=opp_id,
                    doc_type="page",
                    filename="detail_page",
                    extracted_text=result.page_text[:MAX_TEXT_LENGTH],
                    doc_url=opp_url,
                ))

            for doc_link in result.document_links:
                await self._extract_document(page, session, opp_id, doc_link)

            doc_count = session.query(OpportunityDocument).filter_by(
                opportunity_id=opp_id
            ).count()

            all_text = self._gather_all_text(session, opp_id, result)
            if all_text:
                summary = await self._generate_summary(all_text)
                if summary:
                    opp.reader_summary = summary

            opp.reader_status = "done"
            logger.info("reader_done", opp_id=opp_id, docs=doc_count)
            session.commit()

        await page.wait_for_timeout(int(settings.collector_politeness_delay * 1000))

    async def _extract_document(
        self, page: Page, session, opp_id: int, doc_link: DocumentLink
    ) -> None:
        """Download and parse a document in-memory."""
        try:
            if doc_link.doc_type == "pdf":
                text = await self._extract_pdf(page, doc_link.url)
            elif doc_link.doc_type == "docx":
                text = await self._extract_docx(page, doc_link.url)
            else:
                text = None

            session.add(OpportunityDocument(
                opportunity_id=opp_id,
                doc_type=doc_link.doc_type,
                filename=doc_link.filename,
                extracted_text=(text or "")[:MAX_TEXT_LENGTH],
                doc_url=doc_link.url,
                extraction_error=None if text else "unsupported_format",
            ))
            logger.debug("reader_doc_extracted", filename=doc_link.filename, chars=len(text or ""))
        except Exception as exc:
            session.add(OpportunityDocument(
                opportunity_id=opp_id,
                doc_type=doc_link.doc_type,
                filename=doc_link.filename,
                doc_url=doc_link.url,
                extraction_error=str(exc)[:500],
            ))
            logger.warning("reader_doc_failed", filename=doc_link.filename, error=str(exc)[:100])

    async def _extract_pdf(self, page: Page, url: str) -> str | None:
        """Download PDF via Playwright's request context, parse in-memory with pypdf."""
        from pypdf import PdfReader

        response = await page.context.request.get(url, timeout=60000)
        if response.status != 200:
            raise RuntimeError(f"PDF download failed: HTTP {response.status}")

        body = await response.body()
        reader = PdfReader(io.BytesIO(body))

        pages_to_read = min(len(reader.pages), MAX_PDF_PAGES)
        texts = []
        for i in range(pages_to_read):
            text = reader.pages[i].extract_text()
            if text:
                texts.append(text)

        return "\n\n".join(texts) if texts else None

    async def _extract_docx(self, page: Page, url: str) -> str | None:
        """Download DOCX via Playwright's request context, parse in-memory."""
        import docx

        response = await page.context.request.get(url, timeout=60000)
        if response.status != 200:
            raise RuntimeError(f"DOCX download failed: HTTP {response.status}")

        body = await response.body()
        doc = docx.Document(io.BytesIO(body))

        texts = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(texts) if texts else None

    def _gather_all_text(self, session, opp_id: int, result: PageReadResult) -> str:
        """Combine all extracted text for this opportunity."""
        texts = []
        if result.page_text:
            texts.append(result.page_text)
        docs = session.query(OpportunityDocument).filter_by(
            opportunity_id=opp_id
        ).all()
        for doc in docs:
            if doc.extracted_text and doc.doc_type != "page":
                texts.append(f"--- Document: {doc.filename} ---\n{doc.extracted_text}")
        return "\n\n".join(texts)

    async def _generate_summary(self, full_text: str) -> str | None:
        from reader.summarizer import ReaderSummarizer
        summarizer = ReaderSummarizer()
        return await summarizer.summarize(full_text)

    def _get_pending_opportunities(self, limit: int | None) -> list[tuple[int, str, str]]:
        """Get High/Medium opportunities that haven't been read yet."""
        with SessionLocal() as session:
            query = (
                session.query(Opportunity.id, Opportunity.url, Opportunity.title)
                .filter(
                    Opportunity.source_id == self.source_id,
                    Opportunity.url.isnot(None),
                    Opportunity.screening_verdict.in_(["High", "Medium"]),
                    (Opportunity.reader_status.is_(None)) | (Opportunity.reader_status == "pending"),
                )
                .order_by(Opportunity.screening_score.desc())
            )
            if limit:
                query = query.limit(limit)
            return query.all()

    def _mark_status(self, opp_id: int, status: str) -> None:
        with SessionLocal() as session:
            opp = session.get(Opportunity, opp_id)
            if opp:
                opp.reader_status = status
                session.commit()
