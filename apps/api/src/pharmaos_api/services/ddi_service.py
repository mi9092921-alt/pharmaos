"""Local, deterministic drug--drug interaction checks.

The runtime consumes clinically approved rows for production alerts and the
local source-evidence index for development-only warning tests.  Source rows
are never treated as clinical approval and never block a sale.

The service is file-backed for the first slice of the feature.  It is fast
enough for the offline POS path, has no network dependency, and can later be
swapped for the same contract backed by local PostgreSQL tables.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.deps import user_has_permission
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.models import (
    DdiAckToken,
    DdiAuditLog,
    DdiIngredient,
    DdiOverrideReason,
    DdiReview,
    Medication,
    MedicationIngredient,
    User,
)
from pharmaos_api.security.passwords import verify_password


class DdiDatasetError(RuntimeError):
    """The local DDI package is missing or malformed."""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DdiDatasetError(f"Unable to read DDI dataset file: {path}") from exc
    if not isinstance(value, dict):
        raise DdiDatasetError(f"DDI dataset manifest must be an object: {path}")
    return value


def _read_jsonl(path: Path, *, required: bool) -> list[dict[str, Any]]:
    if not path.exists():
        if required:
            raise DdiDatasetError(f"Missing DDI dataset file: {path}")
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise DdiDatasetError(f"Unable to read DDI dataset file: {path}") from exc
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DdiDatasetError(f"Invalid JSONL at {path}:{line_number}") from exc
        if not isinstance(value, dict):
            raise DdiDatasetError(f"DDI JSONL record must be an object at {path}:{line_number}")
        records.append(value)
    return records


def _unique_strings(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _pair_key(first: str, second: str) -> tuple[str, str]:
    return (first, second) if first <= second else (second, first)


def _identity_name_key(value: str) -> str:
    """Normalize an exact English ingredient name for local POS identity lookup."""

    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def resolve_dataset_dir(configured: str | Path | None) -> str | None:
    """Find the offline release without depending on the process CWD.

    The packaged API lives at ``resources/api/pharmaos-api.exe`` while the
    Dataset lives at ``resources/ddi``.  The launcher normally supplies this
    through ``DDI_DATASET_DIR``; the executable-relative fallback keeps the
    feature working if an older launcher or a Windows shortcut drops that
    environment variable.
    """

    # An explicit path is authoritative. Silently falling back to a different
    # dataset when that path is missing can make the pharmacist believe the
    # configured release is active while the engine is using another artifact.
    explicit = configured or os.environ.get("DDI_DATASET_DIR")
    if explicit:
        candidate = Path(explicit).expanduser()
        return str(candidate.resolve()) if (candidate / "manifest.json").is_file() else None

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent.parent / "ddi")
    candidates.append(Path.cwd() / "outputs" / "ddi-free-source-20261113" / "normalized-v0.3.0")
    for candidate in candidates:
        if (candidate / "manifest.json").is_file():
            return str(candidate.resolve())
    # A configured-but-missing artifact is the same operational state as an
    # unset artifact: the caller must receive an explicit incomplete result,
    # not a filesystem exception that breaks unrelated sales/test flows.
    return None


def compute_check_hash(
    *,
    branch_id: str | uuid.UUID | None,
    basket_items: Iterable[tuple[str, str, str | Decimal]],
    medication_ids: Iterable[str],
    ingredient_ids: Iterable[str],
    dataset_version: str,
    contract_version: str = "1",
) -> str:
    """Compute canonical SHA-256 check_hash per DDI contract § 4.2."""

    normalized_basket = sorted(
        (
            {
                "medication_id": str(med_id).strip().lower(),
                "packaging_id": str(pkg_id).strip().lower(),
                "quantity": str(Decimal(str(qty)).normalize()) if str(qty).strip() else "0",
            }
            for med_id, pkg_id, qty in basket_items
        ),
        key=lambda item: (item["medication_id"], item["packaging_id"], item["quantity"]),
    )
    input_payload = {
        "branch_id": str(branch_id).strip().lower() if branch_id is not None else None,
        "contract_version": contract_version,
        "basket": normalized_basket,
        "medication_ids": sorted(
            str(mid).strip().lower() for mid in _unique_strings(medication_ids)
        ),
        "ingredient_ids": sorted(_unique_strings(ingredient_ids)),
        "dataset_version": dataset_version,
    }
    return hashlib.sha256(
        json.dumps(input_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


@dataclass(frozen=True)
class DdiDataset:
    """In-memory indexes for one immutable local dataset release."""

    root: Path
    dataset_id: str
    dataset_version: str
    release_status: str
    ingredient_names: dict[str, str]
    ingredient_name_index: dict[str, tuple[str, ...]]
    medication_ingredients: dict[str, tuple[str, ...]]
    approved_pairs: dict[tuple[str, str], dict[str, Any]]
    test_warning_pairs: dict[tuple[str, str], dict[str, Any]]
    source_warning_pairs: dict[tuple[str, str], dict[str, Any]]
    candidate_pairs: dict[tuple[str, str], tuple[dict[str, Any], ...]]

    @classmethod
    def load(cls, root: str | Path) -> DdiDataset:
        dataset_root = Path(root).expanduser().resolve()
        if not dataset_root.is_dir():
            raise DdiDatasetError(f"DDI dataset directory does not exist: {dataset_root}")

        manifest = _read_json(dataset_root / "manifest.json")
        version = manifest.get("dataset_version")
        if not isinstance(version, str) or not version:
            raise DdiDatasetError("DDI dataset manifest has no dataset_version")
        dataset_id = manifest.get("dataset_id")
        if not isinstance(dataset_id, str) or not dataset_id:
            raise DdiDatasetError("DDI dataset manifest has no dataset_id")
        release_status = manifest.get("release_status")
        if not isinstance(release_status, str) or not release_status:
            raise DdiDatasetError("DDI dataset manifest has no release_status")

        ingredient_names: dict[str, str] = {}
        for record in _read_jsonl(
            dataset_root / "catalog" / "global-ingredients.jsonl", required=True
        ):
            ingredient_id = record.get("ingredient_id")
            name = record.get("name")
            if isinstance(ingredient_id, str) and isinstance(name, str):
                ingredient_names[ingredient_id] = name
        name_index: dict[str, list[str]] = {}
        for ingredient_id, name in ingredient_names.items():
            key = _identity_name_key(name)
            if key:
                name_index.setdefault(key, []).append(ingredient_id)

        medication_ingredients: dict[str, tuple[str, ...]] = {}
        # The global medication catalog is intentionally not used as a runtime
        # identity map yet: its current release contains label observations,
        # not reviewed application-medication mappings. Keep the first POS
        # path small and deterministic; future enriched releases can add a
        # mapped catalog file here without changing the check contract.
        medication_paths = (dataset_root / "catalog" / "egyptian-medications.jsonl",)
        for medication_path in medication_paths:
            for record in _read_jsonl(medication_path, required=False):
                medication_id = record.get("medication_id")
                ingredient_ids = record.get("ingredient_ids")
                if not isinstance(medication_id, str) or not isinstance(ingredient_ids, list):
                    continue
                normalized = tuple(
                    _unique_strings(value for value in ingredient_ids if isinstance(value, str))
                )
                if normalized:
                    medication_ingredients[medication_id] = normalized

        approved_pairs: dict[tuple[str, str], dict[str, Any]] = {}
        test_warning_pairs: dict[tuple[str, str], dict[str, Any]] = {}
        for record in _read_jsonl(
            dataset_root / "ddi" / "approved-interactions.jsonl", required=True
        ):
            first = record.get("ingredient_a")
            second = record.get("ingredient_b")
            if not isinstance(first, str) or not isinstance(second, str) or first == second:
                continue
            pair = _pair_key(first, second)
            if (
                release_status == "CLINICALLY_APPROVED"
                and record.get("clinical_review_status") == "approved"
            ):
                approved_pairs[pair] = record
            elif (
                release_status == "TESTABLE_NOT_RELEASE_READY"
                and record.get("clinical_review_status") == "test_authorized_warning_only"
                and record.get("runtime_action") == "warn_only_no_block"
            ):
                test_warning_pairs[pair] = record

        source_warning_pairs: dict[tuple[str, str], dict[str, Any]] = {}
        for record in _read_jsonl(dataset_root / "ddi" / "source-relations.jsonl", required=False):
            first = record.get("ingredient_a")
            second = record.get("ingredient_b")
            if not isinstance(first, str) or not isinstance(second, str) or first == second:
                continue
            pair = _pair_key(first, second)
            if (
                release_status == "TESTABLE_NOT_RELEASE_READY"
                and record.get("clinical_review_status") == "source_evidence_unreviewed"
                and record.get("runtime_action") == "warn_only_no_block"
            ):
                source_warning_pairs[pair] = record

        candidates_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for record in _read_jsonl(
            dataset_root / "ddi" / "candidates" / "candidate-interactions.jsonl",
            required=False,
        ):
            first = record.get("ingredient_a")
            second = record.get("ingredient_b")
            if isinstance(first, str) and isinstance(second, str) and first != second:
                candidates_by_pair.setdefault(_pair_key(first, second), []).append(record)

        return cls(
            root=dataset_root,
            dataset_id=dataset_id,
            dataset_version=version,
            release_status=release_status,
            ingredient_names=ingredient_names,
            ingredient_name_index={key: tuple(value) for key, value in name_index.items()},
            medication_ingredients=medication_ingredients,
            approved_pairs=approved_pairs,
            test_warning_pairs=test_warning_pairs,
            source_warning_pairs=source_warning_pairs,
            candidate_pairs={key: tuple(value) for key, value in candidates_by_pair.items()},
        )

    def resolve_ingredient_names(self, names: Iterable[str]) -> list[str]:
        """Resolve only unambiguous exact catalog names; never fuzzy-match."""

        resolved: list[str] = []
        for name in names:
            key = _identity_name_key(name)
            matches = self.ingredient_name_index.get(key, ())
            if len(matches) == 1:
                resolved.append(matches[0])
        return _unique_strings(resolved)

    def check(
        self,
        *,
        medication_ids: Iterable[str] = (),
        ingredient_ids: Iterable[str] = (),
        source_medication_ids: Iterable[str] | None = None,
        allow_test_warnings: bool = False,
        branch_id: str | uuid.UUID | None = None,
        basket_items: Iterable[tuple[str, str, str | Decimal]] = (),
    ) -> dict[str, Any]:
        mapped_medications = _unique_strings(medication_ids)
        requested_medications = _unique_strings(
            source_medication_ids if source_medication_ids is not None else mapped_medications
        )
        requested_ingredients = _unique_strings(ingredient_ids)
        resolved_ingredients: list[str] = list(requested_ingredients)
        unidentified: list[dict[str, str]] = []

        for medication_id in mapped_medications:
            mapped = self.medication_ingredients.get(medication_id)
            if not mapped:
                unidentified.append(
                    {
                        "kind": "medication",
                        "id": medication_id,
                        "reason": "ingredient_mapping_missing",
                    }
                )
                continue
            resolved_ingredients.extend(mapped)

        resolved_ingredients = _unique_strings(resolved_ingredients)
        for ingredient_id in resolved_ingredients:
            if ingredient_id not in self.ingredient_names:
                unidentified.append(
                    {
                        "kind": "ingredient",
                        "id": ingredient_id,
                        "reason": "ingredient_not_in_catalog",
                    }
                )

        check_hash = compute_check_hash(
            branch_id=branch_id,
            basket_items=basket_items,
            medication_ids=requested_medications,
            ingredient_ids=resolved_ingredients,
            dataset_version=self.dataset_version,
        )

        basket_pairs = {
            _pair_key(first, second)
            for index, first in enumerate(resolved_ingredients)
            for second in resolved_ingredients[index + 1 :]
            if first != second
        }
        approved = [
            self._interaction_payload(self.approved_pairs[pair], pair)
            for pair in sorted(basket_pairs & self.approved_pairs.keys())
        ]
        test_warnings = (
            [
                self._interaction_payload(self.test_warning_pairs[pair], pair)
                for pair in sorted(basket_pairs & self.test_warning_pairs.keys())
            ]
            if allow_test_warnings
            else []
        )
        source_warnings = (
            [
                self._interaction_payload(self.source_warning_pairs[pair], pair)
                for pair in sorted(
                    basket_pairs
                    & self.source_warning_pairs.keys()
                    - self.test_warning_pairs.keys()
                    - self.approved_pairs.keys()
                )
            ]
            if allow_test_warnings
            else []
        )
        review_required = [
            self._interaction_payload(record, pair)
            for pair in sorted(basket_pairs & self.candidate_pairs.keys())
            for record in self.candidate_pairs[pair]
        ]

        complete = bool(resolved_ingredients) and not unidentified
        if unidentified:
            status = "check_failed_or_incomplete"
        elif approved or test_warnings or source_warnings:
            status = "interaction_warning"
        elif review_required:
            status = "review_required"
        else:
            status = "completed_no_approved_interactions"

        return {
            "check_completed": complete,
            "status": status,
            "has_interactions": bool(approved) if complete else False,
            "has_warnings": (
                bool(approved or test_warnings or source_warnings) if complete else False
            ),
            "all_ingredients_identified": complete,
            "medication_ids": requested_medications,
            "ingredient_ids": resolved_ingredients,
            "unidentified": unidentified,
            "identified_no_pairs_in_dataset": (
                not approved
                and not test_warnings
                and not source_warnings
                and not review_required
                and complete
            ),
            "alerts": approved,
            "test_warnings": test_warnings,
            "source_warnings": source_warnings,
            "review_required": review_required,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "dataset_scope": "basket_only",
            "check_hash": check_hash,
        }

    @staticmethod
    def _interaction_payload(record: dict[str, Any], pair: tuple[str, str]) -> dict[str, Any]:
        return {
            "interaction_id": record.get("interaction_id") or record.get("candidate_id"),
            "ingredient_a": pair[0],
            "ingredient_b": pair[1],
            "severity": record.get("severity"),
            "clinical_effect": record.get("clinical_effect"),
            "mechanism": record.get("mechanism"),
            "management": record.get("management"),
            "evidence_type": record.get("evidence_type"),
            "source_document_id": record.get("source_document_id"),
            "source_section": record.get("source_section"),
            "clinical_review_status": record.get("clinical_review_status"),
            "runtime_action": record.get("runtime_action"),
            "evidence_count": record.get("evidence_count"),
            "source_document_ids": record.get("source_document_ids", []),
            "source_urls": record.get("source_urls", []),
            "evidence_excerpt": record.get("evidence_excerpt"),
        }


def check_basket(
    dataset_dir: str | Path | None,
    *,
    medication_ids: Iterable[str] = (),
    ingredient_ids: Iterable[str] = (),
    source_medication_ids: Iterable[str] | None = None,
    allow_test_warnings: bool = False,
    branch_id: str | uuid.UUID | None = None,
    basket_items: Iterable[tuple[str, str, str | Decimal]] = (),
) -> dict[str, Any]:
    """Load and check one basket; no network or database access is performed."""

    resolved_dataset_dir = resolve_dataset_dir(dataset_dir)
    if not resolved_dataset_dir:
        return {
            "check_completed": False,
            "status": "dataset_unavailable",
            "has_interactions": False,
            "all_ingredients_identified": False,
            "medication_ids": _unique_strings(
                source_medication_ids if source_medication_ids is not None else medication_ids
            ),
            "ingredient_ids": [],
            "unidentified": [
                {"kind": "dataset", "id": "", "reason": "dataset_directory_not_configured"}
            ],
            "identified_no_pairs_in_dataset": False,
            "alerts": [],
            "test_warnings": [],
            "source_warnings": [],
            "review_required": [],
            "dataset_id": None,
            "dataset_version": None,
            "dataset_scope": "basket_only",
            "check_hash": None,
        }
    dataset = _load_cached_dataset(resolved_dataset_dir)
    return dataset.check(
        medication_ids=medication_ids,
        ingredient_ids=ingredient_ids,
        source_medication_ids=source_medication_ids,
        allow_test_warnings=allow_test_warnings,
        branch_id=branch_id,
        basket_items=basket_items,
    )


def resolve_ingredient_names(dataset_dir: str | Path | None, names: Iterable[str]) -> list[str]:
    """Resolve exact local ingredient names for development identity bridging."""

    resolved_dataset_dir = resolve_dataset_dir(dataset_dir)
    if not resolved_dataset_dir:
        return []
    return _load_cached_dataset(resolved_dataset_dir).resolve_ingredient_names(names)


async def load_reviewed_medication_ingredients(
    session: AsyncSession, medication_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Load only reviewed DB mappings; pending mappings are incomplete."""

    ids = tuple(dict.fromkeys(medication_ids))
    if not ids:
        return {}
    stmt = (
        select(
            MedicationIngredient.medication_id,
            MedicationIngredient.ingredient_id,
        )
        .join(DdiIngredient, DdiIngredient.ingredient_id == MedicationIngredient.ingredient_id)
        .where(
            MedicationIngredient.medication_id.in_(ids),
            MedicationIngredient.is_deleted.is_(False),
            MedicationIngredient.mapping_status == "reviewed",
            DdiIngredient.is_deleted.is_(False),
        )
    )
    result: dict[uuid.UUID, list[str]] = {}
    for medication_id, ingredient_id in (await session.execute(stmt)).all():
        result.setdefault(medication_id, []).append(ingredient_id)
    return {medication_id: tuple(ingredients) for medication_id, ingredients in result.items()}


@lru_cache(maxsize=4)
def _load_cached_dataset(dataset_dir: str | Path) -> DdiDataset:
    """Cache immutable, versioned releases for sub-50ms repeat checks."""

    return DdiDataset.load(dataset_dir)


DDI_ACK_TTL_MINUTES = 10
DDI_REAUTH_HOURLY_CAP = 20

_SEVERITY_RANK: dict[str, int] = {
    "minor": 1,
    "low": 1,
    "moderate": 2,
    "major": 3,
    "high": 3,
    "contraindicated": 4,
}


def normalize_severity(severity: str | None) -> str:
    """Map dataset severity labels; NULL/unknown defaults to 'moderate' per § 4.5."""
    if not severity:
        return "moderate"
    val = severity.strip().lower()
    if val in _SEVERITY_RANK:
        return val
    return "moderate"


def highest_severity(alerts: Iterable[dict[str, Any]]) -> str | None:
    """Return the highest severity label among alerts, or None if empty."""
    best_rank = 0
    best_label: str | None = None
    for alert in alerts:
        norm = normalize_severity(alert.get("severity"))
        rank = _SEVERITY_RANK.get(norm, 2)
        if rank > best_rank:
            best_rank = rank
            best_label = norm
    return best_label


def requires_reauth(severity: str | None, *, has_ack_permission: bool) -> bool:
    """Determine if password re-auth is required per decision matrix § 4.5."""
    if severity is None:
        return False
    norm = normalize_severity(severity)
    rank = _SEVERITY_RANK.get(norm, 2)
    return rank >= 3 or (rank == 2 and not has_ack_permission)


async def record_ddi_audit(
    session: AsyncSession,
    *,
    event_type: str,
    branch_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    delegate_id: uuid.UUID | None = None,
    review_id: uuid.UUID | None = None,
    token_id: uuid.UUID | None = None,
    invoice_id: uuid.UUID | None = None,
    fingerprint: str | None = None,
    dataset_version: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Append one immutable audit event to ddi_audit_log."""
    entry = DdiAuditLog(
        event_type=event_type,
        branch_id=branch_id,
        actor_id=actor_id,
        delegate_id=delegate_id,
        review_id=review_id,
        token_id=token_id,
        invoice_id=invoice_id,
        fingerprint=fingerprint,
        dataset_version=dataset_version,
        payload=payload or {},
    )
    session.add(entry)


async def list_override_reasons(session: AsyncSession) -> list[dict[str, Any]]:
    """Return active DDI override reasons for POS modal selection."""
    stmt = (
        select(DdiOverrideReason)
        .where(
            DdiOverrideReason.is_deleted.is_(False),
            DdiOverrideReason.is_active.is_(True),
        )
        .order_by(DdiOverrideReason.code)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "code": row.code,
            "label_ar": row.label_ar,
            "label_en": row.label_en,
            "applies_to": row.applies_to,
        }
        for row in rows
    ]


async def issue_ack_token(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    session_user_id: uuid.UUID,
    issued_by: uuid.UUID,
    fingerprint_kind: str,
    fingerprint: str,
    kind: str,
    decisions: list[dict[str, Any]],
    dataset_version: str | None = None,
) -> dict[str, Any]:
    """Upsert DdiReview and issue a single-use 256-bit ack token (10-min TTL)."""
    if fingerprint_kind not in ("full_check", "basket_only"):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid fingerprint_kind.")
    if kind not in ("alerts_ack", "check_skipped"):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="Invalid ack kind.")

    upsert_stmt = (
        pg_insert(DdiReview)
        .values(
            branch_id=branch_id,
            session_user_id=session_user_id,
            issued_by=issued_by,
            fingerprint_kind=fingerprint_kind,
            fingerprint=fingerprint,
            kind=kind,
            decisions=decisions,
        )
        .on_conflict_do_update(
            constraint="uq_ddi_review",
            set_={
                "issued_by": issued_by,
                "kind": kind,
                "decisions": decisions,
            },
        )
        .returning(DdiReview.id)
    )
    review_id = (await session.execute(upsert_stmt)).scalar_one()

    raw_token = secrets.token_hex(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = datetime.now(UTC) + timedelta(minutes=DDI_ACK_TTL_MINUTES)

    token_row = DdiAckToken(
        review_id=review_id,
        token_hash=token_hash,
        fingerprint_kind=fingerprint_kind,
        fingerprint=fingerprint,
        kind=kind,
        issued_by=issued_by,
        session_user_id=session_user_id,
        decisions=decisions,
        expires_at=expires_at,
    )
    session.add(token_row)
    await session.flush()

    delegate_id = issued_by if issued_by != session_user_id else None
    await record_ddi_audit(
        session,
        event_type="DDI_DECISION_RECORDED",
        branch_id=branch_id,
        actor_id=session_user_id,
        delegate_id=delegate_id,
        review_id=review_id,
        fingerprint=fingerprint,
        dataset_version=dataset_version,
        payload={"kind": kind, "decisions_count": len(decisions)},
    )
    await record_ddi_audit(
        session,
        event_type="DDI_ACK_ISSUED",
        branch_id=branch_id,
        actor_id=session_user_id,
        delegate_id=delegate_id,
        review_id=review_id,
        token_id=token_row.id,
        fingerprint=fingerprint,
        dataset_version=dataset_version,
        payload={"kind": kind, "fingerprint_kind": fingerprint_kind},
    )

    return {
        "token": raw_token,
        "expires_at": expires_at.isoformat(),
        "review_id": str(review_id),
    }


async def reverify_and_issue_ack(
    session: AsyncSession,
    *,
    branch_id: uuid.UUID,
    requester: User,
    target_username: str | None,
    password: str,
    fingerprint_kind: str,
    fingerprint: str,
    kind: str,
    decisions: list[dict[str, Any]],
    dataset_version: str | None = None,
) -> dict[str, Any]:
    """Re-verify password (self or delegated pharmacist) and issue ack token."""
    if target_username and target_username != requester.username:
        stmt = select(User).where(
            User.username == target_username,
            User.is_deleted.is_(False),
            User.is_active.is_(True),
        )
        target_user = (await session.execute(stmt)).scalar_one_or_none()
        is_delegated = True
    else:
        target_user = requester
        is_delegated = False

    if target_user is None:
        await record_ddi_audit(
            session,
            event_type="DDI_REAUTH_FAILED",
            branch_id=branch_id,
            actor_id=requester.id,
            fingerprint=fingerprint,
            dataset_version=dataset_version,
            payload={"reason": "target_user_not_found", "target_username": target_username},
        )
        await session.commit()
        raise ApiError(ErrorCode.DDI_REAUTH_FAILED, 401)

    if not await user_has_permission(session, target_user, "ddi.acknowledge"):
        await record_ddi_audit(
            session,
            event_type="DDI_REAUTH_FAILED",
            branch_id=branch_id,
            actor_id=requester.id,
            delegate_id=target_user.id if is_delegated else None,
            fingerprint=fingerprint,
            dataset_version=dataset_version,
            payload={"reason": "missing_ddi_acknowledge_permission"},
        )
        await session.commit()
        raise ApiError(ErrorCode.DDI_PERMISSION_DENIED, 403)

    # Enforce hourly failed-attempt cap (§ 4.5).
    one_hour_ago = datetime.now(UTC) - timedelta(hours=1)
    if is_delegated:
        cap_stmt = select(func.count(DdiAuditLog.id)).where(
            DdiAuditLog.event_type == "DDI_REAUTH_FAILED",
            DdiAuditLog.delegate_id == target_user.id,
            DdiAuditLog.created_at >= one_hour_ago,
        )
    else:
        cap_stmt = select(func.count(DdiAuditLog.id)).where(
            DdiAuditLog.event_type == "DDI_REAUTH_FAILED",
            DdiAuditLog.actor_id == requester.id,
            DdiAuditLog.delegate_id.is_(None),
            DdiAuditLog.created_at >= one_hour_ago,
        )
    recent_failures = (await session.execute(cap_stmt)).scalar_one()
    if recent_failures >= DDI_REAUTH_HOURLY_CAP:
        await record_ddi_audit(
            session,
            event_type="DDI_REAUTH_LOCKED",
            branch_id=branch_id,
            actor_id=requester.id,
            delegate_id=target_user.id if is_delegated else None,
            fingerprint=fingerprint,
            dataset_version=dataset_version,
            payload={"recent_failures": recent_failures, "cap": DDI_REAUTH_HOURLY_CAP},
        )
        await session.commit()
        raise ApiError(ErrorCode.DDI_REAUTH_LOCKED, 423)

    if not verify_password(target_user.password_hash, password):
        await record_ddi_audit(
            session,
            event_type="DDI_REAUTH_FAILED",
            branch_id=branch_id,
            actor_id=requester.id,
            delegate_id=target_user.id if is_delegated else None,
            fingerprint=fingerprint,
            dataset_version=dataset_version,
            payload={"reason": "invalid_password"},
        )
        await session.commit()
        raise ApiError(ErrorCode.DDI_REAUTH_FAILED, 401)

    return await issue_ack_token(
        session,
        branch_id=branch_id,
        session_user_id=requester.id,
        issued_by=target_user.id,
        fingerprint_kind=fingerprint_kind,
        fingerprint=fingerprint,
        kind=kind,
        decisions=decisions,
        dataset_version=dataset_version,
    )


async def verify_and_consume_ack_in_sale(
    session: AsyncSession,
    *,
    raw_token: str | None,
    invoice_id: uuid.UUID,
    branch_id: uuid.UUID,
    cashier_id: uuid.UUID,
    computed_check_hash: str,
    alerts: list[dict[str, Any]],
    dataset_version: str | None,
) -> None:
    """Enforce DDI ack token presence, hash match, and atomic consumption in create_sale."""
    has_alerts = len(alerts) > 0
    if not raw_token:
        if has_alerts:
            await record_ddi_audit(
                session,
                event_type="DDI_ACK_REJECTED",
                branch_id=branch_id,
                actor_id=cashier_id,
                invoice_id=invoice_id,
                fingerprint=computed_check_hash,
                dataset_version=dataset_version,
                payload={"reason": "missing_ack_token", "alerts_count": len(alerts)},
            )
            raise ApiError(ErrorCode.DDI_ACK_REQUIRED, 409)
        return

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    consume_stmt = text("""
        UPDATE ddi_ack_tokens
        SET consumed_invoice_id = :invoice_id, consumed_at = NOW()
        WHERE token_hash = :token_hash
          AND consumed_at IS NULL
          AND expires_at > NOW()
        RETURNING id, kind, fingerprint_kind, fingerprint, session_user_id, decisions
    """)
    row = (
        (
            await session.execute(
                consume_stmt,
                {"token_hash": token_hash, "invoice_id": invoice_id},
            )
        )
        .mappings()
        .first()
    )

    if row is None:
        await record_ddi_audit(
            session,
            event_type="DDI_ACK_REJECTED",
            branch_id=branch_id,
            actor_id=cashier_id,
            invoice_id=invoice_id,
            fingerprint=computed_check_hash,
            dataset_version=dataset_version,
            payload={"reason": "token_invalid_expired_or_consumed"},
        )
        raise ApiError(ErrorCode.DDI_ACK_INVALID, 409)

    if row["session_user_id"] != cashier_id:
        raise ApiError(ErrorCode.DDI_ACK_INVALID, 403)

    if row["fingerprint"] != computed_check_hash:
        raise ApiError(ErrorCode.DDI_ACK_MISMATCH, 409)

    if has_alerts and row["kind"] != "alerts_ack":
        raise ApiError(ErrorCode.DDI_ACK_MISMATCH, 409)


_REVIEWED_INGREDIENT_KEYWORDS: dict[str, str] = {
    "bisoprolol": "ing_rxcui_19484",
    "concor": "ing_rxcui_19484",
    "كونكور": "ing_rxcui_19484",
    "albuterol": "ing_rxcui_435",
    "salbutamol": "ing_rxcui_435",
    "ventolin": "ing_rxcui_435",
    "فنتولين": "ing_rxcui_435",
    "amoxicillin": "ing_rxcui_723",
    "augmentin": "ing_rxcui_723",
    "أوجمنتين": "ing_rxcui_723",
    "probenecid": "ing_rxcui_8698",
    "بروبينسيد": "ing_rxcui_8698",
    "allopurinol": "ing_rxcui_519",
    "zyloric": "ing_rxcui_519",
    "زيلوريك": "ing_rxcui_519",
    "warfarin": "ing_rxcui_11289",
    "marevan": "ing_rxcui_11289",
    "ماريفان": "ing_rxcui_11289",
    "metformin": "ing_rxcui_6809",
    "glucophage": "ing_rxcui_6809",
    "جلوكوفاج": "ing_rxcui_6809",
    "topiramate": "ing_rxcui_38404",
    "topamax": "ing_rxcui_38404",
    "توباماكس": "ing_rxcui_38404",
    "azithromycin": "ing_rxcui_18631",
    "zithromax": "ing_rxcui_18631",
    "زيثروماكس": "ing_rxcui_18631",
    "pantoprazole": "ing_rxcui_40790",
    "controloc": "ing_rxcui_40790",
    "كونترولوك": "ing_rxcui_40790",
}


def extract_reviewed_ingredient_ids_for_medication(
    *,
    scientific_name: str | None = None,
    trade_name: str | None = None,
    trade_name_ar: str | None = None,
) -> list[str]:
    """Match exact word tokens in scientific/trade names to approved DDI ingredients."""

    found: list[str] = []
    seen: set[str] = set()
    for field in (scientific_name, trade_name, trade_name_ar):
        if not field:
            continue
        tokens = re.findall(r"[^\s+/,&;()]+", field.casefold())
        for token in tokens:
            ing_id = _REVIEWED_INGREDIENT_KEYWORDS.get(token)
            if ing_id and ing_id not in seen:
                seen.add(ing_id)
                found.append(ing_id)
    return found


async def sync_medication_ingredients_from_catalog(
    session: AsyncSession,
    med: Medication,
    *,
    actor_id: uuid.UUID,
) -> list[str]:
    """Ensure newly created/updated medications link to known approved DDI ingredients."""

    candidate_ids = extract_reviewed_ingredient_ids_for_medication(
        scientific_name=med.scientific_name,
        trade_name=med.trade_name,
        trade_name_ar=med.trade_name_ar,
    )
    if not candidate_ids:
        return []

    existing_ing_ids = set(
        (
            await session.execute(
                select(DdiIngredient.ingredient_id).where(
                    DdiIngredient.ingredient_id.in_(candidate_ids),
                    DdiIngredient.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    valid_ids = [ing_id for ing_id in candidate_ids if ing_id in existing_ing_ids]
    if not valid_ids:
        return []

    rows = [
        {
            "medication_id": med.id,
            "ingredient_id": ing_id,
            "mapping_status": "reviewed",
            "mapping_source": "catalog_exact_ingredient_sync",
            "mapping_confidence": Decimal("1.0"),
            "created_by": actor_id,
            "updated_by": actor_id,
        }
        for ing_id in valid_ids
    ]
    stmt = (
        pg_insert(MedicationIngredient)
        .values(rows)
        .on_conflict_do_nothing(constraint="uq_medication_ingredient")
    )
    await session.execute(stmt)
    return valid_ids
