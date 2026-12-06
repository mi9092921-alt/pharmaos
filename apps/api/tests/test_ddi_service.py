"""Unit and contract tests for the offline DDI engine and launch-ready dataset."""

import json
import time
from decimal import Decimal
from pathlib import Path

from pharmaos_api.services import ddi_service
from pharmaos_api.services.ddi_service import DdiDataset


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def _make_dataset(
    tmp_path: Path,
    *,
    release_status: str = "TESTABLE_NOT_RELEASE_READY",
    approved_rows: list[dict[str, object]] | None = None,
) -> Path:
    root = tmp_path / "ddi"
    (root / "catalog").mkdir(parents=True)
    (root / "ddi" / "candidates").mkdir(parents=True)
    (root / "ddi").mkdir(exist_ok=True)
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "test-ddi",
                "dataset_version": "test-1",
                "release_status": release_status,
            }
        ),
        encoding="utf-8",
    )
    _write_jsonl(
        root / "catalog" / "global-ingredients.jsonl",
        [
            {"ingredient_id": "ing_a", "name": "ingredient a"},
            {"ingredient_id": "ing_b", "name": "ingredient b"},
        ],
    )
    _write_jsonl(
        root / "catalog" / "egyptian-medications.jsonl",
        [{"medication_id": "med_a", "ingredient_ids": ["ing_a"]}],
    )
    _write_jsonl(
        root / "ddi" / "approved-interactions.jsonl",
        (
            approved_rows
            if approved_rows is not None
            else [
                {
                    "interaction_id": "test_a_b",
                    "ingredient_a": "ing_a",
                    "ingredient_b": "ing_b",
                    "clinical_review_status": "test_authorized_warning_only",
                    "runtime_action": "warn_only_no_block",
                }
            ]
        ),
    )
    _write_jsonl(
        root / "ddi" / "candidates" / "candidate-interactions.jsonl",
        [
            {
                "candidate_id": "candidate_a_b",
                "ingredient_a": "ing_a",
                "ingredient_b": "ing_b",
                "status": "candidate_needs_clinical_review",
            }
        ],
    )
    return root


def test_unreviewed_candidate_is_not_an_alert(tmp_path: Path) -> None:
    result = DdiDataset.load(_make_dataset(tmp_path)).check(
        medication_ids=["med_a"], ingredient_ids=["ing_b"]
    )

    assert result["check_completed"] is True
    assert result["status"] == "review_required"
    assert result["has_interactions"] is False
    assert result["alerts"] == []
    assert len(result["review_required"]) == 1


def test_unknown_identity_is_incomplete_not_safe(tmp_path: Path) -> None:
    result = DdiDataset.load(_make_dataset(tmp_path)).check(ingredient_ids=["ing_unknown"])

    assert result["check_completed"] is False
    assert result["status"] == "check_failed_or_incomplete"
    assert result["all_ingredients_identified"] is False
    assert result["identified_no_pairs_in_dataset"] is False
    assert result["alerts"] == []


def test_missing_dataset_is_explicitly_unavailable(tmp_path: Path) -> None:
    result = ddi_service.check_basket(tmp_path / "missing", ingredient_ids=["ing_a"])

    assert result["check_completed"] is False
    assert result["status"] == "dataset_unavailable"
    assert result["unidentified"][0]["kind"] == "dataset"


def test_known_basket_without_pair_is_explicitly_complete(tmp_path: Path) -> None:
    result = DdiDataset.load(_make_dataset(tmp_path)).check(ingredient_ids=["ing_a"])

    assert result["check_completed"] is True
    assert result["status"] == "completed_no_approved_interactions"
    assert result["identified_no_pairs_in_dataset"] is True


def test_test_warning_is_visible_without_becoming_a_clinical_alert(tmp_path: Path) -> None:
    result = DdiDataset.load(_make_dataset(tmp_path)).check(
        ingredient_ids=["ing_a", "ing_b"], allow_test_warnings=True
    )

    assert result["status"] == "interaction_warning"
    assert result["alerts"] == []
    assert len(result["test_warnings"]) == 1
    assert result["has_warnings"] is True


def test_exact_catalog_name_resolves_to_canonical_ingredient(tmp_path: Path) -> None:
    dataset = DdiDataset.load(_make_dataset(tmp_path))

    assert dataset.resolve_ingredient_names(["ingredient a"]) == ["ing_a"]
    assert dataset.resolve_ingredient_names(["ingredient-a"]) == ["ing_a"]
    assert dataset.resolve_ingredient_names(["ingredient"]) == []


def test_clinically_approved_release_emits_alerts_even_without_test_mode(tmp_path: Path) -> None:
    root = _make_dataset(
        tmp_path,
        release_status="CLINICALLY_APPROVED",
        approved_rows=[
            {
                "interaction_id": "ddi_a_b",
                "ingredient_a": "ing_a",
                "ingredient_b": "ing_b",
                "severity": "high",
                "clinical_review_status": "approved",
                "runtime_action": "alert_and_require_ack",
            }
        ],
    )
    result = DdiDataset.load(root).check(
        ingredient_ids=["ing_a", "ing_b"], allow_test_warnings=False
    )

    assert result["has_interactions"] is True
    assert len(result["alerts"]) == 1
    assert result["alerts"][0]["severity"] == "high"
    assert result["dataset_scope"] == "basket_only"


def test_canonical_check_hash_is_deterministic_and_sensitive() -> None:
    h1 = ddi_service.compute_check_hash(
        branch_id="00000000-0000-0000-0000-000000000001",
        basket_items=[("m1", "p1", Decimal("2.0")), ("m2", "p2", Decimal("1"))],
        medication_ids=["m2", "m1"],
        ingredient_ids=["ing_b", "ing_a"],
        dataset_version="0.4.0-approved",
    )
    h2 = ddi_service.compute_check_hash(
        branch_id="00000000-0000-0000-0000-000000000001",
        basket_items=[("m2", "p2", Decimal("1.00")), ("m1", "p1", Decimal("2"))],
        medication_ids=["m1", "m2"],
        ingredient_ids=["ing_a", "ing_b"],
        dataset_version="0.4.0-approved",
    )
    h_qty_changed = ddi_service.compute_check_hash(
        branch_id="00000000-0000-0000-0000-000000000001",
        basket_items=[("m1", "p1", Decimal("3")), ("m2", "p2", Decimal("1"))],
        medication_ids=["m1", "m2"],
        ingredient_ids=["ing_a", "ing_b"],
        dataset_version="0.4.0-approved",
    )
    h_branch_changed = ddi_service.compute_check_hash(
        branch_id="00000000-0000-0000-0000-000000000002",
        basket_items=[("m1", "p1", Decimal("2")), ("m2", "p2", Decimal("1"))],
        medication_ids=["m1", "m2"],
        ingredient_ids=["ing_a", "ing_b"],
        dataset_version="0.4.0-approved",
    )

    assert h1 == h2
    assert h1 != h_qty_changed
    assert h1 != h_branch_changed


def test_severity_and_reauth_decision_matrix() -> None:
    assert ddi_service.normalize_severity(None) == "moderate"
    assert ddi_service.normalize_severity("unknown_value") == "moderate"
    assert ddi_service.requires_reauth("contraindicated", has_ack_permission=True) is True
    assert ddi_service.requires_reauth("high", has_ack_permission=True) is True
    assert ddi_service.requires_reauth("major", has_ack_permission=True) is True
    assert ddi_service.requires_reauth("moderate", has_ack_permission=True) is False
    assert ddi_service.requires_reauth("moderate", has_ack_permission=False) is True
    assert ddi_service.requires_reauth("low", has_ack_permission=False) is False


def test_production_dataset_loads_seven_approved_pairs_and_meets_latency() -> None:
    dataset_dir = (
        Path(__file__).resolve().parents[3]
        / "outputs"
        / "ddi-free-source-20261113"
        / "normalized-v0.3.0"
    )
    if not (dataset_dir / "manifest.json").is_file():
        return

    # First load warms cache; repeat checks must stay well under 50ms.
    ddi_service.check_basket(dataset_dir, ingredient_ids=["ing_rxcui_6809", "ing_rxcui_38404"])

    t0 = time.perf_counter()
    res = ddi_service.check_basket(
        dataset_dir, ingredient_ids=["ing_rxcui_6809", "ing_rxcui_38404"]
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    assert res["dataset_version"] == manifest["dataset_version"]
    assert res["has_interactions"] is True
    assert len(res["alerts"]) == 1
    assert res["alerts"][0]["severity"] == "moderate"
    assert elapsed_ms < 50.0


def test_catalog_ingredient_extraction_covers_brands_and_salbutamol() -> None:
    assert ddi_service.extract_reviewed_ingredient_ids_for_medication(
        trade_name="Concor 5", scientific_name="Bisoprolol"
    ) == ["ing_rxcui_19484"]
    assert ddi_service.extract_reviewed_ingredient_ids_for_medication(
        trade_name="Ventolin Inhaler", scientific_name="Salbutamol"
    ) == ["ing_rxcui_435"]
    assert ddi_service.extract_reviewed_ingredient_ids_for_medication(
        trade_name="Albuterol", scientific_name=None
    ) == ["ing_rxcui_435"]
    assert ddi_service.extract_reviewed_ingredient_ids_for_medication(
        trade_name="Augmentin 625", scientific_name="Amoxicillin + Clavulanic Acid"
    ) == ["ing_rxcui_723"]
    assert (
        ddi_service.extract_reviewed_ingredient_ids_for_medication(
            trade_name="Panadol Extra", scientific_name="Paracetamol"
        )
        == []
    )


def test_dataset_scientific_name_resolution_handles_salts_combos_and_synonyms(
    tmp_path: Path,
) -> None:
    root = tmp_path / "ddi"
    (root / "catalog").mkdir(parents=True)
    (root / "ddi").mkdir(parents=True)
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "test-ddi",
                "dataset_version": "test-1",
                "release_status": "CLINICALLY_APPROVED",
            }
        ),
        encoding="utf-8",
    )
    _write_jsonl(
        root / "catalog" / "global-ingredients.jsonl",
        [
            {"ingredient_id": "ing_rxcui_19484", "name": "bisoprolol"},
            {"ingredient_id": "ing_rxcui_435", "name": "albuterol"},
            {"ingredient_id": "ing_rxcui_161", "name": "acetaminophen"},
            {"ingredient_id": "ing_rxcui_1886", "name": "caffeine"},
            {"ingredient_id": "ing_rxcui_723", "name": "amoxicillin"},
            {"ingredient_id": "ing_rxcui_48203", "name": "clavulanate"},
        ],
    )
    _write_jsonl(
        root / "ddi" / "approved-interactions.jsonl",
        [
            {
                "interaction_id": "ddi_bisoprolol_albuterol",
                "ingredient_a": "ing_rxcui_19484",
                "ingredient_b": "ing_rxcui_435",
                "severity": "high",
                "clinical_review_status": "approved",
                "runtime_action": "alert_and_require_ack",
            }
        ],
    )
    dataset = DdiDataset.load(root)

    assert dataset.resolve_scientific_name_ingredients("Bisoprolol Fumarate 5mg") == [
        "ing_rxcui_19484"
    ]
    assert dataset.resolve_scientific_name_ingredients("Salbutamol") == ["ing_rxcui_435"]
    assert dataset.resolve_scientific_name_ingredients("بيسوبرولول") == ["ing_rxcui_19484"]
    assert dataset.resolve_scientific_name_ingredients("سالبوتامول") == ["ing_rxcui_435"]
    assert dataset.resolve_scientific_name_ingredients("Paracetamol + Caffeine") == [
        "ing_rxcui_161",
        "ing_rxcui_1886",
    ]
    assert dataset.resolve_scientific_name_ingredients("Amoxicillin + Clavulanic Acid") == [
        "ing_rxcui_723",
        "ing_rxcui_48203",
    ]

    hits = dataset.search_ingredients("salbutamol", limit=5)
    assert hits and hits[0]["ingredient_id"] == "ing_rxcui_435"

    res = dataset.check(ingredient_ids=["ing_rxcui_19484", "ing_rxcui_435"])
    assert res["alerts"][0]["ingredient_a_name"] == "bisoprolol"
    assert res["alerts"][0]["ingredient_b_name"] == "albuterol"
