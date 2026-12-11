"""Wave 1 §1 — the UI must not fetch anything from the internet.

"Offline-first" fails the first time a page pulls a font, an icon pack or a
script from a CDN: the pharmacy's screen renders half-broken exactly when the
line is down. The installer ships the whole frontend, so every asset has to be
local. This is a static guard over the shipped source trees; a deliberate
exception has to say so with an `offline-audit-allow` marker on the line.
"""

from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]

_SCANNED_TREES = (
    _REPO_ROOT / "apps" / "web" / "src",
    _REPO_ROOT / "packages" / "ui" / "src",
    _REPO_ROOT / "apps" / "web" / "public",
    _REPO_ROOT / "apps" / "desktop" / "resources",
)

_SUFFIXES = {".ts", ".tsx", ".js", ".mjs", ".css", ".html"}

_REMOTE_MARKERS = (
    "http://",
    "https://",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "unpkg.com",
    "cdn.jsdelivr.net",
    "cdnjs.cloudflare.com",
)

_ALLOW_MARKER = "offline-audit-allow"


def _files() -> list[Path]:
    found: list[Path] = []
    for tree in _SCANNED_TREES:
        if not tree.is_dir():
            continue
        found.extend(
            path for path in tree.rglob("*") if path.is_file() and path.suffix in _SUFFIXES
        )
    return found


def test_shipped_ui_sources_reference_no_remote_host() -> None:
    offenders: list[str] = []
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):  # pragma: no cover - binary-ish asset
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            if _ALLOW_MARKER in lowered:
                continue
            if any(marker in lowered for marker in _REMOTE_MARKERS):
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{number}: {line.strip()[:120]}")
    assert (
        not offenders
    ), "the shipped UI must not reference a remote host (offline-first, Wave 1 §1):\n" + "\n".join(
        offenders
    )


def test_next_config_pins_no_remote_image_host() -> None:
    config = (_REPO_ROOT / "apps" / "web" / "next.config.ts").read_text(encoding="utf-8")
    assert "remotePatterns" not in config
    assert "assetPrefix" not in config


def test_scanner_actually_sees_the_trees() -> None:
    """A guard that scans nothing would pass forever."""
    files = _files()
    assert len(files) > 50
    assert any(path.name == "page.tsx" for path in files)


@pytest.mark.parametrize("marker", ["https://cdn.example.com/x.js"])
def test_scanner_would_catch_a_remote_reference(tmp_path: Path, marker: str) -> None:
    probe = tmp_path / "probe.tsx"
    probe.write_text(f"const src = '{marker}';\n", encoding="utf-8")
    text = probe.read_text(encoding="utf-8").lower()
    assert any(candidate in text for candidate in _REMOTE_MARKERS)
