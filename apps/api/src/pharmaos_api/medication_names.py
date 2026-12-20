"""The one definition of a medication's duplicate-name key.

Every path that creates or renames a medication — the catalog import, the CLI
seed, the manual create and the PATCH rename — writes ``medications.name_key``
through :func:`medication_name_key`, and the migration that backfills the column
uses the same normalisation. Keeping one definition is what makes the partial
unique index guard exactly what the application checks.

Postgres ``lower()`` is deliberately not the key: it disagrees with Python
``casefold()`` in both directions. ``lower('Straße') = 'straße'`` while
``lower('STRASSE') = 'strasse'``, so a lower()-keyed index would accept a pair
the application calls the same name; ``lower('İstanbul') = 'istanbul'`` while
casefold gives ``i̇stanbul``, so it would reject a legitimate insert with a raw
unique violation instead of a named error.

The SQL twin of this function (``medication_name_key_sql``, migration
20261210000400) strips the same whitespace set and maps EXACTLY FIVE case-only
folds - µ, ς, ŉ, ǰ and İ. The rest of casefold()'s case mappings are deliberately
not mirrored in SQL (around 283 of them: Cherokee, the Greek variants ϐ ϑ ϕ ϖ ϰ
ϱ ϵ, ΐ ΰ, ͅ, և, ...): widening them changes which names collide, so it needs its
own data migration. The SQL key is therefore a subset of this one - never stricter
in the direction that matters, but not yet identical for those scripts.
"""

from __future__ import annotations

#: Every character Python's ``str.strip()`` removes, spelled out once. The SQL
#: function ``medication_name_key_sql`` (migration 20261210000400) must strip
#: exactly this set; tests/test_review3_hardening.py compares the two character
#: by character so the SQL side cannot drift back to a space-only btrim().
STRIPPED_WHITESPACE = (
    "\t\n\v\f\r \x1c\x1d\x1e\x1f\x85\xa0"
    "\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)

# Advisory-lock key for the medication name space. The catalog import and the
# CLI seed both take it, so two writers cannot create the same trade name at once.
CATALOG_NAME_LOCK_KEY = 0x50484152  # "PHAR"


def medication_name_key(trade_name: str) -> str:
    """Return the duplicate-name key for a trade name.

    Strip first (an import cell can carry padding), then casefold. Casefold, not
    lower: it folds ß to ss and expands the ligatures, so two names a pharmacist
    reads as identical compare identical here.
    """
    return trade_name.strip().casefold()
