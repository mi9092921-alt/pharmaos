"""Every mobile route the client can call is reachable from a screen (plan §6.2).

The server contract test proves the client calls all eleven routes; this one
proves a pharmacist can actually get to each of them. An unused client method is
a screen nobody wired, and a screen missing from the stack is a screen nobody can
open — both compile and both look finished.
"""

import pathlib
import re

MOBILE = pathlib.Path(__file__).resolve().parents[2] / "mobile"
CLIENT = MOBILE / "src" / "api" / "client.ts"
LAYOUT = MOBILE / "app" / "_layout.tsx"


def _client_methods() -> set[str]:
    source = CLIENT.read_text(encoding="utf-8")
    body = source[source.index("export const api = {") :]
    return set(re.findall(r"^\s{2}(\w+):", body, re.M))


def _screens_source() -> str:
    parts = [p.read_text(encoding="utf-8") for p in MOBILE.glob("app/*.tsx")]
    parts += [p.read_text(encoding="utf-8") for p in MOBILE.glob("src/**/*.ts*")]
    return "\n".join(p for p in parts if "api/client" not in p)


def test_every_client_call_is_used_by_a_screen_or_hook() -> None:
    methods = _client_methods()
    assert methods, "no client methods parsed"
    source = _screens_source()
    unused = sorted(m for m in methods if f"api.{m}(" not in source)
    assert unused == [], {"client_calls_with_no_screen": unused}


def test_every_query_hook_is_used_by_a_screen() -> None:
    """A hook nobody calls is a route nobody reaches, one layer up."""
    queries = (MOBILE / "src" / "api" / "queries.ts").read_text(encoding="utf-8")
    hooks = set(re.findall(r"export const (use\w+) =", queries))
    assert hooks, "no hooks parsed"
    screens = "\n".join(p.read_text(encoding="utf-8") for p in MOBILE.glob("app/*.tsx"))
    unused = sorted(h for h in hooks if f"{h}(" not in screens)
    assert unused == [], {"hooks_with_no_screen": unused}


def test_every_screen_is_registered_in_the_stack() -> None:
    layout = LAYOUT.read_text(encoding="utf-8")
    registered = set(re.findall(r'<Stack\.Screen\s+name="([^"]+)"', layout))
    screens = {p.stem for p in MOBILE.glob("app/*.tsx") if not p.stem.startswith("_")}
    missing = sorted(screens - registered)
    assert missing == [], {"screens_not_in_stack": missing}
