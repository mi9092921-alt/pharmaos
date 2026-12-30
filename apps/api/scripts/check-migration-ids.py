#!/usr/bin/env python3
"""Two migrations must never share a number.

A migration's number is its identity: the runner records the filename in _pharmaos_migrations and a
database at version N is supposed to mean one thing. Two lanes collided twice in one night on
20261223000300 and 20261223000600, and each collision was found by a person reading two patch files
side by side - which is not a check.

The rule is one number, one migration. This check reads every migration under the tree and fails
when a number is carried by more than one file.

WHAT IT DOES NOT DO. It does not renumber anything. A migration that has been applied somewhere
cannot be renamed without becoming an unapplied migration on that database, so a historical
collision is a fact about the tree, not something this check can repair. Those are pinned in
check-migration-ids.ratchet.json with the reason, and the pinned list may only fall: an entry that
is no longer a collision fails, and a collision that is not listed fails. That is the same shape as
the seed ratchet, and for the same reason - a count that is allowed to rise is not a rule.

The population is what is on disk: supabase/migrations/*.sql and packages/db/downs/*.sql. A down
file shares its up file's number by design and is not counted separately; the number is the unit.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[3]
MIGRATIONS = REPO / "supabase" / "migrations"
DOWNS = REPO / "packages" / "db" / "downs"
RATCHET = pathlib.Path(__file__).resolve().parent / "check-migration-ids.ratchet.json"

NUMBERED = re.compile(r"^(\d{14})_(.+)\.sql$")


def numbers_on_disk() -> dict[str, set[str]]:
    """number -> the distinct migrations that carry it.

    A migration and its own down file share a number by design, so the unit is the NAME: two files
    with the same number and the same name are one migration, and two names under one number are
    the collision this check exists for.
    """
    found: dict[str, set[str]] = {}
    for directory, suffix in ((MIGRATIONS, ""), (DOWNS, "_down")):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.sql")):
            match = NUMBERED.match(path.name)
            if match is None:
                continue
            if suffix and not path.stem.endswith("_down"):
                continue
            if not suffix and path.stem.endswith("_down"):
                continue
            number, name = match.group(1), match.group(2)
            if suffix:
                name = name[: -len("_down")]
            found.setdefault(number, set()).add(name)
    return found


def main() -> int:
    on_disk = numbers_on_disk()
    if not on_disk:
        print(
            f"REFUSING: no numbered migration under {MIGRATIONS} or {DOWNS} - "
            "a check whose population is empty has not passed, it has abstained",
            file=sys.stderr,
        )
        return 2

    collisions = {number: names for number, names in on_disk.items() if len(names) > 1}
    pinned: dict[str, str] = {}
    if RATCHET.is_file():
        pinned = json.loads(RATCHET.read_text(encoding="utf-8")).get("collisions", {})

    new = sorted(number for number in collisions if number not in pinned)
    stale = sorted(number for number in pinned if number not in collisions)

    total_files = sum(len(names) for names in on_disk.values())
    print(
        f"migration numbers: {len(on_disk)} number(s) over {total_files} migration(s); "
        f"{len(collisions)} carried by more than one ({len(pinned)} pinned, {len(new)} new)"
    )
    for number in new:
        print(f"FAIL  {number} is carried by: {', '.join(sorted(collisions[number]))}")
    for number in stale:
        print(
            f"FAIL  {number} is pinned in the ratchet and is no longer a collision - "
            "delete its entry"
        )
    if new or stale:
        print(
            "One number, one migration: a database at version N has to mean one thing. Give the "
            "second migration the next free number, and re-apply it to a fresh database - a rename "
            "that has not been re-applied proves nothing.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
