"""
CLAIM THE CERTIFICATE BEFORE MEASURING, SO "IN FLIGHT" AND "NEVER RAN" ARE NOT THE SAME ANSWER.

Measured 28 Dec 2026 on 05b8bfac: the register read the API gate's record at 18:42-18:53 and found
no certificate for the sha; the gate's own run finished at 18:50 and wrote
gate-verdicts/05b8bfac....green.txt to the ref afterwards. The row was red, and the tree was fine.
The row could not tell that red from the red of a gate nobody started, and those are different
facts: one is a race with a 34-minute sibling run, the other is a gate that never ran.

The distinction needs no token and no API call, because the record ref can carry both halves:

gate-claims/<sha>.claim.txt     written when the run STARTS, naming the run and its own ceiling
gate-verdicts/<sha>.green.txt   written when a full green sweep COMPLETES

A reader that finds the second is green. A reader that finds the first and not the second is NOT
MEASURED, naming the run. A reader that finds neither is red. And a claim that is older than the
ceiling it declares, with no certificate beside it, is red again - a run that died must not leave a
row saying "in flight" for ever, because that is worse than a red: it is a red that looks like work.

The claim carries its own expiry because the writer is the only party that knows its job's timeout
(gate-image.yml's gate-in-image job). A reader that computed the ceiling itself would be guessing at
a number that lives in the workflow.

AND THE CLAIM CARRIES THE TIP IT WAS CHECKED AGAINST, BECAUSE A CLAIM CAN OUTLIVE THE TIP. Measured
30 Dec 2026: run 52761534162's relevance job passed at 13:40:39, its gate job started at 13:45:31,
and the branch tip moved at 13:43:02 - so the record showed a claim for a sha that was no longer the
tip, reading as in-flight evidence about a tree the release had already left. The relevance answer
lives in one job and the claim in another, and between them the tip can move. So the claim now states
the tip observed at claim time, and a reader can tell "in flight on the tip" from "in flight on a
tree the tip left".

THREE STATES, NOT TWO, and the third one is the point: `tip_at_claim: <sha>` means the tip was read
and it was this sha; `tip_at_claim: <other sha>` is REFUSED, because a claim on a superseded tree is
not evidence about the tip and the gate job fails fast rather than sweeping a tree nobody will read;
`tip_at_claim: unchecked` means the tip could not be read at claim time (a rate limit, a network
blip) and the run proceeds - a gate that refuses to measure because it could not read the tip is
worse than one that measures and turns out to be superseded. A claim that cannot say which of the
three it is, is not a claim.

python3 apps/api/scripts/write_gate_claim.py --sha <40 hex> --run-id <id> --ceiling-minutes 90 \
--out gate-claims/<sha>.claim.txt

"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

SHA = re.compile(r"^[0-9a-f]{40}$")
CLAIM_DIR = "gate-claims"


TIP_UNCHECKED = "unchecked"


def claim_text(
    sha: str,
    run_id: str,
    ceiling_minutes: int,
    *,
    tip: str = TIP_UNCHECKED,
    tip_checked_at: str | None = None,
    now: dt.datetime | None = None,
) -> str:
    """
    The claim's bytes. Refuses anything that would make the claim unreadable or unbounded.

    `tip` is the branch tip observed when this claim was written, or the literal `unchecked` when the
    tip could not be read. It is never allowed to be a DIFFERENT sha: that is a claim on a superseded
    tree, and the gate job fails fast before it gets here. The refusal is kept because the alternative
    is a record that says "in flight" about a tree the release has already left.
    """
    if not SHA.match(sha):
        raise SystemExit(f"refusing to write a claim: {sha!r} is not a 40-character commit sha")
    if not run_id.strip():
        raise SystemExit(
            "refusing to write a claim with no run id: a claim that cannot name its run "
            "cannot tell a reader which run to look at"
        )
    if ceiling_minutes <= 0:
        raise SystemExit(
            f"refusing to write a claim with ceiling {ceiling_minutes}: a claim with no "
            "ceiling would read as in-flight for ever"
        )
    if tip != TIP_UNCHECKED:
        if not SHA.match(tip):
            raise SystemExit(
                f"refusing to write a claim: tip {tip!r} is neither a 40-character commit sha nor "
                f"{TIP_UNCHECKED!r}, so a reader cannot tell whether the tip was read"
            )
        if tip != sha:
            raise SystemExit(
                f"refusing to claim {sha[:12]}: the branch tip is {tip[:12]}, so this claim would "
                "describe a tree the release has already left. A claim on a superseded tree is not "
                "evidence about the tip; the gate job fails fast on this before measuring."
            )
    if tip != TIP_UNCHECKED and not (tip_checked_at or "").strip():
        raise SystemExit(
            "refusing to write a claim that names a tip but no time it was read: a stamp with no "
            "clock is a claim a reader cannot date"
        )
    written = now or dt.datetime.now(dt.UTC)
    expires = written + dt.timedelta(minutes=ceiling_minutes)
    return (
        f"sha: {sha}\n"
        f"run_id: {run_id.strip()}\n"
        f"written_at: {written.replace(microsecond=0).isoformat()}\n"
        f"expires_at: {expires.replace(microsecond=0).isoformat()}\n"
        f"ceiling_minutes: {ceiling_minutes}\n"
        f"tip_at_claim: {tip}\n"
        f"tip_checked_at: {(tip_checked_at or '-').strip()}\n"
    )


def parse_claim(text: str) -> dict[str, str]:
    """
    Read a claim back. Every field is required: a partial claim is not a claim.
    """
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    missing = [
        k
        for k in ("sha", "run_id", "written_at", "expires_at", "tip_at_claim", "tip_checked_at")
        if not fields.get(k)
    ]
    if missing:
        raise ValueError(f"claim is missing {', '.join(missing)}")
    return fields


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--ceiling-minutes", required=True, type=int)
    parser.add_argument(
        "--tip",
        default=TIP_UNCHECKED,
        help="the branch tip observed at claim time, or 'unchecked' when it could not be read",
    )
    parser.add_argument("--tip-checked-at", default=None)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    text = claim_text(
        args.sha,
        args.run_id,
        args.ceiling_minutes,
        tip=args.tip,
        tip_checked_at=args.tip_checked_at,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(
        f"claimed {args.sha[:12]} for run {args.run_id}: {out} expires at "
        f"{parse_claim(text)['expires_at']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
