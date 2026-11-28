"""Build a deterministic pair index from the local FDA/openFDA label evidence.

This is an evidence index, not a clinical approval process.  The source labels
are preserved separately; this script only links an exact RxNorm ingredient
name in a label's interaction text to an ingredient named by that label.
Every emitted row therefore remains ``source_evidence_unreviewed`` and is
allowed at runtime only as a development warning.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any


SALT_WORDS = {
    "acetate",
    "benzoate",
    "bromide",
    "carbonate",
    "chloride",
    "citrate",
    "fumarate",
    "gluconate",
    "hydrobromide",
    "hydrochloride",
    "maleate",
    "mesilate",
    "mesylate",
    "nitrate",
    "phosphate",
    "potassium",
    "sodium",
    "succinate",
    "sulfate",
    "tartrate",
    "tosylate",
    "valerate",
}
TOKEN_RE = re.compile(r"[a-z0-9]+")
TAG_RE = re.compile(r"<[^>]+>")


def _tokens(value: str) -> list[str]:
    return TOKEN_RE.findall(html.unescape(value).lower())


def _aliases(name: str) -> set[tuple[str, ...]]:
    tokens = _tokens(name)
    aliases = {tuple(tokens)} if tokens else set()
    base = tuple(token for token in tokens if token not in SALT_WORDS)
    if len("".join(base)) >= 5:
        aliases.add(base)
    return aliases


def _read_ingredients(path: Path) -> tuple[dict[str, list[tuple[tuple[str, ...], str]]], set[str]]:
    by_first: dict[str, list[tuple[tuple[str, ...], str]]] = defaultdict(list)
    ingredient_ids: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        ingredient_id = record.get("ingredient_id")
        name = record.get("name")
        if not isinstance(ingredient_id, str) or not isinstance(name, str):
            continue
        ingredient_ids.add(ingredient_id)
        for alias in _aliases(name):
            by_first[alias[0]].append((alias, ingredient_id))
    for values in by_first.values():
        values.sort(key=lambda item: len(item[0]), reverse=True)
    return dict(by_first), ingredient_ids


def _find_ingredients(value: str, by_first: dict[str, list[tuple[tuple[str, ...], str]]]) -> set[str]:
    tokens = _tokens(TAG_RE.sub(" ", value))
    found: set[str] = set()
    for index, token in enumerate(tokens):
        for alias, ingredient_id in by_first.get(token, []):
            end = index + len(alias)
            if end <= len(tokens) and tokens[index:end] == list(alias):
                found.add(ingredient_id)
                break
    return found


def _source_text(record: dict[str, Any]) -> str:
    sections = record.get("drug_interactions") or []
    tables = record.get("drug_interactions_table") or []
    values = [value for value in [*sections, *tables] if isinstance(value, str)]
    return " ".join(values)


def _excerpt(text: str, names: list[str]) -> str:
    clean = re.sub(r"\s+", " ", TAG_RE.sub(" ", html.unescape(text))).strip()
    lower = clean.lower()
    positions = [lower.find(name.lower()) for name in names if name]
    position = min((value for value in positions if value >= 0), default=0)
    return clean[max(0, position - 180) : position + 620]


def build(root: Path) -> tuple[int, int]:
    by_first, ingredient_ids = _read_ingredients(root / "catalog" / "global-ingredients.jsonl")
    source_path = root / "evidence" / "openfda-label-interactions-current-through-20261114.jsonl.gz"
    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    with gzip.open(source_path, "rt", encoding="utf-8") as source:
        for line in source:
            record = json.loads(line)
            text = _source_text(record)
            if not text:
                continue

            primary: set[str] = set()
            primary_names: list[str] = []
            for field in ("substance_names", "generic_names"):
                for name in record.get(field) or []:
                    if not isinstance(name, str):
                        continue
                    matches = _find_ingredients(name, by_first)
                    primary.update(matches)
                    if matches:
                        primary_names.append(name)
                if primary:
                    break
            if not primary:
                primary = {
                    f"ing_rxcui_{value}"
                    for value in record.get("rxcuis") or []
                    if f"ing_rxcui_{value}" in ingredient_ids
                }
            if not primary:
                continue

            mentioned = _find_ingredients(text, by_first) - primary
            if not mentioned:
                continue

            label_id = record.get("label_id")
            if not isinstance(label_id, str):
                continue
            names = [name for name in primary_names if isinstance(name, str)]
            for first in primary:
                for second in mentioned:
                    if first == second:
                        continue
                    pair = tuple(sorted((first, second)))
                    row = grouped.setdefault(
                        pair,
                        {
                            "interaction_id": "source_" + hashlib.sha1(
                                f"{pair[0]}:{pair[1]}".encode("utf-8")
                            ).hexdigest()[:16],
                            "ingredient_a": pair[0],
                            "ingredient_b": pair[1],
                            "severity": None,
                            "evidence_type": "openFDA drug_interactions label evidence",
                            "source_section": "7 / drug_interactions",
                            "clinical_effect": None,
                            "mechanism": None,
                            "management": None,
                            "source_document_ids": [],
                            "source_urls": [],
                            "evidence_count": 0,
                            "evidence_excerpt": None,
                            "clinical_review_status": "source_evidence_unreviewed",
                            "runtime_action": "warn_only_no_block",
                        },
                    )
                    row["evidence_count"] += 1
                    if len(row["source_document_ids"]) < 8:
                        row["source_document_ids"].append(label_id)
                    source_url = record.get("source_url")
                    if (
                        isinstance(source_url, str)
                        and source_url
                        and source_url not in row["source_urls"]
                        and len(row["source_urls"]) < 8
                    ):
                        row["source_urls"].append(source_url)
                    if row["evidence_excerpt"] is None:
                        row["evidence_excerpt"] = _excerpt(text, names)

    output = root / "ddi" / "source-relations.jsonl"
    output.write_text(
        "".join(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
            for value in sorted(grouped.values(), key=lambda item: item["interaction_id"])
        ),
        encoding="utf-8",
    )
    return len(grouped), output.stat().st_size


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    count, size = build(args.root.resolve())
    print(json.dumps({"source_relations": count, "bytes": size}))


if __name__ == "__main__":
    main()
