"""Validate the clinical fields and provenance of an approved DDI dataset."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ALLOWED_SEVERITIES = {
    "minor",
    "low",
    "moderate",
    "major",
    "high",
    "contraindicated",
}
REQUIRED_APPROVED_FIELDS = (
    "severity",
    "clinical_effect",
    "management",
    "clinical_review_status",
    "runtime_action",
    "reviewed_by",
    "reviewed_at",
    "source_dataset",
    "source_version",
    "source_document_id",
    "source_section",
    "source_url",
)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"Expected JSON object at {path}:{line_number}")
        rows.append(value)
    return rows


def validate(dataset_root: Path) -> dict[str, Any]:
    dataset_root = dataset_root.resolve()
    manifest = _read_json(dataset_root / "manifest.json")
    approved_path = dataset_root / "ddi" / "approved-interactions.jsonl"
    rows = _read_jsonl(approved_path)
    errors: list[str] = []
    pairs: set[tuple[str, str]] = set()

    for index, row in enumerate(rows, 1):
        first = row.get("ingredient_a")
        second = row.get("ingredient_b")
        if not isinstance(first, str) or not isinstance(second, str) or first == second:
            errors.append(f"row {index}: invalid ingredient pair")
            continue
        pair = tuple(sorted((first, second)))
        if pair in pairs:
            errors.append(f"row {index}: duplicate pair {pair[0]}::{pair[1]}")
        pairs.add(pair)
        for field in REQUIRED_APPROVED_FIELDS:
            value = row.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append(f"row {index}: missing {field}")
        severity = row.get("severity")
        if isinstance(severity, str) and severity.strip().lower() not in ALLOWED_SEVERITIES:
            errors.append(f"row {index}: unsupported severity {severity!r}")
        if row.get("clinical_review_status") != "approved":
            errors.append(f"row {index}: clinical_review_status is not approved")
        if row.get("runtime_action") != "alert_and_require_ack":
            errors.append(f"row {index}: runtime_action is not alert_and_require_ack")

    result = {
        "dataset_root": str(dataset_root),
        "dataset_id": manifest.get("dataset_id"),
        "dataset_version": manifest.get("dataset_version"),
        "release_status": manifest.get("release_status"),
        "approved_records": len(rows),
        "unique_pairs": len(pairs),
        "valid": not errors,
        "errors": errors,
    }
    if errors:
        raise SystemExit(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_root", type=Path)
    args = parser.parse_args()
    print(json.dumps(validate(args.dataset_root), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
