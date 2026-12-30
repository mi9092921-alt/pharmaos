"""Seed a shelf and three roles, so a screen can be shot as somebody other than the owner.

WHY THIS EXISTS. Every screen lane needed a frame signed in as a role that is not the owner,
and every lane rebuilt the same forty lines of curl to get one: a branch, an owner, a cashier,
a few medicines, a couple of lots that went past their date. The rig behind the stores frames
lived in /tmp and died with the sandbox, which is the same cost paid again by the next lane.

WHAT IT DOES, in order:
  1. starts the API if it is not already answering on DEV_API (it does not touch a running one);
  2. `bootstrap-branch` and `bootstrap-admin` through the product's own CLI;
  3. creates one user per role through the real POST /api/v1/users - cashier, pharmacist,
     branch_manager - so the permissions they get are the permissions the product gives them;
  4. seeds three medicines with three lots each, two of them past their date, and the
     branch_inventory rows that carry shelf A1;
  5. presses the sweep ONCE as the owner, so the quarantined lots are visible on the expiry tab
     and the header's «آخر حجر تلقائي» has to stay where the automatic run left it;
  6. writes every session's cookie pair to /tmp/rig-tokens.json for the capture script.

A SECOND RUN RESETS ITS OWN SHELF rather than adding a second one: it finds the lots it wrote by
batch number (LIVE-*, OLD-*, OLDER-*) and puts them back to a past date and status active, so the
next sweep quarantines them again. It does not delete them, and cannot: the stock ledger refuses
DELETE by trigger ("correct stock_movements by a reversing entry"), which is the right rule and
means a seed reset has to leave the previous runs in the history where they belong.

WHAT IT NEEDS, and each of these cost somebody an hour:
  * PHARMAOS_ENV=development. The CLI refuses DATABASE_URL on what it calls a production
    device, and the API's dev entrypoint (scripts/dev_server.py) is the only one that trusts
    the development keys.
  * A licensed device. See docs/dev/stores-rig.md - the licence has to be issued and activated
    before /setup or login will answer anything but E-LIC-001.
  * PHARMAOS_CHAIN_WRITER_URL, or activation answers a bare E-SYS-001 (the licence clock has
    nowhere to append when role provisioning was skipped for want of an OS keyring).

USAGE
    cd apps/api
    DATABASE_URL=postgresql+asyncpg://... PHARMAOS_ENV=development \
      PYTHONPATH=src /tmp/apivenv/bin/python scripts/dev_seed_stores_rig.py

DEV ONLY, by location: this file is outside the `pharmaos_api` package, so no wheel and no
frozen build can contain it, and it is never imported by a production path.
"""

# ruff: noqa: S108, S603
# A development rig spawns the product's own CLI and API and writes its cookie file under /tmp.
# Both are the point of the file, and both are bounded by it being outside the package: no wheel,
# no frozen build and no production path can contain it.
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

API = os.environ.get("DEV_API", "http://127.0.0.1:8000")
DB = os.environ["DATABASE_URL"]
API_DIR = Path(__file__).resolve().parent.parent
PY = sys.executable

# The owner the product's own bootstrap creates, and the password every seeded role user gets.
# Dev values, overridable, and never used anywhere a customer's data lives.
OWNER_USERNAME = os.environ.get("DEV_OWNER_USERNAME", "owner")
OWNER_PASSWORD = os.environ.get("DEV_OWNER_PASSWORD", "Owner Pass 2026!")
ROLE_PASSWORD = os.environ.get("DEV_ROLE_PASSWORD", "Passw0rd!2026")
TOKENS_PATH = Path(os.environ.get("DEV_TOKENS", "/tmp/rig-tokens.json"))

MEDICINES = [
    ("أموكسيسيلين 500 مجم", "Amoxicillin 500mg"),
    ("باراسيتامول 500 مجم", "Paracetamol 500mg"),
    ("أوميبرازول 20 مجم", "Omeprazole 20mg"),
]
# (days from today, quantity, batch prefix): one live lot, and two that sat on the shelf past
# their date - the state between a lot expiring and somebody pressing the sweep.
LOTS = ((300, 40, "LIVE"), (-3, 12, "OLD"), (-40, 6, "OLDER"))

ROLES = [
    ("cashier1", "cashier", "كاشير الوردية"),
    ("pharmacist1", "pharmacist", "صيدلي"),
    ("manager1", "branch_manager", "مدير الفرع"),
]


def cli(*args: str) -> None:
    env = {
        **os.environ,
        "PYTHONPATH": str(API_DIR / "src"),
        "PHARMAOS_ADMIN_PASSWORD": OWNER_PASSWORD,
        "PHARMAOS_ENV": "development",
    }
    out = subprocess.run(
        [PY, "-m", "pharmaos_api.cli", *args], cwd=API_DIR, env=env, capture_output=True, text=True
    )
    print(f"cli {args[0]}: rc={out.returncode} {(out.stdout + out.stderr).strip()[-200:]}")


def healthy() -> bool:
    try:
        return httpx.get(f"{API}/api/v1/health", timeout=3).status_code == 200
    except Exception:
        return False


def start_api() -> None:
    env = {
        **os.environ,
        "PYTHONPATH": str(API_DIR / "src"),
        "DATABASE_URL": DB,
        "PHARMAOS_CHAIN_WRITER_URL": os.environ.get("PHARMAOS_CHAIN_WRITER_URL", DB),
        "PHARMAOS_LICENSE_ALLOW_REHEARSAL_KEY": "1",
        "PHARMAOS_DATA_DIR": os.environ.get("PHARMAOS_DATA_DIR", "/tmp/rigdata"),
        "PHARMAOS_ENV": "development",
    }
    log = open("/tmp/dev-seed-api.log", "a")  # noqa: SIM115 - owned by the child for its life
    subprocess.Popen(
        [PY, "scripts/dev_server.py", "--port", API.rsplit(":", 1)[-1]],
        cwd=API_DIR,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
    )
    for _ in range(40):
        if healthy():
            return
        time.sleep(1)
    raise SystemExit(f"the API did not come up on {API}; see /tmp/dev-seed-api.log")


def login(username: str, password: str) -> dict[str, str]:
    r = httpx.post(f"{API}/api/v1/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    return {
        "access": r.cookies.get("pharmaos_access", ""),
        "csrf": r.cookies.get("pharmaos_csrf", ""),
    }


def cookies(session: dict[str, str]) -> dict[str, str]:
    return {
        "X-CSRF-Token": session["csrf"],
        "Cookie": f"pharmaos_access={session['access']}; pharmaos_csrf={session['csrf']}",
    }


def create_user(
    session: dict[str, str], username: str, role: str, branch_id: str, full: str
) -> None:
    r = httpx.post(
        f"{API}/api/v1/users",
        headers=cookies(session),
        json={
            "username": username,
            "full_name": full,
            "password": ROLE_PASSWORD,
            "role_code": role,
            "branch_ids": [branch_id],
        },
    )
    # 409 on a second run is the point of the re-run, not a failure.
    print(f"user {username} ({role}): {r.status_code} {r.text[:120]}")


async def seed() -> str:
    import asyncpg

    dsn = DB.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        branch_id = await conn.fetchval("SELECT id FROM branches ORDER BY created_at LIMIT 1")
        if branch_id is None:
            raise SystemExit("no branch: bootstrap-branch did not create one")
        # RE-RUNNABLE BY RESET, NOT BY DELETE. A swept lot is referenced by the ledger row that
        # swept it, and the ledger refuses DELETE by trigger ("correct stock_movements by a
        # reversing entry") - which is right, and means a seed reset has to put the lot back
        # rather than remove it: same batch number, fresh dates, status active again. The next
        # sweep quarantines it again and the ledger keeps both runs, as history.
        for ar, en in MEDICINES:
            med_id = await conn.fetchval("SELECT id FROM medications WHERE trade_name = $1", en)
            if med_id is None:
                med_id = await conn.fetchval(
                    "INSERT INTO medications (trade_name, trade_name_ar) VALUES ($1,$2) "
                    "RETURNING id",
                    en,
                    ar,
                )
            for days, qty, prefix in LOTS:
                number = f"{prefix}-{en[:3].upper()}"
                existing = await conn.fetchval(
                    "SELECT id FROM medication_batches WHERE branch_id = $1 AND batch_number = $2",
                    branch_id,
                    number,
                )
                if existing is None:
                    await conn.execute(
                        """INSERT INTO medication_batches
                             (branch_id, medication_id, batch_number, expiry_date, quantity,
                              purchase_price, status)
                           VALUES ($1,$2,$3, CURRENT_DATE + ($4)::int, $5, 12.50, 'active')""",
                        branch_id,
                        med_id,
                        number,
                        days,
                        qty,
                    )
                else:
                    await conn.execute(
                        """UPDATE medication_batches
                              SET expiry_date = CURRENT_DATE + ($2)::int, quantity = $3,
                                  status = 'active', is_deleted = FALSE
                            WHERE id = $1""",
                        existing,
                        days,
                        qty,
                    )
            await conn.execute(
                """INSERT INTO branch_inventory
                     (branch_id, medication_id, cached_quantity, reorder_point, shelf_location)
                   VALUES ($1,$2,$3,10,'A1')
                   ON CONFLICT (branch_id, medication_id)
                   DO UPDATE SET cached_quantity = EXCLUDED.cached_quantity,
                                 shelf_location = EXCLUDED.shelf_location""",
                branch_id,
                med_id,
                sum(qty for _, qty, _ in LOTS),
            )
        runs = await conn.fetch("SELECT job, trigger FROM maintenance_runs ORDER BY ran_at")
        print(
            f"seeded {len(MEDICINES)} medicines on {branch_id}; "
            f"maintenance_runs: {[(r['job'], r['trigger']) for r in runs]}"
        )
        return str(branch_id)
    finally:
        await conn.close()


def main() -> None:
    if not healthy():
        start_api()
    cli("bootstrap-branch", "--name", "صيدلية الرف")
    cli("bootstrap-admin", "--username", OWNER_USERNAME, "--full-name", "صاحب الصيدلية")
    branch_id = asyncio.run(seed())

    owner = login(OWNER_USERNAME, OWNER_PASSWORD)
    for username, role, full in ROLES:
        create_user(owner, username, role, branch_id, full)

    # A person presses the sweep: the quarantined lots become visible on the expiry tab, and
    # «آخر حجر تلقائي» must NOT move because of it - that is the property the frame is for.
    swept = httpx.post(f"{API}/api/v1/inventory/expiry-sweep", headers=cookies(owner))
    print(f"manual sweep: {swept.status_code} {swept.text[:120]}")

    sessions = {"owner": owner}
    for username, role, _ in ROLES:
        sessions[role] = login(username, ROLE_PASSWORD)
    TOKENS_PATH.write_text(json.dumps(sessions))
    print(f"tokens for {sorted(sessions)} written to {TOKENS_PATH}")


if __name__ == "__main__":
    main()
