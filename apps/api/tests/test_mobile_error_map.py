"""The phone knows every error the mobile API can send it (plan §5.6, G14).

Two cheap guards over the client source:

* every `E-MOB-*` code in the server's append-only registry has an entry in
  `apps/mobile/src/errors.ts` — a new code cannot ship without a phone behaviour;
* every literal `t('...')` key in the app resolves in `apps/mobile/src/i18n.ts`,
  so a screen never renders a raw key at the pharmacist.
"""

import pathlib
import re

from pharmaos_api.errors import ErrorCode

MOBILE = pathlib.Path(__file__).resolve().parents[2] / "mobile"
ERRORS_TS = MOBILE / "src" / "errors.ts"
I18N_TS = MOBILE / "src" / "i18n.ts"


def _server_mob_codes() -> set[str]:
    """`ErrorCode` is a namespace of string constants, not an enum."""
    return {
        v
        for k, v in vars(ErrorCode).items()
        if not k.startswith("_") and isinstance(v, str) and v.startswith("E-MOB-")
    }


def _client_mob_codes() -> set[str]:
    source = ERRORS_TS.read_text(encoding="utf-8")
    return set(re.findall(r"'(E-MOB-\d{3})':\s*\{", source))


def test_every_server_mobile_code_has_a_client_plan() -> None:
    server = _server_mob_codes()
    client = _client_mob_codes()
    assert server, "no E-MOB codes in the server registry"
    assert server - client == set(), {"unhandled_on_phone": sorted(server - client)}
    assert client - server == set(), {"client_only_codes": sorted(client - server)}


def test_every_client_string_key_resolves() -> None:
    keys = set(re.findall(r"^\s*'([^']+)':", I18N_TS.read_text(encoding="utf-8"), re.M))
    sources = [*MOBILE.glob("app/*.tsx"), *MOBILE.glob("src/*.ts"), *MOBILE.glob("src/*.tsx")]
    used: set[str] = set()
    for path in sources:
        used |= set(re.findall(r"\bt\('([^']+)'\)", path.read_text(encoding="utf-8")))
    missing = sorted(k for k in used if k not in keys)
    assert missing == [], {"missing_strings": missing}
