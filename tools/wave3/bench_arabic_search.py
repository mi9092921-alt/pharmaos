"""Measure Arabic search latency on a catalog of the size the import produces.

This is a measuring tool, not a test: it builds a deterministic synthetic catalog
of N products (default 24,949, the number of products the workbook import
produced), seeds it into a QA database, and times the real service call the POS
and the catalog screen make, taking the first five results.

The corpus is synthetic on purpose — the imported workbook is not in the repo, so
no real patient-facing data is invented here — but its SHAPE follows the import:
Arabic and Latin trade names, a scientific name, a pack-printed strength that is
sometimes missing, a dosage form that is sometimes missing, and only 1,627 rows
with a barcode (the number the import reported), so the name search is the only
way to reach the rest.

Usage (API venv, from the repo root):
  apps/api/.venv/bin/python tools/wave3/bench_arabic_search.py \
      --url postgresql://... --rows 24949 --samples 20

The URL must point at a database whose name contains "_qa_" — the same guard the
pytest suite applies, so this can never be pointed at a live pharmacy database.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import platform
import random  # noqa: S311 - deterministic corpus, not crypto
import statistics
import sys
import time
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Real INNs (the active ingredient), Arabic label with its proper hamza plus the
#: Latin spelling. A product's scientific_name is one of these.
INNS: list[tuple[str, str]] = [
    ("أموكسيسيلين", "Amoxicillin"),
    ("إيبوبروفين", "Ibuprofen"),
    ("باراسيتامول", "Paracetamol"),
    ("ديكلوفيناك", "Diclofenac"),
    ("أزيثروميسين", "Azithromycin"),
    ("سيفترياكسون", "Ceftriaxone"),
    ("ميترونيدازول", "Metronidazole"),
    ("فلوكونازول", "Fluconazole"),
    ("أوميبرازول", "Omeprazole"),
    ("رانيتيدين", "Ranitidine"),
    ("أتورفاستاتين", "Atorvastatin"),
    ("لوسارتان", "Losartan"),
    ("أملوديبين", "Amlodipine"),
    ("ميتفورمين", "Metformin"),
    ("سيتيريزين", "Cetirizine"),
    ("كلورفينامين", "Chlorpheniramine"),
    ("سالبوتامول", "Salbutamol"),
    ("بوديزونيد", "Budesonide"),
    ("سيفيكسيم", "Cefixime"),
    ("كلاريثروميسين", "Clarithromycin"),
    ("أموكسيسيلين كلافولانيك", "Amoxicillin Clavulanate"),
    ("نابروكسين", "Naproxen"),
    ("كيتوبروفين", "Ketoprofen"),
    ("ميلوكسيكام", "Meloxicam"),
    ("إندوميثاسين", "Indomethacin"),
    ("أسبيرين", "Aspirin"),
    ("مونتيلوكاست", "Montelukast"),
    ("لوراتادين", "Loratadine"),
    ("فيكسوفينادين", "Fexofenadine"),
    ("إيزوميبرازول", "Esomeprazole"),
    ("بانتوبرازول", "Pantoprazole"),
    ("دومبيريدون", "Domperidone"),
    ("ميتوكلوبراميد", "Metoclopramide"),
    ("أموكسيسيلين", "Amoxicillin"),
    ("سيفاليكسين", "Cephalexin"),
    ("دوكسيسيكلين", "Doxycycline"),
    ("أزيثرومايسين", "Azithromycin"),
    ("بريدنيزولون", "Prednisolone"),
    ("ديكساميثازون", "Dexamethasone"),
    ("هيدروكورتيزون", "Hydrocortisone"),
    ("كلوتريمازول", "Clotrimazole"),
    ("بيتاميثازون", "Betamethasone"),
    ("جنتاميسين", "Gentamicin"),
    ("سيفتازيديم", "Ceftazidime"),
    ("فيتامين د3", "Vitamin D3"),
    ("حمض الفوليك", "Folic Acid"),
    ("حديد", "Ferrous Sulfate"),
    ("كالسيوم", "Calcium Carbonate"),
    ("زنك", "Zinc Sulfate"),
    ("أوميغا 3", "Omega 3"),
]

#: Brand stems. Realistic Egyptian pharmacy morphology, invented words — this is a
#: benchmark corpus, not a drug list.
BRANDS: list[tuple[str, str]] = [
    ("فاموكسيل", "Famoxil"),
    ("كلافوكس", "Clavox"),
    ("زيثروما", "Zithroma"),
    ("بانافين", "Panafin"),
    ("ديكلوفار", "Diclofar"),
    ("أوميبرال", "Omepral"),
    ("لوسارتان", "Losartan"),
    ("أملوديبين", "Amlodipine"),
    ("جلوكوفار", "Glucofar"),
    ("سيتيزين", "Cetizine"),
    ("كلورفين", "Chlorphen"),
    ("فينتولين", "Ventolin"),
    ("بوديكورت", "Budecort"),
    ("سيفيكسين", "Cefixin"),
    ("كلاريميد", "Clarimed"),
    ("أوجمنتين", "Augmentin"),
    ("نابروفين", "Naprofen"),
    ("كيتوفلام", "Ketoflam"),
    ("ميلوكسام", "Meloxam"),
    ("إندوسيد", "Indocid"),
    ("أسبروفار", "Asprofar"),
    ("مونتيكير", "Monticare"),
    ("لوراتين", "Loratine"),
    ("فيكسوفار", "Fexofar"),
    ("إيزوميد", "Esomid"),
    ("بانتوفار", "Pantofar"),
    ("دومبي", "Dompy"),
    ("ميتوكلوب", "Metoclop"),
    ("سيفالكس", "Cefalex"),
    ("دوكسيفار", "Doxifar"),
    ("بريدنيس", "Prednis"),
    ("ديكساميد", "Dexamid"),
    ("هيدروكيرت", "Hydrocort"),
    ("كلوتريما", "Clotrima"),
    ("بيتاميد", "Betamid"),
    ("جنتاميد", "Gentamid"),
    ("سيفتازيد", "Ceftazid"),
    ("فيتاد", "Vitad"),
    ("فوليكميد", "Folicmed"),
    ("فيروفار", "Ferrofar"),
    ("كالسيميد", "Calcimed"),
    ("زنكوميد", "Zincomid"),
    ("أوميغافار", "Omegafar"),
    # Names that carry a taa marbuta or an alef maqsura, because those are the
    # two letters the counter types differently from the pack.
    ("راحة", "Raha"),
    ("قطرة", "Qatra"),
    ("أوكسى", "Oxy"),
    ("ماكسى", "Maxy"),
]

#: Pack-printed strengths: Latin and Arabic spellings, plain and concentration,
#: with the units a pharmacist actually sees.
STRENGTHS: list[tuple[str, str]] = [
    ("500 mg", "500 مجم"),
    ("250 mg", "250 مجم"),
    ("125 mg", "125 مجم"),
    ("100 mg", "100 مجم"),
    ("50 mg", "50 مجم"),
    ("10 mg", "10 مجم"),
    ("5 mg", "5 مجم"),
    ("20 mg", "20 مجم"),
    ("1 g", "1 جم"),
    ("0.5 g", "0.5 جم"),
    ("250 mg/5 ml", "250 مجم/5 مل"),
    ("100 mg/ml", "100 مجم/مل"),
    ("100 mcg", "100 مكروجرام"),
    ("500 mcg", "500 مكروجرام"),
    ("50000 IU", "50000 وحدة دولية"),
    ("625 mg", "625 مجم"),
    ("1000 mg", "1000 مجم"),
    ("40 mg", "40 مجم"),
]

#: (Arabic form, Latin form, route)
FORMS: list[tuple[str, str, str]] = [
    ("أقراص", "Tablet", "oral"),
    ("كبسولات", "Capsule", "oral"),
    ("شراب", "Syrup", "oral"),
    ("نقط للفم", "Oral Drops", "oral"),
    ("تحاميل", "Suppository", "rectal"),
    ("مرهم", "Ointment", "topical"),
    ("كريم", "Cream", "topical"),
    ("أمبولات", "Ampoule", "intramuscular"),
    ("بخاخ", "Inhaler", "inhalation"),
    ("أكياس", "Sachet", "oral"),
    ("نقط للعين", "Eye Drops", "ophthalmic"),
    ("جل", "Gel", "topical"),
]

#: The import reported exactly this many real barcodes among 24,949 products.
BARCODE_ROWS = 1627

#: The counter queries this benchmark measures. One per search rule, plus the
#: cases that must NOT match.
QUERIES: list[tuple[str, str]] = [
    ("exact Arabic name", "فاموكسيل"),
    ("exact Arabic name + strength", "فاموكسيل 500 مجم"),
    ("hamza form (أ vs ا)", "اموكسيسيلين"),
    ("hamza form (إ vs ا)", "ايبوبروفين"),
    ("taa marbuta vs haa", "راحه"),
    ("alef maqsura vs yaa", "اوكسي"),
    ("no space between name and strength", "فاموكسيل500"),
    ("space where the pack has none", "فاموكسيل 500"),
    ("Arabic-Indic digits", "٥٠٠ مجم"),
    ("one missing letter", "فاموكسيل 500 مجم اقرص"),
    ("one wrong letter", "فاموكسيل 500 مجم اقراصا"),
    ("Latin trade name", "famoxil"),
    ("Latin trade name + number", "famoxil 500"),
    ("Latin uppercase", "FAMOXIL 500"),
    ("scientific name", "أموكسيسيلين"),
    ("two words, both meaningful", "شراب اموكسيسيلين"),
    ("short prefix", "فامو"),
    ("a query that must find nothing", "ززززززز"),
    ("a number that must not match 1500", "1500"),
]


#: Pack sizes as printed on an Egyptian box ("20 قرص").
PACK_SIZES = (10, 15, 20, 30, 60, 100)

#: brand x strength x form x pack. Every seq maps to its own combination, so a
#: trade name is unique by construction and the corpus has no accidental
#: duplicate-name collision to explain away.
_COMBOS = len(BRANDS) * len(STRENGTHS) * len(FORMS) * len(PACK_SIZES)


def _row(seq: int) -> dict[str, object]:
    rng = random.Random(0xA1B2C300 + seq)  # noqa: S311 - reproducible corpus
    combo = seq % _COMBOS
    brand_ar, brand_latin = BRANDS[combo % len(BRANDS)]
    combo //= len(BRANDS)
    strength_latin, strength_ar = STRENGTHS[combo % len(STRENGTHS)]
    combo //= len(STRENGTHS)
    form_ar, form_latin, route = FORMS[combo % len(FORMS)]
    combo //= len(FORMS)
    pack = PACK_SIZES[combo % len(PACK_SIZES)]
    inn_ar, inn_latin = INNS[(seq * 7 + 3) % len(INNS)]

    # 30% of the imported rows have no readable strength and 25% no dosage form;
    # both stay NULL rather than being guessed, which is what makes the POS
    # warning honest for those rows.
    has_strength = rng.random() > 0.30
    has_form = rng.random() > 0.25
    # 10% of Arabic names are written without the space before the strength,
    # which is how they arrive from a workbook.
    tight = rng.random() < 0.10

    # The pack always PRINTS the strength; the structured column is what the
    # import sometimes fails to read (30% of rows). That gap is the real shape of
    # the data and the reason the alternatives warning has an "unknown" bucket.
    if tight:
        name_ar = f"{brand_ar}{strength_ar} {form_ar} {pack}"
    else:
        name_ar = f"{brand_ar} {strength_ar} {form_ar} {pack}"
    trade_name = f"{brand_latin} {strength_latin} {form_latin} {pack}"

    return {
        "seq": seq,
        "trade_name": trade_name.strip(),
        "trade_name_ar": name_ar.strip(),
        "scientific_name": inn_ar,
        "inn_latin": inn_latin,
        "strength": strength_latin if has_strength else None,
        "dosage_form": form_latin if has_form else None,
        "route": route,
        "barcode": f"622{seq:010d}" if seq <= BARCODE_ROWS else None,
    }


def _esc(value: object) -> str:
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return "t" if value else "f"
    return str(value)


async def _copy(conn, table: str, columns: list[str], records: list[tuple]) -> None:
    payload = "\n".join("\t".join(_esc(v) for v in row) for row in records) + "\n"
    await conn.copy_to_table(
        table, columns=columns, source=io.BytesIO(payload.encode("utf-8"))
    )


async def seed(url: str, rows: int) -> None:
    import asyncpg

    conn = await asyncpg.connect(url)
    try:
        existing = await conn.fetchval(
            "SELECT count(*) FROM medications WHERE NOT is_deleted"
        )
        if existing >= rows:
            print(f"seed   : {existing} products already present — skipping")
            return
        await conn.execute(
            "TRUNCATE medications, medication_packaging, medication_barcodes CASCADE"
        )

        unit_ids: dict[str, str] = {}
        for name in ("علبة", "شريط", "قرص"):
            unit_ids[name] = str(
                await conn.fetchval(
                    "INSERT INTO units (name_ar) VALUES ($1) "
                    "ON CONFLICT (name_ar) DO UPDATE SET name_ar = EXCLUDED.name_ar "
                    "RETURNING id",
                    name,
                )
            )

        data = [_row(seq) for seq in range(1, rows + 1)]
        med_ids = [uuid.uuid4() for _ in data]
        await _copy(
            conn,
            "medications",
            [
                "id",
                "trade_name",
                "trade_name_ar",
                "scientific_name",
                "strength",
                "dosage_form",
                "route",
            ],
            [
                (
                    med_id,
                    row["trade_name"],
                    row["trade_name_ar"],
                    row["scientific_name"],
                    row["strength"],
                    row["dosage_form"],
                    row["route"],
                )
                for med_id, row in zip(med_ids, data, strict=True)
            ],
        )
        packaging: list[tuple] = []
        barcodes: list[tuple] = []
        for med_id, row in zip(med_ids, data, strict=True):
            box_id = uuid.uuid4()
            for level, unit, name_ar, qty, price in (
                (1, "علبة", "علبة", None, "35.00"),
                (2, "شريط", "شريط", 3, "12.00"),
                (3, "قرص", "قرص", 10, "1.20"),
            ):
                packaging.append(
                    (
                        box_id if level == 1 else uuid.uuid4(),
                        med_id,
                        level,
                        unit_ids[unit],
                        name_ar,
                        qty,
                        True,
                        price,
                        level == 1,
                    )
                )
            if row["barcode"]:
                barcodes.append(
                    (uuid.uuid4(), med_id, box_id, row["barcode"], "EAN13", True)
                )
        await _copy(
            conn,
            "medication_packaging",
            [
                "id",
                "medication_id",
                "level",
                "unit_id",
                "name_ar",
                "qty_in_parent",
                "is_sellable",
                "selling_price",
                "is_default_sale",
            ],
            packaging,
        )
        await _copy(
            conn,
            "medication_barcodes",
            [
                "id",
                "medication_id",
                "packaging_id",
                "barcode",
                "barcode_type",
                "is_primary",
            ],
            barcodes,
        )
        await conn.execute(
            "ANALYZE medications, medication_packaging, medication_barcodes"
        )
        total = await conn.fetchval(
            "SELECT count(*) FROM medications WHERE NOT is_deleted"
        )
        no_gtin = await conn.fetchval(
            "SELECT count(*) FROM medications m WHERE NOT m.is_deleted "
            "AND NOT EXISTS (SELECT 1 FROM medication_barcodes b "
            "                WHERE b.medication_id = m.id AND NOT b.is_deleted)"
        )
        print(f"seed   : {total} products, {no_gtin} with no barcode")
    finally:
        await conn.close()


def _machine() -> str:
    cpu = "unknown cpu"
    try:
        for line in (
            Path("/proc/cpuinfo")
            .read_text(encoding="utf-8", errors="replace")
            .splitlines()
        ):
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:  # pragma: no cover - non-Linux host
        cpu = platform.processor() or cpu
    mem_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_kb = int(line.split()[1])
                break
    except OSError:  # pragma: no cover - non-Linux host
        pass
    return (
        f"{platform.python_version()} on {platform.system()} {platform.machine()}, "
        f"{os.cpu_count()} vCPU, {cpu}, {mem_kb / 1024 / 1024:.1f} GiB RAM"
    )


def _pct(values: list[float]) -> tuple[float, float, float]:
    ordered = sorted(values)
    p50 = statistics.median(ordered)
    p95 = ordered[max(0, int(len(ordered) * 0.95) - 1)]
    return (p50 * 1000, p95 * 1000, ordered[-1] * 1000)


async def measure(url: str, samples: int) -> None:
    os.environ["PHARMAOS_ENV"] = "test"
    os.environ["DATABASE_URL"] = url
    src = REPO_ROOT / "apps" / "api" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

    from sqlalchemy import text as sql_text

    from pharmaos_api.config import get_settings
    from pharmaos_api.db import get_session_factory
    from pharmaos_api.services import catalog_service
    from pharmaos_api.services.inventory_service import search_pos_catalog

    get_settings.cache_clear()
    factory = get_session_factory()
    branch_id = uuid.uuid4()

    print(f"host   : {_machine()}")
    async with factory() as session:
        version = (await session.execute(sql_text("SELECT version()"))).scalar_one()
        total = (
            await session.execute(
                sql_text("SELECT count(*) FROM medications WHERE NOT is_deleted")
            )
        ).scalar_one()
        print(f"db     : {version}")
        print(f"rows   : {total} products")
        print(f"samples: {samples} per query, warm cache, first 5 results\n")

        print(
            f"{'query':44} {'kind':22} {'p50 ms':>8} {'p95 ms':>8} {'max ms':>8}  hits"
        )
        all_catalog: list[float] = []
        all_pos: list[float] = []
        misses: list[str] = []
        for label, query in QUERIES:
            for _ in range(3):  # warm-up
                await catalog_service.list_medications(
                    session, search=query, skip=0, limit=5
                )
            times: list[float] = []
            hits = 0
            for _ in range(samples):
                start = time.perf_counter()
                rows, _total = await catalog_service.list_medications(
                    session, search=query, skip=0, limit=5
                )
                times.append(time.perf_counter() - start)
                hits = len(rows)
            all_catalog.extend(times)
            if hits == 0 and "must" not in label:
                misses.append(label)
            p50, p95, worst = _pct(times)
            print(f"{query:44} {label:22} {p50:8.1f} {p95:8.1f} {worst:8.1f}  {hits}")

            for _ in range(2):
                await search_pos_catalog(
                    session, branch_id=branch_id, search=query, limit=5
                )
            pos_times: list[float] = []
            for _ in range(samples):
                start = time.perf_counter()
                await search_pos_catalog(
                    session, branch_id=branch_id, search=query, limit=5
                )
                pos_times.append(time.perf_counter() - start)
            all_pos.extend(pos_times)

    c50, c95, cmax = _pct(all_catalog)
    p50, p95, pmax = _pct(all_pos)
    print()
    print(f"catalog search  : p50 {c50:.1f} ms | p95 {c95:.1f} ms | max {cmax:.1f} ms")
    print(f"POS name search : p50 {p50:.1f} ms | p95 {p95:.1f} ms | max {pmax:.1f} ms")
    if misses:
        print(f"queries with no hit: {', '.join(misses)}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--rows", type=int, default=24949)
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--seed-only", action="store_true")
    args = parser.parse_args()
    if "_qa_" not in args.url:
        sys.exit(
            "refusing: the database name must contain '_qa_' (benchmark databases only)"
        )
    await seed(args.url, args.rows)
    if not args.seed_only:
        await measure(args.url, args.samples)


if __name__ == "__main__":
    asyncio.run(main())
