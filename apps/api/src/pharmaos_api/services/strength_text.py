"""Read a pack-printed strength and compare two of them.

The catalog stores strength as free text exactly as the pack prints it
("500 mg", "0.5 g", "10 mg/5 ml", "٥٠٠ مجم", "50000 IU"), and NULL means the
importer could not read one. Two consequences the counter cares about:

  * "500 mg" and "0.5 g" are the SAME strength. Comparing the raw strings, as
    classify_substitute() in shortage_service does, calls them different, which
    is how a correct substitute gets hidden from the pharmacist.
  * "500 mg" and "500 mcg" are NOT the same strength, and neither are
    "500 mg" and "500 mg/5 ml". Only a numeric comparison sees either.

So this module parses a strength into numbers and units, converts to one base
unit per family (mg for mass, ml for volume, IU for international units, and the
percentage family for w/v strengths), and compares numbers. Anything it cannot
parse stays None — unknown, never "equal". The whole point of the POS warning is
that unknown must be visible, so a failed parse never quietly becomes a match.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from pharmaos_api.services.arabic_search import fold

#: Unit spellings, Arabic and Latin, mapped to (family, factor to the family's
#: base unit). "جم" is gram, "مجم" is milligram, "ميكروجرام" is microgram; the
#: Arabic words are matched after fold(), which already removed the diacritics.
_UNITS: dict[str, tuple[str, Decimal]] = {
    "mcg": ("mass", Decimal("0.001")),
    "ug": ("mass", Decimal("0.001")),
    "µg": ("mass", Decimal("0.001")),
    "μg": ("mass", Decimal("0.001")),
    "mcg.": ("mass", Decimal("0.001")),
    "mg": ("mass", Decimal("1")),
    "mgs": ("mass", Decimal("1")),
    "مجم": ("mass", Decimal("1")),
    "ملجم": ("mass", Decimal("1")),
    "g": ("mass", Decimal("1000")),
    "gm": ("mass", Decimal("1000")),
    "gms": ("mass", Decimal("1000")),
    "gram": ("mass", Decimal("1000")),
    "جم": ("mass", Decimal("1000")),
    "جرام": ("mass", Decimal("1000")),
    "غرام": ("mass", Decimal("1000")),
    "kg": ("mass", Decimal("1000000")),
    "ml": ("volume", Decimal("1")),
    "mls": ("volume", Decimal("1")),
    "مل": ("volume", Decimal("1")),
    "سم3": ("volume", Decimal("1")),
    "l": ("volume", Decimal("1000")),
    "liter": ("volume", Decimal("1000")),
    "لتر": ("volume", Decimal("1000")),
    "iu": ("iu", Decimal("1")),
    "i.u": ("iu", Decimal("1")),
    "unit": ("iu", Decimal("1")),
    "units": ("iu", Decimal("1")),
    "وحدة": ("iu", Decimal("1")),
    "%": ("percent", Decimal("1")),
}

#: "10 mg/5 ml", "500 mg / 5ml", "2mg/1ml" — a concentration, which is a
#: different strength from the same number without the denominator.
_CONCENTRATION = re.compile(
    r"(?P<amount>\d+(?:[.,]\d+)?)\s*(?P<unit>[^\s/]+)\s*/\s*"
    r"(?P<per>\d+(?:[.,]\d+)?)?\s*(?P<per_unit>ml|مل|g|جم|l|لتر|dose|جرعة)?"
)
_AMOUNT = re.compile(r"(?P<amount>\d+(?:[.,]\d+)?)\s*(?P<unit>[^\s\d/,+]+)")

#: A strength string longer than this is a name with a number in it, not a
#: strength field; refuse rather than guess.
_MAX_LEN = 60


@dataclass(frozen=True)
class Component:
    """One strength component, converted to its family's base unit."""

    family: str  # mass | volume | iu | percent
    amount: Decimal  # in the family's base unit
    per_ml: Decimal | None  # concentration denominator, normalized to 1 ml

    def key(self) -> tuple[str, str, str]:
        return (
            self.family,
            str(self.amount.normalize()),
            "" if self.per_ml is None else str(self.per_ml.normalize()),
        )


@dataclass(frozen=True)
class Strength:
    """A parsed strength: one component, or several for a combination product."""

    components: tuple[Component, ...]
    raw: str

    def key(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(sorted(c.key() for c in self.components))


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - regex only feeds digits
        return None


def _unit(raw: str) -> tuple[str, Decimal] | None:
    return _UNITS.get(raw.strip().lower().rstrip("."))


def parse_strength(raw: str | None) -> Strength | None:
    """Parse "500 mg", "0.5 g", "10 mg/5 ml", "٥٠٠ مجم", "500mg+125mg".

    Returns None when nothing usable is there — the caller must treat None as
    unknown, never as equal to anything.
    """
    if raw is None:
        return None
    text_value = fold(raw).strip()
    if not text_value or len(text_value) > _MAX_LEN:
        return None

    components: list[Component] = []
    consumed: list[tuple[int, int]] = []
    for match in _CONCENTRATION.finditer(text_value):
        amount = _decimal(match.group("amount"))
        unit = _unit(match.group("unit"))
        if amount is None or unit is None:
            continue
        family, factor = unit
        per_ml: Decimal | None = None
        per_amount = match.group("per")
        per_unit = match.group("per_unit")
        if per_amount or per_unit:
            # A denominator with no number ("2 mg/ml") means one unit.
            per_value = _decimal(per_amount) if per_amount else Decimal("1")
            per_base = _unit(per_unit) if per_unit else ("volume", Decimal("1"))
            if per_value is None or per_value == 0 or per_base is None:
                continue
            # Normalize the denominator to 1 ml so 10 mg/5 ml == 2 mg/ml.
            denom = per_value * per_base[1] if per_base[0] == "volume" else per_value
            if denom == 0:
                continue
            # Store the rate (per 1 ml) and mark it as a concentration, so
            # "10 mg/5 ml" and "2 mg/ml" compare equal while neither equals a
            # plain "500 mg" tablet.
            components.append(
                Component(family=family, amount=(amount * factor) / denom, per_ml=Decimal("1"))
            )
            consumed.append((match.start(), match.end()))
            continue
        components.append(Component(family=family, amount=amount * factor, per_ml=per_ml))
        consumed.append((match.start(), match.end()))

    if not components:
        # No concentration form: plain amounts, possibly a combination.
        for match in _AMOUNT.finditer(text_value):
            if any(start <= match.start() < end for start, end in consumed):
                continue
            amount = _decimal(match.group("amount"))
            unit = _unit(match.group("unit"))
            if amount is None or unit is None:
                continue
            family, factor = unit
            components.append(Component(family=family, amount=amount * factor, per_ml=None))

    if not components:
        return None
    return Strength(components=tuple(components), raw=raw.strip())


def compare_strengths(source: Strength | None, candidate: Strength | None) -> str:
    """'same' | 'differs' | 'unknown' for a source strength against a candidate.

    Unknown wins over differs: when one side has no readable strength the honest
    answer is "we cannot tell", and the counter warning says so.
    """
    if source is None or candidate is None or not source.components or not candidate.components:
        return "unknown"
    return "same" if source.key() == candidate.key() else "differs"


def describe(strength: Strength | None) -> str | None:
    """The strength as the pack prints it, for the warning line."""
    return None if strength is None else strength.raw
