"""Layered catalog search: the ranking the counter needs, in one place.

Why layers instead of one clever WHERE clause: a single OR over different
expressions (normalized trigram, levenshtein, raw ILIKE) cannot use any of their
indexes and turns into a per-row scan at catalog scale — the release-prep phase 3
note in catalog_service recorded 264ms for exactly that shape. So each layer is
its own indexed statement, and the merge happens in Python with the layer as the
primary rank. A hit from the exact/prefix layer always beats a hit from the
substring layer, and a typo hit is always last, instead of everything being
re-sorted alphabetically as it was before.

The layers, in rank order:
  1. fts        the generated search_vector (arabic_simple + normalize_arabic),
                ranked by ts_rank_cd — unchanged rules, unchanged index
  2. prefix     search_squash LIKE 'query%'   (btree, text_pattern_ops)
  3. substring  search_squash LIKE '%query%'  (GIN trigram) and the Latin trade
                name, which the fold never rewrites (GIN trigram on lower())
  4. similar    trigram similarity >= the operator's default threshold
  5. typo       levenshtein_less_equal <= 2, bounded by the trigram index for
                Latin names and by an indexed Arabic prefix/length window for
                Arabic names (pg_trgm does not tokenize Arabic letters)

Every layer after the first two runs the digit guard from arabic_search: a digit
run in the query must appear as a whole run in the candidate, so a search for
"500" cannot surface a 1500 mg pack as if it were the same strength.

Everything here is read-only and takes no branch: the POS overlay and the catalog
list both call it and then add what they own (stock, shelf, price).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.services.arabic_search import digit_runs_match, query_forms

MATCH_FTS = "fts"
MATCH_PREFIX = "prefix"
MATCH_SUBSTRING = "substring"
MATCH_SIMILAR = "similar"
MATCH_TYPO = "typo"

#: Layer order is rank order: a lower number is a better match.
_LAYER_RANK = {
    MATCH_FTS: 1,
    MATCH_PREFIX: 2,
    MATCH_SUBSTRING: 3,
    MATCH_SIMILAR: 4,
    MATCH_TYPO: 5,
}

#: How many rows a single layer may contribute. Enough that the best matches of
#: that layer are present, small enough that five layers stay cheap.
_LAYER_CAP = 50

#: How many trigram candidates the edit-distance layer may score. 200 is far more
#: than the five results the counter shows, and it keeps a no-hit query at a few
#: milliseconds instead of an edit distance over the whole catalog.
_TYPO_CANDIDATES = 200

#: Edit distance allowed in the typo layer. One for short queries (2-6 letters,
#: where distance 2 merges unrelated drugs), two for longer ones.
_TYPO_SHORT = 6


@dataclass(frozen=True)
class SearchHit:
    """One medication id with the layer that found it."""

    medication_id: uuid.UUID
    match: str

    @property
    def rank(self) -> int:
        return _LAYER_RANK[self.match]


_SELECT_COLUMNS = "m.id, coalesce(m.trade_name_ar, '') , m.trade_name"

_FTS_SQL = """
SELECT m.id, coalesce(m.trade_name_ar, ''), m.trade_name
FROM medications m
WHERE NOT m.is_deleted
  AND (NOT :active_only OR m.is_active)
  AND m.search_vector @@ plainto_tsquery('arabic_simple', normalize_arabic(:q))
ORDER BY ts_rank_cd(
             m.search_vector,
             plainto_tsquery('arabic_simple', normalize_arabic(:q))
         ) DESC,
         length(m.trade_name), m.trade_name
LIMIT :lim
"""

_PREFIX_SQL = """
SELECT m.id, coalesce(m.trade_name_ar, ''), m.trade_name
FROM medications m
WHERE NOT m.is_deleted
  AND (NOT :active_only OR m.is_active)
  AND m.search_squash LIKE :sq || '%'
ORDER BY length(m.search_squash), m.trade_name
LIMIT :lim
"""

_SUBSTRING_SQL = """
SELECT m.id, coalesce(m.trade_name_ar, ''), m.trade_name
FROM medications m
WHERE NOT m.is_deleted
  AND (NOT :active_only OR m.is_active)
  AND (m.search_squash LIKE '%' || :sq || '%'
       OR lower(m.trade_name) LIKE '%' || lower(:q) || '%')
ORDER BY length(m.search_squash), m.trade_name
LIMIT :lim
"""

# The trigram operator is the index's job; the ranking is the outer query's. The
# CTE cap matters: "% 500" alone pulls 14,796 index entries on a 24,949-row
# catalog, and a bitmap heap scan over all of them cost ~300ms before this cap.
_SIMILAR_SQL = """
WITH candidates AS (
    SELECT m.id,
           coalesce(m.trade_name_ar, '') AS name_ar,
           m.trade_name,
           m.name_ar_squash
    FROM medications m
    WHERE NOT m.is_deleted
      AND (NOT :active_only OR m.is_active)
      AND (m.name_ar_squash % :sq
           OR lower(m.trade_name) % lower(:q))
    LIMIT :cand
)
SELECT id, name_ar, trade_name
FROM candidates
ORDER BY greatest(
             similarity(name_ar_squash, :sq),
             similarity(lower(trade_name), lower(:q))
         ) DESC,
         trade_name
LIMIT :lim
"""

# The edit-distance layer is the only one that runs a per-candidate function, so
# it is bounded twice: the trigram operator restricts the rows to those the GIN
# index can find, and the CTE's LIMIT stops the levenshtein call after a fixed
# number of candidates. Without that bound a query that matches nothing pays for
# an edit distance over the whole catalog (measured at ~500ms before this).
_TYPO_SQL = """
WITH candidates AS (
    SELECT m.id,
           coalesce(m.trade_name_ar, '') AS name_ar,
           m.trade_name,
           m.name_ar_squash,
           lower(m.trade_name) AS latin
    FROM medications m
    WHERE NOT m.is_deleted
      AND (NOT :active_only OR m.is_active)
      AND (
          (m.name_ar_squash % :sq OR lower(m.trade_name) % lower(:q))
          OR (
              :arabic_query
              AND m.name_ar_squash LIKE :typo_prefix
              AND abs(length(m.name_ar_squash) - length(:sq)) <= :maxd
          )
      )
    ORDER BY abs(length(m.name_ar_squash) - length(:sq)), m.name_ar_squash, m.trade_name
    LIMIT :cand
)
SELECT id, name_ar, trade_name
FROM candidates
WHERE (levenshtein_less_equal(name_ar_squash, :sq, :maxd) <= :maxd
       OR levenshtein_less_equal(latin, lower(:q), :maxd) <= :maxd)
ORDER BY least(
             levenshtein_less_equal(name_ar_squash, :sq, :maxd),
             levenshtein_less_equal(latin, lower(:q), :maxd)
         ),
         length(trade_name), trade_name
LIMIT :lim
"""


async def _run_layer(
    session: AsyncSession,
    sql: str,
    *,
    params: dict[str, object],
    match: str,
    seen: set[uuid.UUID],
    out: list[SearchHit],
    limit: int,
    guard_digits: bool,
    query: str,
) -> None:
    """Run one layer, append the hits it adds, and stop at ``limit``."""
    room = limit - len(out)
    if room <= 0:
        return
    rows = (await session.execute(text(sql), {**params, "lim": min(room, _LAYER_CAP)})).all()
    for row in rows:
        medication_id = row[0]
        if medication_id in seen:
            continue
        if guard_digits and not digit_runs_match(query, f"{row[1]} {row[2]}"):
            continue
        seen.add(medication_id)
        out.append(SearchHit(medication_id=medication_id, match=match))
        if len(out) >= limit:
            return


async def search_medication_ids(
    session: AsyncSession, *, query: str, limit: int, active_only: bool = True
) -> list[SearchHit]:
    """Ranked medication ids for a counter query. Empty list for a blank query.

    ``active_only`` is True for the counter (a discontinued pack must not be
    offered to a customer) and False for the catalog list, where an inactive
    item still has to be findable to be fixed.
    """
    folded, squashed = query_forms(query)
    if not folded or not squashed:
        return []
    params: dict[str, object] = {
        "q": folded,
        "sq": squashed,
        "active_only": active_only,
        # pg_trgm treats Arabic words as having no usable trigrams. The typo
        # layer therefore uses the first three folded characters plus a length
        # window to keep the Levenshtein candidate set index-backed.
        "arabic_query": any("\u0600" <= char <= "\u06ff" for char in folded),
        "typo_prefix": f"{squashed[:3]}%",
    }
    maxd = 1 if len(squashed) <= _TYPO_SHORT else 2
    seen: set[uuid.UUID] = set()
    out: list[SearchHit] = []

    # 1) FTS. No digit guard: plainto_tsquery tokenises, so "500" only matches a
    #    real 500 token, which is stronger than the guard.
    await _run_layer(
        session,
        _FTS_SQL,
        params=params,
        match=MATCH_FTS,
        seen=seen,
        out=out,
        limit=limit,
        guard_digits=False,
        query=query,
    )
    # 2) prefix, 3) substring, 4) similarity, 5) typo — each with the digit guard.
    # A query with no letters (a bare "1500", an internal code) skips the last two:
    # trigram similarity and edit distance on digits only return noise, and on a
    # catalog this size they are the two layers that cost real time.
    layers = [(_PREFIX_SQL, MATCH_PREFIX), (_SUBSTRING_SQL, MATCH_SUBSTRING)]
    if any(char.isalpha() for char in squashed):
        layers += [(_SIMILAR_SQL, MATCH_SIMILAR), (_TYPO_SQL, MATCH_TYPO)]
    for sql, match in layers:
        if len(out) >= limit:
            break
        await _run_layer(
            session,
            sql,
            params={**params, "maxd": maxd, "cand": _TYPO_CANDIDATES},
            match=match,
            seen=seen,
            out=out,
            limit=limit,
            guard_digits=True,
            query=query,
        )
    return out
