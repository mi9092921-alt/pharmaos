"""Arabic shaping and bidi reordering for the raster receipt path.

Pure standard library: no HarfBuzz, no ICU, no network. The two pieces a cheap
80mm printer cannot be trusted to do for Arabic are exactly these, so we do
them ourselves and hand the printer a bitmap instead of bytes:

1. **Shaping** — pick the isolated / initial / medial / final presentation form
   of each letter according to the letters around it, and form the lam-alef
   ligatures. The form table is derived from Unicode itself (each
   ``U+FE70..U+FEFC`` character carries a ``<form> <base letter>``
   decomposition), so it is not a hand-typed table that can drift.
2. **Bidi** — put the shaped clusters into visual order for a right-to-left
   line with embedded numbers and Latin words (UAX #9, the subset a receipt
   needs: rules P2/P3, N1/N2, I1/I2, L2, L4). Explicit embeddings, isolates
   and overrides are stripped rather than honoured; bracket pairing (N0) is not
   implemented. A receipt line has neither.

Both are deterministic and side-effect free, which is what makes the golden
byte tests in ``tests/test_printing_arabic.py`` meaningful.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# Presentation-form tags used by the Unicode decompositions.
ISOLATED = "isolated"
FINAL = "final"
INITIAL = "initial"
MEDIAL = "medial"

TATWEEL = 0x0640
ZWNJ = 0x200C
ZWJ = 0x200D


def _build_forms() -> dict[int, dict[str, int]]:
    """Map base letter -> {form: presentation codepoint} from Unicode data."""
    forms: dict[int, dict[str, int]] = {}
    for cp in range(0xFE70, 0xFF00):
        decomposition = unicodedata.decomposition(chr(cp))
        if not decomposition or not decomposition.startswith("<"):
            continue
        parts = decomposition.split()
        if len(parts) != 2:  # ligatures decompose to two letters; handled below
            continue
        form, base = parts[0][1:-1], int(parts[1], 16)
        forms.setdefault(base, {})[form] = cp
    return forms


def _build_ligatures() -> dict[tuple[int, int], dict[str, int]]:
    """Lam + alef ligatures: {(0x0644, alef): {form: codepoint}}."""
    ligatures: dict[tuple[int, int], dict[str, int]] = {}
    for cp in range(0xFE70, 0xFF00):
        decomposition = unicodedata.decomposition(chr(cp))
        if not decomposition or not decomposition.startswith("<"):
            continue
        parts = decomposition.split()
        if len(parts) != 3:
            continue
        form = parts[0][1:-1]
        first, second = int(parts[1], 16), int(parts[2], 16)
        ligatures.setdefault((first, second), {})[form] = cp
    return ligatures


FORMS = _build_forms()
LIGATURES = _build_ligatures()


def _is_mark(cp: int) -> bool:
    """Combining marks travel with their base letter and never break joining."""
    return unicodedata.category(chr(cp)) in {"Mn", "Me", "Cf"}


def _joins_forward(cp: int) -> bool:
    """True when the letter offers a connector to the following letter."""
    if cp in (TATWEEL, ZWJ):
        return True
    forms = FORMS.get(cp, {})
    return INITIAL in forms or MEDIAL in forms


def _joins_backward(cp: int) -> bool:
    """True when the letter accepts a connector from the preceding letter."""
    if cp in (TATWEEL, ZWJ):
        return True
    forms = FORMS.get(cp, {})
    return FINAL in forms or MEDIAL in forms


def _choose_form(cp: int, *, prev_connects: bool, next_connects: bool) -> str:
    forms = FORMS.get(cp, {})
    if prev_connects and next_connects and MEDIAL in forms:
        return MEDIAL
    if prev_connects and FINAL in forms:
        return FINAL
    if next_connects and INITIAL in forms:
        return INITIAL
    return ISOLATED


@dataclass(frozen=True)
class Cluster:
    """One visual unit: a shaped base character plus its combining marks."""

    text: str
    bidi_class: str
    base: int

    @property
    def is_neutral(self) -> bool:
        return self.bidi_class in {"WS", "ON", "ES", "ET", "CS", "BN"}

    @property
    def number_direction_class(self) -> str:
        """Class used when resolving adjacent neutrals (UAX #9 rule N1)."""
        return "R" if self.bidi_class in {"EN", "AN"} else self.bidi_class


def shape(text: str) -> list[Cluster]:
    """Shape Arabic text into presentation forms, in logical order.

    Latin and digits pass through untouched. Each returned cluster carries the
    bidi class of its base character, so :func:`reorder` can work on the shaped
    text without a second classification pass.
    """
    codepoints = [ord(ch) for ch in text]
    shaped: list[Cluster] = []

    index = 0
    while index < len(codepoints):
        cp = codepoints[index]
        if cp in (ZWNJ, ZWJ):
            # Zero-width controls steer joining but have no glyph of their own.
            index += 1
            continue

        # Collect the marks that follow this base character.
        marks: list[str] = []
        look = index + 1
        while look < len(codepoints) and _is_mark(codepoints[look]) and codepoints[look] != ZWJ:
            marks.append(chr(codepoints[look]))
            look += 1

        if cp in FORMS:
            # Lam followed by an alef: one ligature glyph instead of two letters.
            next_base = _next_joining_base(codepoints, look)
            ligature = LIGATURES.get((cp, next_base)) if next_base is not None else None
            if ligature is not None:
                prev_connects = _prev_connects(codepoints, index)
                form = FINAL if prev_connects and FINAL in ligature else ISOLATED
                shaped.append(Cluster(chr(ligature[form]) + "".join(marks), "AL", cp))
                index = _skip_marks(codepoints, look + 1)  # past the alef itself
                continue

            prev_connects = _prev_connects(codepoints, index)
            next_connects = _next_connects(codepoints, look)
            form = _choose_form(cp, prev_connects=prev_connects, next_connects=next_connects)
            form_cp = FORMS[cp].get(form, cp)
            shaped.append(Cluster(chr(form_cp) + "".join(marks), _class_of(cp), cp))
        elif cp == TATWEEL:
            shaped.append(Cluster(chr(cp) + "".join(marks), "AL", cp))
        else:
            shaped.append(Cluster(chr(cp) + "".join(marks), _class_of(cp), cp))

        index = _skip_marks(codepoints, index + 1)

    return shaped


def _skip_marks(codepoints: list[int], start: int) -> int:
    index = start
    while index < len(codepoints) and _is_mark(codepoints[index]) and codepoints[index] != ZWJ:
        index += 1
    return index


def _next_joining_base(codepoints: list[int], start: int) -> int | None:
    index = start
    while index < len(codepoints):
        cp = codepoints[index]
        if cp == ZWNJ:
            return None
        if cp == ZWJ or _is_mark(cp):
            index += 1
            continue
        return cp
    return None


def _prev_base_index(codepoints: list[int], index: int) -> int | None:
    look = index - 1
    while look >= 0:
        cp = codepoints[look]
        if cp == ZWNJ:
            return None
        if cp == ZWJ or _is_mark(cp):
            look -= 1
            continue
        return look
    return None


def _prev_connects(codepoints: list[int], index: int) -> bool:
    previous = _prev_base_index(codepoints, index)
    if previous is None:
        return False
    return _joins_forward(codepoints[previous])


def _next_connects(codepoints: list[int], start: int) -> bool:
    following = _next_joining_base(codepoints, start)
    if following is None:
        return False
    return _joins_backward(following)


def _class_of(cp: int) -> str:
    return unicodedata.bidirectional(chr(cp)) or "ON"


def _resolved_classes(clusters: list[Cluster]) -> list[str]:
    """Apply the UAX #9 weak rules (W2..W7) a receipt line actually needs.

    Without W4 a decimal point counts as a neutral, which splits ``60.00`` into
    two right-to-left runs and prints the price as ``00.60`` — the exact class
    of silent, plausible-looking error this module exists to prevent.
    """
    original = [cluster.bidi_class for cluster in clusters]
    classes = list(original)

    # W2: European numbers after an Arabic letter become Arabic numbers.
    last_strong: str | None = None
    for index, cls in enumerate(original):
        if cls in {"R", "AL", "L"}:
            last_strong = cls
        if cls == "EN" and last_strong == "AL":
            classes[index] = "AN"

    # W3: Arabic letters are treated as right-to-left for the rest of the rules.
    classes = ["R" if cls == "AL" else cls for cls in classes]

    # W4: a common separator between two numbers of the same type joins them.
    # A hyphen (ES) only ever joins European numbers, never Arabic-Indic ones —
    # that is why "60.00" stays one number but "٢٠٢٦-١٢-١٠" reads as three
    # number groups, exactly as FriBidi lays it out.
    for index in range(1, len(classes) - 1):
        separator = classes[index]
        before, after = classes[index - 1], classes[index + 1]
        if before != after:
            continue
        if separator == "CS" and before in {"EN", "AN"}:
            classes[index] = before
        elif separator == "ES" and before == "EN":
            classes[index] = "EN"

    # W5: a terminator next to a European number is part of that number.
    for index, cls in enumerate(classes):
        if cls != "ET":
            continue
        prev: str | None = classes[index - 1] if index > 0 else None
        nxt: str | None = classes[index + 1] if index + 1 < len(classes) else None
        if prev == "EN" or nxt == "EN":
            classes[index] = "EN"

    # W6: leftover separators and terminators are neutral.
    classes = ["ON" if cls in {"ES", "ET", "CS"} else cls for cls in classes]

    # W7: European numbers after Latin text stay left-to-right.
    last_strong = None
    for index, cls in enumerate(classes):
        if cls in {"R", "L"}:
            last_strong = cls
        if cls == "EN" and last_strong == "L":
            classes[index] = "L"
    return classes


def _levels(clusters: list[Cluster], base_level: int) -> list[int]:
    """Embedding level per cluster for a single-run line (UAX #9 N1/N2, I1/I2)."""
    classes = _resolved_classes(clusters)
    levels: list[int] = []
    for cls in classes:
        if cls in {"R", "AL"}:
            levels.append(base_level)
        elif cls in {"L", "EN", "AN"}:
            levels.append(base_level + 1)
        else:
            levels.append(-1)  # unresolved neutral

    index = 0
    while index < len(levels):
        if levels[index] != -1:
            index += 1
            continue
        end = index
        while end < len(levels) and levels[end] == -1:
            end += 1
        before = _direction_class(classes, index - 1, -1)
        after = _direction_class(classes, end, 1)
        resolved = _level_for(before, base_level) if before == after else base_level
        for position in range(index, end):
            levels[position] = resolved
        index = end
    return levels


def _direction_class(classes: list[str], start: int, step: int) -> str | None:
    """Nearest strong direction (numbers count as R, per rule N1)."""
    index = start
    while 0 <= index < len(classes):
        cls = classes[index]
        if cls in {"R", "L"}:
            return cls
        if cls in {"EN", "AN"}:
            return "R"
        index += step
    return None


def _level_for(direction: str | None, base_level: int) -> int:
    if direction == "L":
        return base_level + 1
    return base_level


_MIRRORED = {
    0x0028: 0x0029,
    0x0029: 0x0028,
    0x005B: 0x005D,
    0x005D: 0x005B,
    0x007B: 0x007D,
    0x007D: 0x007B,
    0x003C: 0x003E,
    0x003E: 0x003C,
}


def reorder(clusters: list[Cluster], *, base_level: int = 1) -> list[Cluster]:
    """Reorder shaped clusters into visual order (UAX #9 L2 + L4 mirroring).

    ``base_level`` 1 means the paragraph is right-to-left, which is the case for
    every line of an Egyptian pharmacy receipt.
    """
    if not clusters:
        return []

    levels = _levels(clusters, base_level)
    visual = list(reversed(clusters))
    visual_levels = list(reversed(levels))

    # L2: reverse back each maximal run at or above the second level so numbers
    # and Latin words read left-to-right inside the reversed line.
    index = 0
    while index < len(visual):
        if visual_levels[index] <= base_level:
            index += 1
            continue
        end = index
        while end < len(visual) and visual_levels[end] > base_level:
            end += 1
        visual[index:end] = list(reversed(visual[index:end]))
        visual_levels[index:end] = list(reversed(visual_levels[index:end]))
        index = end

    # L4: mirror brackets that ended up inside a right-to-left run.
    mirrored: list[Cluster] = []
    for cluster, level in zip(visual, visual_levels, strict=True):
        if level % 2 == 1 and len(cluster.text) >= 1:
            first = ord(cluster.text[0])
            if first in _MIRRORED:
                cluster = Cluster(
                    chr(_MIRRORED[first]) + cluster.text[1:], cluster.bidi_class, cluster.base
                )
        mirrored.append(cluster)
    return mirrored


def visual_text(text: str) -> str:
    """Shaped + reordered text — the glyph sequence a reader sees left to right."""
    return "".join(cluster.text for cluster in reorder(shape(text)))


def is_rtl_text(text: str) -> bool:
    """True when the text contains a right-to-left character."""
    return any(unicodedata.bidirectional(ch) in {"R", "AL", "AN"} for ch in text)
