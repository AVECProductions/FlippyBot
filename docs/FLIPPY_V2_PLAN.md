# FLIPPY v2 — Snow Gear Deal Engine

_Drafted: 2026-12-06_

## Goal

Find the most profitable used **skis, ski boots, and snowboards** on Facebook Marketplace along the Colorado Front Range + I-70 corridor, and get the best ones in front of the user within ~10 minutes of being listed.

v2 replaces v1's "agent per query, two-pass yes/no" model with a **staged pipeline** that (a) scrapes fast, (b) spends AI effort in priority order, (c) identifies every listing as a specific product, and (d) ranks deals by **expected dollar profit × confidence**.

Over time the identification + price history becomes the real asset: a local catalog of what every ski/boot/board model actually sells for.

---

## Decisions (from grill session, 2026-12-06)

| Topic | Decision |
|---|---|
| Codebase | **Evolve in place.** Keep auth, Railway deploy, Postgres, Playwright login/session code, frontend shell. Replace the pipeline; add a new `gear` Django app. |
| Launch scope | **Skis, ski boots, snowboards.** Outerwear later (fakes + condition-from-photos make it harder). Snowboard boots/bindings ride along with boards when bundled. |
| Comps | **Own data first, eBay sold second.** Every scraped listing feeds local price history; eBay sold comps added for well-known models. |
| Ranking | **Absolute expected profit × confidence**, adjusted for freshness and pickup distance. |
| Models | **Gemini Flash** for all automated high-volume steps (existing key). **Claude Code** (local, subscription) for low-volume high-judgment work + analytics. |
| Latency | **< ~10 min** from listing to alert for top deals. Push notifications (ntfy or Pushover), email as fallback. |
| Geography | Denver, Boulder, Fort Collins, Colorado Springs, and I-70 mountain towns. Distance is a cost in the deal math. |
| v1 data | **Archive.** v1 tables stay read-only. Bike agents turned off. v2 tables start clean. |

---

## Architecture

All services run in the **local worker** (home PC) as independent loops in one process (threads) — or separate processes later if needed. They never talk to each other directly. **Postgres is the queue**: each listing carries a `stage` and a `priority`, and each service claims work with:

```sql
SELECT ... FROM gear_listing
WHERE stage = %s
ORDER BY priority DESC, first_seen_at
LIMIT %s
FOR UPDATE SKIP LOCKED;
```

That gives crash-safety (restart = resume), visibility (the UI can show the queue), and no new infrastructure.

```
┌────────────┐  stage=raw   ┌─────────────┐ stage=queued ┌───────────┐ stage=enriched ┌────────────┐ stage=identified ┌───────────┐ stage=judged
│ 1 Scraper  │ ───────────▶ │ 2 Prioritizer│ ───────────▶ │ 3 Enricher│ ─────────────▶ │ 4 Identifier│ ──────────────▶ │ 5 Valuator│ ──────────▶ 6 Best Deals + Alerts
└────────────┘              └─────────────┘   (or        └───────────┘                └────────────┘                  └───────────┘
  search cards only           rules + Flash    stage=      detail page:                 → CatalogItem                   comps → expected
  every 3–5 min, jittered     score 0–100      skipped)    desc, all photos,            (brand/model/year/              profit, confidence
                                                           seller, posted time          size) + condition
```

Plus two side loops:
- **Recheck loop** — revisits judged/top listings to detect price drops and sold/removed (feeds price history + "time to sell" data).
- **Claude Code jobs** — scheduled locally (see below).

### 1. Scraper — "get it in the door"
- Playwright, reuses v1 login/session handling.
- Runs a set of **search definitions** (query + location + price band), e.g. `skis` / `ski boots` / `snowboard` / brand queries (`volkl`, `atomic bent`, `burton custom`…) across the target cities.
- Scrapes **search result cards only**: FB item ID, title, price, city, thumbnail, URL. No detail pages here — that's what keeps it fast.
- Interval 3–5 min per search, **randomized jitter**, staggered so searches drift apart. Global rate cap to limit FB detection.
- **Dedupe on FB item ID** (v1 has no stable external ID — this is new). Seen before → update `last_seen_at` and record a price change if any; never re-queue.
- Uses the "find first $ part" card parsing fix from the uncommitted v1 change.

### 2. Prioritizer — "what deserves attention first"
- **Tier 0, rules (free):** drop obvious junk — kids' gear below a size threshold (configurable), "wanted/ISO" posts, rentals, price $0/$1 placeholders, keyword blocklist, out-of-range cities.
- **Tier 1, Gemini Flash (batched, ~20 cards/call):** from title + price + thumbnail, return `category`, a rough `brand/model guess`, and a `priority 0–100` meaning "how likely is this a profitable deal". Goal is ranking, not deciding.
- If a cheap catalog match is already possible from the title (known model + known median price), use it to boost priority directly.
- Below a threshold → `stage=skipped` (kept for price history, never enriched).

### 3. Enricher — "get the full picture"
- Pops the highest-priority `queued` listing. Opens the detail page: full description, **all** photos, seller name/join date/rating, posted time, condition field, delivery/shipping flags.
- Randomized 5–15 s delay between detail fetches. Concurrency 1 (FB safety) to start.
- Photos stored as URLs (download/cache only for top deals, later).

### 4. Identifier — "what exactly is this"
- Gemini Flash with description + up to N photos (start text-first; add photos only if identification confidence is low — this is v1's Phase 8a idea, applied here).
- Output (structured JSON, use Gemini response schema — no more "Extra data" parse failures):
  - `category`: ski | ski_boot | snowboard | bundle
  - `brand`, `model`, `model_year` (or year range), `size` (ski/board length cm; boot mondopoint + flex), `gender`, `includes` (bindings model, boots, poles)
  - `condition`: grade A–D + notes (base/edge damage, delam, core shots, shell cracks, liner packed out)
  - `id_confidence` 0–100
- Matches to or creates a **CatalogItem**. New/uncertain catalog entries are flagged for Claude Code review.

### 5. Valuator — "is it a good deal"
- Pulls comps for the CatalogItem (and near neighbours: adjacent years, adjacent sizes):
  1. **Local history** — asking prices of the same model in our DB, and *time-to-disappear* as a sale proxy.
  2. **eBay sold** — when we have API access + enough volume for the model (Phase C).
  3. **Model prior** — Flash's estimate, only when nothing else exists; tagged as low confidence.
- Computes:
  - `est_resale_value` (local pickup price, condition-adjusted)
  - `est_profit = est_resale_value − asking_price − fees − pickup_cost(distance)`
  - `confidence` (blend of id_confidence, comp count, comp spread)
  - `sell_speed` hint (popular length/size? in-season?)
  - `deal_score = est_profit × confidence × freshness_decay` — this is the Best Deals sort key.
- Seasonality factor: resale assumes selling in-season (Nov–Mar); buying in spring/summer gets credit for holding period.

### 6. Best Deals + Alerts
- **Best Deals view** (new home screen): ranked by `deal_score`, filters for category, size, city, max price, "still live". Each row: photo, product identity, asking vs. est. value, est. profit, confidence, age, distance.
- **Alerts:** push when `est_profit ≥ $X` and `confidence ≥ Y` (user-configurable). Includes link, one-line why, and comps summary.
- **Recheck:** top deals rechecked every ~30 min; mark `sold_or_removed`; record final asking price + days live → feeds local comps.

---

## Where Claude Code fits

Runs on the home PC on a schedule (Windows Task Scheduler / `claude -p` scripts), against the DB via the existing `mcp/SQL-MCP` (or a small read-mostly DB MCP). Low call volume, high judgment:

| Job | Cadence | What it does |
|---|---|---|
| **Top-deal review** | 2–3×/day | Reviews top ~15 by deal_score; writes a short verdict + adjusts confidence; catches what Flash got wrong. |
| **Catalog curator** | Daily | Merges duplicate CatalogItems ("Volkl M6 Mantra" vs "Mantra M6"), fills in MSRP/year data, reviews flagged uncertain identifications. |
| **Market report** | Weekly | Which models/sizes moved fastest, price trends, where margins are. |
| **Ad-hoc analytics** | On demand | "What's my best margin under $400?", "Which brands sit unsold longest?" |
| **Prompt tuning** | As needed | Reads misses (user-dismissed alerts, deals that were actually bad) and proposes prompt/rule changes. |

Rule of thumb: if it runs per listing, it's Gemini Flash. If it runs per day, it can be Claude Code.

---

## Data Model (new `gear` app)

```
SearchDefinition   query, category, locations[], min/max price, enabled, interval_min, last_run_at
GearListing        fb_item_id (unique), url, title, asking_price (Decimal), city, distance_mi,
                   thumb_url, stage, priority, first_seen_at, last_seen_at, posted_at,
                   description, photos[], seller{}, raw_condition,
                   catalog_item FK (null), size, condition_grade, condition_notes, includes{},
                   id_confidence, est_resale_value, est_profit, confidence, deal_score,
                   status (live | sold_or_removed), removed_at,
                   user_action (none | dismissed | contacted | bought | passed)
PriceObservation   listing FK, price, observed_at        ← every price seen, incl. drops
CatalogItem        category, brand, model, model_year_min/max, sizes_known[], msrp,
                   aliases[], needs_review, notes
CompSnapshot       catalog_item FK, size_bucket, source (local|ebay|prior), median, p25, p75,
                   n, avg_days_to_sell, computed_at
PipelineEvent      listing FK, stage_from, stage_to, service, tokens, cost, ms, error, at
AlertRule          category, min_profit, min_confidence, channels[], enabled
```

- Reuse `LLMUsage` for cost tracking (add `service` field), `WorkerStatus` for heartbeat (one row per service loop).
- `PipelineEvent` replaces scattered logging and powers a "pipeline health" panel.
- Index on `(stage, priority DESC)` for the queue claims.

---

## Build Phases

### Phase A — Foundation (get listings flowing)
- [ ] Commit pending v1 fixes (`close_old_connections`, card price parsing, GAMEPLAN)
- [ ] Turn off bike agents; mark v1 pipeline legacy
- [ ] Create `gear` app + models + migrations
- [ ] Scraper service: SearchDefinitions, card scraping, FB item ID dedupe, PriceObservation, jitter
- [ ] Worker runs services as loops with per-service heartbeat; DB-claim helper (`SKIP LOCKED`)
- [ ] Log rotation for `worker.log` (currently 187 MB)
- [ ] Seed SearchDefinitions for skis/boots/boards × target cities
- **Done when:** raw listings for all three categories accumulate continuously with no duplicates.

### Phase B — Intelligence pipeline
- [ ] Prioritizer (rules + batched Flash scoring)
- [ ] Enricher (detail page fetch, priority order)
- [ ] Identifier (structured output, CatalogItem match/create, condition grading)
- [ ] Valuator v1 (local comps + model prior, deal_score)
- [ ] Gemini structured-output schemas everywhere (kills JSON parse errors)
- **Done when:** listings flow raw → judged automatically and deal_score looks sane on spot checks.

### Phase C — Surface it
- [ ] Best Deals view (new home), listing detail with comps breakdown
- [ ] Queue/pipeline health panel (counts per stage, throughput, cost/day)
- [ ] Push alerts (ntfy/Pushover) + AlertRule settings; email fallback
- [ ] User actions (dismiss / contacted / bought / passed)
- [ ] Recheck loop (sold/removed, price drops)
- **Done when:** a real good deal reaches the user's phone within ~10 min of posting.

### Phase D — Claude Code layer
- [ ] DB access for Claude Code (SQL-MCP or read-mostly MCP with write access to review fields only)
- [ ] Top-deal review, catalog curator, weekly market report scripts + schedule
- **Done when:** daily review runs unattended and the catalog stays clean.

### Phase E — Market data depth
- [ ] eBay sold comps for well-known models
- [ ] Seasonality model from accumulated local history
- [ ] Catalog browser UI (models, price history charts)

### Later
- Outerwear (with authenticity checks), snowboard bindings/boots as standalone, more regions, seller message drafting, inventory/ROI tracking (v1 Phases 12–13 carry over).

---

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| FB detects faster scraping | Jitter, global rate cap, cards-only scraping, single detail-fetch concurrency, back off on login challenges. |
| Bad identification → bad valuations | `id_confidence` gates confidence; Claude Code reviews top deals and uncertain catalog entries; user feedback loop. |
| Thin comps early on | Model prior marked low-confidence; history accumulates fast at 3–5 min scraping. It's December — prime season to collect asking-price data. |
| Asking price ≠ sold price | Use time-to-disappear + final asking price as sale proxy; calibrate against eBay sold where available. |
| Home PC downtime | DB-as-queue resumes cleanly; heartbeat shows offline in UI. |
| Claude subscription limits / terms | Claude Code only for low-volume jobs; pipeline never depends on it. |

---

## Open Questions (decide during build)
- Alert thresholds to start (suggest: est_profit ≥ $150 and confidence ≥ 60).
- Exact size cutoffs for "kids' gear" filter.
- Push provider: ntfy (free, self-serve) vs Pushover (one-time $5, polished).
- Whether to cache photos for top deals (listings disappear; photos help later calibration).
