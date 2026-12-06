# FLIPPY — Production Roadmap

_Last updated: 2026-04-07 (session 7)_

> **2026-12-06:** Direction changed. FLIPPY v2 focuses on skis, ski boots and snowboards with a staged pipeline. See [`docs/FLIPPY_V2_PLAN.md`](docs/FLIPPY_V2_PLAN.md). That plan replaces Phases 8–11 below.

## Goal

FLIPPY is a personal AI-powered arbitrage engine. It finds underpriced items on Facebook Marketplace (and eventually other platforms), evaluates them against real market data, and handles the early stages of the deal funnel autonomously — so the only thing left for the user is to show up and buy.

**North star:** Flippy does the intelligence. You do the transactions.

---

## Architecture

| Component | Where it runs | Role |
|---|---|---|
| **Frontend** | Railway (static service) | Vue 3 SPA — scanner/agent control, listings, inventory |
| **Backend API** | Railway (web service) | Django REST API — auth, CRUD, config, interactive AI |
| **Worker** | Local PC (home) | Playwright scraping + multi-tier analysis pipeline → DB |

---

## Architecture Decisions (Do Not Revisit)

- **Shared Postgres on Railway** — single source of truth; both Railway backend and local worker connect via `DATABASE_URL`
- **Worker is a standalone Python process** — imports Django models but doesn't run a web server
- **Worker polls for active scanners** on a configurable interval rather than receiving push commands
- **Single-user auth** — shared credentials for trusted friends; no SaaS. FB scraping personal use = minimal legal risk; commercial/SaaS = real target. Keep it personal.
- **No separate worker API** — frontend talks only to Railway backend; worker communicates solely through shared DB
- **AI split**: Worker handles all automated/batch AI calls. Backend handles interactive/real-time AI calls.
- **Backend is a pure API layer**: No Playwright, no scanning on Railway. All scraping in `worker/`.

---

## Phase Status

| Phase | Status | Description |
|---|---|---|
| 0 — Backend Cleanup | ✅ Done | Remove legacy agents, dead code |
| 1 — Pre-deployment UI | ✅ Done | Frontend restructure — all pages complete |
| 2 — Database | ✅ Done | Railway Postgres + env config |
| 3 — Auth | ✅ Done | Single-user login |
| 4 — Worker | ✅ Done | Standalone worker with 4-state heartbeat |
| 4.5 — Monorepo | ✅ Done | backend + frontend + worker in one repo |
| 5 — Deployment | ✅ Done | Railway backend + frontend |
| 6 — Domain | ✅ Done | flippybot.app DNS + HTTPS |
| 7 — Hardening | 🚧 In Progress | Rate limiting, Sentry, security headers |
| 8 — Intelligence v1 | 🚧 In Progress | Cost optimization, progressive pass 2, chat with listing |
| 9 — Mobile UI/UX | 🚧 In Progress | Full mobile optimization pass |
| 10 — Pipeline Upgrade | 🔲 Next | Fast scanning + priority queue + multi-tier LLM |
| 11 — Market Intelligence | 🔲 | eBay API + price knowledge base + local market history |
| 12 — Negotiation Layer | 🔲 | AI drafts first-contact messages + deal lifecycle tracking |
| 13 — Inventory & Portfolio | 🔲 | Track holdings, cash position, selling strategy |
| 14 — Platform Expansion | 🔲 | Craigslist + OfferUp scrapers, same pipeline |

---

## Phase 7 — Hardening 🚧

- [ ] Set `ALLOWED_HOSTS` to only Railway domain (no `*`)
- [ ] Add rate limiting to login endpoint (django-ratelimit or DRF throttling)
- [ ] Remove `ENABLE_SCANNER` from settings + Railway env vars
- [ ] Sentry free tier (`pip install sentry-sdk`, one line in settings)
- [ ] Archive old `AVECProductions/FLIPPY` and `AVECProductions/FLIPPY_FRONTEND` GitHub repos

---

## Phase 8 — Intelligence v1 🚧

### 8a — Progressive Pass 2 (description-first, then images)
**Goal:** Cut Pass 2 Gemini cost 50–80% by bailing before fetching images when text is enough to reject.

- [ ] Refactor `_fetch_listing_details` to return images lazily
- [ ] Add intermediate analysis steps: `analyze_text_only()` → `analyze_with_images(n)`
- [ ] Update `two_pass_analysis_service.py` to loop: text → image 1 → more, bail at each step
- [ ] Add `needs_more_images: bool` to agent response schema
- [ ] Update `LLMUsage` tracking to record step number

### 8b — Chat with Listing
**Goal:** User asks ad-hoc questions about a specific listing in the UI.

- [ ] Add `chat` action to `ListingViewSet` in backend
- [ ] Backend calls Gemini with listing context + user question
- [ ] Add chat UI to listing detail/card in frontend

### 8d — Ask Flippy (Natural Language Deal Search)

**Goal:** Ask Flippy questions across your entire listing database in plain English. "What are the best deals right now?", "Any GPUs worth looking at this week?", "What's my highest margin opportunity under $500?"

**Architecture:** Interactive, user-triggered → runs in **backend** (Railway).
- Chat input on the home dashboard (always visible, not buried in a listing)
- `POST /api/listings/ask/` with `{ question: str }`
- Backend fetches recent listings from DB: last 7 days, ordered by priority score / NOTIFY status
- Passes listing summaries as context to Gemini with the user's question
- Returns a natural language answer with specific listing callouts (title, price, URL)
- No conversation history for v1 — each question is stateless

**Gets smarter over time:**
- Phase 10: priority scores in DB mean "best deals" is a real ranked answer, not just recency
- Phase 11: eBay comps + local market data get injected too — "best margin" becomes genuinely calculated

**Todos:**
- [ ] Add `ask` action to `ListingViewSet`: fetch recent listings, build context, call Gemini, return answer
- [ ] Limit context to top 50 listings by score/recency (avoid token bloat)
- [ ] Add Ask Flippy input to `HomeView` — prominent, always visible
- [ ] Display response as formatted text with listing references (title + price + link)
- [ ] Add loading state (Gemini call takes 2–4s)

---

### 8c — Cross-Agent Routing
**Goal:** Good deals found by the wrong agent's scanner get re-routed to the right agent.

- [ ] Inject summary of other active agents into triage context
- [ ] Add optional `suggest_agent` to triage response schema
- [ ] Update `TwoPassAnalysisService` to dispatch re-routes (max 1 re-route per listing per cycle)

---

## Phase 9 — Mobile UI/UX 🚧

- [x] Header: `fixed` positioning + `pt-16` offset
- [x] Header: Flippy status sub-bar on mobile
- [x] Agents page: stacked card layout, always-visible query actions on mobile
- [x] AI Analysis modal: vertical stacking, single-column grid on mobile
- [x] Scan batch: compact inline stats row
- [x] Scanner control: Auto Mode first, unified status bar
- [x] Schedule window feature (6:30 AM–11:00 PM MST, owenlheron-only edit)
- [x] All dates/times in MST via `formatDateTimeMST` utility
- [x] ScanBatchView: remove back button, remove redundant stats, rename filters
- [x] HistoryView: mobile-friendly timestamp + stats layout
- [ ] ListingsView / ListingCard: verify no overflow issues on mobile

---

## Phase 10 — Pipeline Upgrade (Three-Thread Architecture + Priority Queue)

**Why this matters:** The current pipeline is single-threaded and sequential — scan, then triage, then deep analyze, repeat. The best deals go in hours. This phase separates the three concerns into independent threads connected by a shared priority queue, so each layer runs at its own pace and the deep analyzer is always working on the highest-value items first.

### Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  THREAD 1: Scanner                                          │
│  Runs N scanners on randomized intervals (8–14 min each)    │
│  Adds raw listings to the raw_queue                         │
│  Jitter prevents pattern detection by Facebook              │
└──────────────────────┬──────────────────────────────────────┘
                       │ raw listings
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  THREAD 2: Prioritizer (Middle Layer)                       │
│  Continuously drains raw_queue                              │
│  Tier 0: Rule filter (<1ms, no LLM)                         │
│    — duplicate check, price range, keyword blocklist        │
│  Tier 1: Fast score (Gemini Flash or local LLM, <3s)        │
│    — returns score 1–10 + one-line reason                   │
│    — goal is ranking, not analysis                          │
│  Inserts into priority_queue ordered by score DESC          │
└──────────────────────┬──────────────────────────────────────┘
                       │ scored + ranked listings
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  THREAD 3: Deep Analyzer                                    │
│  Continuously pops highest-priority item from queue         │
│  Runs current Pass 1 triage → Pass 2 deep analysis          │
│  Randomized delay between items (human-like pacing)         │
│  NOTIFY → draft message + alert                             │
└─────────────────────────────────────────────────────────────┘
```

### Key design decisions

- **Threads share a `PriorityQueue`** (Python `queue.PriorityQueue`) — thread-safe, no DB polling needed for the queue itself. The DB is still the source of truth for persistence.
- **Scanner thread uses per-scanner jitter**: each scanner fires on its own randomized interval (e.g. 8–14 min base ± random offset). 10 scanners won't all fire at once — they drift naturally.
- **Prioritizer is the cheap filter**: Tier 0 drops obvious junk for free. Tier 1 spends a tiny amount (Flash is ~$0.001/call) to rank, not decide. Deep analyzer only ever sees pre-ranked, pre-filtered items.
- **Deep analyzer runs continuously** with built-in randomized delay between items (5–15s jitter). It's never idle if the queue has items, but it doesn't hammer the API.
- **Deduplication**: listing `listing_idx` hash checked against DB — seen in last 48h? Skip entirely, never enters raw_queue.
- **Local LLM option for Tier 1**: if home PC has a GPU, Ollama + Mistral handles the fast-score pass for zero API cost. Falls back to Gemini Flash if not available.

### Todos

**Worker refactor:**
- [ ] Refactor `worker/main.py` into three thread classes: `ScannerThread`, `PrioritizerThread`, `AnalyzerThread`
- [ ] Add `raw_queue` (list) and `priority_queue` (`queue.PriorityQueue`) as shared state between threads
- [ ] Scanner thread: per-scanner randomized interval with ±3 min jitter, stagger startup so all 10 don't fire simultaneously
- [ ] Add deduplication check: skip any `listing_idx` seen in DB within last 48h before adding to raw_queue
- [ ] Prioritizer thread: implement Tier 0 rule filter (price range from agent config, keyword blocklist, duplicate check)
- [ ] Prioritizer thread: implement Tier 1 fast-score LLM call — minimal prompt, structured output `{score: int, reason: str}`
- [ ] Add `priority_score` + `priority_reason` fields to `Listing` model + migration
- [ ] Analyzer thread: pop from priority_queue, run existing Pass 1 → Pass 2 pipeline, randomized inter-item delay
- [ ] Thread supervisor: if any thread dies, log + restart it (don't take down the whole worker)
- [ ] Graceful shutdown: `SIGINT` drains in-progress items before exit

**Config:**
- [ ] Add `scan_interval_min` / `scan_interval_max` to `ScannerSettings` (default 8–14 min)
- [ ] Add `tier1_model` to `ScannerSettings`: `gemini_flash` | `local_ollama`
- [ ] Expose thread health in `WorkerStatus` — scanner / prioritizer / analyzer each report last-active timestamp
- [ ] Show per-thread status in `ScannerControlView` (all three dots, not just one)

**Ollama (optional, evaluate when building):**
- [ ] If home PC has GPU: `ollama pull mistral` + build `OllamaService` wrapper for Tier 1
- [ ] Benchmark: is local inference faster/cheaper than Gemini Flash for the scoring pass?
- [ ] If no GPU or local is slower: Gemini Flash is fine, Tier 1 cost is negligible at this volume

---

## Phase 11 — Market Intelligence Layer

**Why this matters:** Gemini's training data goes stale. eBay prices shift weekly. Right now Flippy estimates resale value from memory. This phase gives it real, current market data — and builds a local price history so it learns your specific market over time.

### 11a — eBay Sold Price Integration

eBay has a legitimate Browse API (no scraping, no ToS issues). Query it at analysis time, cache results.

**New model: `MarketPrice`**
```
item_keywords: str        # normalized search terms
platform: str             # 'ebay', 'facebook_local'
avg_sold: decimal
low_sold: decimal
high_sold: decimal
sample_size: int
last_fetched: datetime
```

- [ ] Register eBay developer account + get Browse API credentials
- [ ] Build `EbayPriceService`: given item title/keywords → returns sold price stats
- [ ] Cache results in `MarketPrice` table (refresh if > 48h old)
- [ ] Inject eBay comps into Pass 2 analysis prompt: "eBay recent sold: avg $X, range $Y–$Z (N sales)"
- [ ] Surface eBay comps in listing detail UI

### 11b — Local Market History

Track what Flippy has seen locally over time. Over weeks, this becomes more accurate than eBay comps for your specific market.

**New model: `LocalMarketObservation`**
```
item_keywords: str
asking_price: decimal
listing_appeared_at: datetime
listing_disappeared_at: datetime   # proxy for sold/removed
days_on_market: int                # derived
scan_batch: FK
```

- [ ] After each scan, record new listings as `LocalMarketObservation`
- [ ] Background job: check if previously seen listings have disappeared (likely sold)
- [ ] Calculate `days_on_market` when a listing disappears — fast disappearance = strong demand
- [ ] Build retrieval helper: "what does this category sell for locally, how fast does it move?"
- [ ] Inject local velocity data into analysis prompt: "Local market: similar items sell in avg 3.2 days"

### 11c — Knowledge Base UI

- [ ] Add "Market Intelligence" section to frontend
- [ ] Browse cached eBay price data by category
- [ ] View local market observations — what's moved fast, what's sat
- [ ] Agent-level price history: what has this agent flagged, what were the outcomes

---

## Phase 12 — Negotiation & Deal Lifecycle

**Why this matters:** Right now Flippy ends at NOTIFY. The deal funnel doesn't stop there — you still have to reach out, vet the seller, and confirm the item is real and still available. This phase extends Flippy's intelligence into that gap.

### 12a — First Contact Message Drafting

After NOTIFY, Flippy drafts a tailored opening message in your voice. You review and send (copy-paste — no automated FB sending, ever). Keeps you from writing the same message 20 times.

- [ ] After deep analysis NOTIFY result, generate draft message via Gemini
- [ ] Prompt includes: item details, your target price, your personality/tone (configurable)
- [ ] Show draft message prominently in listing detail UI with copy button
- [ ] User can edit before sending

### 12b — Deal Status Tracking

Track each deal from NOTIFY through outcome. Gives you data on what's converting and filters out dead leads.

**New model: `DealStatus`**
```
listing: FK
status: enum [notified, contacted, responding, meeting_set, bought, passed, no_response, too_expensive]
notes: str
contacted_at: datetime
outcome_at: datetime
purchase_price: decimal
```

- [ ] Add `DealStatus` model + migration
- [ ] Add deal tracking UI to listing cards (quick status buttons)
- [ ] "Mark as contacted" → starts no-response timer (24h default)
- [ ] If no response in 24h → auto-mark `no_response`, archive from active queue
- [ ] Surface deal funnel stats: X notified → Y contacted → Z bought this week

### 12c — Listing Staleness Detection

If a listing disappears from Marketplace before you act on it, Flippy should tell you it's gone.

- [ ] Worker checks NOTIFY listings on each scan cycle to see if they're still live
- [ ] If gone → mark listing `status = 'sold_or_removed'` + notify user
- [ ] Surface "still available" / "gone" badge in listing UI

---

## Phase 13 — Inventory & Portfolio Intelligence

**Why this matters:** At scale you're running capital. You need to know what you own, what it's worth, how liquid you are, and what to sell next.

### 13a — Inventory Tracking

- [ ] New model: `InventoryItem` (item, purchase price, purchase date, condition, photos, status: holding/listed/sold)
- [ ] Link `InventoryItem` to the source `Listing` record when bought via Flippy
- [ ] Add Inventory view to frontend
- [ ] Track: cost basis, estimated current value (from `MarketPrice` data), days held

### 13b — Cash Position & Deal Sequencing

- [ ] Add `cash_available` to user settings (manually updated)
- [ ] When Flippy finds a NOTIFY deal, show: "You have $X available — this deal costs $Y"
- [ ] If multiple NOTIFY deals, rank by ROI and flag which ones fit within available capital
- [ ] "Deal queue": ordered list of active NOTIFY items ranked by margin × confidence × days available

### 13c — Selling Assistant

When you're ready to sell, Flippy knows what you have and what the market is doing.

- [ ] Draft eBay listing copy from inventory item details + photos
- [ ] Suggest optimal asking price based on current eBay sold comps
- [ ] Track items listed for sale + when they sold + actual sale price
- [ ] Build out actual ROI tracking: purchase price → sale price → profit per item

---

## Phase 14 — Platform Expansion

**Goal:** Same intelligence layer, more data sources. Each new platform is just a new scraper feeding the same pipeline.

### 14a — Craigslist
- [ ] Add Craigslist scraper to worker (Playwright, search page + listing detail)
- [ ] Map Craigslist listing fields to `Listing` model (`source` field to distinguish platform)
- [ ] Add `source` filter to listings UI

### 14b — OfferUp
- [ ] Evaluate OfferUp scrapeability (mobile-first, may need mobile UA emulation)
- [ ] Same mapping + pipeline as Craigslist

### 14c — Geographic Expansion
- [ ] Support scanning multiple metro areas per scanner (already partially supported via location list)
- [ ] Add city-level filter to listings UI
- [ ] Surface geographic arbitrage: "This item is $400 in Denver, $900 avg on eBay nationally"

---

## Active Todos (phase 7/8/9 wrap-up)

- [ ] Phase 7: Rate limiting on login endpoint
- [ ] Phase 7: Sentry error monitoring
- [ ] Phase 7: Remove `ENABLE_SCANNER` from settings + Railway env vars
- [ ] Phase 7: Archive old GitHub repos
- [ ] Phase 8a: Progressive Pass 2 (description-first)
- [ ] Phase 8b: Chat with listing
- [ ] Phase 8c: Cross-agent routing
- [ ] Phase 9: ListingsView / ListingCard mobile verification
- [ ] Push migration 0023 to production (fixes schedule defaults on Railway DB)
- [ ] Restart local worker to pick up schedule enforcement code

---

## Recently Completed

- [x] Schedule window feature: restrict auto scans to 6:30 AM–11:00 PM MST; owenlheron-only edit; enforced in worker
- [x] Timezone: all dates/times display in MST via `formatDateTimeMST`
- [x] Unified status bar on scanner page (worker status + task status merged)
- [x] ScanBatchView: removed back button, removed redundant stats row, renamed filter buttons
- [x] HistoryView: mobile-responsive timestamp + inline stats on mobile
- [x] Migration 0023: data migration to fix production schedule defaults
- [x] Phase 9 mobile pass: fixed header, status bar, agent cards, query rows, AI modal, scan batch metrics
- [x] Phase 6: `flippybot.app` DNS + HTTPS on Railway
- [x] Phase 4.5: FlippyBot monorepo at `AVECProductions/FlippyBot`
- [x] Phase 4: Worker with 4-state heartbeat (standby/waiting/scanning/offline)
- [x] Phase 3: JWT auth, login page, router guards
- [x] Phase 5: Railway backend + frontend deployed
