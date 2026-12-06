"""
Cheap scrape-time relevance filter: is this card plausibly snow gear?

Facebook pads search results with unrelated "more listings" filler after the
real matches. This drops the obvious junk before it hits the DB. It is meant
to be generous (false positives are fine — the Prioritizer rejects them);
false negatives lose deals, so err on the side of keeping.
"""
import re

_TERMS = [
    # generic gear words
    r"skis?", r"skiing", r"snow\s?boards?", r"splitboard", r"bindings?", r"mondo(point)?",
    r"\bdin\b", r"twin\s?tips?", r"freeride", r"backcountry", r"touring", r"telemark", r"tele",
    r"boa",
    # ski brands
    r"atomic", r"salomon", r"solomon", r"rossignol", r"rossi", r"v[oö]lkl", r"volkl", r"nordica",
    r"k2", r"blizzard", r"dynastar", r"elan", r"fischer", r"tecnica", r"lange", r"dalbello",
    r"full\s?tilt", r"scarpa", r"black\s?crows?", r"faction", r"armada", r"4frnt", r"icelantic",
    r"moment", r"dps", r"j\s?skis", r"liberty", r"k[aä]stle", r"st[oö]ckli", r"head\s+(skis?|kore|supershape)",
    r"line\s+(skis?|sakana|blend|vision|pandora|chronic)", r"marker", r"tyrolia", r"look\s+pivot",
    r"shift\s+mnc", r"kingpin", r"dynafit", r"g3", r"roxa", r"k2\s+mindbender",
    # snowboard brands
    r"burton", r"never\s?summer", r"lib\s?tech", r"gnu", r"capita", r"jones", r"arbor", r"yes\.",
    r"rome\s+(sds|snowboards?)", r"union\s+(bindings?|force|strata)", r"flux", r"nitro",
    r"thirty\s?two", r"32\s+(lashed|tm|stw)", r"ride\s+(anthem|lasso|fuse|trident|snowboards?|bindings?|c\d)",
    r"bataleon", r"rossignol", r"salomon",
]

_PATTERN = re.compile(r"\b(?:" + "|".join(_TERMS) + r")\b", re.IGNORECASE)


def is_snow_gear_title(title: str) -> bool:
    return bool(_PATTERN.search(title or ""))
