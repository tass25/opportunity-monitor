"""
LLM-based summarizer — condenses extracted documents into a structured summary.

Runs after documents are extracted. Produces a JSON summary with:
  - budget, eligibility, sectors, key dates, submission requirements, summary
"""

import json

import structlog
from openai import AsyncOpenAI

from config.settings import settings

logger = structlog.get_logger()

SUMMARY_PROMPT = """You are analyzing a procurement/tender opportunity. Extract structured information from the text below.

Return ONLY a JSON object with these fields (use null if not found):
{
  "summary": "2-3 sentence description of what this opportunity is about",
  "budget": "estimated budget/value if mentioned (string with currency)",
  "eligibility": "who can apply — required qualifications, experience, certifications",
  "sectors": ["list", "of", "relevant", "sectors"],
  "submission_deadline": "deadline date if found (as written in text)",
  "submission_method": "how to submit (email, portal, physical, etc.)",
  "evaluation_criteria": "how proposals will be evaluated",
  "duration": "contract/assignment duration if mentioned",
  "location": "where the work takes place",
  "language": "EN or FR based on the document language"
}

OPPORTUNITY TEXT:
"""

MAX_INPUT_CHARS = 12_000


class ReaderSummarizer:
    def __init__(self):
        self.client = AsyncOpenAI(
            api_key=settings.groq_api_key,
            base_url="https://api.groq.com/openai/v1",
        )
        self.model = settings.llm_model

    async def summarize(self, full_text: str) -> str | None:
        if not full_text or len(full_text.strip()) < 100:
            return None

        truncated = full_text[:MAX_INPUT_CHARS]

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You extract structured data from procurement documents. Always respond with valid JSON only."},
                    {"role": "user", "content": SUMMARY_PROMPT + truncated},
                ],
                temperature=0.1,
                max_tokens=1000,
            )
            raw = response.choices[0].message.content.strip()

            if raw.startswith("```"):
                raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

            json.loads(raw)
            return raw
        except Exception as exc:
            logger.warning("summarizer_failed", error=str(exc)[:200])
            return None
