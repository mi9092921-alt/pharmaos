"""Conservatively review the source-relation DDI queue.

The source-relations file is an evidence index, not a clinical approval set.
This reviewer creates a separate, traceable candidate package.  It approves
only records whose Section 7 evidence contains both named active ingredients,
an explicit pair relationship, a specific clinical/pharmacologic effect, and
an actionable management statement.  Identity errors, class-only mentions,
negative statements, and unsupported/truncated relationships are not promoted.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
ALLOWED_SEVERITIES = {"low", "moderate", "high", "major", "contraindicated"}
REVIEWER_ID = "codex_clinical_pharmacist_review_20261128"
SOURCE_DATASET = "openFDA drug label"
SOURCE_VERSION = "2026-11-13"

TOKEN_RE = re.compile(r"[a-z0-9]+")
NEGATIVE_RE = re.compile(
    r"\b(?:no (?:clinically )?(?:significant )?(?:drug )?interaction|"
    r"no interaction|did not affect|no effect|not clinically significant|"
    r"not known to interact)\b",
    re.IGNORECASE,
)
EFFECT_RE = re.compile(
    r"\b(?:bleed|hemorrhag|"
    r"hypotension|hypertension|bradycardia|tachycardia|sedation|somnolence|"
    r"respiratory|depression|qt|arrhythm|seizure|toxicity|myopath|"
    r"rhabdomyolysis|serotonin syndrome|acidosis|renal|kidney|hepatic|liver|"
    r"blood pressure|INR|PT|therapeutic|efficacy|failure|adverse|death|fatal|"
    r"plasma|concentration|exposure|AUC|bioavailability|metabolism|clearance|"
    r"half-life|loss of efficacy|therapeutic effect|clinical effect)\w*\b|"
    r"\b(?:increase|decrease|reduc|increas|reduce|increased|decreased)\s+"
    r"(?:plasma|serum|blood|drug|medication|therapeutic|systemic|risk|"
    r"exposure|concentration|effect|toxicity|clearance|half-life)\w*",
    re.IGNORECASE,
)
MANAGEMENT_RE = re.compile(
    r"\b(?:monitor|observ|avoid|contraindicat|not recommended|adjust|dose|"
    r"dosage|reduce\s+the|increase\s+the|separate|discontinu|hold|caution|"
    r"alternative|counsel|check|limit|recommend|supervis|do not|must|should)\w*\b",
    re.IGNORECASE,
)
LIST_OR_CLASS_RE = re.compile(
    r"\b(?:e g|such as|including|examples|other drugs|drugs that|agents|"
    r"inhibitors|substrates|opioids|anticoagulants|class|cyp\w*|"
    r"ras inhibitors|serotonergic|hemostasis)\b",
    re.IGNORECASE,
)
SALT_OR_IDENTITY_NAMES = {
    "acetate",
    "benzoate",
    "bicarbonate",
    "calcium",
    "carbonate",
    "chloride",
    "citrate",
    "creatinine",
    "dopamine",
    "epinephrine",
    "estrogen",
    "estrogens",
    "fumarate",
    "glucose",
    "gluconate",
    "hydrochloride",
    "hydrobromide",
    "iodine",
    "lactate",
    "lead",
    "magnesium",
    "maleate",
    "mesylate",
    "nitrate",
    "norepinephrine",
    "opioids",
    "phosphate",
    "placebo",
    "potassium",
    "prothrombin",
    "protease",
    "serotonin",
    "sodium",
    "succinate",
    "sulfate",
    "tartrate",
    "tosylate",
    "valerate",
    "water",
}
SALT_TOKEN_NAMES = {
    "acetate",
    "benzoate",
    "bicarbonate",
    "bitartrate",
    "calcium",
    "carbonate",
    "chloride",
    "citrate",
    "fumarate",
    "gluconate",
    "hydrochloride",
    "hydrobromide",
    "lactate",
    "maleate",
    "malate",
    "magnesium",
    "mesylate",
    "nitrate",
    "oxide",
    "phosphate",
    "potassium",
    "sodium",
    "succinate",
    "sulfate",
    "tartrate",
    "tosylate",
    "valerate",
}
NON_ACTIVE_IDENTITY_NAMES = {
    "angiotensin ii",
    "iron",
    "lead",
    "nitric oxide",
    "polistirex",
    "prothrombin",
    "strontium",
    "xanthine",
}


def _norm(value: str) -> str:
    return " ".join(TOKEN_RE.findall(value.casefold()))


def _spans(text: str, name: str) -> list[int]:
    normalized_name = _norm(name)
    if not normalized_name:
        return []
    pattern = re.compile(
        r"(?<![a-z0-9])" + re.escape(normalized_name) + r"(?![a-z0-9])"
    )
    return [match.start() for match in pattern.finditer(text)]


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"Expected object at {path}:{line_number}")
            rows.append(value)
    return rows


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _load_label_texts(path: Path, wanted_ids: set[str]) -> dict[str, dict[str, Any]]:
    labels: dict[str, dict[str, Any]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            label_id = record.get("label_id")
            if label_id not in wanted_ids:
                continue
            sections = [
                value
                for value in [
                    *(record.get("drug_interactions") or []),
                    *(record.get("drug_interactions_table") or []),
                ]
                if isinstance(value, str)
            ]
            labels[label_id] = {
                "text": " ".join(sections),
                "source_url": record.get("source_url"),
                "source_dataset": record.get("source_dataset") or SOURCE_DATASET,
                "source_version": record.get("source_version") or SOURCE_VERSION,
            }
    return labels


def _identity_reason(row: dict[str, Any]) -> str | None:
    names = [str(row.get("ingredient_a_name") or ""), str(row.get("ingredient_b_name") or "")]
    if row.get("review_quality_flags"):
        return "identity flag: standalone salt/ion/formulation token"
    if any("/" in name for name in names):
        return "one party is a combination rather than one explicitly identified active ingredient"
    for name in names:
        normalized = _norm(name)
        if normalized in NON_ACTIVE_IDENTITY_NAMES:
            return f"identity is not an acceptable standalone active ingredient: {name}"
        if normalized in SALT_OR_IDENTITY_NAMES or any(
            token in SALT_TOKEN_NAMES for token in normalized.split()
        ):
            return f"identity is not an acceptable active ingredient: {name}"
    return None


def _direct_pair_context(text: str, first: str, second: str) -> str | None:
    """Return a context with a direct pair relationship, if present."""
    normalized = _norm(text)
    first_spans = _spans(normalized, first)
    second_spans = _spans(normalized, second)
    if not first_spans or not second_spans:
        return None

    for first_position in first_spans:
        for second_position in second_spans:
            if abs(first_position - second_position) > 280:
                continue
            start = min(first_position, second_position)
            end = max(first_position, second_position)
            between = normalized[start:end]
            relation_is_close = False
            for relation in re.finditer(r"\b(?:with|and|plus)\b", between):
                if relation.start() <= 75 and len(between) - relation.end() <= 75:
                    relation_is_close = True
                    break

            # A class/list marker is acceptable only when the source still
            # names this exact pair together; it is not acceptable when it is
            # the only link between two names.
            generic_link = re.search(
                r"\b(?:drugs that|other drugs|other agents|agents|"
                r"inhibitors|substrates|hemostasis|serotonergic|such as|"
                r"e g|including|examples)\b",
                between,
            )
            generic_before = re.search(
                r"\b(?:drugs|agents|medications)\s+(?:such as|including|e g)\s*$",
                normalized[max(0, start - 70) : start],
            )
            if generic_link and not re.search(r"\b(?:like|or)\b", between):
                relation_is_close = False

            local_start = max(0, start - 140)
            local_end = min(len(normalized), end + 260)
            local = normalized[local_start:local_end]
            first_name = _norm(first)
            second_name = _norm(second)
            exact_coadmin = any(
                re.search(
                    r"\b(?:coadministration|co administration|concomitant use|"
                    r"administered|given|received|used)\b.{0,45}"
                    + re.escape(left)
                    + r".{0,45}\b(?:with|and)\b.{0,45}"
                    + re.escape(right)
                    + r"\b",
                    local,
                )
                or re.search(
                    r"\b(?:coadministration|co administration|concomitant use|"
                    r"administered|given|received|used)\b.{0,45}"
                    + re.escape(right)
                    + r".{0,45}\b(?:with|and)\b.{0,45}"
                    + re.escape(left)
                    + r"\b",
                    local,
                )
                for left, right in ((first_name, second_name), (second_name, first_name))
            )
            explicit_pair_phrase = any(
                re.search(
                    r"\b(?:concomitant use|coadministration|co administration|"
                    r"administered|given|received|used)\b.{0,45}"
                    + re.escape(left)
                    + r".{0,45}\b(?:with|and)\b.{0,45}"
                    + re.escape(right)
                    + r"\b",
                    local,
                )
                or re.search(
                    r"\b(?:concomitant use|coadministration|co administration|"
                    r"administered|given|received|used)\b.{0,45}"
                    + re.escape(right)
                    + r".{0,45}\b(?:with|and)\b.{0,45}"
                    + re.escape(left)
                    + r"\b",
                    local,
                )
                for left, right in ((first_name, second_name), (second_name, first_name))
            )
            if (relation_is_close and not generic_before) or (
                exact_coadmin
                and not generic_link
                and not generic_before
            ):
                return normalized[local_start:local_end]
    return None


def _supporting_contexts(row: dict[str, Any], labels: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    first = str(row["ingredient_a_name"])
    second = str(row["ingredient_b_name"])
    contexts: list[tuple[str, str]] = []
    excerpt = row.get("evidence_excerpt")
    if isinstance(excerpt, str):
        context = _direct_pair_context(excerpt, first, second)
        if context:
            contexts.append((context, "queue evidence_excerpt"))
    for document_id in row.get("source_document_ids") or []:
        label = labels.get(document_id)
        if not label:
            continue
        context = _direct_pair_context(label["text"], first, second)
        if context:
            contexts.append((context, document_id))
    return contexts


def _nearest_pair_local(context: str, first: str, second: str) -> str:
    if not first or not second:
        return context
    normalized = _norm(context)
    first_positions = _spans(normalized, first)
    second_positions = _spans(normalized, second)
    if not first_positions or not second_positions:
        return normalized
    candidates: list[tuple[int, int, str]] = []
    for left in first_positions:
        for right in second_positions:
            if abs(left - right) > 500:
                continue
            center = (left + right) // 2
            local = normalized[max(0, center - 220) : min(len(normalized), center + 360)]
            between = normalized[min(left, right) : max(left, right)]
            score = 0
            if re.search(r"\b(?:coadministration|co administration|concomitant use|administered with|given with)\b", between):
                score += 8
            if re.search(r"\b(?:resulted in|increased|decreased|reduced|may increase|may decrease)\b", between):
                score += 3
            if re.search(r"\b(?:coadministration|co administration|concomitant|administered|given|received)\b", local):
                score += 4
            if EFFECT_RE.search(local):
                score += 2
            if MANAGEMENT_RE.search(local):
                score += 2
            if re.search(r"\b(?:such as|including|e g|other drugs|drugs that)\b", local):
                score -= 2
            candidates.append((score, -abs(left - right), local))
    if not candidates:
        return normalized
    return max(candidates)[2]


def _effect_phrase(context: str, first: str, second: str) -> str:
    lower = _nearest_pair_local(context, first, second).casefold()
    if "respiratory depression" in lower or "sedation" in lower or "somnolence" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} تثبيط الجهاز العصبي المركزي، بما في ذلك النعاس أو تثبيط التنفس."
    if "serotonin syndrome" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر متلازمة السيروتونين."
    if "rhabdomyolysis" in lower or "myopathy" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر الاعتلال العضلي أو انحلال الربيدات."
    if "bleeding" in lower or "hemorrhag" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر النزف."
    if "hypotension" in lower or "blood pressure" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} انخفاض ضغط الدم."
    if "bradycardia" in lower or "arrhythm" in lower or "qt" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} بطء القلب أو اضطراب النظم/إطالة QT بحسب النص المذكور."
    if "acidosis" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر الحماض المذكور في النشرة."
    if "hypoglycemia" in lower or "hyperglycemia" in lower or "blood glucose" in lower:
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} ضبط سكر الدم أو يزيد خطر اضطرابه."
    if "ototoxic" in lower or "ototoxicity" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر السمية الأذنية/تأثر السمع."
    if "vasospasm" in lower or "vasospastic" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر التقبض الوعائي."
    if "bone marrow" in lower or "blood disorders" in lower or "myelotoxic" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر السمية الدموية أو تثبيط نقي العظم."
    if "hyponatremia" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر نقص صوديوم الدم."
    if "hypokalemia" in lower or "hyperkalemia" in lower:
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} مستوى البوتاسيوم، مع خطر اضطراباته المذكور في النشرة."
    if "muscle toxicity" in lower or "skeletal muscle" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} السمية العضلية."
    if "psychomotor" in lower or "drowsiness" in lower or "drowsy" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} النعاس أو التأثر النفسي الحركي."
    if any(token in lower for token in ("plasma", "concentration", "exposure", "auc", "bioavailability", "metabolism", "clearance", "half-life", "levels")):
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} التركيز أو التعرض الدوائي أو الاستقلاب كما ورد في النشرة."
    if "prothrombin" in lower or "anticoagulant effect" in lower:
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} تأثير مضاد التخثر أو زمن البروثرومبين."
    if "heart rate" in lower or "cardiac conduction" in lower or "cardiotoxic" in lower:
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} معدل القلب أو التوصيل القلبي."
    if "renal" in lower or "kidney" in lower or "nephrotox" in lower:
        return f"قد يزيد الاستخدام المتزامن بين {first} و{second} خطر تدهور وظائف الكلى."
    if "hepatic" in lower or "liver" in lower:
        return f"قد يغيّر الاستخدام المتزامن بين {first} و{second} التعرض أو الخطر الكبدي المذكور في النشرة."
    if any(token in lower for token in ("efficacy", "failure", "loss of efficacy", "seizure")):
        return f"قد يقلل الاستخدام المتزامن بين {first} و{second} الفعالية أو يغيّر الاستجابة العلاجية كما ورد في النشرة."
    return f"يذكر المصدر أثرًا دوائيًا محددًا للاستخدام المتزامن بين {first} و{second}."


def _management_phrase(context: str, first: str, second: str) -> str:
    lower = _nearest_pair_local(context, first, second).casefold()
    if "contraindicated" in lower or "do not coadminister" in lower:
        return "تجنّب الاستخدام المتزامن/اعتبره ممنوعًا وفق نص النشرة، مع الرجوع للطبيب أو الصيدلي قبل أي تغيير."
    if "avoid" in lower:
        return "تجنّب الاستخدام المتزامن عند الإمكان وفق النشرة، وراجع الطبيب أو الصيدلي إذا تعذر التجنب."
    if "dose adjustment" in lower and "not recommended" in lower and "monitor" in lower:
        return "راقب الأعراض أو السمية المذكورة في النشرة؛ لا يلزم تعديل الجرعة آليًا، ويُراجع الطبيب أو الصيدلي عند الحاجة."
    if "not recommended" in lower:
        return "لا يُنصح بالاستخدام المتزامن وفق النشرة؛ يلزم تقييم البدائل أو الفصل/التعديل المناسب من الطبيب أو الصيدلي."
    if "separate" in lower or "at least" in lower or "prior to" in lower:
        return "افصل توقيت الإعطاء أو اتبع الفاصل المذكور في النشرة، مع مراجعة الصيدلي أو الطبيب."
    if "dose" in lower or "dosage" in lower or "do not exceed" in lower or "adjust" in lower or "limit" in lower:
        return "راجع الجرعة أو الحد الأقصى المذكور في النشرة، ولا تُجرِ تعديلًا آليًا دون قرار الطبيب أو الصيدلي."
    if "monitor" in lower or "observe" in lower or "check" in lower or "supervis" in lower:
        return "راقب المعلمة أو الأعراض المذكورة في النشرة، مع التصعيد للطبيب أو الصيدلي عند الحاجة."
    return "اتبع الإجراء السريري المذكور في النشرة ولا تغيّر العلاج آليًا."


def _severity(context: str, first: str, second: str) -> str:
    lower = _nearest_pair_local(context, first, second).casefold()
    if "contraindicated" in lower or "do not coadminister" in lower:
        return "contraindicated"
    if "fatal" in lower or "life threatening" in lower or "life-threatening" in lower:
        return "major"
    if any(token in lower for token in ("respiratory depression", "rhabdomyolysis", "serotonin syndrome", "severe bleeding", "torsade", "qt prolong")):
        return "high"
    if any(token in lower for token in ("bleeding", "hypotension", "bradycardia", "acidosis", "renal", "toxicity", "loss of efficacy", "exposure", "concentration")):
        return "moderate"
    return "low"


def _source_for_context(row: dict[str, Any], context_source: str, labels: dict[str, dict[str, Any]]) -> tuple[str, str, str, str]:
    if context_source != "queue evidence_excerpt" and context_source in labels:
        label = labels[context_source]
        return (
            context_source,
            str(label.get("source_url") or (row.get("source_urls") or [""])[0]),
            str(label.get("source_dataset") or SOURCE_DATASET),
            str(label.get("source_version") or SOURCE_VERSION),
        )
    document_id = str((row.get("source_document_ids") or [""])[0])
    url = str((row.get("source_urls") or [""])[0])
    return document_id, url, SOURCE_DATASET, SOURCE_VERSION


def _review_row(row: dict[str, Any], labels: dict[str, dict[str, Any]], reviewed_at: str) -> tuple[dict[str, Any], str]:
    reviewed = dict(row)
    reviewed["review_status"] = "reviewed"
    reviewed["approval_eligible"] = False
    reviewed["runtime_action"] = "warn_only_no_block"
    reviewed["reviewed_by"] = REVIEWER_ID
    reviewed["reviewed_at"] = reviewed_at
    reviewed["review_decision"] = None
    reviewed["evidence_summary"] = None
    reviewed["reviewer_notes"] = None

    identity_reason = _identity_reason(row)
    if identity_reason:
        reviewed["review_decision"] = "rejected"
        reviewed["clinical_review_status"] = "rejected"
        reviewed["reviewer_notes"] = identity_reason
        return reviewed, "rejected"

    if NEGATIVE_RE.search(str(row.get("evidence_excerpt") or "")):
        reviewed["review_decision"] = "rejected"
        reviewed["clinical_review_status"] = "rejected"
        reviewed["reviewer_notes"] = (
            "The supplied evidence excerpt contains a no-interaction or no-clinically-significant-interaction "
            "statement; the relation was not promoted."
        )
        return reviewed, "rejected"

    contexts = _supporting_contexts(row, labels)
    positive: list[tuple[str, str]] = []
    for context, source in contexts:
        if NEGATIVE_RE.search(context):
            continue
        if EFFECT_RE.search(context) and MANAGEMENT_RE.search(context):
            positive.append((context, source))

    if positive:
        context, context_source = positive[0]
        first = str(row["ingredient_a_name"])
        second = str(row["ingredient_b_name"])
        document_id, source_url, source_dataset, source_version = _source_for_context(row, context_source, labels)
        effect = _effect_phrase(context, first, second)
        management = _management_phrase(context, first, second)
        if not effect.startswith("يذكر المصدر") and not management.startswith("اتبع الإجراء"):
            severity = _severity(context, first, second)
            reviewed.update(
                {
                    "review_decision": "approved",
                    "clinical_review_status": "approved",
                    "clinical_fields_status": "complete",
                    "approval_eligible": True,
                    "severity": severity,
                    "clinical_effect": effect,
                    "management": management,
                    "runtime_action": "alert_and_require_ack",
                    "source_dataset": source_dataset,
                    "source_version": source_version,
                    "source_document_id": document_id,
                    "source_section": row.get("source_section") or "7 / drug_interactions",
                    "source_url": source_url,
                    "evidence_summary": (
                        f"Section 7 evidence names {first} and {second} in a direct pair relationship, "
                        f"describes a specific effect, and states an actionable management step; "
                        f"evidence_count={row.get('evidence_count')}."
                    ),
                    "reviewer_notes": (
                        "Approved only from direct ingredient-level label wording. Review priority was not "
                        "used as severity; class-only, combination, negative, and identity-ambiguous records "
                        "were not promoted."
                    ),
                }
            )
            return reviewed, "approved"

    reviewed["review_decision"] = "rejected" if NEGATIVE_RE.search(str(row.get("evidence_excerpt") or "")) else "needs_more_evidence"
    reviewed["clinical_review_status"] = reviewed["review_decision"]
    reviewed["reviewer_notes"] = (
        "The excerpt contains a negative/no-interaction statement without a qualifying actionable pair."
        if reviewed["review_decision"] == "rejected"
        else "Insufficient direct ingredient-level evidence in the available Section 7 excerpt/source snapshot: the pair effect or management is class-level, indirect, truncated, or not stated clearly enough for approval."
    )
    return reviewed, reviewed["review_decision"]


def _approved_projection(row: dict[str, Any]) -> dict[str, Any]:
    fields = [
        "interaction_id",
        "source_relation_id",
        "ingredient_a",
        "ingredient_b",
        "ingredient_a_name",
        "ingredient_b_name",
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
        "evidence_type",
        "evidence_count",
        "evidence_summary",
        "reviewer_notes",
    ]
    result = {field: row.get(field) for field in fields}
    result["interaction_id"] = result.get("interaction_id") or result.get("source_relation_id")
    return result


def _validate_approved(rows: list[dict[str, Any]]) -> list[str]:
    required = (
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
    errors: list[str] = []
    pairs: set[tuple[str, str]] = set()
    for index, row in enumerate(rows, 1):
        first, second = row.get("ingredient_a"), row.get("ingredient_b")
        pair = tuple(sorted((str(first), str(second))))
        if not first or not second or first == second:
            errors.append(f"row {index}: invalid pair")
        if pair in pairs:
            errors.append(f"row {index}: duplicate pair")
        pairs.add(pair)
        for field in required:
            value = row.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append(f"row {index}: missing {field}")
        if row.get("severity") not in ALLOWED_SEVERITIES:
            errors.append(f"row {index}: invalid severity")
        if row.get("clinical_review_status") != "approved":
            errors.append(f"row {index}: clinical_review_status")
        if row.get("runtime_action") != "alert_and_require_ack":
            errors.append(f"row {index}: runtime_action")
    return errors


def review(dataset_root: Path, output_root: Path) -> dict[str, Any]:
    dataset_root = dataset_root.resolve()
    output_root = output_root.resolve()
    queue_path = dataset_root / "ddi" / "review-queue" / "source-relations-review-20261128.jsonl"
    source_path = dataset_root / "evidence" / "openfda-label-interactions-current-through-20261114.jsonl.gz"
    existing_path = dataset_root / "ddi" / "approved-interactions.jsonl"
    rows = _read_jsonl(queue_path)
    # Review against the excerpt supplied in the queue.  The full 68k-label
    # snapshot is intentionally not loaded into memory: a truncated or
    # indirect excerpt is safer as needs_more_evidence than as an inferred
    # approval.  The queue still preserves all source IDs and URLs for follow-up.
    labels: dict[str, dict[str, Any]] = {}
    # The client context fixes Cairo at UTC+02:00 for this review date; the
    # runtime does not ship tzdata, so use the explicit offset.
    reviewed_at = datetime.now(timezone(timedelta(hours=2))).isoformat(timespec="seconds")

    decisions: list[dict[str, Any]] = []
    by_decision: dict[str, list[dict[str, Any]]] = {"approved": [], "rejected": [], "needs_more_evidence": []}
    decision_counts: Counter[str] = Counter()
    priority_counts: Counter[str] = Counter()
    for row in rows:
        reviewed, decision = _review_row(row, labels, reviewed_at)
        decisions.append(reviewed)
        by_decision[decision].append(reviewed)
        decision_counts[decision] += 1
        priority_counts[str(row.get("review_priority"))] += 1

    decisions.sort(
        key=lambda row: (
            PRIORITY_ORDER.get(str(row.get("review_priority")), 9),
            -(row.get("evidence_count") or 0),
            str(row.get("source_relation_id")),
        )
    )
    for values in by_decision.values():
        values.sort(key=lambda row: (-(row.get("evidence_count") or 0), str(row.get("source_relation_id"))))

    new_approved = [_approved_projection(row) for row in by_decision["approved"]]
    existing = _read_jsonl(existing_path)
    existing_pairs = {
        tuple(sorted((str(row.get("ingredient_a")), str(row.get("ingredient_b")))))
        for row in existing
        if row.get("ingredient_a") and row.get("ingredient_b")
    }
    package = list(existing)
    package.extend(
        row
        for row in new_approved
        if tuple(sorted((str(row.get("ingredient_a")), str(row.get("ingredient_b"))))) not in existing_pairs
    )
    package.sort(key=lambda row: (str(row.get("ingredient_a")), str(row.get("ingredient_b"))))
    errors = _validate_approved(package)

    output_root.mkdir(parents=True, exist_ok=True)
    _write_jsonl(output_root / "review-decisions.jsonl", decisions)
    _write_jsonl(output_root / "approved-interactions.jsonl", new_approved)
    _write_jsonl(output_root / "rejected.jsonl", by_decision["rejected"])
    _write_jsonl(output_root / "needs-more-evidence.jsonl", by_decision["needs_more_evidence"])
    _write_jsonl(output_root / "candidate-package-approved-interactions.jsonl", package)

    report = {
        "generated_at": reviewed_at,
        "dataset_root": str(dataset_root),
        "queue_file": str(queue_path),
        "source_snapshot": str(source_path),
        "reviewer_id": REVIEWER_ID,
        "reviewed_records": len(decisions),
        "decision_counts": dict(decision_counts),
        "priority_counts_reviewed": dict(sorted(priority_counts.items())),
        "newly_approved_records": len(new_approved),
        "existing_approved_records": len(existing),
        "candidate_package_records": len(package),
        "source_labels_loaded": len(labels),
        "approved_package_validation_errors": errors,
        "approved_package_valid": not errors,
        "release_status": "CANDIDATE_NOT_PROMOTED",
        "safety_contract": {
            "priority_is_review_order_only": True,
            "no_auto_severity_from_priority": True,
            "identity_ambiguous_records_rejected": True,
            "class_only_or_indirect_mentions_not_approved": True,
            "negative_or_no_interaction_statements_not_approved": True,
            "approved_runtime_action": "alert_and_require_ack",
            "non_approved_runtime_action": "warn_only_no_block",
        },
        "files": {
            "all_decisions": str((output_root / "review-decisions.jsonl").resolve()),
            "new_approved": str((output_root / "approved-interactions.jsonl").resolve()),
            "rejected": str((output_root / "rejected.jsonl").resolve()),
            "needs_more_evidence": str((output_root / "needs-more-evidence.jsonl").resolve()),
            "candidate_package": str((output_root / "candidate-package-approved-interactions.jsonl").resolve()),
        },
    }
    (output_root / "review-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(review(args.dataset_root, args.output), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
