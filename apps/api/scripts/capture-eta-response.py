#!/usr/bin/env python3
"""Capture one real ETA exchange into a recording the suite can replay.

WHY. The Invalid verdict path is proved by a stub that returns a hand-built verdict, so the code
that reads the authority's JSON has never seen the authority's JSON. The simulator must keep
refusing to invent an Invalid verdict, so the only honest source is a real exchange - and that
needs the pharmacy's POS credentials. This script is the whole of that step:

    python scripts/capture-eta-response.py --receipt-uuid <uuid> \\
        --out tests/fixtures/eta/get-receipt-details-invalid.json

It builds the real adapter from the configured credentials, wraps its transport in
eta_recording.Recorder, asks for one receipt's details, and writes what went out and what came
back - with credential-bearing header values and the token endpoint's access_token redacted. Then
point the test at the file and it reads `source: captured`, which is the difference between
proving the parser and proving the authority.

NOTHING IS SUBMITTED. One GET: Get Receipt Details. A capture run cannot change a receipt's state.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from pharmaos_api.config import get_settings  # noqa: E402
from pharmaos_api.services.compliance import eta_http_adapter, eta_recording  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt-uuid", required=True, help="the receipt to ask the authority about")
    parser.add_argument("--out", required=True, help="where to write the recording")
    parser.add_argument(
        "--note",
        default="Captured from the authority by scripts/capture-eta-response.py.",
        help="what this file is, stored in it",
    )
    args = parser.parse_args()

    credentials = eta_http_adapter.credentials_from_settings(get_settings())
    recorder = eta_recording.Recorder(eta_http_adapter._urllib_transport(credentials.timeout_seconds))
    adapter = eta_http_adapter.HttpEtaAdapter(credentials, transport=recorder)

    verdict = adapter.fetch_receipt(eta_uuid=args.receipt_uuid)
    path = recorder.dump(args.out, source="captured", note=args.note)
    print(f"captured {len(recorder.exchanges)} exchange(s) to {path}")
    print(f"the authority said: {verdict.status}")
    if verdict.reasons:
        for reason in verdict.reasons:
            print(f"  - {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
