"""Arabic-tolerant catalog search: the folding rules, in Python and in SQL.

The pharmacist at the counter types what he hears. The pack says أموكسيسيلين,
he types اموكسيسيلين; the pack says كبسولات, he types كبسوله; the pack says
موسى, he types موسي; the pack says 500 مجم, he types 500مجم or ٥٠٠ مجم; and
sometimes he drops or adds a letter. Every one of those has to find the pack.

The existing ``normalize_arabic()`` (migration 20260711000300) folds hamza
forms, alef maqsura and taa marbuta, and it stays exactly as it is: the
generated ``search_vector`` and every index built on it keep using it. This
module adds what it does not cover, as a SECOND function with its own generated
columns and indexes, so the FTS path cannot drift when this one changes:

  1. hamza forms      أ إ آ ٱ ٲ ٳ -> ا, ؤ -> و, ئ -> ي, bare ء dropped
  2. taa marbuta/ha   ة -> ه
  3. alef maqsura/ya  ى -> ي
  4. optional spaces  :func:`squash` drops every space, and the search compares
                      squashed forms in their own layer, so "اموكسيسيلين 500"
                      and "اموكسيسيلين500" meet. Digits are NOT free: a digit run
                      in the query must appear as a whole run in the candidate,
                      so 500 never matches 1500 (see :func:`digit_runs_match`).
  5. misspellings     one- and two-character slips are caught by edit distance
                      over the squashed form, bounded by a trigram index
                      (levenshtein_less_equal, not a seq scan).
  6. Latin and numbers are never rewritten: Latin is lowercased, Arabic-Indic
                      and Persian digits become ASCII, nothing else is touched,
                      so "Augmentin 625" and "1 g" keep their meaning.

The SQL twin is ``arabic_search_fold`` / ``arabic_search_squash`` in migration
20261210001200. The two must agree character for character;
tests/test_wave3_arabic_search.py pushes a table of samples through both and
fails on any drift, the same way test_review3_hardening.py guards the name key.
"""

from __future__ import annotations

import re
import unicodedata

#: Everything that carries no searchable meaning, removed in one pass: tashkeel
#: and Quranic marks, tatweel, and the zero-width / bidi controls a Word or PDF
#: copy leaves behind. One pass, not three, because this runs per row on the
#: write path of every generated column.
_REMOVED = re.compile(
    "[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640"
    "\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_SPACES = re.compile(r"\s+")

#: One character in, one character out. Order matters only in that every
#: mapped character appears once.
_LETTERS = {
    # 1) hamza-carrying and alef variants -> bare alef
    "\u0623": "\u0627",  # أ
    "\u0625": "\u0627",  # إ
    "\u0622": "\u0627",  # آ
    "\u0671": "\u0627",  # ٱ
    "\u0672": "\u0627",  # ٲ
    "\u0673": "\u0627",  # ٳ
    # hamza on a seat
    "\u0624": "\u0648",  # ؤ -> و
    "\u0626": "\u064a",  # ئ -> ي
    "\u0621": "",  # ء dropped: دواء and دوا are the same word at the counter
    # 2) taa marbuta -> haa
    "\u0629": "\u0647",  # ة -> ه
    # 3) alef maqsura -> yaa
    "\u0649": "\u064a",  # ى -> ي
    # heh with yeh above (Persian/Urdu input methods)
    "\u06c0": "\u0647",  # ۀ -> ه
}

_DIGITS = {
    **{chr(0x0660 + i): str(i) for i in range(10)},  # ٠-٩ Arabic-Indic
    **{chr(0x06F0 + i): str(i) for i in range(10)},  # ۰-۹ Extended Arabic-Indic
}

_TRANSLATE = {
    **{ord(k): v for k, v in _LETTERS.items()},
    **{ord(k): v for k, v in _DIGITS.items()},
}


def fold(text: str | None) -> str:
    """The comparison form of a name, a query or a strength string.

    NFKC first (so Arabic presentation forms from Word become normal letters),
    then the rules above, then lowercase and single spaces. Idempotent: folding
    a folded string returns it unchanged.
    """
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", text)
    value = _REMOVED.sub("", value)
    value = value.translate(_TRANSLATE)
    value = _SPACES.sub(" ", value).strip()
    return value.lower()


def squash(text: str | None) -> str:
    """The space-free form: the layer that makes spaces optional.

    "اموكسيسيلين 500 مجم", "اموكسيسيلين500مجم" and "اموكسيسيلين   500مجم" all
    squash to the same string. Latin names keep their letters and digits, so
    "Augmentin 625" squashes to "augmentin625" and still matches
    "Augmentin 625 mg" -> "augmentin625mg".
    """
    return fold(text).replace(" ", "")


def digit_runs(text: str | None) -> list[str]:
    """Every run of digits in the folded text, in order. Empty when there is none."""
    return re.findall(r"\d+", fold(text))


def _runs_present(wanted: list[str], haystack: str) -> bool:
    """True when every wanted digit run sits in ``haystack`` as a whole run."""
    for run in wanted:
        start = haystack.find(run)
        found = False
        while start != -1:
            before = haystack[start - 1] if start > 0 else ""
            after_at = start + len(run)
            after = haystack[after_at] if after_at < len(haystack) else ""
            if not before.isdigit() and not after.isdigit():
                found = True
                break
            start = haystack.find(run, start + 1)
        if not found:
            return False
    return True


def digit_runs_match(query: str | None, candidate: str | None) -> bool:
    """True when every digit run of the query appears in the candidate as a whole
    run, not as part of a longer number.

    This is the guard that keeps the space-free layer from turning "500" into a
    match for "1500": 500 is a 250 mg pack's neighbour, and offering it as the
    same strength is the exact mistake the strength warning exists to prevent.

    The candidate is read both ways, folded and squashed, and either reading may
    satisfy the guard, because the query itself may be either. A pharmacist who
    types "augmentin625410c04" has one run where the pack's name has two, so the
    folded reading alone would reject the pack the customer is holding. The
    squashed reading alone would be too strict in the other direction: it glues a
    strength to the next number ("augmentin625327501"), which makes a real run
    look embedded in a longer one. Neither reading ever lets "500" pass for
    "1500", because gluing only happens where a space was dropped on both sides.
    """
    wanted = digit_runs(query)
    if not wanted:
        return True
    folded = fold(candidate)
    return _runs_present(wanted, folded) or _runs_present(wanted, folded.replace(" ", ""))


def query_forms(query: str) -> tuple[str, str]:
    """(folded, squashed) forms of a user query. Either may be empty."""
    folded = fold(query)
    return folded, folded.replace(" ", "")
