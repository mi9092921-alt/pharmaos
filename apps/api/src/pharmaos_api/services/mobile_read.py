"""Mobile read models (R1) — plan Rev 5.9 §6.

The mobile surface gets its OWN read queries: fixed ordering with `id` as the
secondary key, `has_more`, server-side filters and redaction. The shared
services are deliberately untouched — their ordering drives web pagination, so
changing it here would change web behaviour for the mobile client's benefit.

Everything in this module is read-only. No INSERT/UPDATE/DELETE exists here.
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pharmaos_api.branch_access import accessible_branch_ids
from pharmaos_api.config import get_settings
from pharmaos_api.deps import user_has_permission
from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.timeutil import pharmacy_today

LIMIT_DEFAULT = 25
LIMIT_MAX = 100
SKIP_MAX = 500
SKIP_MAX_EXPIRY = 2000

# Deny-by-default allowlist for alert/notification params on the mobile channel.
# A key not listed here is dropped unless the caller holds reports.financial.
SAFE_PARAM_KEYS = frozenset(
    {
        "rule_key",
        "severity",
        "status",
        "bucket",
        "days",
        "days_left",
        "reason",
        "entity_type",
        "quantity",
        "count",
        "threshold",
        "expiry_date",
        "medication_name",
    }
)

ALERT_STATUSES = ("active", "acknowledged", "resolved")
ALERT_SEVERITIES = ("critical", "warning", "info")
EXPIRY_BUCKETS = ("expired", "critical", "warning")
INVENTORY_STATUSES = ("low", "out", "ok")
SHORTAGE_SEVERITIES = ("critical", "warning", "info")

# is_low_stock uses the SAME threshold expression as the web (inventory_service).
_LOW_THRESHOLD = "COALESCE(NULLIF(bi.reorder_point, 0), NULLIF(bi.min_stock_level, 0), 0)"
# Every f-string below interpolates ONLY this constant (module-level, no runtime
# input); user values are always bound parameters. S608 is suppressed per query.


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().device_timezone)
    except (ZoneInfoNotFoundError, ValueError):  # pragma: no cover - host fallback
        return ZoneInfo("UTC")


def day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    tz = _tz()
    start = dt.datetime.combine(day, dt.time.min, tzinfo=tz)
    end = start + dt.timedelta(days=1)
    return start, end


def paging(limit: int | None, skip: int | None, *, skip_max: int = SKIP_MAX) -> tuple[int, int]:
    """Validate pagination. Unknown/out-of-range values are rejected (E-VAL-001)."""
    lim = LIMIT_DEFAULT if limit is None else limit
    sk = 0 if skip is None else skip
    if sk > skip_max:
        # Plan §6.1: the cap carries the way out, not just a refusal.
        raise ApiError(
            ErrorCode.VALIDATION_FAILED,
            422,
            message=f"أول {skip_max} — استخدم التصفية.",
            details={"skip": sk, "skip_max": skip_max},
        )
    if lim < 1 or lim > LIMIT_MAX or sk < 0:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    return lim, sk


def _check_choice(value: str | None, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if value not in allowed:
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    return value


def redact_params(params: dict[str, Any] | None, *, can_see_financial: bool) -> dict[str, Any]:
    """Deny-by-default redaction (plan §6.3). Financial keys survive only for
    callers holding reports.financial."""
    if not params:
        return {}
    if can_see_financial:
        return dict(params)
    return {k: v for k, v in params.items() if k in SAFE_PARAM_KEYS}


async def resolve_branch(
    session: AsyncSession, user: Any, requested: uuid.UUID | None
) -> uuid.UUID:
    """The branch a mobile read applies to (plan §6.2).

    Explicit branch_id wins when it is accessible; otherwise the caller's only
    branch is used. Several branches without an explicit choice is E-MOB-006
    WITH the accessible list, so the app never guesses.
    """
    allowed = await accessible_branch_ids(session, user)
    if requested is not None:
        if allowed is not None and requested not in allowed:
            raise ApiError(
                ErrorCode.MOB_BRANCH_REQUIRED, 403, details=await _branch_choices(session, allowed)
            )
        exists = (
            await session.execute(
                text("SELECT 1 FROM branches WHERE id = :b AND NOT is_deleted"), {"b": requested}
            )
        ).scalar_one_or_none()
        if exists is None:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
        return requested
    if allowed is not None and len(allowed) == 1:
        return next(iter(allowed))
    if allowed is None:
        rows = (
            (
                await session.execute(
                    text("SELECT id FROM branches WHERE NOT is_deleted ORDER BY name")
                )
            )
            .scalars()
            .all()
        )
        if len(rows) == 1:
            return uuid.UUID(str(rows[0]))
    raise ApiError(
        ErrorCode.MOB_BRANCH_REQUIRED, 403, details=await _branch_choices(session, allowed)
    )


async def _branch_choices(
    session: AsyncSession, allowed: frozenset[uuid.UUID] | None
) -> dict[str, Any]:
    sql = "SELECT id AS branch_id, name FROM branches WHERE NOT is_deleted"
    params: dict[str, Any] = {}
    if allowed is not None:
        if not allowed:
            return {"available_branches": []}
        sql += " AND id = ANY(:ids)"
        params["ids"] = list(allowed)
    sql += " ORDER BY name"
    rows = (await session.execute(text(sql), params)).mappings().all()
    return {
        "available_branches": [{"branch_id": str(r["branch_id"]), "name": r["name"]} for r in rows]
    }


async def _can(session: AsyncSession, user: Any, code: str) -> bool:
    """Permission probe. A missing user (service-level caller) holds nothing."""
    if user is None:
        return False
    return await user_has_permission(session, user, code)


async def dashboard(session: AsyncSession, user: Any, branch_id: uuid.UUID) -> dict[str, Any]:
    """Server-built cards; each card carries its own permission gate (§6.2أ)."""
    today = pharmacy_today()
    start, end = day_bounds(today)
    week_start, _ = day_bounds(today - dt.timedelta(days=6))
    prev_start, _ = day_bounds(today - dt.timedelta(days=13))
    _, prev_end = day_bounds(today - dt.timedelta(days=6))
    cards: list[dict[str, Any]] = []

    can_sales = await _can(session, user, "reports.sales")
    if can_sales:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT COALESCE(SUM(total), 0) AS amount, COUNT(*) AS invoices "
                        "FROM invoices WHERE branch_id = :b AND status = 'completed' "
                        "AND NOT is_deleted AND created_at >= :s AND created_at < :e"
                    ),
                    {"b": branch_id, "s": start, "e": end},
                )
            )
            .mappings()
            .one()
        )
        week = (
            (
                await session.execute(
                    text(
                        "SELECT COALESCE(SUM(total), 0) AS amount FROM invoices "
                        "WHERE branch_id = :b AND status = 'completed' AND NOT is_deleted "
                        "AND created_at >= :s AND created_at < :e"
                    ),
                    {"b": branch_id, "s": week_start, "e": end},
                )
            )
            .mappings()
            .one()
        )
        prev = (
            (
                await session.execute(
                    text(
                        "SELECT COALESCE(SUM(total), 0) AS amount FROM invoices "
                        "WHERE branch_id = :b AND status = 'completed' AND NOT is_deleted "
                        "AND created_at >= :s AND created_at < :e"
                    ),
                    {"b": branch_id, "s": prev_start, "e": prev_end},
                )
            )
            .mappings()
            .one()
        )
        cards.append(
            {
                "key": "sales_today",
                "title_key": "mobile.card.sales_today",
                "value": str(rows["amount"]),
                "unit": "EGP",
                "comparison": {
                    "previous": str(prev["amount"]),
                    "period": "previous_7_days",
                },
            }
        )
        cards.append(
            {
                "key": "sales_week",
                "title_key": "mobile.card.sales_week",
                "value": str(week["amount"]),
                "unit": "EGP",
            }
        )
        cards.append(
            {
                "key": "invoice_count",
                "title_key": "mobile.card.invoice_count",
                "value": int(rows["invoices"]),
                "unit": "count",
            }
        )

    if await _can(session, user, "reports.inventory"):
        inv = (
            (
                await session.execute(
                    text(
                        f"SELECT COUNT(*) FILTER (WHERE {_LOW_THRESHOLD} > 0 "  # noqa: S608
                        f"AND bi.cached_quantity <= {_LOW_THRESHOLD}) AS low, "
                        "COUNT(*) FILTER (WHERE bi.cached_quantity <= 0) AS out "
                        "FROM branch_inventory bi WHERE bi.branch_id = :b"
                    ),
                    {"b": branch_id},
                )
            )
            .mappings()
            .one()
        )
        expiring = (
            await session.execute(
                text(
                    "SELECT COUNT(*) AS n FROM medication_batches WHERE branch_id = :b "
                    "AND status = 'active' AND quantity > 0 AND NOT is_deleted "
                    "AND expiry_date >= :today AND expiry_date <= :horizon"
                ),
                {"b": branch_id, "today": today, "horizon": today + dt.timedelta(days=90)},
            )
        ).scalar_one()
        cards.append(
            {
                "key": "low_stock",
                "title_key": "mobile.card.low_stock",
                "value": int(inv["low"]),
                "unit": "count",
            }
        )
        cards.append(
            {
                "key": "expiring_soon",
                "title_key": "mobile.card.expiring_soon",
                "value": int(expiring),
                "unit": "count",
            }
        )

    if await _can(session, user, "alerts.view"):
        alerts = (
            await session.execute(
                text(
                    "SELECT COUNT(*) AS n FROM alerts WHERE branch_id = :b "
                    "AND status = 'active' AND NOT is_deleted"
                ),
                {"b": branch_id},
            )
        ).scalar_one()
        cards.append(
            {
                "key": "open_alerts",
                "title_key": "mobile.card.open_alerts",
                "value": int(alerts),
                "unit": "count",
            }
        )

    if await _can(session, user, "reports.financial"):
        valuation = (
            await session.execute(
                text(
                    "SELECT COALESCE(SUM(quantity * purchase_price), 0) AS v "
                    "FROM medication_batches WHERE branch_id = :b AND status = 'active' "
                    "AND quantity > 0 AND NOT is_deleted AND expiry_date >= :today"
                ),
                {"b": branch_id, "today": today},
            )
        ).scalar_one()
        cards.append(
            {
                "key": "inventory_valuation",
                "title_key": "mobile.card.inventory_valuation",
                "value": str(valuation),
                "unit": "EGP",
            }
        )

    return {"cards": cards, "generated_at": dt.datetime.now(dt.UTC).isoformat()}


async def overview(session: AsyncSession, branch_id: uuid.UUID) -> dict[str, Any]:
    today = pharmacy_today()
    row = (
        (
            await session.execute(
                text(
                    "SELECT (SELECT COUNT(*) FROM alerts WHERE branch_id "  # noqa: S608
                    "= :b AND status = 'active' "  # noqa: S608
                    "AND NOT is_deleted) AS alerts_open, "
                    "(SELECT COUNT(*) FROM medication_batches WHERE branch_id = :b "
                    "AND status = 'active' AND quantity > 0 AND NOT is_deleted "
                    "AND expiry_date >= :today AND expiry_date <= :horizon) AS expiring_soon, "
                    "(SELECT COUNT(*) FROM branch_inventory bi WHERE bi.branch_id = :b "
                    f"AND {_LOW_THRESHOLD} > 0 AND bi.cached_quantity "
                    f"<= {_LOW_THRESHOLD}) AS low_stock, "
                    "(SELECT COUNT(*) FROM shortage_items WHERE branch_id = :b "
                    "AND status = 'open' AND NOT is_deleted) AS shortages_open"
                ),
                {"b": branch_id, "today": today, "horizon": today + dt.timedelta(days=90)},
            )
        )
        .mappings()
        .one()
    )
    return {
        "alerts_open": int(row["alerts_open"]),
        "expiring_soon": int(row["expiring_soon"]),
        "low_stock": int(row["low_stock"]),
        "shortages_open": int(row["shortages_open"]),
    }


async def alerts(
    session: AsyncSession,
    user: Any,
    branch_id: uuid.UUID,
    *,
    status: str | None,
    severity: str | None,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    status = _check_choice(status, ALERT_STATUSES)
    severity = _check_choice(severity, ALERT_SEVERITIES)
    can_fin = await _can(session, user, "reports.financial")
    rows = (
        (
            await session.execute(
                text(
                    "SELECT id, rule_key, severity, entity_type, first_seen, last_seen, "
                    "message_key, status, params FROM alerts WHERE branch_id = :b "
                    "AND NOT is_deleted "
                    "AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text)) "
                    "AND (CAST(:severity AS text) IS NULL OR severity = CAST(:severity AS text)) "
                    "ORDER BY CASE severity WHEN 'critical' THEN 0 "
                    "WHEN 'warning' THEN 1 ELSE 2 END, "
                    "last_seen DESC, id "
                    "LIMIT :lim OFFSET :skip"
                ),
                {
                    "b": branch_id,
                    "status": status,
                    "severity": severity,
                    "lim": limit + 1,
                    "skip": skip,
                },
            )
        )
        .mappings()
        .all()
    )
    has_more = len(rows) > limit
    items = [
        {
            "id": str(r["id"]),
            "rule_key": r["rule_key"],
            "severity": r["severity"],
            "entity_type": r["entity_type"],
            "first_seen": r["first_seen"].isoformat() if r["first_seen"] else None,
            "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
            "message_key": r["message_key"],
            "status": r["status"],
            "params_redacted": redact_params(r["params"], can_see_financial=can_fin),
        }
        for r in rows[:limit]
    ]
    return {"items": items, "has_more": has_more}


async def alerts_summary(session: AsyncSession, branch_id: uuid.UUID) -> dict[str, Any]:
    rows = (
        (
            await session.execute(
                text(
                    "SELECT severity, status, COUNT(*) AS n FROM alerts WHERE branch_id = :b "
                    "AND NOT is_deleted GROUP BY severity, status"
                ),
                {"b": branch_id},
            )
        )
        .mappings()
        .all()
    )
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for r in rows:
        by_severity[r["severity"]] = by_severity.get(r["severity"], 0) + int(r["n"])
        by_status[r["status"]] = by_status.get(r["status"], 0) + int(r["n"])
    return {"by_severity": by_severity, "by_status": by_status}


async def expiry(
    session: AsyncSession,
    branch_id: uuid.UUID,
    *,
    bucket: str | None,
    days: int | None,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    bucket = _check_choice(bucket, EXPIRY_BUCKETS)
    if days is not None and (days < 0 or days > 3650):
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422)
    today = pharmacy_today()
    rows = (
        (
            await session.execute(
                text(
                    "SELECT mb.id AS batch_id, COALESCE(m.trade_name_ar, m.trade_name) AS name, "
                    "mb.expiry_date, mb.quantity, "
                    "(mb.expiry_date - :today) AS days_left, "
                    "CASE WHEN mb.expiry_date < :today THEN 'expired' "
                    "WHEN mb.expiry_date <= :today + 30 THEN "
                    "'critical' ELSE 'warning' END AS bucket "
                    "FROM medication_batches mb JOIN medications m ON m.id = mb.medication_id "
                    "WHERE mb.branch_id = :b AND mb.status = 'active' AND mb.quantity > 0 "
                    "AND NOT mb.is_deleted "
                    "AND mb.expiry_date <= :today + 90 "
                    "AND (CAST(:days AS integer) IS NULL OR mb.expiry_date "
                    "<= :today + CAST(:days AS integer)) "
                    "AND (CAST(:bucket AS text) IS NULL OR (CASE "
                    "WHEN mb.expiry_date < :today THEN 'expired' "
                    "WHEN mb.expiry_date <= :today + 30 THEN 'critical' "
                    "ELSE 'warning' END) = CAST(:bucket AS text)) "
                    "ORDER BY mb.expiry_date, mb.id LIMIT :lim OFFSET :skip"
                ),
                {
                    "b": branch_id,
                    "today": today,
                    "days": days,
                    "bucket": bucket,
                    "lim": limit + 1,
                    "skip": skip,
                },
            )
        )
        .mappings()
        .all()
    )
    has_more = len(rows) > limit
    items = [
        {
            "batch_id": str(r["batch_id"]),
            "medication_name": r["name"],
            "expiry_date": r["expiry_date"].isoformat(),
            "days_left": int(r["days_left"]),
            "quantity": str(r["quantity"]),
            "bucket": r["bucket"],
        }
        for r in rows[:limit]
    ]
    return {"items": items, "has_more": has_more}


async def inventory(
    session: AsyncSession,
    user: Any,
    branch_id: uuid.UUID,
    *,
    status: str | None,
    q: str | None,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    status = _check_choice(status, INVENTORY_STATUSES)
    can_fin = await _can(session, user, "reports.financial")
    rows = (
        (
            await session.execute(
                text(
                    "SELECT bi.medication_id, COALESCE(m.trade_name_ar, m.trade_name) AS name, "  # noqa: S608
                    "bi.cached_quantity, bi.reorder_point, "
                    f"{_LOW_THRESHOLD} AS threshold, "  # noqa: S608
                    "CASE WHEN bi.cached_quantity <= 0 THEN 'out' "
                    f"WHEN {_LOW_THRESHOLD} > 0 AND "
                    f"bi.cached_quantity <= {_LOW_THRESHOLD} THEN 'low' "  # noqa: S608
                    "ELSE 'ok' END AS status "
                    "FROM branch_inventory bi JOIN medications m ON m.id = bi.medication_id "
                    "WHERE bi.branch_id = :b AND NOT m.is_deleted "
                    "AND (CAST(:q AS text) IS NULL OR m.trade_name ILIKE "
                    "CAST(:like AS text) OR m.trade_name_ar ILIKE CAST(:like AS text)) "
                    "AND (CAST(:status AS text) IS NULL OR "
                    "(CASE WHEN bi.cached_quantity <= 0 THEN 'out' "
                    f"WHEN {_LOW_THRESHOLD} > 0 AND "
                    f"bi.cached_quantity <= {_LOW_THRESHOLD} THEN 'low' "  # noqa: S608
                    "ELSE 'ok' END) = CAST(:status AS text)) "
                    "ORDER BY m.trade_name, bi.medication_id LIMIT :lim OFFSET :skip"
                ),
                {
                    "b": branch_id,
                    "q": q,
                    "like": f"%{q}%" if q else None,
                    "status": status,
                    "lim": limit + 1,
                    "skip": skip,
                },
            )
        )
        .mappings()
        .all()
    )
    has_more = len(rows) > limit
    items: list[dict[str, Any]] = []
    for r in rows[:limit]:
        item = {
            "medication_id": str(r["medication_id"]),
            "name": r["name"],
            "on_hand": str(r["cached_quantity"]),
            "reorder_point": str(r["reorder_point"]) if r["reorder_point"] is not None else None,
            "is_low_stock": bool(
                r["threshold"] and Decimal(r["cached_quantity"]) <= Decimal(r["threshold"])
            ),
            "status": r["status"],
        }
        if can_fin:
            item["valuation"] = str(await _valuation(session, branch_id, r["medication_id"]))
        items.append(item)
    return {"items": items, "has_more": has_more}


async def _valuation(
    session: AsyncSession, branch_id: uuid.UUID, medication_id: uuid.UUID
) -> Decimal:
    value = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(quantity * purchase_price), 0) FROM medication_batches "
                "WHERE branch_id = :b AND medication_id = :m AND status = 'active' "
                "AND quantity > 0 AND NOT is_deleted AND expiry_date >= :today"
            ),
            {"b": branch_id, "m": medication_id, "today": pharmacy_today()},
        )
    ).scalar_one()
    return Decimal(value)


async def shortages(
    session: AsyncSession,
    branch_id: uuid.UUID,
    *,
    severity: str | None,
    q: str | None,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    """Shortages, without any customer field (§6.2).

    The schema has NO severity column on shortage_items, so severity is DERIVED
    from age and status (see DECISIONS.md): open for more than 7 days is
    critical, open is warning, anything else is info. Filtering uses the same
    expression, so the filter and the field can never disagree.
    """
    severity = _check_choice(severity, SHORTAGE_SEVERITIES)
    derived = (
        "CASE WHEN s.status = 'open' AND s.created_at < NOW() - INTERVAL '7 days' "
        "THEN 'critical' WHEN s.status = 'open' THEN 'warning' ELSE 'info' END"
    )
    rows = (
        (
            await session.execute(
                text(
                    "SELECT s.id AS shortage_id, s.name_text, s.status, s.created_at, "  # noqa: S608
                    "(SELECT COUNT(*) FROM medications m WHERE s.medication_id IS NOT NULL "
                    "AND NOT m.is_deleted AND m.id <> s.medication_id "
                    "AND m.trade_name ILIKE '%' || split_part(s.name_text, ' ', 1) || '%') "
                    f"AS substitutes_count, {derived} AS severity "  # noqa: S608
                    "FROM shortage_items s WHERE s.branch_id = :b AND NOT s.is_deleted "
                    "AND (CAST(:q AS text) IS NULL OR s.name_text ILIKE CAST(:like AS text)) "
                    f"AND (CAST(:severity AS text) IS NULL OR {derived} = CAST(:severity AS text)) "  # noqa: S608
                    "ORDER BY s.created_at DESC, s.id LIMIT :lim OFFSET :skip"
                ),
                {
                    "b": branch_id,
                    "q": q,
                    "like": f"%{q}%" if q else None,
                    "severity": severity,
                    "lim": limit + 1,
                    "skip": skip,
                },
            )
        )
        .mappings()
        .all()
    )
    has_more = len(rows) > limit
    items = [
        {
            "shortage_id": str(r["shortage_id"]),
            "medication_name": r["name_text"],
            "severity": r["severity"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "substitutes_count": int(r["substitutes_count"] or 0),
        }
        for r in rows[:limit]
    ]
    return {"items": items, "has_more": has_more}


async def substitutes(
    session: AsyncSession, branch_id: uuid.UUID, shortage_id: uuid.UUID
) -> dict[str, Any]:
    shortage = (
        (
            await session.execute(
                text(
                    "SELECT id, medication_id, name_text FROM shortage_items "
                    "WHERE id = :s AND branch_id = :b AND NOT is_deleted"
                ),
                {"s": shortage_id, "b": branch_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if shortage is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    rows = (
        (
            await session.execute(
                text(
                    "SELECT m.id AS medication_id, "
                    "COALESCE(m.trade_name_ar, m.trade_name) AS name, "
                    "COALESCE(bi.cached_quantity, 0) AS stock, "
                    "(SELECT mp.selling_price FROM medication_packaging mp "
                    "WHERE mp.medication_id = m.id AND mp.is_sellable AND NOT mp.is_deleted "
                    "ORDER BY mp.level DESC LIMIT 1) AS price "
                    "FROM medications m LEFT JOIN branch_inventory bi "
                    "ON bi.medication_id = m.id AND bi.branch_id = :b "
                    "WHERE NOT m.is_deleted AND m.is_active AND m.id <> COALESCE(:mid, m.id) "
                    "AND m.trade_name ILIKE '%' || split_part(:name, ' ', 1) || '%' "
                    "AND COALESCE(bi.cached_quantity, 0) > 0 "
                    "ORDER BY m.trade_name, m.id LIMIT 25"
                ),
                {"b": branch_id, "mid": shortage["medication_id"], "name": shortage["name_text"]},
            )
        )
        .mappings()
        .all()
    )
    return {
        "items": [
            {
                "medication_id": str(r["medication_id"]),
                "name": r["name"],
                "stock": str(r["stock"]),
                "price": str(r["price"]) if r["price"] is not None else None,
            }
            for r in rows
        ]
    }


async def notifications(
    session: AsyncSession,
    user: Any,
    branch_id: uuid.UUID,
    *,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    can_fin = await _can(session, user, "reports.financial")
    rows = (
        (
            await session.execute(
                text(
                    "SELECT id, title_key, body_key, priority, created_at, read_at, params "
                    "FROM notifications WHERE branch_id = :b AND channel = 'in_app' "
                    "AND (user_id = :u OR user_id IS NULL) AND NOT is_deleted "
                    "ORDER BY created_at DESC, id LIMIT :lim OFFSET :skip"
                ),
                {"b": branch_id, "u": user.id, "lim": limit + 1, "skip": skip},
            )
        )
        .mappings()
        .all()
    )
    has_more = len(rows) > limit
    items = [
        {
            "id": str(r["id"]),
            "title_key": r["title_key"],
            "body_key": r["body_key"],
            "priority": r["priority"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "read_at": r["read_at"].isoformat() if r["read_at"] else None,
            "params_redacted": redact_params(r["params"], can_see_financial=can_fin),
        }
        for r in rows[:limit]
    ]
    return {"items": items, "has_more": has_more}


async def unread_count(session: AsyncSession, user: Any, branch_id: uuid.UUID) -> dict[str, Any]:
    count = (
        await session.execute(
            text(
                "SELECT COUNT(*) FROM notifications WHERE branch_id = :b AND channel = 'in_app' "
                "AND (user_id = :u OR user_id IS NULL) AND read_at IS NULL AND NOT is_deleted"
            ),
            {"b": branch_id, "u": user.id},
        )
    ).scalar_one()
    return {"count": int(count)}


async def barcode_lookup(
    session: AsyncSession, user: Any, branch_id: uuid.UUID, barcode: str
) -> dict[str, Any]:
    """Item card for a scanned barcode: identity, packaging, SELLABLE stock and
    the nearest expiry. The barcode is never logged (plan §12.4 #5)."""
    med = (
        (
            await session.execute(
                text(
                    "SELECT m.id, m.trade_name, m.trade_name_ar, m.requires_prescription, "
                    "m.controlled_substance FROM medication_barcodes b "
                    "JOIN medications m ON m.id = b.medication_id "
                    "WHERE b.barcode = :code AND NOT b.is_deleted AND NOT m.is_deleted "
                    "LIMIT 1"
                ),
                {"code": barcode},
            )
        )
        .mappings()
        .one_or_none()
    )
    if med is None:
        raise ApiError(ErrorCode.NOT_FOUND, 404)
    today = pharmacy_today()
    packaging = (
        (
            await session.execute(
                text(
                    "SELECT level, name_ar, selling_price FROM medication_packaging "
                    "WHERE medication_id = :m AND NOT is_deleted ORDER BY level DESC"
                ),
                {"m": med["id"]},
            )
        )
        .mappings()
        .all()
    )
    stock = (
        (
            await session.execute(
                text(
                    "SELECT COALESCE(SUM(quantity), 0) AS sellable, MIN(expiry_date) AS nearest, "
                    "COUNT(*) FILTER (WHERE expiry_date >= :today "
                    "AND expiry_date <= :horizon) AS soon "
                    "FROM medication_batches WHERE branch_id = :b AND medication_id = :m "
                    "AND status = 'active' AND quantity > 0 AND NOT is_deleted "
                    "AND expiry_date >= :today"
                ),
                {
                    "b": branch_id,
                    "m": med["id"],
                    "today": today,
                    "horizon": today + dt.timedelta(days=90),
                },
            )
        )
        .mappings()
        .one()
    )
    expired = (
        await session.execute(
            text(
                "SELECT COUNT(*) FROM medication_batches WHERE branch_id = :b "
                "AND medication_id = :m AND status = 'active' AND quantity > 0 "
                "AND NOT is_deleted AND expiry_date < :today"
            ),
            {"b": branch_id, "m": med["id"], "today": today},
        )
    ).scalar_one()
    shelf = (
        (
            await session.execute(
                text(
                    "SELECT bi.shelf_location, bi.cached_quantity, "  # noqa: S608
                    f"{_LOW_THRESHOLD} AS threshold FROM branch_inventory bi "  # noqa: S608
                    "WHERE bi.branch_id = :b AND bi.medication_id = :m"
                ),
                {"b": branch_id, "m": med["id"]},
            )
        )
        .mappings()
        .one_or_none()
    )
    can_price = await _can(session, user, "sales.view")
    selling_price = None
    if can_price and packaging:
        selling_price = str(packaging[0]["selling_price"])
    threshold = shelf["threshold"] if shelf else None
    return {
        "identity": {
            "medication_id": str(med["id"]),
            "trade_name": med["trade_name"],
            "trade_name_ar": med["trade_name_ar"],
        },
        "names": {"trade_name": med["trade_name"], "trade_name_ar": med["trade_name_ar"]},
        "packaging": [
            {
                "level": int(p["level"]),
                "name_ar": p["name_ar"],
                "selling_price": str(p["selling_price"]),
            }
            for p in packaging
            if can_price
        ]
        or [{"level": int(p["level"]), "name_ar": p["name_ar"]} for p in packaging],
        "selling_price": selling_price,
        "requires_prescription": med["requires_prescription"],
        "controlled_substance": med["controlled_substance"],
        "shelf_location": shelf["shelf_location"] if shelf else None,
        "sellable_stock": str(stock["sellable"]),
        "nearest_expiry": stock["nearest"].isoformat() if stock["nearest"] else None,
        "expiring_batches_count": int(stock["soon"] or 0),
        "is_low_stock": bool(
            threshold and shelf and Decimal(shelf["cached_quantity"]) <= Decimal(threshold)
        ),
        "expired_line": int(expired) > 0,
    }
