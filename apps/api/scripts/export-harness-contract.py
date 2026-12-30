#!/usr/bin/env python3
"""Write (or check) apps/web/harness/api-contract.json from the API's own schema.

    python apps/api/scripts/export-harness-contract.py          # write it
    python apps/api/scripts/export-harness-contract.py --check   # fail if stale

Run it with the API's own interpreter, from anywhere:

    cd apps/api && .venv/bin/python scripts/export-harness-contract.py

The file it writes is what the web side's fixture guard reads, so a response model
that changes without this being re-run fails `tests/test_harness_contract.py` rather
than quietly disagreeing with the harness.

THE BETTER ARRANGEMENT, NOT YET DONE. The staleness test compares this file BYTE FOR BYTE
against `render(...)`, which is why the file is in .prettierignore: a formatter and a
byte-comparison cannot both own it, and today the generator wins. The arrangement that
removes the exception is this script emitting prettier-canonical JSON and the staleness
test comparing parsed structures instead of text - and that change is only worth making
with a red test that proves the parse comparison still catches a stale field (drop a
property from a response model, re-run nothing, watch it fail). Until then the exclusion
in .prettierignore is the honest record of the conflict rather than a hole in the gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pharmaos_api.harness_contract import build_contract, contract_path, render  # noqa: E402
from pharmaos_api.main import app  # noqa: E402


def coverage_line(contract: dict) -> str:
    """What the artifact compares, in one line, printed on every run.

    A reader who sees "OK: matches the API's declared shapes" has to know which shapes that
    sentence is about. It is about the top-level keys of each payload and the keys of one item
    when the payload is a list - not about an item nested inside an object, and not about
    nullability.
    """
    c = contract["coverage"]
    counted = ", ".join(f"{n} {kind}" for kind, n in c["counted"].items() if n)
    return f"coverage: compared - {c['compared']}; NOT compared - {c['not_compared']} ({counted})"


def main(argv: list[str]) -> int:
    target = contract_path()
    contract = build_contract(app)
    rendered = render(contract)
    check = "--check" in argv
    if check:
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        if existing != rendered:
            print(f"STALE: {target} does not match the API's declared shapes.")
            print("Run: cd apps/api && .venv/bin/python scripts/export-harness-contract.py")
            return 1
        print(f"OK: {target} matches the API's declared shapes.")
        print(coverage_line(contract))
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    print(f"wrote {target}")
    print(coverage_line(contract))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
