"""Schemas (Pydantic → Gemini structured output) and prompts for each AI stage."""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel

CategoryLit = Literal["ski", "ski_boot", "snowboard", "bundle", "other"]

MARKET_CONTEXT = """\
You work for a one-person used snow-gear flipping business in Colorado (Front Range +
I-70 corridor). The business buys underpriced skis, ski boots and snowboards on Facebook
Marketplace and resells them locally (Marketplace, local ski swaps) for profit.
Out of scope: clothing/outerwear, helmets, goggles, gloves, roof racks, bags, sleds,
skates, snowshoes, and anything that isn't skis, ski boots or snowboards (bindings only
count when mounted on/included with skis or boards).

What resells well here: modern (roughly last ~8 years) all-mountain/freeride/touring skis
and boards from recognized brands (Volkl, Atomic, Salomon, Nordica, Blizzard, Rossignol,
K2, Black Crows, DPS, Faction, Armada, Line, Moment, 4FRNT, Icelantic, Head, Elan,
Fischer, Dynastar; Burton, Lib Tech, GNU, Never Summer, Jones, Capita, Ride, Arbor,
Yes, Rome, K2; boots: Tecnica, Lange, Salomon, Atomic, Nordica, Rossignol, Dalbello,
Full Tilt, Scarpa, Dynafit), touring/splitboard setups, and premium bindings
(Pivot/Look, Marker Duke/Jester/Griffon, Salomon/Atomic Shift, Tyrolia, Kingpin, Union).
Common adult lengths (skis ~165–190cm, boards ~150–165cm) and boot sizes (mondo
25.5–28.5) sell fastest.
What sells poorly: kids/junior gear (low value, but sometimes fast), very old/straight
skis, rental-fleet gear, damaged gear (core shots, delamination, cracked shells,
broken edges), packed-out boot liners, odd sizes, unbranded/department-store gear.
"""

# ─── Prioritizer (batched, title-only) ────────────────────────────────────────


class TriageItem(BaseModel):
    idx: int
    category: CategoryLit
    brand: str
    model_guess: str
    is_kids: bool
    priority: int
    reason: str


class TriageBatch(BaseModel):
    items: List[TriageItem]


TRIAGE_SYSTEM = MARKET_CONTEXT + """
TASK: Rank raw Marketplace search results so the most promising flips get looked at first.
You only see title, asking price and city. For each listing return:
- category: ski | ski_boot | snowboard | bundle (several items, e.g. skis+boots or a lot)
  | other (anything out of scope — including clothing, helmets, racks, "wanted"/ISO posts)
- brand / model_guess: best guess from the title ("" if unknown)
- is_kids: true for kids/junior/youth/toddler gear or obviously child sizes
- priority 0–100: how likely this is a PROFITABLE flip × how big the profit could be.
  Think: what does this usually resell for used in Colorado vs. the asking price?
  90+ = clearly underpriced desirable gear; 60–89 = likely deal, worth a look;
  35–59 = maybe, needs details; <35 = unlikely (fairly priced, low value, kids, junk);
  0 for category "other".
  Vague titles with a low price (e.g. "Salomon skis $40") deserve a look (40–60):
  sellers who don't know what they have are where deals come from.
  Free items in scope: priority >= 50.
- reason: one short sentence.
Return exactly one item per input idx.
"""


def triage_prompt(rows: List[dict]) -> str:
    lines = ["LISTINGS:"]
    for r in rows:
        lines.append(f'{r["idx"]}. "{r["title"]}" | asking: {r["price"]} | {r["city"]} | '
                     f'found via search: {r["search"]}')
    return "\n".join(lines)


# ─── Identifier (one listing, text + photos) ──────────────────────────────────


class Includes(BaseModel):
    bindings: bool
    bindings_model: str
    boots: bool
    poles: bool
    other: str


class Identification(BaseModel):
    category: CategoryLit
    is_kids: bool
    is_multi_item: bool
    brand: str
    model: str
    model_year_min: Optional[int]
    model_year_max: Optional[int]
    size_cm: Optional[int]
    boot_mondo: Optional[float]
    size_text: str
    gender: Literal["mens", "womens", "unisex", "kids", "unknown"]
    includes: Includes
    condition_grade: Literal["A", "B", "C", "D", "?"]
    condition_notes: str
    red_flags: List[str]
    catalog_match_id: Optional[int]
    retail_price_new_usd: Optional[int]
    id_confidence: int
    priced_separately: bool = False
    item_asking_usd: Optional[int] = None


IDENTIFY_SYSTEM = MARKET_CONTEXT + """
TASK: Identify exactly what this listing is, from the title, description, page text and
photos. Be precise and conservative.
- brand: canonical spelling (Volkl, Salomon, Rossignol, Black Crows, Lib Tech, ...).
- model: the specific model WITHOUT size or year, e.g. "Mantra M6", "Bent 110",
  "QST 98", "Custom Camber", "Mach1 130". "" if truly unknown.
- model_year_min/max: plausible production years from graphics/specs/description; null if unknown.
- size_cm: ski/board length in cm. boot_mondo: boot mondopoint (convert US sizes:
  men's US 9 ≈ 27.0, women's US 8 ≈ 25.0). size_text: size as written.
- FIRST decide what the asking price actually buys. Sellers often post several items in
  one listing with a separate price for each ("Excavator 154 - $300, Alchemist 163 - $350"),
  or tiered prices ("$450 skis only, $850 with bindings"). Then:
  - priced_separately: true. The listing's asking price does NOT buy everything shown.
  - Identify ONLY the item/package the asking price buys: the one whose stated price
    equals the asking price; if none matches, the one that best fits the title and first
    photo. NEVER pick the most valuable item just because it is in the listing.
  - item_asking_usd: the seller's stated price for the item you identified, when the
    description states one (e.g. 350 for the Alchemist); null if no price is stated for it.
  - includes: only what that price includes ("$450 skis only" → bindings false).
  - Mention the other items briefly in condition_notes.
  Otherwise priced_separately false and item_asking_usd null.
- is_multi_item: the asking price buys several pairs/boards or a lot together
  ("$150 takes all"); then describe the most valuable item in brand/model and list the
  rest in includes.other.
- includes: bindings (and model if stated/visible), boots, poles, other.
- condition_grade from photos + text: A like new / barely used, B good with normal wear,
  C well used (base scratches, edge rust, topsheet chips), D damaged (core shots,
  delam, cracked shell/cuff, broken edges, packed-out liners). "?" if unclear.
- red_flags: e.g. "rental fleet", "possible delamination", "no photos of base",
  "bindings not indemnified/very old", "shipping only", "trade only",
  "stock/catalog photos", "seller out of town / asks for deposit".
  A low price alone is NOT a red flag — cheap motivated sellers are the point.
- catalog_match_id: if one of the KNOWN CATALOG ITEMS is the same product (same
  brand+model, overlapping years), return its id; otherwise null.
- retail_price_new_usd: approximate MSRP when new, if you know it.
- id_confidence 0–100: how sure you are of brand+model+size.
"""


def identify_prompt(*, title: str, price: str, city: str, condition: str, description: str,
                    page_text: str, brand_field: str, catalog: List[dict]) -> str:
    cat_lines = "\n".join(
        f'  id={c["id"]}: {c["label"]}' for c in catalog) or "  (none yet for this brand)"
    return f"""LISTING
Title: {title}
Asking price: {price}
City: {city}
Condition (seller-selected): {condition or "n/a"}
Brand field: {brand_field or "n/a"}
Description:
{description or "(none)"}

Raw page text (may contain extra details; ignore site chrome and seller reviews):
{page_text[:3000]}

KNOWN CATALOG ITEMS (same brand/category):
{cat_lines}

Photos of the listing are attached (if any)."""


# ─── Valuator (one listing, identification + comps) ───────────────────────────


class Valuation(BaseModel):
    resale_value_usd: int
    quick_sale_usd: int
    sell_days_estimate: int
    demand: Literal["high", "medium", "low"]
    confidence: int
    reasoning: str


VALUE_SYSTEM = MARKET_CONTEXT + """
TASK: Estimate what this exact item (this condition, this size, with what's included)
would realistically SELL for used, locally in Colorado, listed during ski season
(Nov–Mar), by a seller who prices it fairly and is willing to wait ~2 weeks.
- resale_value_usd: that realistic fair-market sale price.
- quick_sale_usd: price that would sell within ~3 days.
- sell_days_estimate: days to sell at resale_value_usd.
- demand: high / medium / low for this item locally.
- confidence 0–100 in your resale estimate (lower for obscure models, bundles,
  unclear condition, unknown size).
- reasoning: 1–3 sentences; cite the comps if provided.
Do NOT anchor on the asking price — the point is to find mispriced listings.
Used gear typically sells for 30–65% of MSRP depending on age, condition and demand;
bindings add value only if modern and in good shape.
"""


def value_prompt(*, ident: dict, title: str, asking: str, local_comps: dict) -> str:
    comps = "none yet"
    if local_comps.get("n"):
        comps = (f'{local_comps["n"]} local asking prices for this model/size: median '
                 f'${local_comps["median"]:.0f} (range ${local_comps["min"]:.0f}–${local_comps["max"]:.0f}). '
                 f"Asking prices run ~10–15% above actual sale prices.")
    return f"""ITEM (identified)
{ident}

Original listing title: {title}
Asking price: {asking}  (for context only — do not anchor on it)
Local comps: {comps}"""
