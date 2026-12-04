"""F-002 — a sale line split across FEFO batches must conserve money exactly.

Seeded randomized property test (stdlib only, deterministic): for any line
total, VAT and slice mix, the slices sum EXACTLY to the line total, the line
VAT and the line quantity, and no slice is negative.
"""

import random
from decimal import Decimal

from pharmaos_api.services.sales_service import allocate_line_slices
from pharmaos_api.services.tax_service import split_inclusive


def test_review_example_24_99_times_3_over_two_batches() -> None:
    line_total = (Decimal("3") * Decimal("24.99")).quantize(Decimal("0.01"))
    assert line_total == Decimal("74.97")
    _, vat = split_inclusive(line_total, Decimal("14"))
    out = allocate_line_slices(
        line_quantity=Decimal("3"),
        line_total=line_total,
        line_vat=vat,
        slice_quantities=[Decimal("15"), Decimal("15")],
    )
    assert sum(t for _, t, _ in out) == Decimal("74.97")
    assert sum(v for _, _, v in out) == vat
    assert sum(d for d, _, _ in out) == Decimal("3")


def test_random_slices_always_sum_to_line_authority() -> None:
    rng = random.Random(20261204)  # noqa: S311 - deterministic test data
    for _ in range(20000):
        qty = Decimal(rng.randint(1, 500)) / Decimal(rng.choice([1, 2, 4, 10]))
        price = Decimal(rng.randint(1, 200000)) / Decimal(100)
        rate = Decimal(rng.choice([0, 5, 14]))
        line_total = (qty * price).quantize(Decimal("0.01"))
        _, vat = split_inclusive(line_total, rate)
        n = rng.randint(1, 6)
        slices = [Decimal(rng.randint(1, 400)) / Decimal(rng.choice([1, 10])) for _ in range(n)]
        out = allocate_line_slices(
            line_quantity=qty, line_total=line_total, line_vat=vat, slice_quantities=slices
        )
        assert len(out) == n
        assert sum(t for _, t, _ in out) == line_total
        assert sum(v for _, _, v in out) == vat
        assert sum(d for d, _, _ in out) == qty
        for d, t, v in out:
            assert t >= 0 and v >= 0 and d >= 0, (qty, price, rate, slices, out)
            assert v <= t
