"""The web UI's loyalty rate comes from packages/shared and must equal the API's."""

import re
from pathlib import Path

from pharmaos_api.services.customer_service import LOYALTY_POINTS_PER_CURRENCY

_SHARED = Path(__file__).resolve().parents[3] / "packages" / "shared" / "src" / "loyalty.ts"


def test_shared_ts_constant_matches_api_constant() -> None:
    match = re.search(r"LOYALTY_POINTS_PER_CURRENCY\s*=\s*(\d+)", _SHARED.read_text("utf-8"))
    assert match is not None, "shared loyalty constant missing"
    assert int(match.group(1)) == LOYALTY_POINTS_PER_CURRENCY


def test_pos_page_uses_the_shared_constant_not_a_literal() -> None:
    page = _SHARED.parents[3] / "apps" / "web" / "src" / "app" / "(app)" / "pos" / "page.tsx"
    text = page.read_text("utf-8")
    assert "LOYALTY_POINTS_PER_CURRENCY } from '@pharmaos/shared'" in text
    assert not re.search(r"POINTS_PER_CURRENCY\s*=\s*\d", text)
