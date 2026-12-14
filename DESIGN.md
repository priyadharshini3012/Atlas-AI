# ATLAS — System Design & Architecture Document

## 1. Project Overview

**ATLAS (Adaptive Web Intelligence Agent)** is an evidence-driven conversational web research assistant built with Python, Flask, SQLite, HTML/CSS/Vanilla JavaScript, the Google Gemini API, and the Tavily Search API.

Unlike single-shot "search-then-summarize" chatbots, ATLAS treats web research as an iterative, bounded verification workflow. For each user question, ATLAS decides whether external search is necessary, decomposes multi-part questions into research sub-tasks, executes deduplicated search queries, organizes extracted facts into a structured **Evidence Ledger**, detects contradictions across sources, performs targeted follow-up searches when unresolved conflicts or gaps remain, and synthesizes a citation-backed answer that explicitly distinguishes verified claims from conflicting or unverified information.

---

## 2. Problem Statement

Conventional LLM + web search integrations suffer from four common reliability failures:

1. **Unnecessary or redundant searching:** Simple conversational turns trigger expensive web searches, or multi-turn research repeats identical queries.
2. **Shallow single-pass retrieval:** When initial search snippets disagree or miss a sub-question, a single-pass pipeline silently guesses or glosses over the gap.
3. **Citation fabrication and overclaiming:** Models sometimes cite URLs that were never retrieved or mark weakly supported statements as verified facts.
4. **Opaque reasoning:** Users see a polished paragraph without knowing which claims are strongly supported, which are disputed across sources, and which lack sufficient evidence.

ATLAS addresses these issues through an **Adaptive Research Engine** paired with a deterministic **Evidence Ledger**.

---

## 3. Goals and Non-Goals

### Goals
- Separate conversational turns from research turns so simple greetings and context-only replies avoid unnecessary search latency and API cost.
- Decompose complex questions into explicit sub-tasks and targeted search queries.
- Persist claim-level evidence (`Supported`, `Conflicting`, `Insufficient evidence`, `Unverified`) linked strictly to retrieved source URLs and timestamps.
- Detect cross-source conflicts and run bounded follow-up search iterations to resolve them.
- Stream live research progress to the browser via Server-Sent Events (SSE) while supporting standard JSON requests for programmatic clients.
- Persist conversations, messages, research sessions, search history, and evidence claims in SQLite for follow-up memory and date-aware reasoning.

### Non-Goals
- **Not a heavy agent framework wrapper:** ATLAS intentionally avoids LangChain, LlamaIndex, or autonomous multi-agent swarms in favor of explicit, inspectable Python control flow.
- **Not a full-page web crawler/scraper:** ATLAS relies on Tavily Search API snippets and metadata rather than headless browser scraping, keeping latency predictable and avoiding brittle site-specific parsers.
- **Not a multi-tenant cloud service:** Built for local single-user execution with SQLite WAL mode; authentication and multi-user isolation are out of scope for this version.

---

## 4. System Architecture

ATLAS follows a layered, modular architecture with strict separation between the browser UI, HTTP/SSE transport, agent orchestration, domain services (planning, search, evidence verification, memory), external API clients, and SQLite persistence.

**Why direct REST clients (`requests`) instead of heavy SDKs or agent frameworks?**
1. **Transparency and determinism:** Every prompt, timeout, HTTP status code, and JSON extraction step is visible and debuggable in `backend/llm.py` and `backend/search.py`.
2. **Reliable error mapping:** Handling HTTP 401/403 (auth), 429 (rate limits), 404 (model retirement/fallback), and network timeouts explicitly is cleaner and lighter than wrapping opaque third-party exceptions.
3. **Zero-credit unit testing:** Thin client boundaries (`GeminiClient` and `TavilySearchClient`) make dependency injection and `unittest.mock` testing straightforward.

**Why Vanilla HTML/CSS/JS instead of React/Next.js?**
- Zero build pipeline or Node.js runtime overhead on Windows, instant serving directly from Flask, and minimal bundle complexity while still supporting SSE streaming, responsive drawers, and interactive evidence inspection.

---

## 5. Architecture Diagram

```mermaid
flowchart TD
    UI["Browser UI (HTML5 / CSS3 / Vanilla JS)"] -->|"POST /api/chat (SSE or JSON)"| API["Flask API Server (backend/app.py)"]
    UI -->|"GET /api/conversations, /api/research/{id}"| API

    API --> Agent["AtlasAgent Orchestrator (backend/agent.py)"]
    Agent --> Memory["MemoryManager (backend/memory.py)"]
    Agent --> Planner["ResearchPlanner (backend/planner.py)"]
    Agent --> Search["TavilySearchClient (backend/search.py)"]
    Agent --> Ledger["EvidenceLedger (backend/evidence.py)"]
    Agent --> Verifier["EvidenceVerifier (backend/verifier.py)"]

    Planner --> LLM["GeminiClient (backend/llm.py)"]
    Verifier --> LLM
    Agent -->|"Synthesis"| LLM

    LLM -->|"HTTPS / generateContent"| GeminiAPI["Google Gemini API"]
    Search -->|"HTTPS / search"| TavilyAPI["Tavily Search API"]

    Memory --> DB["SQLite Database (backend/database.py)"]
    Agent --> DB
```

---

## 6. Component Responsibilities

| Module | File | Responsibility |
| --- | --- | --- |
| Configuration | [config.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/config.py) | Loads environment variables from `.env`, validates numeric search budgets, and provides an immutable `Config` dataclass. |
| Database | [database.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/database.py) | Initializes SQLite schema with foreign keys and WAL mode; executes typed CRUD for conversations, messages, sessions, search history, and claims. |
| LLM Client | [llm.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/llm.py) | Wraps Gemini REST `generateContent` using `x-goog-api-key` headers, handles model 404 fallback, extracts JSON safely, and classifies auth/rate/network errors. |
| Search Client | [search.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/search.py) | Integrates Tavily Search API, validates HTTP(S) URLs, extracts domains/snippets/timestamps, and provides query normalization and URL deduplication. |
| Memory Manager | [memory.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/memory.py) | Combines current UTC timestamp, recent thread turns, previously investigated claims, and keyword-matched cross-conversation snippets. |
| Planner | [planner.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/planner.py) | Performs local fast-path check for trivial greetings and invokes Gemini JSON planning to classify the question, decompose sub-tasks, and propose queries. |
| Evidence Ledger | [evidence.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/evidence.py) | Stores retrieved sources by exact URL, strips any ungrounded/fabricated URLs proposed by the LLM, and enforces verification status invariants. |
| Verifier | [verifier.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/verifier.py) | Evaluates collected sources into claims, detects cross-source contradictions, checks sufficiency, and produces non-duplicate follow-up queries. |
| Agent Engine | [agent.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/agent.py) | Executes the bounded research loop, emits real-time progress events, persists session artifacts, and synthesizes citation-backed responses. |
| Flask Server | [app.py](file:///d:/MYOWNPROJECTS/ATLAS%20AI/backend/app.py) | Serves static frontend files, validates REST requests, streams SSE events via a worker thread + queue, and maps backend exceptions to HTTP status codes. |
| Frontend Modules | [app.js](file:///d:/MYOWNPROJECTS/ATLAS%20AI/frontend/js/app.js), [chat.js](file:///d:/MYOWNPROJECTS/ATLAS%20AI/frontend/js/chat.js), [research.js](file:///d:/MYOWNPROJECTS/ATLAS%20AI/frontend/js/research.js) | Manages conversation state, safe Markdown + `[N]` citation rendering, live SSE parsing, Research Activity timeline, expandable Evidence Ledger, and Sources panel. |

---

## 7. Agent Workflow

Each user message flows through a deterministic pipeline inside `AtlasAgent.run_turn`:

1. **Persist User Turn & Initialize Session:** Auto-titles `"New Research"` conversations from the first query, stores the user message in SQLite, and creates a `research_sessions` record with status `"running"`.
2. **Understand & Retrieve Memory:** `MemoryManager` fetches up to 10 recent messages, prior research claims in the thread, previously executed search queries, and keyword-matched turns from earlier conversations, anchored with the current UTC timestamp.
3. **Plan:** `ResearchPlanner` first runs a zero-API-cost check (`is_trivial_greeting`). For non-trivial prompts, Gemini evaluates whether live search is needed, breaks the query into 1–5 sub-tasks, and proposes up to `MAX_QUERIES_PER_ROUND` search queries.
4. **Branch:**
   - If `requires_search == False`, ATLAS answers directly from conversation context, marks the session `"conversational"`, and skips web search.
   - If `requires_search == True`, ATLAS enters the **Adaptive Research Loop**.
5. **Synthesize & Persist:** ATLAS generates a Markdown answer with `[N]` inline citations restricted to the collected source list, updates `research_sessions` (`completed` or `partial`), stores the assistant message linked to `research_session_id`, and emits `answer_ready`.

---

## 8. Adaptive Research Loop

```mermaid
flowchart LR
    U["Understand & Memory"] --> P["Plan Sub-Tasks & Queries"]
    P -->|"No Search Needed"| SDirect["Direct Context Reply"]
    P -->|"Search Needed"| LoopSearch["Execute Deduplicated Tavily Searches"]
    LoopSearch --> Collect["Register & Deduplicate Sources"]
    Collect --> Eval["Verify Claims & Detect Conflicts"]
    Eval --> Check{"Sufficient Evidence OR Budget Exhausted?"}
    Check -->|"No (Novel Follow-Up Queries Exist)"| LoopSearch
    Check -->|"Yes"| Synth["Synthesize Citation-Backed Answer"]
```

### Termination Guarantees
- **Hard iteration cap:** `while pending_queries and iteration < config.max_search_iterations` guarantees termination even if sources remain permanently conflicting.
- **Query deduplication:** Every query is normalized via `normalize_query()` (lowercased, punctuation-stripped, whitespace-collapsed) and checked against `executed_normalized`. If all suggested follow-up queries have already run, the loop exits immediately instead of wasting API credits.

---

## 9. Evidence Ledger Data Model

Each claim stored in `evidence_claims` and returned by `GET /api/research/{id}` follows this structure:

```json
{
  "id": "uuid",
  "research_session_id": "uuid",
  "claim_text": "Atomic factual statement evaluated against sources",
  "verification_status": "Supported | Conflicting | Insufficient evidence | Unverified",
  "supporting_sources": [
    {
      "title": "Source Title",
      "url": "https://example.com/article",
      "domain": "example.com",
      "snippet": "Relevant excerpt from Tavily",
      "published_date": "2026-02-01",
      "accessed_at": "2026-12-14T06:00:00+00:00"
    }
  ],
  "contradicting_sources": [],
  "source_urls": ["https://example.com/article"],
  "analysis_note": "Brief summary of agreement or conflict across sources",
  "created_at": "2026-12-14T06:00:00+00:00",
  "updated_at": "2026-12-14T06:00:00+00:00"
}
```

### Deterministic Guardrails (`EvidenceLedger._enforce_status`)
Even though Gemini extracts claims and classifies evidence, **Python enforces invariant rules** before anything is stored or shown:
1. **No fabricated URLs:** `supporting_urls` and `contradicting_urls` are resolved strictly against `self._sources_by_url`, which only contains URLs returned by Tavily in the current session. Unknown URLs are silently dropped.
2. **Conflict enforcement:** If a claim has both supporting and contradicting resolved sources, its status is forced to `"Conflicting"`.
3. **No ungrounded "Supported" claims:** If `supporting_sources` is empty after URL validation, the status cannot remain `"Supported"` and is downgraded to `"Insufficient evidence"` or `"Unverified"`.

---

## 10. Database Schema and Relationships

```mermaid
erDiagram
    conversations ||--o{ messages : "contains"
    conversations ||--o{ research_sessions : "owns"
    research_sessions ||--o{ messages : "linked_to"
    research_sessions ||--o{ search_history : "logs"
    research_sessions ||--o{ evidence_claims : "tracks"

    conversations {
        TEXT id PK
        TEXT title
        TEXT created_at
        TEXT updated_at
    }
    messages {
        TEXT id PK
        TEXT conversation_id FK
        TEXT role
        TEXT content
        TEXT research_session_id FK
        TEXT created_at
    }
    research_sessions {
        TEXT id PK
        TEXT conversation_id FK
        TEXT query
        INTEGER requires_search
        TEXT plan_json
        TEXT status
        INTEGER iterations_used
        INTEGER search_count
        TEXT sources_json
        TEXT timeline_json
        TEXT summary_notes
        TEXT error_message
        TEXT created_at
        TEXT completed_at
    }
    search_history {
        TEXT id PK
        TEXT research_session_id FK
        TEXT conversation_id FK
        INTEGER iteration
        TEXT query
        TEXT normalized_query
        INTEGER result_count
        TEXT results_json
        TEXT created_at
    }
    evidence_claims {
        TEXT id PK
        TEXT research_session_id FK
        TEXT claim_text
        TEXT verification_status
        TEXT supporting_sources_json
        TEXT contradicting_sources_json
        TEXT source_urls_json
        TEXT analysis_note
        TEXT created_at
        TEXT updated_at
    }
```

SQLite is configured with `PRAGMA foreign_keys = ON` and `PRAGMA journal_mode = WAL` so concurrent reads from the UI and writes from background SSE worker threads do not block each other.

---

## 11. API Design

| Method & Path | Purpose | Request Body / Params | Response |
| --- | --- | --- | --- |
| `GET /` | Serve SPA entry page | — | `frontend/index.html` |
| `GET /api/health` | Configuration & readiness check | — | `{status, gemini_configured, tavily_configured, model, max_search_iterations, max_queries_per_round}` |
| `GET /api/conversations` | List saved threads | — | `200 {conversations: [...]}` |
| `POST /api/conversations` | Create new thread | `{title?: string}` | `201 {conversation: {...}}` |
| `GET /api/conversations/{id}` | Get thread & messages | Path `id` | `200 {conversation: {...}}` or `404` |
| `DELETE /api/conversations/{id}` | Cascade-delete thread | Path `id` | `200 {deleted: true, id}` or `404` |
| `GET /api/research/{id}` | Inspect research session | Path `id` | `200 {research_session: {...}}` |
| `POST /api/chat` | Run research turn | `{message: string, conversation_id?: string, stream?: bool}` | JSON payload (`200`) or SSE event stream (`text/event-stream`) |

**SSE Event Types emitted by `POST /api/chat`:**
`connected`, `session_started`, `status`, `plan_ready`, `search_started`, `search_completed`, `evidence_updated`, `answer_ready`, `error`.

---

## 12. Memory Retrieval Strategy

`MemoryManager` balances relevance, token efficiency, and temporal accuracy:
1. **Immediate Thread Window:** Fetches the last 10 messages chronologically with ISO-8601 UTC timestamps so follow-ups ("what about their 2025 results?", "compare that to the second option") resolve cleanly.
2. **Thread Research Continuity:** Pulls claims from the last 3 `research_sessions` in the conversation plus previously executed `search_history` queries so the planner avoids re-searching already-established context.
3. **Cross-Conversation Keyword Retrieval:** `extract_keywords()` filters common stop words and queries `messages` across *other* conversations via SQL `LIKE` matching, returning up to 4 timestamped historical snippets with their source conversation titles.
4. **Date Awareness:** Every planner, verifier, and synthesis prompt receives `Current UTC Timestamp` alongside source `published_date` and `accessed_at` metadata.

**Why SQL keyword retrieval instead of vector embeddings?**
For local SQLite single-user history, deterministic SQL keyword matching adds zero embedding API calls, zero vector index dependencies, and predictable sub-millisecond latency.

---

## 13. Error Handling and Fallback Mechanisms

| Failure Mode | Handling & User Experience |
| --- | --- |
| Invalid/missing API keys (`401`/`403` or empty) | Raises `LLMAuthError` or `SearchAuthError`; HTTP `401` (`API_AUTH_ERROR`) with clear `.env` guidance. |
| Rate limits / quota (`429`) | Raises `LLMRateLimitError` / `SearchRateLimitError`; HTTP `429` (`RATE_LIMIT_ERROR`). |
| Network / timeout errors | Raises `LLMNetworkError` / `SearchNetworkError`; HTTP `503` (`NETWORK_ERROR`). |
| Model 404 (deprecated model name) | `GeminiClient` automatically tries fallback models in `DEFAULT_FALLBACK_MODELS` before failing. |
| Malformed LLM JSON output | `extract_json_object` strips Markdown fences and scans JSON boundaries; if still invalid, `ResearchPlanner` and `EvidenceVerifier` degrade to deterministic fallbacks. |
| Synthesis failure after search | `AtlasAgent._deterministic_fallback_answer` renders the verified Evidence Ledger and citations directly so collected research is never lost. |
| Empty search results | Marks session `partial` with `Insufficient evidence` and explicitly tells the user no supporting sources were found. |
| Partial query failure in a round | Logs warning to session timeline and continues with sources collected from successful queries. |
| Database errors | Wrapped in `DatabaseError` with transaction rollback and HTTP `500` (`DATABASE_ERROR`). |

---

## 14. API Security

- `GEMINI_API_KEY` and `TAVILY_API_KEY` reside strictly in `.env` / backend environment variables (`.env` is listed in `.gitignore`).
- Gemini requests send the API key via the `x-goog-api-key` HTTP header rather than URL query parameters, preventing accidental key leakage in HTTP access logs.
- `/api/health` exposes only boolean readiness flags (`gemini_configured`, `tavily_configured`), never key prefixes or secrets.
- Frontend `chat.js` and `research.js` escape all dynamic HTML and validate link protocols (`http:` / `https:` only) to prevent XSS from untrusted web snippets.
- Input validation enforces non-empty strings and a 6,000-character upper bound on `/api/chat`.

---

## 15. Search Budget Management

To conserve free-tier Tavily and Gemini credits:
- **Zero-cost greeting filter:** `is_trivial_greeting` bypasses both LLM planning and Tavily search for greetings/thanks.
- **Planner gating:** Conversational or context-only follow-ups set `requires_search = false`.
- **Configurable caps:** `MAX_SEARCH_ITERATIONS` (default `3`), `MAX_QUERIES_PER_ROUND` (default `4`), and `MAX_RESULTS_PER_QUERY` (default `5`) bound worst-case API calls per turn.
- **Basic search depth:** Tavily queries use `search_depth="basic"` (1 credit per query).
- **Duplicate suppression:** `normalize_query` prevents re-running identical or trivially punctuated queries within a session, and `past_search_queries` informs the planner across turns.

---

## 16. Performance Considerations

- **Real-time perceived latency:** SSE streaming (`POST /api/chat` with `stream: true`) keeps the user informed at every stage (`memory` -> `planning` -> `searching` -> `evaluating` -> `synthesizing`) using a daemon worker thread and `queue.Queue`.
- **SQLite concurrency:** Indexed foreign keys (`idx_messages_conv_created`, `idx_sessions_conv_created`, `idx_search_session`, `idx_claims_session`) and WAL mode keep reads fast during active writes.
- **Prompt bounding:** `MemoryManager.format_for_prompt` caps memory blocks at 4,500 characters and `EvidenceVerifier._format_sources` truncates snippets cleanly to keep Gemini input tokens compact and fast.

---

## 17. Testing and Evaluation Strategy

Automated tests in `tests/` run offline with mocked `GeminiClient`, `TavilySearchClient`, and `requests.post` calls so CI and local runs consume zero paid API credits:
- `tests/test_planner.py`: Trivial greeting fast-path, multi-task decomposition, query count caps, invalid-JSON fallback, auth error propagation.
- `tests/test_search.py`: Query normalization, URL deduplication, `javascript:` URL filtering, missing key `401`, rate limit `429`, timeout handling.
- `tests/test_evidence.py`: Anti-fabrication URL stripping, preventing ungrounded `"Supported"` claims, forcing `"Conflicting"` status when support and contradiction coexist.
- `tests/test_verifier_and_agent.py`: Multi-round conflict resolution loop, duplicate follow-up filtering, iteration budget enforcement, empty-search honesty, conversational bypass.
- `tests/test_memory_and_db.py`: Keyword extraction, SQLite persistence, cross-conversation memory retrieval.
- `tests/test_api.py`: Flask `/api/health`, conversation CRUD, `/api/chat` validation, JSON and SSE end-to-end flows, and HTTP error status mapping (`401`, `429`, `503`).

---

## 18. Known Limitations and Future Improvements

### Known Limitations
- **Snippet-level verification:** Evidence evaluation relies on Tavily search snippets rather than downloading full web pages; nuanced tables or long PDFs may require deeper extraction.
- **Keyword-based cross-session memory:** Cross-conversation retrieval uses SQL keyword matching rather than semantic embeddings, so synonyms without shared keywords may not match.
- **Sequential query execution:** Queries within a round run sequentially in `AtlasAgent` to keep error handling simple and respect conservative rate limits.

### Future Improvements
- **Parallel search execution** per round using a bounded `ThreadPoolExecutor` for lower multi-query latency.
- **Optional full-page extraction** (e.g., Tavily `extract` or selective content fetch) triggered only when a claim remains `Conflicting` or `Insufficient evidence`.
- **Source credibility weighting** (distinguishing primary documentation, peer-reviewed studies, and secondary blogs in the Evidence Ledger).
- **Exportable research reports** (Markdown / PDF export of the answer alongside the full Evidence Ledger and Sources appendix).
