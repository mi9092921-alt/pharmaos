"""F-012: a calendar date is the pharmacy's day, never the host clock's."""

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_NAIVE = re.compile(r"\bdate\.today\(\)|\.now\((?:dt\.)?UTC\)\.date\(\)")


def test_no_host_or_utc_today() -> None:
    offenders = [
        f"{path.relative_to(_ROOT)}:{number}"
        for folder in ("src", "tests")
        for path in sorted((_ROOT / folder).rglob("*.py"))
        if path.name not in {"timeutil.py", Path(__file__).name}
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _NAIVE.search(line)
    ]
    assert not offenders, "use pharmacy_today() instead: " + ", ".join(offenders)
