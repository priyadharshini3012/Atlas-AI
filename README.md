# ATLAS — Adaptive Web Intelligence Agent

**ATLAS** is an evidence-driven conversational AI web research agent built with **Python**, **Flask**, **SQLite**, **Vanilla HTML/CSS/JS**, **Google Gemini**, and **Tavily Search**.

Instead of executing a single search and summarizing whatever returns, ATLAS decomposes complex questions into research sub-tasks, gathers multi-source evidence, tracks claim-level verification in a structured **Evidence Ledger**, detects contradictions across sources, performs targeted follow-up searches when gaps or conflicts remain, and delivers citation-backed answers.

---

## Problem Being Solved

Standard search-augmented chatbots often:
- Waste API calls on simple greetings or repeat searches across turns.
- Miss nuances when initial results conflict or only answer part of a multi-faceted question.
- Mix verified facts with speculation or cite unverified links.

ATLAS solves this with a bounded **Adaptive Research Engine** (`Understand → Plan → Search → Collect Evidence → Evaluate → Search Again if Necessary → Generate Answer`) and an explicit **Evidence Ledger** that separates `Supported`, `Conflicting`, `Insufficient evidence`, and `Unverified` claims.

---

## Key Features

- **Intelligent Research Planning:** Distinguishes simple conversational messages from factual/multi-part research questions, breaks complex queries into sub-tasks, and generates targeted queries.
- **Adaptive Web Search (Tavily):** Runs deduplicated searches, extracts titles, domains, URLs, snippets, and timestamps, and respects configurable search iteration budgets.
- **Evidence Ledger:** Tracks every key claim with supporting sources, contradicting sources, verification status (`Supported`, `Conflicting`, `Insufficient evidence`, `Unverified`), and deterministic anti-fabrication URL checks.
- **Conflict Detection & Follow-Up Loops:** Identifies disagreements across sources and triggers targeted follow-up searches within the remaining budget before clearly reporting unresolved conflicts.
- **Conversational Memory (SQLite):** Persists conversations, timestamped messages, research sessions, search history, and evidence claims for date-aware follow-up questions.
- **Real-Time Research UI:** Dark-mode interface with live SSE streaming progress, clickable `[1]` inline citations, expandable Evidence Ledger cards, and a Sources panel.

---

## Technology Stack

- **Frontend:** HTML5, CSS3, Vanilla JavaScript (no frontend frameworks)
- **Backend:** Python 3.11+, Flask, Flask-CORS
- **AI Reasoning & Synthesis:** Google Gemini REST API (`gemini-3.5-flash-lite` default with automatic model fallback)
- **Web Search:** Tavily Search API
- **Database:** SQLite (WAL mode with foreign key constraints)
- **Testing:** `pytest` / Python `unittest` with mocked API clients

---

## Architecture Overview

```
ATLAS/
├── backend/
│   ├── app.py          # Flask routes, static serving, and SSE streaming
│   ├── agent.py        # Adaptive research loop orchestrator
│   ├── planner.py      # Search decision & sub-task decomposition
│   ├── search.py       # Tavily API client, query normalization & deduplication
│   ├── evidence.py     # Evidence Ledger & anti-fabrication guardrails
│   ├── verifier.py     # Claim evaluation, conflict detection & follow-ups
│   ├── memory.py       # Timestamped thread & cross-conversation memory
│   ├── llm.py          # Gemini API REST client & JSON extraction
│   ├── database.py     # SQLite schema & CRUD persistence
│   └── config.py       # Environment configuration loader
├── frontend/
│   ├── index.html      # Three-pane dark UI shell
│   ├── css/style.css   # Responsive navy/charcoal styling
│   └── js/             # app.js, chat.js, research.js
├── database/           # Local SQLite database storage (gitignored)
├── tests/              # Automated unit and API integration tests
├── DESIGN.md           # Full system architecture & design rationale
├── README.md
├── requirements.txt
└── .env.example
```

For full architectural diagrams, schema definitions, and design trade-offs, see [DESIGN.md](DESIGN.md).

---

## Installation Instructions (Windows)

### Prerequisites
- Python **3.10+** (tested on Python 3.11)
- A **Google Gemini API Key**
- A **Tavily Search API Key**

### Setup Steps (PowerShell)

1. **Open the project folder:**
   ```powershell
   cd "d:\MYOWNPROJECTS\ATLAS AI"
   ```

2. **Create and activate a virtual environment (recommended):**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

3. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configure environment variables:**
   Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` and set your API keys:
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   TAVILY_API_KEY=your_tavily_api_key_here
   GEMINI_MODEL=gemini-3.5-flash-lite
   FLASK_PORT=5000
   ```

---

## How to Run the Application

Start the Flask server from the project root:

```powershell
python -m backend.app
```

Then open your browser and navigate to:

```text
http://127.0.0.1:5000
```

### Running Automated Tests

All automated tests use mocked Gemini and Tavily responses and consume **zero API credits**:

```powershell
python -m pytest -v
```

---

## Example Research Questions

1. **Multi-Source Comparison:**
   > Compare the current energy density and charging speeds of solid-state EV batteries versus lithium-iron-phosphate (LFP) batteries, noting any conflicting timelines for mass commercialization.
2. **Conflict Detection:**
   > What does recent clinical evidence say about ultra-processed foods and metabolic health, and where do nutrition researchers disagree?
3. **Technical Evaluation:**
   > How do Python 3.13 free-threaded mode (no-GIL) and PyPy compare in real-world CPU-bound benchmarks and ecosystem compatibility?
4. **Follow-Up (Memory + Date Awareness):**
   > Based on what we just found, which limitations specifically affect data science libraries like NumPy in 2026?

---

## Screenshots

> *Placeholders — add screenshots of your running local instance before portfolio submission.*

- `[Screenshot Placeholder 1: ATLAS Welcome Screen & Suggested Research Questions]`
- `[Screenshot Placeholder 2: Live Research Activity Streaming & Citation-Backed Answer]`
- `[Screenshot Placeholder 3: Expandable Evidence Ledger Showing Supported vs. Conflicting Claims]`
- `[Screenshot Placeholder 4: Sources Panel with Domains, Snippets & Clickable Links]`

---

## Limitations & Future Scope

### Current Limitations
- Relies on Tavily search snippets rather than crawling full HTML pages or PDF documents.
- Cross-conversation memory uses SQL keyword matching rather than semantic vector embeddings.
- Designed for local single-user deployment with SQLite rather than multi-tenant cloud hosting.

### Future Scope
- Parallelized per-round Tavily queries and optional deep content extraction for conflicting claims.
- Semantic embedding index for long-term multi-session memory.
- Exportable Markdown/PDF research dossiers including the full Evidence Ledger.
