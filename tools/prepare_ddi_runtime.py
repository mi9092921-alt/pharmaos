"""Validate and stage the minimal offline DDI runtime package.

The clinical dataset is intentionally not stored in Git.  A release job or a
developer supplies its immutable unpacked artifact through ``--source`` (or
``DDI_DATASET_DIR``), and this tool copies only the files the POS runtime
needs into the installer staging directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from validate_ddi_approved_dataset import validate


DEFAULT_SOURCE = Path("outputs/ddi-free-source-20261113/normalized-v0.3.0")
DEFAULT_DESTINATION = Path("installer/dist/ddi")
REQUIRED_RUNTIME_FILES = (
    "manifest.json",
    "catalog/global-ingredients.jsonl",
    "ddi/approved-interactions.jsonl",
    "ddi/source-relations.jsonl",
)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _read_checksums(path: Path) -> dict[str, str]:
    checksums: dict[str, str] = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise ValueError(f"Invalid checksum record at {path}:{line_number}")
        checksums[parts[1].lstrip("*")] = parts[0].lower()
    return checksums


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_relative_path(value: str) -> Path:
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Runtime file must be a safe relative path: {value}")
    return relative


def prepare(source: Path, destination: Path, spec_path: Path) -> dict[str, Any]:
    source = source.resolve()
    destination = destination.resolve()
    spec = _read_json(spec_path.resolve())
    expected_id = spec.get("dataset_id")
    expected_version = spec.get("dataset_version")
    expected_status = spec.get("release_status")
    if not all(isinstance(value, str) and value for value in (expected_id, expected_version)):
        raise ValueError(f"DDI release spec is missing dataset identity: {spec_path}")

    manifest = _read_json(source / "manifest.json")
    for field, expected in (
        ("dataset_id", expected_id),
        ("dataset_version", expected_version),
        ("release_status", expected_status),
    ):
        if manifest.get(field) != expected:
            raise ValueError(
                f"DDI {field} mismatch: expected {expected!r}, got {manifest.get(field)!r}"
            )
    if manifest.get("release_status") != "CLINICALLY_APPROVED":
        raise ValueError("Only a CLINICALLY_APPROVED DDI release may be staged for runtime")
    if manifest.get("clinical_approval_required") is True and not manifest.get(
        "pharmacist_reviewer_id"
    ):
        raise ValueError("Clinically approved DDI release has no pharmacist reviewer")

    # Validate every approved interaction before it can enter the installer.
    validation = validate(source)
    checksums_path = source / "checksums.sha256"
    if not checksums_path.is_file():
        raise ValueError(f"DDI artifact is missing checksums.sha256: {checksums_path}")
    checksums = _read_checksums(checksums_path)

    runtime_files = tuple(spec.get("required_runtime_files") or REQUIRED_RUNTIME_FILES)
    if runtime_files != REQUIRED_RUNTIME_FILES:
        raise ValueError("DDI release spec runtime file list does not match the runtime contract")
    verified: dict[str, str] = {}
    for relative_name in runtime_files:
        relative = _safe_relative_path(relative_name)
        source_file = source / relative
        if not source_file.is_file():
            raise ValueError(f"DDI runtime file is missing: {source_file}")
        expected_sha = checksums.get(relative_name)
        if expected_sha is None:
            raise ValueError(f"DDI runtime file has no checksum: {relative_name}")
        actual_sha = _sha256(source_file)
        if actual_sha != expected_sha:
            raise ValueError(
                f"DDI checksum mismatch for {relative_name}: expected {expected_sha}, got {actual_sha}"
            )
        verified[relative_name] = actual_sha

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = Path(tempfile.mkdtemp(prefix=f"{destination.name}-", dir=destination.parent))
    try:
        for relative_name in runtime_files:
            relative = _safe_relative_path(relative_name)
            target = temp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, target)
        (temp_path / "checksums.sha256").write_text(
            "".join(f"{digest}  {name}\n" for name, digest in verified.items()),
            encoding="utf-8",
        )
        if destination.exists():
            shutil.rmtree(destination)
        temp_path.replace(destination)
    except Exception:
        shutil.rmtree(temp_path, ignore_errors=True)
        raise

    return {
        "dataset_id": expected_id,
        "dataset_version": expected_version,
        "release_status": expected_status,
        "approved_records": validation["approved_records"],
        "destination": str(destination),
        "files": verified,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--destination", type=Path, default=DEFAULT_DESTINATION)
    parser.add_argument(
        "--spec", type=Path, default=Path("installer/ddi-runtime-release.json")
    )
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.destination, args.spec), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
