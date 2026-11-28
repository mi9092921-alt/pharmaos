"""Prepare the largest safe DDI clinical-review queue from label evidence.

This tool does not approve interactions.  It turns the deterministic
``source-relations.jsonl`` evidence index into a reviewable queue while
preserving provenance and explicitly keeping runtime warnings non-blocking.

The queue is intentionally broader than the production dataset: a source
relation may be a true interaction, a class-level mention, or a label passage
that ultimately says there is no clinically meaningful interaction.  That is
why severity, clinical effect, and management remain unset until a pharmacist
reviews the source passage.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


NEGATIVE_RE = re.compile(
    r"\b(?:no (?:clinically )?significant (?:drug )?interaction|"
    r"no interaction|did not affect|no effect|not clinically significant|"
    r"not known to interact)\b",
    re.IGNORECASE,
)
CRITICAL_RE = re.compile(
    r"\b(?:contraindicat|avoid|do not use|should not|fatal|death|"
    r"life[- ]threatening|severe|serious|torsade|qt prolong|"
    r"respiratory depression|lactic acidosis|serotonin syndrome|"
    r"hemorrhage|haemorrhage|bleeding|anaphylaxis)\w*\b",
    re.IGNORECASE,
)
ACTION_RE = re.compile(
    r"\b(?:monitor|monitoring|adjust|dose|dosage|reduce|increase|"
    r"caution|risk|warning|hold|discontinue|not recommended|avoid|"
    r"contraindicat)\w*\b",
    re.IGNORECASE,
)

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}

# Standalone catalog tokens that commonly occur as salts, excipients, or
# formulation words inside labels.  They remain in the queue for identity
# curation, but must not outrank a clinically specific ingredient pair.
STANDALONE_IDENTITY_REVIEW_NAMES = {
    "acetate",
    "bicarbonate",
    "calcium",
    "chloride",
    "citrate",
    "gluconate",
    "magnesium",
    "phosphate",
    "potassium",
    "sodium",
    "sulfate",
}


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"Expected JSON object at {path}:{line_number}")
        records.append(value)
    return records


def _pair(record: dict[str, Any]) -> tuple[str, str] | None:
    first = record.get("ingredient_a")
    second = record.get("ingredient_b")
    if not isinstance(first, str) or not isinstance(second, str) or first == second:
        return None
    return tuple(sorted((first, second)))


def _priority(
    record: dict[str, Any], ingredient_names: tuple[str | None, str | None]
) -> tuple[str, str, list[str]]:
    excerpt = str(record.get("evidence_excerpt") or "")
    evidence_count = record.get("evidence_count")
    count = evidence_count if isinstance(evidence_count, int) else 0
    negative = bool(NEGATIVE_RE.search(excerpt))
    critical = bool(CRITICAL_RE.search(excerpt))
    action = bool(ACTION_RE.search(excerpt))
    identity_flags = [
        "standalone_salt_or_ion_token"
        for name in ingredient_names
        if isinstance(name, str)
        and name.strip().casefold() in STANDALONE_IDENTITY_REVIEW_NAMES
    ]

    if identity_flags:
        return "P3", "identity curation required before clinical review", identity_flags

    # Priority is a review-order signal, never a clinical severity assignment.
    if critical and not negative:
        return "P0", "explicit high-consequence label language", []
    if action and count >= 2:
        return "P1", "actionable label language with repeated evidence", []
    if action or count >= 3:
        return "P2", "actionable or repeated label evidence", []
    if negative:
        return "P3", "possible non-interaction or negative label statement", []
    return "P3", "single or non-actionable label mention", []


def prepare(dataset_root: Path, output_path: Path, report_path: Path) -> dict[str, Any]:
    dataset_root = dataset_root.resolve()
    source_path = dataset_root / "ddi" / "source-relations.jsonl"
    approved_path = dataset_root / "ddi" / "approved-interactions.jsonl"
    ingredients_path = dataset_root / "catalog" / "global-ingredients.jsonl"
    for path in (source_path, approved_path, ingredients_path):
        if not path.is_file():
            raise FileNotFoundError(path)

    manifest = _read_json(dataset_root / "manifest.json")
    ingredients = {
        record["ingredient_id"]: record["name"]
        for record in _read_jsonl(ingredients_path)
        if isinstance(record.get("ingredient_id"), str)
        and isinstance(record.get("name"), str)
    }
    approved_pairs = {
        pair for record in _read_jsonl(approved_path) if (pair := _pair(record)) is not None
    }
    source_records = _read_jsonl(source_path)

    queue: list[dict[str, Any]] = []
    skipped_invalid = 0
    skipped_approved = 0
    missing_names = 0
    priority_counts: Counter[str] = Counter()
    evidence_buckets: Counter[str] = Counter()
    identity_flag_counts: Counter[str] = Counter()

    for record in source_records:
        pair = _pair(record)
        if pair is None:
            skipped_invalid += 1
            continue
        if pair in approved_pairs:
            skipped_approved += 1
            continue

        first, second = pair
        first_name = ingredients.get(first)
        second_name = ingredients.get(second)
        if first_name is None or second_name is None:
            missing_names += 1
        priority, rationale, identity_flags = _priority(
            record, (first_name, second_name)
        )
        evidence_count = record.get("evidence_count")
        bucket = (
            "1"
            if evidence_count == 1
            else "2-3"
            if isinstance(evidence_count, int) and evidence_count <= 3
            else "4+"
        )
        priority_counts[priority] += 1
        evidence_buckets[bucket] += 1
        identity_flag_counts.update(identity_flags)

        queue.append(
            {
                "review_id": f"review_{record['interaction_id']}",
                "source_relation_id": record["interaction_id"],
                "ingredient_a": first,
                "ingredient_b": second,
                "ingredient_a_name": first_name,
                "ingredient_b_name": second_name,
                "review_priority": priority,
                "review_priority_rationale": rationale,
                "review_quality_flags": identity_flags,
                "review_status": "pending_clinical_review",
                "clinical_review_status": "source_evidence_unreviewed",
                # Keep the production contract's exact field names in the
                # worksheet.  Null means "not clinically determined yet";
                # it is not a default severity and cannot be promoted.
                "severity": None,
                "clinical_effect": None,
                "management": None,
                "clinical_fields_status": "pending_pharmacist_review",
                "approval_eligible": False,
                "evidence_type": record.get("evidence_type"),
                "source_section": record.get("source_section"),
                "evidence_count": evidence_count,
                "evidence_excerpt": record.get("evidence_excerpt"),
                "source_document_ids": record.get("source_document_ids", []),
                "source_urls": record.get("source_urls", []),
                "runtime_action": "warn_only_no_block",
                "promotion_requirements": [
                    "pharmacist_reviewer_id",
                    "reviewed_at",
                    "severity",
                    "clinical_effect",
                    "management",
                    "source_document_id",
                    "source_section",
                    "source_url",
                ],
            }
        )

    queue.sort(
        key=lambda record: (
            PRIORITY_ORDER[record["review_priority"]],
            -(record["evidence_count"] or 0),
            record["source_relation_id"],
        )
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
            for record in queue
        ),
        encoding="utf-8",
    )

    generated_at = datetime.now(UTC).isoformat()
    report = {
        "generated_at": generated_at,
        "dataset_root": str(dataset_root),
        "dataset_id": manifest.get("dataset_id"),
        "dataset_version": manifest.get("dataset_version"),
        "release_status_unchanged": manifest.get("release_status"),
        "source_relations_total": len(source_records),
        "approved_pairs_excluded": skipped_approved,
        "review_queue_records": len(queue),
        "invalid_source_relations_skipped": skipped_invalid,
        "records_with_missing_ingredient_names": missing_names,
        "priority_counts": dict(sorted(priority_counts.items())),
        "evidence_count_buckets": dict(sorted(evidence_buckets.items())),
        "review_quality_flag_counts": dict(sorted(identity_flag_counts.items())),
        "output_file": str(output_path.resolve()),
        "safety_contract": {
            "auto_approval": False,
            "runtime_action": "warn_only_no_block",
            "severity_is_unset_until_pharmacist_review": True,
            "clinical_fields_present_on_every_queue_record": True,
            "release_ready": False,
            "note": (
                "A source label mention may describe a true interaction, a class-level "
                "mention, or no clinically meaningful interaction; every record requires "
                "pharmacist disposition before promotion."
            ),
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = prepare(args.dataset_root, args.output, args.report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
