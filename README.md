# Opportunity Monitor

Autonomous tender collection system for **Deloitte Conseil Tunisie** — Data Team.

Collects ~1000 procurement opportunities per run from 6 international platforms, using 3 strategies: API calls, web scraping, and an AI agent that logs in and navigates restricted websites.

---

## How It Works (The Big Picture)

```
    ╔══════════════════════════════════════════════════════════════════╗
    ║                        ORCHESTRATOR                            ║
    ║           Runs each source one by one, isolated                ║
    ╚═══════╤══════╤══════╤══════╤══════╤══════╤═══════════════════╝
            │      │      │      │      │      │
      ┌─────▼──┐ ┌─▼────┐│┌─────▼──┐ ┌─▼────┐│┌──────▼──┐
      │  World │ │Grants│││  AfDB  │ │ UNDP ││  │  UNGM   │   ┌──────┐
      │  Bank  │ │ .gov │││        │ │      ││  │         │   │ J360 │
      │  ───── │ │ ──── │││  ───── │ │ ──── ││  │  ─────  │   │ ──── │
      │  API   │ │ API  │││Browser │ │ HTTP ││  │LLM Agent│   │Login │
      │  GET   │ │ POST │││+Scrape │ │+Parse││  │"thinks" │   │+SPA  │
      └───┬────┘ └──┬───┘│└───┬────┘ └──┬───┘│  └────┬────┘   └──┬───┘
          │         │    │    │         │    │       │            │
          │         │    │    │         │    │       │            │
     ─────┴─────────┴────┴────┴─────────┴────┴───────┴────────────┘
                                  │
                    ┌─────────────▼──────────────┐
                    │     DUAL EXTRACTION        │
                    │                            │
                    │  1. CSS selectors (fast)   │
                    │       ↓ if 0 results       │
                    │  2. LLM reads the page     │
                    │     (resilient to changes) │
                    └─────────────┬──────────────┘
                                  │
              ┌───────────────────┼───────────────────┐
              │                   │                   │
        ┌─────▼─────┐    ┌───────▼───────┐   ┌───────▼───────┐
        │  Dedup    │    │   SQLite DB   │   │  Audit Log    │
        │ (SHA-256) │    │ (→ PostgreSQL)│   │ (append-only) │
        └───────────┘    └───────┬───────┘   └───────────────┘
                                 │
                    ┌────────────▼────────────┐
                    │  HEALTH MONITORING      │
                    │  "UNDP normally gives    │
                    │   511 results — today    │
                    │   it gave 0. ALERT."    │
                    └────────────┬────────────┘
                                 │
                    ┌────────────▼────────────┐
                    │   Streamlit Dashboard   │
                    └─────────────────────────┘
```

**Key rules:**
- Each source is **isolated** — one crash doesn't affect the others
- Every source outputs the **same schema** (`RawOpportunity`) regardless of how it collected
- After 3 consecutive failures, a source is **automatically skipped** (circuit breaker)
- Every record keeps its **raw JSON** — we can always re-process later

---

## The 6 Sources

| Source | Strategy | How | Results | Speed |
|--------|----------|-----|---------|-------|
| **World Bank** | API (GET) | Free REST API, paginated, Africa filter | ~250 | 14s |
| **Grants.gov** | API (POST) | Free search API, keyword filter | ~125 | 19s |
| **AfDB** | Browser + Scrape | Site blocks HTTP → Playwright bypasses bot protection | ~20 | 13s |
| **UNDP** | HTTP + Parse | All 500+ notices in one HTML page, no JS needed | ~511 | 5s |
| **UNGM** | LLM Agent | JS app → AI decides what to click, what to extract | ~15 | 90s |
| **J360** | Login + Navigate | Logs in, searches, extracts from Angular SPA | ~41* | 31s |

*\*J360 filtered to francophone African countries only*

**Total: ~960 opportunities per run, ~3 minutes**

---

## The 3 Strategies Explained

### Strategy 1 — API (World Bank, Grants.gov)

The easiest case. The website gives us a structured endpoint. We send a request, get JSON back, map fields.

```
Our code                          Website
   │                                 │
   ├──── GET /api/procnotices ──────►│
   │                                 │
   │◄──── { notices: [...] } ────────│
   │                                 │
   └──── Parse JSON, next page ─────►│
```

No browser, no scraping, no AI. Just HTTP requests and JSON parsing.

### Strategy 2 — Scraper (AfDB, UNDP)

The website shows data as HTML. We either fetch it directly (UNDP) or use a real browser to bypass bot protection (AfDB), then parse the HTML with BeautifulSoup.

**AfDB** blocks plain HTTP requests with 403. We launch a real Chromium browser with 3 anti-detection layers:
1. Disable automation flags (`--disable-blink-features=AutomationControlled`)
2. Realistic User-Agent (Chrome 120 on Windows)
3. Override `navigator.webdriver` to `false`

**UNDP** is simpler — one HTTP GET returns a 944KB page with all notices. Pure HTML parsing, no browser.

### Strategy 3 — Browser Agent (UNGM, J360)

The impressive part. These sites need a browser that *thinks*.

**UNGM** is a JavaScript SPA — content loads after the page renders. An LLM looks at the page and decides what to do:

```
  ┌──────────────────────────────────────────────┐
  │              THE AGENT LOOP                   │
  │                                               │
  │  SNAPSHOT the page (what's visible)           │
  │       │                                       │
  │       ▼                                       │
  │  ASK THE LLM: "What should I do?"             │
  │       │                                       │
  │       ▼                                       │
  │  LLM responds: {"action": "extract"}          │
  │       │          or "click", "scroll",         │
  │       │          "next_page", "done"           │
  │       ▼                                       │
  │  EXECUTE the action                           │
  │       │                                       │
  │       ▼                                       │
  │  REPEAT (max 20 steps)                        │
  └──────────────────────────────────────────────┘
```

**J360** is login-restricted. The agent:
1. Opens the site, fills email + password, presses Enter
2. Dismisses the cookie banner
3. Clicks "Marchés en cours", clicks search
4. Extracts results across 3 pages
5. Filters to **francophone African countries only** (Tunisie, Sénégal, Côte d'Ivoire, Cameroun, etc.)

This is the "wow factor" demo — the boss sees an agent autonomously logging in and navigating a restricted site.

---

## Resilience: What If a Website Changes?

This was a key concern: *"If the site changes its HTML, hardcoded CSS selectors break silently and you get 0 results."*

We solved this with **two layers** that apply to every scraper:

```
  Website page content arrives
         │
         ▼
  ┌──────────────────────────────┐
  │  LAYER 1: CSS Selectors      │  ← Fast, free, deterministic
  │  (e.g. div.title, a.result)  │
  └──────────┬───────────────────┘
             │
        Got results?
        │          │
       YES         NO (selectors broke?)
        │          │
        ▼          ▼
    Return    ┌──────────────────────────────┐
    results   │  LAYER 2: LLM Extraction      │  ← Slower, but reads MEANING
              │  "Read this page and find     │     not HTML structure
              │   all tenders as JSON"        │
              └──────────┬───────────────────┘
                         │
                    Got results?
                    │          │
                   YES         NO
                    │          │
                    ▼          ▼
               Return     ┌────────────────────────────────┐
               results    │  HEALTH ALERT                   │
               + warn     │  "UNDP returned 0 results.      │
               "selectors │   Historical average: 511.       │
                may be    │   CSS selectors may be broken." │
                broken"   └────────────────────────────────┘
```

**Why this works:**
- **Layer 1 (CSS)** is fast and costs nothing — it handles 99% of runs
- **Layer 2 (LLM)** reads semantic meaning, not HTML tags — it survives layout changes
- **Health monitoring** compares current results against the last 5 runs. A 90%+ drop triggers a structured alert.

The LLM doesn't care if the title is in a `<div class="title">` or a `<span class="heading">` — it reads "this looks like a tender title next to a deadline" and extracts it.

This pattern is built into a **shared `LLMExtractor`** class — every new scraper gets it for free.

---

## Tech Stack

| What | Technology | Why this one |
|------|------------|-------------|
| Language | **Python 3.10+** | AI ecosystem, team expertise, fast prototyping |
| HTTP | **httpx** | Async, modern, clean timeout handling — better than `requests` |
| HTML parsing | **BeautifulSoup + lxml** | Forgiving parser, handles messy real-world HTML |
| Browser | **Playwright** | Faster than Selenium, async-native, good anti-detection |
| LLM | **Groq** (free tier) | Fast inference, OpenAI-compatible API, zero cost |
| LLM model | **openai/gpt-oss-120b** | 120B params, good at reasoning, free on Groq |
| Database | **SQLAlchemy + SQLite** | ORM portability — swap to PostgreSQL with one env var |
| Config | **Pydantic Settings** | Type-safe, loads from `.env`, validates on startup |
| Dashboard | **Streamlit** | Fastest path to a working UI for the demo |
| Logging | **structlog** | Structured JSON logs with context — Deloitte compliance |

**Budget: zero.** Everything is free tier or open source.

---

## Design Patterns

| Pattern | Where | What it does |
|---------|-------|-------------|
| **Strategy** | Each source file | Different collection method, same interface (`_collect()` → `list[RawOpportunity]`) |
| **Template Method** | `BaseCollector.collect()` | Wraps every collector with timing, circuit breaking, error handling |
| **Circuit Breaker** | `BaseCollector` | 3 consecutive failures → source auto-skipped |
| **Dual Extraction** | All scrapers | CSS first → LLM fallback if CSS returns nothing |
| **Health Monitoring** | `check_source_health()` | Compares results against historical average, alerts on anomalies |
| **Hub-and-Spoke** | Orchestrator | One coordinator, isolated collectors, no cross-talk |
| **Repository** | `database.py` | All DB access behind `store_results()` — swap DB engine freely |
| **Dedup** | `compute_hash()` | SHA-256 of `source_id:external_id:title:url` — no duplicates ever |

---

## Project Structure

```
opportunity-monitor/
├── config/settings.py          # All config from .env (Pydantic)
├── core/
│   ├── models.py               # DB tables: Opportunity, CollectionRun, AuditLog
│   ├── schemas.py              # RawOpportunity, CollectionResult
│   └── database.py             # Dedup, storage, health monitoring, seeds
├── collector/
│   ├── base.py                 # BaseCollector (abstract + circuit breaker)
│   └── llm_extractor.py        # Shared LLM fallback extraction
├── sources/
│   ├── worldbank.py            # API GET
│   ├── grantsgov.py            # API POST
│   ├── afdb.py                 # Playwright + BeautifulSoup
│   ├── undp.py                 # httpx + BeautifulSoup
│   ├── ungm.py                 # Playwright + LLM agent loop
│   └── j360.py                 # Playwright + login + Angular
├── orchestrator/runner.py      # Runs everything, stores results
├── ui/app.py                   # Streamlit dashboard
└── .env                        # API keys, credentials (gitignored)
```

---

## Quick Start

```bash
# Setup
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium
cp .env.example .env              # Fill in GROQ_API_KEY + J360 creds

# Run all sources
python -m orchestrator.runner

# Run one source
python -m orchestrator.runner worldbank
python -m orchestrator.runner j360

# Dashboard
streamlit run ui/app.py           # Opens at localhost:8501
```

---

## Adding a New Source

Two files, zero core changes:

**1.** Create `sources/my_source.py`:
```python
from collector.base import BaseCollector
from core.schemas import RawOpportunity

class MySourceCollector(BaseCollector):
    def __init__(self):
        super().__init__(source_id="my_source", source_name="My Source")

    async def _collect(self) -> list[RawOpportunity]:
        # Your logic here — API, scraper, or browser agent
        return [...]
```

**2.** Add one line in `orchestrator/runner.py`:
```python
"my_source": MySourceCollector,
```

Done. Dedup, health monitoring, dashboard, and audit log all work automatically.

---

## What's Next

This POC covers the **Collector Agent** only. The full pipeline has 6 agents:

| # | Agent | Status | What it does |
|---|-------|--------|-------------|
| 1 | **Collector** | Done | Fetches opportunities from 6 sources |
| 2 | Screening | Next | Rule-based filtering (deadline, country, exclusions) |
| 3 | Reader | Planned | LLM extracts structured fields from full notice text |
| 4 | Assessor | Planned | Scores each opportunity Pass/Fail/Unknown |
| 5 | Dispatcher | Planned | Routes to the right team members |
| 6 | Feedback | Planned | Learns from team decisions over time |
