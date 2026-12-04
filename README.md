# Penn State Engineering Engagement Navigator

An informational chatbot prototype that helps company representatives explore ways to engage with Penn State Engineering. Users ask questions in everyday language and receive concise explanations with links to relevant public university pages.

The primary topics are recruitment, career fairs, information sessions, capstone sponsorship, research partnerships, student-organization support, and continuing education. Coverage depends on the pages included in the local collection.

This README describes the code delivered in the **final quality patch and hide-partial patch**. It does not establish that those files, dependencies, or refreshed data are installed on a particular server.

## Current capabilities

- Answers company-facing questions using retrieved website passages.
- Combines semantic retrieval with keyword scoring and topic-specific source selection.
- Provides source links and supporting excerpts, with duplicate source URLs consolidated.
- Returns useful partial answers and clearly labeled general guidance when evidence is incomplete.
- Supports named-person contact and profile questions when the required records are indexed. Exact, unambiguous record matches can be answered without calling the language model.
- Distinguishes employer career fairs, tabling events, information sessions, and interview procedures to reduce mixing of unrelated requirements or prices.
- Supports date-window filtering for indexed event records with explicit dates; it is not a complete live events calendar.
- Records response timing and retrieval diagnostics for evaluation.
- Provides a repeatable collection preparation and selected-page refresh process.

The prototype does not register employers, submit applications, process payments, access private university records, or make commitments on Penn State's behalf. Each submitted question is processed independently; the backend does not send previous conversation turns to the model. Include the relevant topic or name again in follow-up questions.

## How an answer is produced

1. **Retrieve candidates.** MiniLM embeds the question. Chroma returns a bounded set of similar passages from the active local index.
2. **Add targeted candidates.** Where applicable, bounded URL-filtered index queries recover relevant operational pages that the first search missed. These queries reuse the question embedding. A cached name/date lookup also supports exact-person and event queries.
3. **Rank and select.** Keyword scoring runs over the candidate set, rather than scanning the full collection for every question. Rank fusion and topic rules select evidence and filter known workflow mismatches.
4. **Group evidence.** Passages from the same page share a source number and character budget. Broad engagement questions favor distinct recruitment, capstone, and research sources when available.
5. **Respond.** Exact contact/profile records may produce a direct response. Other supported questions use a single normal generation call to the configured OpenAI-compatible model endpoint. The system prompt requests a concise, company-facing answer and a supported next action.
6. **Check and display.** The backend normalizes numeric citations, rejects invalid citation markers, and checks generated emails, phones, currency amounts, supported date formats, and URLs against the cited excerpts. Unsupported sentences may be omitted while useful content is retained.

These checks do **not** establish that every claim is correct. A citation can point to a page that mentions a number without proving that the number applies to the requested activity. Prompt instructions and topic filtering reduce these errors; source review is still necessary.

The interface receives the completed response, rather than a streamed token-by-token answer. Internal decision labels such as `PARTIAL` are removed from answer text. The hide-partial patch also replaces the “Partial answer” badge with “Source-linked answer” or “Guidance,” while retaining useful uncertainty notes.

## Information preparation

The preparation pipeline is:

**Selected public pages → cleaned sections and records → searchable chunks → MiniLM embeddings → Chroma index**

- `web-scraper.py` crawls configured seed URLs with page/depth limits and produces scraped-page JSON plus a crawl report.
- `structured_scrape.py` preserves section boundaries and extracts supported contact/profile/event structures. Identity-bearing URL parameters, such as directory profile `q` values, are retained.
- `prepare_chunks.py` and `record_chunks.py` create text passages with source URLs, titles, identifiers, and available scrape timestamps. Structured contact cards are kept alongside longer detail passages.
- Ordinary chunk preparation defaults to 200 words with 40 words of overlap. The indexer may split passages further to fit MiniLM's token limits.
- `vector_search.py` builds a named collection and updates `vector_db/active_index.json`. Previous collections are retained for recovery.

The local corpus is a snapshot. The bot does not browse current websites while answering, and continuous updates are not implemented as an established capability. Rebuilding the index is a separate maintenance operation; changing the prompt does not add missing pages or correct stale records.

## Project components

| File | Purpose |
|---|---|
| `serve.py` | HTTP server, browser assets, API endpoints, and query logging |
| `app.html`, `chatbot.js`, `chatbot.css` | Browser interface assets |
| `answer.py` | Answer orchestration, evidence budgets, caching, and response metadata |
| `system_prompt.txt` | Audience, scope, source use, and response instructions |
| `hybrid_search.py` | Semantic candidates, keyword ranking, and evidence selection |
| `engagement_routing.py` | Topic detection, source recovery routes, and workflow filtering |
| `candidate_index.py` | Cached exact-name and event-date lookup |
| `person_lookup.py`, `retrieval_records.py` | Name matching and structured-record handling |
| `response_policy.py`, `answer_policy.py` | Citation/literal checks, source grouping, and response labels |
| `llm.py` | Configurable OpenAI-compatible model client |
| `response_cache.py` | Bounded in-memory response cache |
| `refresh_selected.py` | Refresh selected pages into a copy of the full scrape |
| `evaluate_feedback.py` | Replay representative questions against the running bot |
| `run_quality_tests.py` | Run backend regression checks without requiring pytest |

Keep these modules together when copying the application to another machine or building a container. Copying only `serve.py` and `answer.py` is insufficient.

## Local setup

Run commands from the project directory containing `serve.py` and `answer.py`.

Create and activate a virtual environment if one is not already configured:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

On Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Use the project's tested dependency versions. The supplied indexer specifies `chromadb==1.5.9`; the scraping tools additionally require `requests` and `beautifulsoup4`:

```bash
python -m pip install chromadb==1.5.9 requests beautifulsoup4
```

MiniLM downloads on first use. Discover's optional rendered scraper has separate Playwright/browser requirements; it is not required for ordinary indexed answers or the selected-page refresh helper.

### Configure the language model

Create `.env` beside `llm.py`. For the local Ollama model used during development:

```dotenv
NAVIGATOR_LLM_BASE=http://127.0.0.1:11434/v1
NAVIGATOR_LLM_MODEL=gemma3:4b
NAVIGATOR_LLM_KEY=ollama
NAVIGATOR_LLM_TIMEOUT=20
NAVIGATOR_LLM_ATTEMPTS=1
NAVIGATOR_LLM_MAX_TOKENS=200

NAVIGATOR_SEARCH_CANDIDATES=20
NAVIGATOR_TOP_K=5
NAVIGATOR_MAX_SOURCES=3
NAVIGATOR_SOURCE_CHARS=1000
NAVIGATOR_ANSWER_MODE=helpful
```

The client requires a nonempty key value even for a local endpoint; use the credentials appropriate to a remote provider. The base URL must expose the compatible `/chat/completions` endpoint. Explicitly set the model name rather than relying on the client's hosted-provider default.

Check that Ollama is already available and that the configured model is installed:

```bash
ollama list
```

If the model is absent, obtain it using your Ollama installation. If Ollama is not running, start it with `ollama serve`. A port-in-use error on 11434 commonly means an instance is already listening; do not start another instance unnecessarily.

Test the configured client independently:

```bash
python llm.py
```

### Build or use an index

If a complete, compatible `vector_db` already exists, use it. Otherwise, prepare and index your full scraped collection:

```bash
python prepare_chunks.py multi_seed_scrape_data.json --output chunks.json
python vector_search.py index chunks.json
```

Do not use a crawl report as input. `prepare_chunks.py` expects scraped page objects with `url`, `title`, and `content` fields.

Start the application:

```bash
python serve.py --port 8008
```

Open **http://localhost:8008/app.html**. Background warm-up loads the embedding model and lookup data; the first request can be slower while initialization completes.

### Containers and remote hosts

Inside a container, `127.0.0.1` refers to that container. Set `NAVIGATOR_LLM_BASE` to a model endpoint reachable from the chatbot container, and supply its environment variables through the deployment configuration.

The web process should run `python serve.py --host 0.0.0.0 --port 8008` with the intended port mapping. Check the actual Dockerfile/Compose configuration: an older repository Dockerfile starts `hybrid_search.py`, which is a search CLI, not the web server. Include all Python modules, `system_prompt.txt`, browser assets, and a compatible index or mounted database. This README does not assume a particular container name or network layout.

## Configuration and speed

| Setting | Current default | Effect |
|---|---:|---|
| `NAVIGATOR_SEARCH_CANDIDATES` | 20 | Main semantic candidate limit |
| `NAVIGATOR_TOP_K` | 5 | Passage limit used by the answer layer |
| `NAVIGATOR_MAX_SOURCES` | 3 | Unique source-page limit sent to the model |
| `NAVIGATOR_SOURCE_CHARS` | 1000 | Evidence characters per source page |
| `NAVIGATOR_LLM_MAX_TOKENS` | 200 | Requested model output-token cap |
| `NAVIGATOR_LLM_TIMEOUT` | 20 | Model HTTP timeout in seconds; not a total request deadline |
| `NAVIGATOR_LLM_ATTEMPTS` | 1 | Model HTTP attempt count |
| `NAVIGATOR_LLM_CONCURRENCY` | 1 | Concurrent model-generation slots |
| `NAVIGATOR_ANSWER_MODE` | `helpful` | Allows useful general guidance; `strict` requires cited evidence |
| `NAVIGATOR_RESPONSE_CACHE` | `1` | Set to `0` to bypass the response cache |

Actual environment variables override `.env`; `.env` values override code defaults. Restart the process after editing configuration or the system prompt.

Topic recovery adds at most four candidates through bounded index queries. Broad engagement requests use three one-result queries; narrow routed requests use one bounded query. No additional model-based reranker or verification generation is introduced. Exact-person lookup is a separate candidate path.

The response cache holds up to 128 entries for five minutes and includes the index revision, prompt, and relevant settings in its key. It is local to the process. Cached responses can be much faster than uncached requests; disable caching during latency evaluation.

Response speed depends on hardware, model loading, prompt size, provider availability, and concurrent demand. Raising a timeout can allow a response to finish but does not make inference faster. There is no guaranteed response-time target in this prototype.

## Refreshing the collection

For selected-page repairs, use the full existing scrape as input:

```bash
python refresh_selected.py --input multi_seed_scrape_data.json --output refreshed_scrape.json --seeds quality_seeds.json
python prepare_chunks.py refreshed_scrape.json --output refreshed_chunks.json
python vector_search.py index refreshed_chunks.json --db vector_db_quality_test
python answer.py "Who is Robert Rabb?" --db vector_db_quality_test --json
```

The helper prints progress, follows no links, excludes Discover, and preserves unselected pages. All selected fetches must succeed before it publishes the merged output. Failures produce a refresh report; the original input and index remain intact. A smaller seed list can isolate a failing page.

Inspect the new collection before replacing the server's `vector_db`. Stop the server, back up the current database, then activate the tested database and restart. Never replace a full index with an index built only from a directory test or a handful of refreshed pages.

For a new bounded crawl, supply an approved UTF-8 JSON array of seed URLs:

```bash
python -u web-scraper.py --seeds approved_seeds.json --max-pages 300 --max-depth 2 --output new_scrape.json --report new_report.json
```

The crawler can produce `.partial.json` when the crawl is incomplete. Review the report and coverage before treating any output as the complete collection. The standard crawl command does not merge with an older corpus automatically.

## API and diagnostics

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | HTTP process liveness; does not establish model/index readiness |
| `POST /ask` | Full structured answer, citations, evidence, status, and diagnostics |
| `POST /api/chat` | Widget-friendly response and source/passages data |

Example request body for `/ask`:

```json
{"question": "How can our company sponsor a capstone project?", "use_cache": false}
```

The server appends questions, answers, citations, timing, and diagnostics to `query_log.jsonl`. Generated answers may be sent with retrieved public passages to a remote provider if one is configured. This prototype is intended for public engagement information, not confidential company data. It is not a production-authenticated service.

## Evaluation

Run regression tests:

```bash
python run_quality_tests.py
```

With the server running, replay the 15 representative company questions:

```bash
python evaluate_feedback.py --base-url http://127.0.0.1:8008 --output feedback_results.json
```

The evaluation runner disables answer caching by default, prints progress, and saves each response with its supporting passages, timing, and advisory flags. It reports median and maximum response time, with errors counted separately. The first request may include cold-start costs.

For each question, review:

- Whether retrieval found useful information for the requested activity and audience.
- Whether the answer's claims are supported by the cited excerpts.
- Whether links are relevant, distinct, and still usable.
- Whether the next action is clear when supported.
- Whether ambiguity, insufficient evidence, and out-of-scope requests are handled honestly.
- Whether response time meets the team's agreed engineering specifications.

Automated flags are review aids, not an accuracy score. Include ambiguous requests and topics outside the collection. Acceptance thresholds must be agreed with the sponsor; this README assumes no numerical target.

The final-quality patch validation recorded **123 passed, 11 skipped, and 0 failed**. The skipped checks required unavailable scraper or native Chroma dependencies. The subsequent hide-partial patch passed six focused label/prose checks. These results are code regressions, not a benchmark of the deployed model or proof that every generated answer is correct.

## Troubleshooting

| Symptom | Check |
|---|---|
| `ModuleNotFoundError: response_cache` or another local module | Copy the complete patched backend and rebuild/restart the actual running deployment. Installing a similarly named package will not replace the missing project file. |
| Model timed out | Test `python llm.py`, endpoint reachability, model availability, and cold-start/hardware behavior. Inspect model logs before changing timeouts. |
| `/api/health` works but answers fail | Health is liveness only; verify the index and model separately. |
| Faculty member not found | Confirm the individual profile was scraped, produced a person record, and was indexed; a fetched directory landing page alone is insufficient. |
| Irrelevant sources | Inspect `search_stats`, routing diagnostics, and the actual retrieved excerpts. Add or refresh the operational page if it is missing. |
| A contact or fee sentence disappears | Check `claim_checks`; its literal value may not appear in the cited excerpt, or its citation may be invalid. |
| Old answer after changes | Restart the serving process, clear the displayed result, and test with `use_cache: false`. |
| No partial scrape file | Inspect the requested output filename and crawl report; a partial file is created only on the incomplete-crawl path. |

## Known limitations

Coverage and freshness are limited by the selected pages and the most recent successful rebuild. Extraction rules do not handle every page template. Name matching supports documented aliases but does not guarantee fuzzy matching or resolve every ambiguous identity. A research group's list of members does not establish each member's expertise in every listed topic.

General guidance is not a verified Penn State procedure. Literal checks and source links cannot detect all unsupported reasoning. The model may still omit details, misunderstand a question, or produce an incorrect claim. Broader coverage, transaction processing, production deployment, continuous updates, and ongoing operational support require separate work.
