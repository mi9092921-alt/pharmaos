"""Write tests/cost_surface_ratchet.json from the app's own OpenAPI.

Generated, committed, and checked by tests/test_cost_surface_ratchet.py: the file is a claim
about the tree, so it is regenerated in the same commit as any change that moves it - the rule
the suite manifest, the query baseline, the harness contract and the gate's record all follow.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))

from tests.cost_surfaces import walk_cost_surfaces  # noqa: E402

from pharmaos_api.main import app
from pharmaos_api.services.financial_redaction import FINANCIAL_PERMISSION  # noqa: E402

OUT = API / "tests" / "cost_surface_ratchet.json"

#: What the probe proves for each operation, carried in the file so the gap is written down
#: rather than remembered. `probed` means tests/test_cost_surface_probe.py calls it as a caller
#: without the financial permission and reads the body; `refused` means that caller is refused
#: for another permission, so this rule is not what stops it; `covered` names the test that
#: already probes it; `unprobeable` carries the reason.
STATUS = {
    "GET /api/v1/catalog/packaging/{packaging_id}/prices": "probed",
    "GET /api/v1/inventory/price-checks": "probed",
    "GET /api/v1/inventory/batches": "probed",
    "GET /api/v1/inventory/expiry-alerts": "probed",
    # REFUSED, NOT PROBED, AND THE REFUSAL IS THE PROOF. A caller without FINANCIAL_PERMISSION cannot reach
    # the listing at all (403), and the rows are additionally passed through hide_cost_fields, so a
    # relaxation of the permission does not hand the numbers back. The probe states it in EXPECTED_REFUSED.
    "GET /api/v1/catalog/price-below-cost": f"refused: 403 without {FINANCIAL_PERMISSION}",
    "GET /api/v1/reports/inventory/expiry-waste": "refused: 403 without reports.inventory",
    "GET /api/v1/reports/profit-loss": "refused: 403 without reports.*",
    "GET /api/v1/purchases/orders": "refused: 403 without purchases.view",
    "POST /api/v1/inventory/receive": "covered: test_financial_cost_gate",
    # The delivery document (20261226000100) answers each received line's unit_cost and
    # cost_per_smallest_unit. test_purchase_order_receiving_keeps_working_but_hides_cost reads the
    # receipt as a pharmacist and walks every money value in the body, so it proves the blanking
    # rather than the intent.
    "POST /api/v1/purchases/orders/{po_id}/receive": (
        "covered: tests/test_financial_cost_gate.py::test_purchase_order_receiving_keeps_working_but_hides_cost reads the receive response as a pharmacist and walks every money value in the body, so the delivery document's line costs are proved blank rather than assumed: routers/purchases.py passes the receipt through financial_redaction with _RECEIPT_COST_FIELDS"
    ),
    "PATCH /api/v1/inventory/batches/{batch_id}": "covered: test_financial_cost_gate",
    "POST /api/v1/inventory/batches/{batch_id}/adjust": "covered: test_financial_cost_gate",
    "POST /api/v1/inventory/batches/{batch_id}/status": "covered: test_financial_cost_gate",
    "POST /api/v1/inventory/batches/{batch_id}/release-hold": "covered: test_financial_cost_gate",
    "POST /api/v1/purchases/orders": "covered: test_financial_cost_gate",
    "GET /api/v1/purchases/orders/{po_id}": "covered: test_financial_cost_gate",
    "POST /api/v1/purchases/orders/{po_id}/submit": "covered: test_financial_cost_gate",
    "POST /api/v1/purchases/orders/{po_id}/approve": "covered: test_financial_cost_gate",
    "POST /api/v1/purchases/orders/{po_id}/cancel": "covered: test_financial_cost_gate",
    # The purchase-return family: the proof is the HTTP body read as a pharmacist (purchases.view
    # without the financial permission) and the branch-manager control beside it.
    "GET /api/v1/purchases/returns/{purchase_return_id}": "covered: test_a_pharmacist_reads_the_return_without_its_cost",
    "POST /api/v1/purchases/returns": "covered: test_a_pharmacist_reads_the_return_without_its_cost",
    "POST /api/v1/purchases/returns/{purchase_return_id}/post": "covered: test_a_pharmacist_reads_the_return_without_its_cost",
    "POST /api/v1/purchases/returns/{purchase_return_id}/cancel": "covered: test_a_pharmacist_reads_the_return_without_its_cost",
    # The purchasing surfaces this evening's work added. Their proofs are written here verbatim so a
    # regeneration reproduces them instead of refusing.
    "GET /api/v1/purchases/orders/{po_id}/receipts": (
        "covered: tests/test_financial_cost_gate.py::test_the_delivery_documents_lines_hide_their_cost_from_a_pharmacist reads the receipts list over HTTP as a pharmacist and walks every money value in the body, and as a manager for the contrast"
    ),
    "GET /api/v1/purchases/plan": (
        "covered: tests/test_purchase_plan.py::test_the_plan_blanks_money_for_a_pharmacist_and_shows_it_to_a_manager reads GET /api/v1/purchases/plan over HTTP as a pharmacist and as a manager: routers/purchase_plan.py passes every line through redact_fields with _PLAN_COST_FIELDS, so the money is blanked by the one rule in services/financial_redaction.py"
    ),
    "GET /api/v1/reports/analytics/invoices/{invoice_id}": (
        f"test: tests/test_analytics_drill.py::test_the_invoice_detail_withholds_cost_from_a_caller_who_may_not_see_it (a role with reports.sales and no {FINANCIAL_PERMISSION} gets null; a branch manager gets the number)"
    ),
    "GET /api/v1/reports/inventory/oversell/lines": (
        f"tests/test_oversell_lines_route_redaction.py reads the body over HTTP as a pharmacist (reports.inventory, no {FINANCIAL_PERMISSION}) and as a branch manager: the pharmacist's rows carry no unit_cost key at all, the manager's do"
    ),
    "GET /api/v1/transfers": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
    "GET /api/v1/transfers/{transfer_id}": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
    "POST /api/v1/transfers": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
    "POST /api/v1/transfers/{transfer_id}/cancel": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
    "POST /api/v1/transfers/{transfer_id}/receive": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
    "POST /api/v1/transfers/{transfer_id}/send": (
        f"tests/test_branch_transfer.py::test_a_cashier_reads_the_transfer_without_its_cost reads GET /api/v1/transfers over HTTP as a cashier (inventory.view, no {FINANCIAL_PERMISSION}) and asserts unit_cost is None, while test_the_cost_a_transfer_carries_follows_the_financial_permission holds the same rule at the service boundary: routers/transfers.py passes include_cost=can_see_financial(session, actor), so every transfer route redacts by the one rule in services/financial_redaction.py"
    ),
}

surfaces = walk_cost_surfaces(app.openapi())
document = {
    "note": (
        "Every operation whose declared response carries a cost-shaped field, with the JSON path "
        "of each field and what proves it hides the number from a caller without the financial "
        "permission. Generated by scripts/export-cost-surfaces.py; a new cost surface must be "
        "added here in the same commit, and the test names the operation and the path when it "
        "is not."
    ),
    "operations": {
        operation: {"paths": paths, "proved_by": STATUS.get(operation, "UNPROBED")}
        for operation, paths in sorted(surfaces.items())
    },
}
# A REGENERATOR THAT BLANKS WHAT IT DOES NOT KNOW DESTROYS THE THING IT MEASURES. This script
# rewrote 31 recorded proofs to UNPROBED on 2026-12-24 because its STATUS table did not carry them:
# the proofs for the transfers and the oversell report were long, specific, and gone. A better
# STATUS table is not the fix - the next field will not be in it either. The fix is to refuse:
# if this run would change a proof that is already recorded, write NOTHING and exit non-zero, so a
# person reconciles the two by hand. Upgrading UNPROBED to a proof is allowed; replacing a proof is
# not.
if OUT.exists():
    previous = json.loads(OUT.read_text(encoding="utf-8")).get("operations", {})
    clobbered = []
    for operation, entry in sorted(previous.items()):
        was = entry.get("proved_by")
        now = STATUS.get(operation, "UNPROBED")
        if was in (None, "", "UNPROBED") or was == now:
            continue
        # A ROUTE THAT NO LONGER EXISTS IS NOT A PROOF BEING REPLACED. The guard below exists so a
        # regenerator cannot blank a proof it does not know; a deleted operation has no proof left
        # to blank, because the surface is gone from the app's own OpenAPI. Without this line the
        # only way to retire a route would be to hand-edit the ratchet, which is the drift the file
        # exists to prevent. The deletion is printed by name below, so a fall is a sentence in the
        # output and a line in the diff rather than something a reader has to notice.
        if operation not in surfaces:
            continue
        clobbered.append((operation, was, now))
    if clobbered:
        print("REFUSING TO WRITE: this run would replace proofs that are already recorded.")
        print("Carry each one into STATUS (or fix the entry by hand) and run again:")
        for operation, was, now in clobbered:
            print(f"  {operation}\n    recorded: {was}\n    this run: {now}")
        raise SystemExit(1)

OUT.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
retired = sorted(set(previous) - set(surfaces)) if OUT.exists() else []
if retired:
    print("RETIRED (no longer in the app's OpenAPI): " + ", ".join(retired))
unprobed = [op for op, entry in document["operations"].items() if entry["proved_by"] == "UNPROBED"]
print(f"wrote {OUT} with {len(surfaces)} operation(s)")
if unprobed:
    print("UNPROBED (no proof yet): " + ", ".join(unprobed))
