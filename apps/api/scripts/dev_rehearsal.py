"""The development entrypoint: the one process allowed to trust a key we hold.

Why this file exists at all: the rehearsal key used to sit inside VENDOR_LICENSE_PUBLIC_KEYS behind a comment
saying it must never reach the release branch, and the comment was the only enforcement. The key now lives in
licensing/dev_keys.py, and this is the only thing that imports it - so the trust is a property of THIS process,
which either starts this way or does not.

A production process refuses: PHARMAOS_ENV=production makes trust_rehearsal_key raise before anything boots.

    cd apps/api && PHARMAOS_ENV=development python scripts/dev_rehearsal.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("PHARMAOS_ENV", "development")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "devtools"))

from dev_keys import trust_rehearsal_key  # noqa: E402 - dev-only module, outside the package
from pharmaos_api.licensing.vendor_key import VENDOR_LICENSE_PUBLIC_KEYS, vendor_key_ring  # noqa: E402


def main() -> int:
    ring = trust_rehearsal_key(vendor_key_ring())
    print(f"development trust set: {', '.join(sorted(ring.kids()))}")
    print("the production trust set is untouched:", VENDOR_LICENSE_PUBLIC_KEYS or "empty")
    return 0


if __name__ == "__main__":
    sys.exit(main())
