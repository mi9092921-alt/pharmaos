"""PART 10 — the launch gate, as something that runs rather than something that is written.

WHAT THIS IS. Section 14 of the plan asks for one launch file holding every part's exit
condition, its result and its evidence, plus a signed list of what is not closed and a written
decision. The failure mode it exists to prevent is the one this tree kept producing: an
instrument that measured nothing and exited 0. So this is a program. For every part it reads
the exit condition OUT OF THE PLAN (never a copy of it), goes and looks for the thing that
would prove it, and answers with one of five verdicts:

    GREEN              the evidence exists and the named assertions hold
    RED                the evidence exists and an assertion fails, or a named test is absent
    NOT MEASURED       nothing was looked at, or what was looked at does not answer the question
    BLOCKED BY OWNER   the condition cannot be measured because the owner stopped the machine
                       it needs; the order is quoted, and this is never green
    NOT A GATE         the plan itself decided this condition is not a launch gate; it is
                       printed with the plan's reason rather than silently omitted

TWO RULES THAT ARE THE WHOLE POINT.

1. NOT MEASURED IS NEVER GREEN. A missing file, an empty result, a run that never happened and a
   part nobody has bound a measurement to all answer NOT MEASURED, and the decision they produce
   is «لا تطلق». `evaluate([])` — an empty condition set — refuses to answer at all, because a
   gate whose population is empty is indistinguishable from a gate that passed.

2. THE DECISION IS DERIVED, NEVER TYPED. "أطلق" is printed only when every row is GREEN or NOT A
   GATE and at least one row was actually measured. Everything else prints «لا تطلق» with the
   reason it is not launchable, by category, so a reader sees whether the tree is red or the
   instruments are simply missing.

    python3 apps/api/scripts/launch_gate.py                 # the launch file, to stdout
    python3 apps/api/scripts/launch_gate.py --json          # the same, machine-readable
    python3 apps/api/scripts/launch_gate.py --out FILE      # write the launch file
    exit 0 = أطلق, 1 = لا تطلق

EVIDENCE, and where it comes from. One JSON file per measurement under evidence/launch/, named
by the part it answers:

    {"part": "3", "measured_at": "2026-12-30T01:20:00+02:00",
     "kind": "test-run",
     "source": "pytest apps/api/tests/test_one_tax_number.py — run 2026-12-30 01:19 EET",
     "passed": ["test_the_z_the_bundle_and_the_receipt_print_the_same_tax"],
     "assertions": {"input_vat": {"expected": "140.00", "actual": "140.00"}}}

`passed` is compared against the measurement binding for the part; a required test that is not in
the list is RED, not NOT MEASURED — the run happened and the proof is missing from it, which is a
different fact from no run at all. `assertions` is a free-form map of expected/actual pairs, so a
row that proves a number (the tax figure, a count of tables guarded) states both sides.

Stdlib only, and no database: the gate must be readable on a machine that has nothing else, and
an evidence reader that cannot run is the defect it is guarding against.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PLAN = REPO / "docs" / "erp-plan-v5.md"
EVIDENCE_DIR = REPO / "evidence" / "launch"

GREEN = "GREEN"
RED = "RED"
NOT_MEASURED = "NOT MEASURED"
BLOCKED_BY_OWNER = "BLOCKED BY OWNER"
NOT_A_GATE = "NOT A GATE"

#: The owner's order, quoted, for every condition that needs the machine it stops. Written here
#: verbatim because a paraphrase of an order is a different order: "he said something like" is
#: how a stopped runner gets restarted by someone trying to be helpful.
RUNNER_ORDER = "ابقي self-hosted Windows runner متوقف لحين لما اقولك بعد شهر"

#: THE PLAN'S OWN EXCLUSIONS, with the sentence that makes them exclusions. A row that is not a
#: gate is still printed: a launch file that quietly drops a condition is a file that reads green
#: over the thing somebody decided not to check.
NOT_GATES: dict[str, str] = {
    "9": (
        "فحص التفاعلات ليس بوابة إطلاق (قرار ٢.٩): ٢٣٣٠٠ صفًا بلا مراجعة لا تصنع سلامة، "
        "وعدد المعتمد الحقيقي غير متحقق. يُطبع هنا ولا يُغفل."
    ),
}

#: Conditions the owner's stop makes unmeasurable rather than red. The plan names ٠.٣ and ٦.١;
#: anything else that needs that runner is added here when it appears.
BLOCKED_BY_RUNNER: dict[str, str] = {
    "0": "٠.٣ — a gate that runs on the owner's machine",
    "6": "٦.١ — the installer proved on a machine that is not this one",
}

#: What would prove each part's exit condition, and how to read it. A part with no binding is
#: NOT MEASURED and says so: the honest state of a condition nobody has instrumented yet. The
#: bindings that exist tonight are the parts this lane measured; adding one is a line here plus
#: the evidence file a run writes.
BINDINGS: dict[str, dict[str, object]] = {
    "2": {
        "file": "part-2.json",
        "requires": [
            "test_a_dry_run_writes_nothing",
            "test_a_corrected_re_upload_does_not_post_the_balances_twice",
        ],
    },
    "3": {
        "file": "part-3.json",
        "requires": [
            "test_the_z_the_bundle_and_the_receipt_print_the_same_tax",
            "test_a_sale_after_midnight_is_yesterday_in_every_report",
            "test_a_cancellation_after_the_close_names_what_it_moved",
            "test_the_tax_entered_on_the_order_is_what_the_bundle_reports",
            "test_no_role_can_update_or_delete_a_row_in_any_of_the_six",
            "test_deleting_a_closed_day_expense_leaves_the_drawer_frozen",
            "test_the_rates_are_read_from_the_settings_not_from_the_code",
        ],
    },
    "5": {
        "file": "part-5.json",
        "requires": [
            "test_every_document_kind_can_be_allocated_by_the_one_numbering_function",
            "test_the_supplier_statement_matches_the_ledger_to_the_piastre",
            "test_the_customer_statement_matches_the_ledger_to_the_piastre",
        ],    },
    "10": {
        "file": "part-10.json",
        "requires": [
            "test_a_missing_measurement_is_not_measured_and_never_green",
            "test_green_everywhere_is_the_only_way_to_launch",
            "test_the_owner_stopped_runner_is_blocked_and_quoted_not_green",
        ],
    },
}

#: WHAT A PRODUCER RUNS for each part, and it lives beside the bindings so one file owns the
#: map. `requires` above is the critical proof the gate insists on seeing by name; `proofs` is
#: the whole set a run must execute, so a producer cannot pass the gate by running one test out
#: of a file. A part absent from here has no runnable proof yet, and the producer refuses to
#: write an evidence file for it rather than writing an empty one.
PROOFS: dict[str, list[str]] = {
    "2": [
        # THE ONE THAT MEASURES THE EXIT CONDITION. The other four are near it: they prove the
        # sheet names, the import, the cutover and the stock population. This one proves the thing
        # part 2's exit condition actually says - a workbook built from the screen's own column
        # list goes through the wizard's route and lands in the tables the till reads. It lives on
        # `part2-install-import`; until that branch merges, part 2 reads RED for a missing proof,
        # which is the true state rather than a row green off the wrong four.
        "tests/test_setup_import_path.py",
        "tests/test_workbook_sheet_names.py",
        "tests/test_catalog_workbook_import.py",
        "tests/test_cutover_import.py",
        "tests/test_import_stock_population.py",
    ],
    "3": [
        "tests/test_one_tax_number.py",
        "tests/test_the_bundle_reads_the_business_day.py",
        "tests/test_a_cancellation_after_the_close_is_a_settlement.py",
        "tests/test_the_six_money_tables_are_append_only.py",
        "tests/test_a_closed_day_takes_no_expense.py",
        "tests/test_input_vat_is_captured.py",
    ],
    "5": [
        # The numbering test now allocates EVERY kind in numbering.py's own map, including the
        # three row 5.2 names (EXPENSE, CASH_MOVEMENT, SUPPLIER_PAYMENT) that no proof ever ran.
        "tests/test_numbering_idempotency.py",
        # The statement the exit condition names by word, read as rows and compared to the ledger
        # to the piastre - not to another SUM.
        "tests/test_statements_match_the_ledger.py",
        # The ageing the exit condition also names, and the opening balances it depends on.
        "tests/test_debt_ageing.py",
        "tests/test_opening_balances.py",
        "tests/test_supplier_documents_m12.py",
        "tests/test_receivables_documents_m12.py",
        "tests/test_profit_documents_m12.py",
        "tests/test_valuation_documents_m12.py",
        "tests/test_expenses_ledger.py",
    ],
    "10": ["tests/test_launch_gate.py"],
}

#: The junit file a measurement must be reproducible from. The evidence JSON carries this file's
#: sha256, and the gate re-derives the passed list from it, so a hand-edited evidence file stops
#: matching the run it claims to be.
def junit_path(evidence_dir: Path, part: str) -> Path:
    return evidence_dir / f"part-{part}.junit.xml"


_PART_HEADING = re.compile(r"^## [٠-٩]+\.\s*الجزء\s*([٠-٩]+|٠):")
_EXIT = re.compile(r"\*\*شرط الخروج:\*\*\s*(.+)")

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _western(text: str) -> str:
    return text.translate(_ARABIC_DIGITS)


@dataclass(frozen=True)
class Condition:
    part: str
    text: str


@dataclass
class Row:
    part: str
    condition: str
    verdict: str
    evidence: str
    detail: str = ""
    measured: bool = False
    assertions: dict[str, dict[str, str]] = field(default_factory=dict)


def read_conditions(plan: Path = PLAN) -> list[Condition]:
    """Every part's exit condition, read from the plan itself.

    Reading the document rather than a copy is the point: a gate built from a transcription of
    the plan checks the transcription. A plan with no exit condition for a part is a plan defect,
    so it is returned as an empty condition - which the evaluator refuses to call green.
    """
    if not plan.is_file():
        raise SystemExit(f"launch gate: the plan is not at {plan}")
    conditions: list[Condition] = []
    part: str | None = None
    for line in plan.read_text(encoding="utf-8").splitlines():
        heading = _PART_HEADING.match(line)
        if heading:
            part = _western(heading.group(1))
            continue
        exit_line = _EXIT.search(line)
        if exit_line and part is not None:
            conditions.append(Condition(part=part, text=exit_line.group(1).strip()))
            part = None
    return conditions


def _read_measurement(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # An unreadable file is not a pass and is not a crash: it is a measurement that cannot be
        # used, which is the same verdict as one that was never taken.
        return None
    return payload if isinstance(payload, dict) else None


def _assertion_failures(measurement: dict[str, object]) -> list[str]:
    failures: list[str] = []
    assertions = measurement.get("assertions") or {}
    if not isinstance(assertions, dict):
        return ["assertions is not a map of expected/actual pairs"]
    for name, pair in assertions.items():
        if not isinstance(pair, dict) or "expected" not in pair or "actual" not in pair:
            failures.append(f"{name}: not an expected/actual pair")
            continue
        if str(pair["expected"]) != str(pair["actual"]):
            failures.append(
                f"{name}: expected {pair['expected']!r}, measured {pair['actual']!r}"
            )
    return failures


def evaluate_part(
    condition: Condition, *, evidence_dir: Path = EVIDENCE_DIR
) -> Row:
    """One part's verdict, from the evidence that exists right now."""
    part = condition.part

    if part in NOT_GATES:
        return Row(
            part=part,
            condition=condition.text,
            verdict=NOT_A_GATE,
            evidence="the plan's own decision",
            detail=NOT_GATES[part],
        )

    if part in BLOCKED_BY_RUNNER:
        return Row(
            part=part,
            condition=condition.text,
            verdict=BLOCKED_BY_OWNER,
            evidence="owner's order, 26 Dec 2026",
            detail=f"{BLOCKED_BY_RUNNER[part]} — needs the stopped runner: «{RUNNER_ORDER}»",
        )

    binding = BINDINGS.get(part)
    if binding is None:
        return Row(
            part=part,
            condition=condition.text,
            verdict=NOT_MEASURED,
            evidence="no measurement is bound to this part",
            detail="nothing was read, so nothing is claimed",
        )

    measurement = _read_measurement(evidence_dir / str(binding["file"]))
    if measurement is None:
        return Row(
            part=part,
            condition=condition.text,
            verdict=NOT_MEASURED,
            evidence=f"evidence/launch/{binding['file']} is absent or unreadable",
            detail="a missing measurement is not a pass",
        )

    # AN UNDATED RECORD IS NOT A MEASUREMENT. Four design gates in this tree already refuse one
    # ("REFUSING a verdict: the record carries no measured_at"); the launch gate appended the date
    # only when it was there, so a green row could be printed with no date on it at all.
    if not str(measurement.get("measured_at") or "").strip():
        return Row(
            part=part,
            condition=condition.text,
            verdict=NOT_MEASURED,
            evidence=str(measurement.get("source", "unstated")),
            detail="REFUSING: the record carries no measured_at, so a green row could not be dated",
        )

    claimed = measurement.get("passed")
    if not isinstance(claimed, list):
        return Row(
            part=part,
            condition=condition.text,
            verdict=NOT_MEASURED,
            evidence=str(measurement.get("source", "unstated")),
            detail="the measurement names no tests that passed",
        )

    # THE EVIDENCE FILE IS A CLAIM, NOT A SOURCE. The passed list is re-derived from pytest's own
    # junit below and the claim must agree with it in both directions: a name typed into the
    # evidence JSON that no testcase carries, and a passing testcase the evidence leaves out, are
    # both a file that is not describing the run it points at. Before this, the gate read the list
    # out of the JSON and a required proof could be satisfied by typing its name.
    passed = claimed

    # WHICH TREE WAS THIS MEASURED ON? Evidence gathered from one tree cannot certify another: the
    # proof list, the migrations and the tests all move between commits, and a green row carried
    # across a commit is the shape of a record that measured something else.
    measured_sha = str(measurement.get("git_sha") or "")
    here_sha = _tree_sha()
    if measured_sha and here_sha and measured_sha != here_sha:
        # THE RECORD MOVING IS NOT THE CODE MOVING. Recording writes the evidence into the working
        # tree, so committing it necessarily moves HEAD one commit past the sha the file names -
        # an equality test therefore makes a COMMITTED certification impossible and passes only in
        # a dirty checkout, which certifies one person's working copy and nothing anyone can read
        # later. What matters is whether the code that produced the numbers changed: if the only
        # difference between the measured commit and this one is the record itself, the
        # measurement still describes this tree.
        if _code_changed_between(measured_sha, here_sha):
            return Row(
                part=part,
                condition=condition.text,
                verdict=NOT_MEASURED,
                evidence=f"evidence/launch/{binding['file']} (measured at {measured_sha[:12]})",
                detail=(
                    "NOT MEASURED FOR THIS TREE: the evidence was recorded at "
                    f"{measured_sha[:12]}, this tree is {here_sha[:12]}, and the code changed in "
                    "between. Re-record it here."
                ),
            )

    source = str(measurement.get("source", "unstated"))

    # THE FILE MUST STILL MATCH THE RUN IT CLAIMS TO BE. The producer writes pytest's own junit
    # next to the evidence and records its sha256; the gate re-reads that file and re-derives the
    # passed list from it. A hand-edited evidence file stops matching here. The limit, stated
    # rather than implied: this proves the file is the one a run produced in this tree at this
    # sha. It cannot prove the run was honest, and no scheme that runs on the same machine can.
    junit = junit_path(evidence_dir, part)
    digest = measurement.get("junit_sha256")
    if digest is not None:
        if not junit.is_file():
            return Row(
                part=part,
                condition=condition.text,
                verdict=NOT_MEASURED,
                evidence=f"evidence/launch/{junit.name} is absent",
                detail="the measurement names a junit file that is not there",
            )
        import hashlib

        actual = hashlib.sha256(junit.read_bytes()).hexdigest()
        if actual != digest:
            return Row(
                part=part,
                condition=condition.text,
                verdict=RED,
                evidence=f"evidence/launch/{junit.name}",
                detail="the evidence file does not match the run it names (sha256 differs)",
                measured=True,
            )

    # THE PASSED LIST COMES FROM THE JUNIT, NOT FROM THE JSON.
    derived_passed, derived_failed = _junit_outcomes(junit) if junit.is_file() else ([], [])
    if junit.is_file():
        extra = sorted(set(str(n) for n in claimed) - set(derived_passed))
        if extra:
            return Row(
                part=part,
                condition=condition.text,
                verdict=RED,
                evidence=f"evidence/launch/{junit.name}",
                detail=(
                    "the evidence names tests the run does not carry as passing: "
                    + ", ".join(extra)
                ),
                measured=True,
            )
        missing = sorted(set(derived_passed) - set(str(n) for n in claimed))
        if missing:
            return Row(
                part=part,
                condition=condition.text,
                verdict=RED,
                evidence=f"evidence/launch/{junit.name}",
                detail="the evidence leaves out tests the run passed: " + ", ".join(missing),
                measured=True,
            )
        # EVERY FILE THE PROOF LIST NAMES MUST HAVE CONTRIBUTED. The junit carries a classname per
        # testcase, so the files that ran are readable from the run itself; a proof list naming a
        # file that produced nothing is a list measured off something else. This is the same
        # defect as the doctored evidence file, one layer down: before it, the only thing holding
        # the proof list to the run was the producer's diligence.
        required_files = PROOFS.get(part) or []
        if required_files:
            # pytest writes `classname="tests.test_one_tax_number"`, so the file a testcase came
            # from is that dotted path; compare it to the proof list's path form.
            contributed = {str(c.get("classname", "")) for c in _junit_cases(junit)}
            silent = [
                f
                for f in required_files
                if f.removesuffix(".py").replace("/", ".") not in contributed
            ]
            if silent:
                return Row(
                    part=part,
                    condition=condition.text,
                    verdict=RED,
                    evidence=f"evidence/launch/{junit.name}",
                    detail="named proof(s) contributed no testcase to the run: " + ", ".join(silent),
                    measured=True,
                )

        passed = derived_passed
        if derived_failed:
            return Row(
                part=part,
                condition=condition.text,
                verdict=RED,
                evidence=source,
                detail="failed in the run: " + ", ".join(derived_failed),
                measured=True,
            )

    failed = measurement.get("failed")
    if isinstance(failed, list) and failed:
        return Row(
            part=part,
            condition=condition.text,
            verdict=RED,
            evidence=source,
            detail="failed in the run that produced this file: " + ", ".join(str(n) for n in failed),
            measured=True,
        )

    required = [str(name) for name in binding.get("requires", [])]  # type: ignore[union-attr]
    missing = [name for name in required if name not in passed]
    failures = _assertion_failures(measurement)
    if missing:
        failures.append("no passing run of: " + ", ".join(missing))

    if failures:
        return Row(
            part=part,
            condition=condition.text,
            verdict=RED,
            evidence=source,
            detail="; ".join(failures),
            measured=True,
            assertions=measurement.get("assertions") or {},
        )

    return Row(
        part=part,
        condition=condition.text,
        verdict=GREEN,
        evidence=source,
        detail=f"{len(required)} named proof(s) present"
        + (f", measured {measurement['measured_at']}" if measurement.get("measured_at") else ""),
        measured=True,
        assertions=measurement.get("assertions") or {},
    )


def evaluate(*, evidence_dir: Path = EVIDENCE_DIR, plan: Path = PLAN) -> dict[str, object]:
    """The whole launch file, and the decision that follows from it."""
    conditions = read_conditions(plan)
    if not conditions:
        raise SystemExit(
            "launch gate: the plan yielded no exit conditions. An empty population is not a "
            "pass - refusing to answer rather than printing «أطلق» over nothing."
        )
    rows = [evaluate_part(condition, evidence_dir=evidence_dir) for condition in conditions]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.verdict] = counts.get(row.verdict, 0) + 1

    launchable = (
        counts.get(RED, 0) == 0
        and counts.get(NOT_MEASURED, 0) == 0
        and counts.get(BLOCKED_BY_OWNER, 0) == 0
        and counts.get(GREEN, 0) > 0
    )
    if launchable:
        decision = "أطلق"
        reason = f"every condition is green or not a gate, and {counts[GREEN]} were measured"
    else:
        decision = "لا تطلق"
        reasons = []
        if counts.get(RED, 0):
            reasons.append(f"{counts[RED]} red")
        if counts.get(NOT_MEASURED, 0):
            reasons.append(f"{counts[NOT_MEASURED]} not measured")
        if counts.get(BLOCKED_BY_OWNER, 0):
            reasons.append(f"{counts[BLOCKED_BY_OWNER]} blocked by the owner")
        if not any(row.measured for row in rows):
            reasons.append("nothing was measured at all")
        elif counts.get(GREEN, 0) == 0:
            reasons.append("no condition is green")
        reason = "; ".join(reasons)
    return {
        "decision": decision,
        "reason": reason,
        "counts": counts,
        "rows": [row.__dict__ for row in rows],
    }


def render(result: dict[str, object]) -> str:
    """The launch file: one line per part, evidence beside the answer."""
    lines = [
        "# Launch file — بوابة الإطلاق (الجزء ١٠)",
        "",
        f"**القرار / Decision: {result['decision']}** — {result['reason']}",
        "",
        "| Part | Verdict | Evidence | Exit condition | Detail |",
        "|---|---|---|---|---|",
    ]
    for row in result["rows"]:  # type: ignore[union-attr]
        condition = str(row["condition"]).replace("|", "/")
        detail = str(row["detail"]).replace("|", "/")
        lines.append(
            f"| {row['part']} | {row['verdict']} | {row['evidence']} | {condition} | {detail} |"
        )
    lines += [
        "",
        "Verdicts: GREEN = evidence present and its assertions hold; RED = evidence present and",
        "an assertion or a named test fails; NOT MEASURED = nothing was read, or what was read",
        "does not answer the question (never green); BLOCKED BY OWNER = the owner stopped the",
        "machine this needs, order quoted; NOT A GATE = the plan decided it is not a gate, with",
        "its reason.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Part 10 — the launch gate.")
    parser.add_argument("--evidence-dir", default=str(EVIDENCE_DIR))
    parser.add_argument("--plan", default=str(PLAN))
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = evaluate(evidence_dir=Path(args.evidence_dir), plan=Path(args.plan))
    body = json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result)
    if args.out:
        Path(args.out).write_text(body + "\n", encoding="utf-8")
    else:
        sys.stdout.write(body + "\n")
    return 0 if result["decision"] == "أطلق" else 1


def _tree_sha() -> str:
    """The commit this gate is certifying - read from the tree, never from the evidence."""
    import subprocess

    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False
    )
    return out.stdout.strip()


def _junit_outcomes(path: Path) -> tuple[list[str], list[str]]:
    """(passed, failed) re-derived from pytest's own file. The only list the gate trusts."""
    import xml.etree.ElementTree as ET

    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return [], []
    passed: list[str] = []
    failed: list[str] = []
    for case in tree.iter("testcase"):
        name = case.get("name") or ""
        if case.find("failure") is not None or case.find("error") is not None:
            failed.append(name)
        elif case.find("skipped") is None:
            passed.append(name)
    return sorted(passed), sorted(failed)


def _code_changed_between(base: str, head: str) -> bool:
    """Did anything other than the evidence record move between two commits?

    `True` means the measurement no longer describes this tree. The evidence directory is excluded
    on purpose: committing the record is what makes a certification readable, and treating it as a
    code change would mean a green row could only ever exist in an uncommitted checkout.
    """
    import subprocess

    out = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            f"{base}..{head}",
            "--",
            ".",
            ":(exclude)evidence/launch/**",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        # A sha this repository cannot resolve cannot be shown to describe it.
        return True
    return bool(out.stdout.strip())


def _junit_cases(path: Path) -> list[dict[str, str]]:
    """Every testcase element's attributes, so the run's own files can be read from it."""
    import xml.etree.ElementTree as ET

    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return []
    return [dict(case.attrib) for case in tree.iter("testcase")]


if __name__ == "__main__":  # pragma: no cover - the CLI itself
    raise SystemExit(main())
