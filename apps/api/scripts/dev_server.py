"""The development SERVER: the API, in a development process, trusting the keys we hold.

WHY THIS FILE EXISTS. `scripts/dev_rehearsal.py` prints the development trust set and exits - it proves the
dev-only module works, and it was mistaken for a way to RUN the API with it. It is not: it builds a ring,
prints the kids and returns. So when the vendor trust set became empty by design (the vendor keypair does not
exist yet), every running process trusted nothing, and a rehearsal machine could not activate a licence at
all: /license/status answered license_evaluation_failed, /license/activate answered E-LIC-007, and login
itself was refused, because the session path needs a valid licence.

The trust is a property of the PROCESS, not of a flag: this entrypoint merges the dev-only keys into the
module's map BEFORE the app is imported, so every verification path in this process - the licence, the
session, the startup assertion - sees them. A production process cannot use this file: it sets PHARMAOS_ENV
to development only if it is unset, and `trust_rehearsal_key` raises in a production process regardless.

    cd apps/api
    PHARMAOS_LICENSE_ALLOW_REHEARSAL_KEY=1 python scripts/dev_server.py --port 8000

The second lock stays: PHARMAOS_LICENSE_ALLOW_REHEARSAL_KEY=1 has to be said out loud, so a development
process cannot inherit a key it never asked for. Neither key's private half is in this repository.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

API = Path(__file__).resolve().parent.parent
os.environ.setdefault("PHARMAOS_ENV", "development")

sys.path.insert(0, str(API / "src"))
sys.path.insert(0, str(API / "devtools"))

from dev_keys import trust_rehearsal_key  # noqa: E402 - dev-only module, outside the package

from pharmaos_api.licensing import vendor_key  # noqa: E402


def install_rehearsal_trust() -> list[str]:
    """Merge the dev-only keys into the process's trust map, and say which kids are live.

    THE MAP IS THE PROCESS'S, not a local copy: `vendor_key_ring()` reads VENDOR_LICENSE_PUBLIC_KEYS and
    nothing else, so a ring built here and thrown away would leave every verification path trusting nothing -
    which is the failure this entrypoint exists to end.
    """
    trusted = trust_rehearsal_key({})
    vendor_key.VENDOR_LICENSE_PUBLIC_KEYS.update(trusted)
    return sorted(kid for kid, pem in vendor_key.VENDOR_LICENSE_PUBLIC_KEYS.items() if pem is not None)


def main() -> int:
    kids = install_rehearsal_trust()
    print(f"development trust set: {', '.join(kids)}", flush=True)

    import uvicorn  # imported after the trust set is installed, so the app cannot capture an empty one

    port = int(os.environ.get("PHARMAOS_DEV_PORT", "8000"))
    argv = sys.argv[1:]
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    uvicorn.run("pharmaos_api.main:app", host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
