#!/usr/bin/env python3
"""Backfill `data_subjects.national_id_lookup_hash` for rows written before the column existed.

WHY THIS IS A SCRIPT AND NOT PART OF THE MIGRATION. The digest is an HMAC under the device's
field-encryption key, which lives in the OS keystore - a SQL migration cannot reach it, and a
migration that shipped the key would defeat the point of the column. So the column starts
NULL for existing rows, national-ID search finds nothing for them, and this script fills it
once, in place, on the device that holds the key.

    DATABASE_URL=postgresql://... PYTHONPATH=apps/api/src \
      python apps/api/scripts/backfill_national_id_hash.py [--dry-run]

IDEMPOTENT: it only reads rows whose digest is still NULL, so a second run reports zero.
A row whose ciphertext will not decrypt (key rotated away, a corrupted row) is reported and
skipped rather than failing the run - one orphan must not block the rest of the pharmacy.
A national ID that is already held by another subject is reported as a collision and left
NULL: the unique index would refuse it, and deciding which of two people is the real holder
of a number is a human decision, not a migration's.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import asyncpg

API = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API / "src"))
os.environ.setdefault("PHARMAOS_ENV", "development")

from pharmaos_api.security.crypto import DecryptionError, decrypt_field  # noqa: E402
from pharmaos_api.services.customer_service import (  # noqa: E402
    NATIONAL_ID_CONTEXT,
    national_id_lookup_hash,
)


async def run(dsn: str, *, dry_run: bool) -> int:
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            "SELECT id, national_id_encrypted FROM data_subjects "
            "WHERE national_id_encrypted IS NOT NULL AND national_id_lookup_hash IS NULL "
            "AND is_deleted = FALSE"
        )
        print(f"rows to backfill: {len(rows)}")
        written = 0
        undecryptable = 0
        collisions = 0
        for row in rows:
            try:
                plain = decrypt_field(bytes(row["national_id_encrypted"]), context=NATIONAL_ID_CONTEXT)
            except DecryptionError:
                undecryptable += 1
                print(f"  undecryptable: {row['id']}")
                continue
            digest = national_id_lookup_hash(plain)
            if digest is None:
                continue
            clash = await conn.fetchval(
                "SELECT id FROM data_subjects WHERE national_id_lookup_hash = $1 AND id <> $2",
                digest,
                row["id"],
            )
            if clash is not None:
                collisions += 1
                print(f"  collision: {row['id']} already held by {clash}")
                continue
            if not dry_run:
                await conn.execute(
                    "UPDATE data_subjects SET national_id_lookup_hash = $1 WHERE id = $2",
                    digest,
                    row["id"],
                )
            written += 1
        print(
            f"done: written={written} undecryptable={undecryptable} collisions={collisions} "
            f"dry_run={dry_run}"
        )
        return 0
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", ""))
    args = parser.parse_args()
    dsn = args.dsn.replace("postgresql+asyncpg://", "postgresql://")
    if not dsn:
        print("DATABASE_URL is not set")
        return 2
    return asyncio.run(run(dsn, dry_run=args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
