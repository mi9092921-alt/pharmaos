"""Alternatives at the point of sale — ranked, and loud when they are not equal.

The counter situation: the pack in the pharmacist's hand is out of stock, or he
is holding a 250 mg box and the customer was prescribed 500 mg. He needs the
other products with the same active ingredient, ordered so the closest one is
first, and he needs the difference to be impossible to miss rather than a column
he has to read.

Ranking is by how interchangeable the candidate actually is, not by name:

    0  same strength and same dosage form   — the only silent case
    1  same strength, different form        — offered, form warning
    2  strength not recorded on one side    — offered, "verify the pack" warning
    3  strength differs                     — offered LAST, with the two
                                              strengths spelled out in the warning

Strength-differing candidates are shown rather than hidden because the parent
product decision for this slice is that a 500 mg pack must be visible next to a
250 mg one, with the difference stated. That is a deliberate divergence from
shortage_service.classify_substitute(), which excludes a known-different strength
outright: that rule guards automatic shortage substitution, this one is a list a
pharmacist reads with the customer in front of him. Every item here carries
``requires_warning`` and the literal Arabic sentence to display, and nothing is
ever added to a sale by this module.

Strength comparison is numeric (strength_text), so 500 mg and 0.5 g are the same
strength and 500 mg against 500 mcg is not. A strength the parser cannot read
stays unknown and warns; it never becomes "same" by accident.

Ingredient matching uses medication_ingredients when the item has rows there
(the DDI identity mapping), and falls back to the folded scientific_name, because
the imported catalog carries scientific names but not always ingredient links.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services.arabic_search import squash
from pharmaos_api.services.strength_text import (
    Strength,
    compare_strengths,
    parse_strength,
)

SAME_STRENGTH_AND_FORM = "same_strength_and_form"
FORM_DIFFERS = "form_differs"
STRENGTH_UNKNOWN = "strength_unknown"
STRENGTH_DIFFERS = "strength_differs"

#: Display order. Lower is closer to the pack in hand.
_RANK = {
    SAME_STRENGTH_AND_FORM: 0,
    FORM_DIFFERS: 1,
    STRENGTH_UNKNOWN: 2,
    STRENGTH_DIFFERS: 3,
}

#: How many candidates one request may scan before ranking. A shared ingredient
#: rarely has more than a few dozen products; the cap keeps a pathological
#: ingredient (paracetamol) from turning a counter keystroke into a report.
_SCAN_CAP = 200

_WARNING_DECISION = "البدائل اقتراح، والقرار النهائي للصيدلي بعد مراجعة الجرعة والعلبة."
_WARNING_STRENGTH_DIFFERS = (
    "تحذير: القوة مختلفة — البديل {alt} والصنف المطلوب {src}. ليست بديلاً مباشراً."
)
_WARNING_STRENGTH_UNKNOWN = "تحذير: القوة غير مسجّلة لأحد الصنفين — راجع العلبة قبل الصرف."
_WARNING_FORM_DIFFERS = "الشكل الدوائي مختلف ({alt_form}) — راجع قبل الصرف."

_SOURCE_SQL = """
SELECT id, trade_name, trade_name_ar, scientific_name, strength, dosage_form, route
FROM medications
WHERE id = :m AND NOT is_deleted
"""

_INGREDIENT_SQL = """
SELECT DISTINCT ingredient_id
FROM medication_ingredients
WHERE medication_id = :m AND NOT is_deleted
"""

#: Candidate columns, shared by both candidate queries so the row mapping in
#: Python has one shape. on_hand is this branch's active stock; the default
#: sellable price is the level the POS would sell.
_CANDIDATE_COLUMNS = """
    alt.id, alt.trade_name, alt.trade_name_ar, alt.scientific_name,
    alt.strength, alt.dosage_form, alt.route, alt.manufacturer,
    COALESCE((
        SELECT SUM(b.quantity) FROM medication_batches b
        WHERE b.branch_id = :b AND b.medication_id = alt.id
          AND NOT b.is_deleted AND b.status = 'active' AND b.quantity > 0
    ), 0) AS on_hand,
    (
        SELECT mp.selling_price FROM medication_packaging mp
        WHERE mp.medication_id = alt.id AND NOT mp.is_deleted AND mp.is_sellable
        ORDER BY mp.is_default_sale DESC, mp.level ASC
        LIMIT 1
    ) AS selling_price
"""

_BY_INGREDIENT_SQL = f"""
SELECT {_CANDIDATE_COLUMNS}
FROM medications alt
WHERE NOT alt.is_deleted AND alt.is_active AND alt.id <> :m
  AND EXISTS (
      SELECT 1 FROM medication_ingredients mi
      WHERE mi.medication_id = alt.id
        AND NOT mi.is_deleted
        AND mi.ingredient_id IN :ings
  )
ORDER BY alt.trade_name
LIMIT :scan
"""  # noqa: S608 (f-string carries a constant column list, never user input)

_BY_SCIENTIFIC_SQL = f"""
SELECT {_CANDIDATE_COLUMNS}
FROM medications alt
WHERE NOT alt.is_deleted AND alt.is_active AND alt.id <> :m
  AND alt.scientific_name IS NOT NULL
  AND arabic_search_squash(alt.scientific_name) = :sci
ORDER BY alt.trade_name
LIMIT :scan
"""  # noqa: S608 (f-string carries a constant column list, never user input)


@dataclass(frozen=True)
class Alternative:
    medication_id: str
    name: str
    trade_name: str
    scientific_name: str | None
    strength: str | None
    dosage_form: str | None
    route: str | None
    manufacturer: str | None
    on_hand: str
    selling_price: str | None
    match: str
    requires_warning: bool
    warning: str | None
    strength_distance: float

    @property
    def rank(self) -> int:
        return _RANK[self.match]

    def as_dict(self) -> dict[str, Any]:
        return {
            "medication_id": self.medication_id,
            "name": self.name,
            "trade_name": self.trade_name,
            "scientific_name": self.scientific_name,
            "strength": self.strength,
            "dosage_form": self.dosage_form,
            "route": self.route,
            "manufacturer": self.manufacturer,
            "on_hand": self.on_hand,
            "selling_price": self.selling_price,
            "match": self.match,
            "requires_warning": self.requires_warning,
            "warning": self.warning,
            "strength_distance": round(self.strength_distance, 4),
        }


def _form_key(value: str | None) -> str | None:
    """Folded dosage form for comparison; None when the pack does not say."""
    if value is None:
        return None
    folded = squash(value)
    return folded or None


def strength_distance(source: Strength | None, candidate: Strength | None) -> float:
    """How far apart two strengths are, as a fraction of the source.

    0.0 is the same strength, 1.0 is "twice as strong or half as strong", and
    2.0 is the floor for incomparable strengths (a different unit family, a
    combination product, or an unreadable value) so they always sort last inside
    their group. This is what orders 250 mg before 1 g when the pack in hand is
    500 mg — the difference the pharmacist is about to accept is the smallest one
    available.
    """
    if source is None or candidate is None:
        return 2.0
    if len(source.components) != 1 or len(candidate.components) != 1:
        return 2.0
    left, right = source.components[0], candidate.components[0]
    if left.family != right.family or left.amount == 0:
        return 2.0
    return float(abs(left.amount - right.amount) / left.amount)


def classify(
    *,
    source_strength: str | None,
    source_form: str | None,
    candidate_strength: str | None,
    candidate_form: str | None,
) -> tuple[str, bool, str | None]:
    """(match, requires_warning, warning text) for one candidate.

    Strength is compared numerically; the form is compared as folded text. A
    difference in either is a warning, and an unreadable strength is a warning
    too — silence is reserved for the case where both sides are known and equal.
    """
    parsed_source = parse_strength(source_strength)
    parsed_candidate = parse_strength(candidate_strength)
    strength_verdict = compare_strengths(parsed_source, parsed_candidate)

    src_form = _form_key(source_form)
    alt_form = _form_key(candidate_form)
    form_verdict = (
        "unknown"
        if src_form is None or alt_form is None
        else ("same" if src_form == alt_form else "differs")
    )

    if strength_verdict == "differs":
        return (
            STRENGTH_DIFFERS,
            True,
            _WARNING_STRENGTH_DIFFERS.format(
                alt=candidate_strength or "—", src=source_strength or "—"
            ),
        )
    if strength_verdict == "unknown":
        return STRENGTH_UNKNOWN, True, _WARNING_STRENGTH_UNKNOWN
    if form_verdict == "differs":
        return (
            FORM_DIFFERS,
            True,
            _WARNING_FORM_DIFFERS.format(alt_form=candidate_form or "—"),
        )
    return SAME_STRENGTH_AND_FORM, False, None


async def alternatives(
    session: AsyncSession,
    *,
    medication_id: uuid.UUID,
    branch_id: uuid.UUID,
    limit: int = 5,
) -> dict[str, Any]:
    """Ranked alternatives for one medication, with the warning each one needs."""
    capped = min(max(limit, 1), 20)
    source = (await session.execute(text(_SOURCE_SQL), {"m": medication_id})).first()
    if source is None:
        return {"source": None, "items": [], "counts": {}, "note": _WARNING_DECISION}

    ingredient_ids = [
        row[0] for row in (await session.execute(text(_INGREDIENT_SQL), {"m": medication_id})).all()
    ]

    params: dict[str, Any] = {"m": medication_id, "b": branch_id, "scan": _SCAN_CAP}
    rows: Sequence[Any] = []
    basis = "none"
    if ingredient_ids:
        basis = "ingredient"
        rows = (
            await session.execute(
                text(_BY_INGREDIENT_SQL).bindparams(bindparam("ings", expanding=True)),
                {**params, "ings": ingredient_ids},
            )
        ).all()
    if not rows and source[3]:
        # No reviewed ingredient link (or none of its products are sellable):
        # fall back to the scientific name, folded so "أموكسيسيلين" and
        # "اموكسيسيلين" are the same ingredient.
        basis = "scientific_name"
        rows = (
            await session.execute(text(_BY_SCIENTIFIC_SQL), {**params, "sci": squash(source[3])})
        ).all()

    items: list[Alternative] = []
    parsed_source = parse_strength(source[4])
    for row in rows:
        match, requires_warning, warning = classify(
            source_strength=source[4],
            source_form=source[5],
            candidate_strength=row[4],
            candidate_form=row[5],
        )
        items.append(
            Alternative(
                medication_id=str(row[0]),
                name=row[2] or row[1],
                trade_name=row[1],
                scientific_name=row[3],
                strength=row[4],
                dosage_form=row[5],
                route=row[6],
                manufacturer=row[7],
                on_hand=str(row[8]),
                selling_price=None if row[9] is None else str(row[9]),
                match=match,
                requires_warning=requires_warning,
                warning=warning,
                strength_distance=strength_distance(parsed_source, parse_strength(row[4])),
            )
        )

    # Closest first, then the ones actually on the shelf, then by name — so a
    # same-strength pack in stock never sits under a different-strength one.
    items.sort(key=lambda a: (a.rank, a.strength_distance, -_decimalish(a.on_hand), a.name))
    counts = dict.fromkeys(_RANK, 0)
    for item in items:
        counts[item.match] += 1

    return {
        "source": {
            "medication_id": str(source[0]),
            "name": source[2] or source[1],
            "trade_name": source[1],
            "scientific_name": source[3],
            "strength": source[4],
            "dosage_form": source[5],
            "route": source[6],
        },
        "basis": basis,
        "items": [item.as_dict() for item in items[:capped]],
        "counts": counts,
        "note": _WARNING_DECISION,
    }


def _decimalish(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):  # pragma: no cover - on_hand is a DB numeric
        return 0.0
