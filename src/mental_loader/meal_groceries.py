"""Conservative comparisons between recipe needs and reported pantry amounts."""

import re
import unicodedata
from collections import defaultdict
from datetime import timedelta
from fractions import Fraction

from mental_loader.storage import now

UNITS = {
    "g": ("g", 1),
    "kg": ("g", 1000),
    "gram": ("g", 1),
    "grams": ("g", 1),
    "ml": ("ml", 1),
    "l": ("ml", 1000),
    "cups": ("cup", 1),
    "tins": ("tin", 1),
    "cans": ("tin", 1),
    "can": ("tin", 1),
    "cloves": ("clove", 1),
    "bags": ("bag", 1),
    "packs": ("pack", 1),
}


def item_key(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def quantity(text):
    text = re.sub(r"(?<=\d)(?=[¼½¾⅐⅑⅒⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞])", " ", text)
    text = unicodedata.normalize("NFKC", text).replace("⁄", "/").strip().lower()
    match = re.fullmatch(r"(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)(?:\s*([a-z]+))?", text)
    if not match:
        return None
    value, unit = match.groups()
    try:
        amount = sum(map(Fraction, value.split()))
    except (ValueError, ZeroDivisionError):
        return None
    base, scale = UNITS.get(unit, (unit or "", 1))
    return base, amount * scale


def amount_text(amount, unit):
    number = str(amount.numerator) if amount.denominator == 1 else str(amount)
    return f"{number} {unit}".strip()


def propose(meals, pantry, preferences, purchases):
    needs = defaultdict(list)
    for meal in meals:
        for item in meal["ingredients"]:
            needs[item_key(item["name"])].append(item)

    staples = {item_key(name) for name in preferences.get("usual_staples", [])}
    cutoff = (now() - timedelta(days=7)).isoformat()
    recent = {item_key(item["name"]) for item in purchases if item["bought_on"] >= cutoff[:10]}
    proposed = []
    for key, items in needs.items():
        amounts = [quantity(item["amount"]) for item in items]
        units = {amount[0] for amount in amounts if amount is not None}
        comparable = len(units) == 1 and all(amount is not None for amount in amounts)
        record = pantry.get(key)
        present = record and record["in_stock"]
        available = quantity(record["amount"]) if present else None
        current = present and (record["confirmed_at"] or "") >= cutoff
        note = ""
        selected = True
        if comparable:
            unit = next(iter(units))
            total = sum(amount[1] for amount in amounts)
            if current and available and available[0] == unit:
                total -= available[1]
                if total <= 0:
                    continue
            elif present:
                note = "Check pantry · amount unknown, old or in different units."
                selected = False
            amount = amount_text(total, unit)
        else:
            amount = " + ".join(dict.fromkeys(item["amount"] for item in items if item["amount"]))
            if present or len(items) > 1:
                note = "Check quantities before buying."
                selected = False
        if not record and (key in recent or key in staples):
            note = "Check pantry · recently bought or usually on hand."
            selected = False
        proposed.append(
            {
                "key": key,
                "name": items[0]["name"],
                "amount": amount,
                "note": note,
                "selected": selected,
                "state": "proposed",
            }
        )
    return sorted(proposed, key=lambda item: item["key"])
