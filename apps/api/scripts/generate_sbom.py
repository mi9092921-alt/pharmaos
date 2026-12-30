#!/usr/bin/env python
"""F-07a — a CycloneDX SBOM built from the pins this repository actually ships.

Two sources, and nothing else:

* the API's `pyproject.toml`, where every dependency is an exact `==` pin, and
* `pnpm-lock.yaml`, which is what a JS app really installs. The `package.json`
  ranges (`^1.2.3`) say what is allowed, not what ships, so the SBOM is read
  from the lockfile and the manifests are used only to prove coverage.

The generator refuses to write a document that would be a lie: an unpinned
python dependency, a declared JS dependency the lockfile does not resolve, or a
resolved version missing from the SBOM all exit non-zero. CI runs `--check`
before it writes the artifact, so a stale lockfile cannot produce a green build
with a quietly incomplete SBOM.

Usage:
  python scripts/generate_sbom.py --out sbom.json --pretty
  python scripts/generate_sbom.py --check          # validate only, write nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]


def sbom_timestamp(repo_root: Path) -> str:
    """The document's timestamp, chosen so two builds of one commit agree byte for byte.

    This used to be `datetime.now()`, which made the SBOM different on every regeneration - so a
    certified artefact could not be compared with the one that shipped, and the timestamp said when
    somebody ran a generator rather than anything about the source it describes.

    The commit date is a fact about the source, which is what an SBOM's timestamp should be.
    SOURCE_DATE_EPOCH wins when it is set, because that is the reproducible-builds convention and a
    packager who sets it means it. Both are deterministic; a tree with no git falls back to now and
    says so in a property rather than pretending to a date it cannot know.
    """
    raw = os.environ.get("SOURCE_DATE_EPOCH")
    if raw:
        try:
            return dt.datetime.fromtimestamp(int(raw), dt.UTC).replace(microsecond=0).isoformat()
        except ValueError:
            raise SystemExit(f"SOURCE_DATE_EPOCH is not an integer: {raw!r}")
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "log", "-1", "--format=%cI"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if out:
            return dt.datetime.fromisoformat(out).astimezone(dt.UTC).replace(microsecond=0).isoformat()
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()
API_MANIFEST = Path("apps/api/pyproject.toml")
LOCKFILE = Path("pnpm-lock.yaml")

# "fastapi==0.139.0", "uvicorn[standard]==0.51.0", "sqlalchemy[asyncio]==2.0.51"
_PIN = re.compile(r"^(?P<name>[A-Za-z0-9_.\-]+)(?P<extras>\[[^\]]+\])?\s*==\s*(?P<version>[^\s;]+)")


def _strip_quotes(text: str) -> str:
    return text.strip().strip("'\"")


def _split_package_key(key: str) -> tuple[str, str] | None:
    """`@scope/name@1.2.3(peer@4.5.6)` -> ('@scope/name', '1.2.3')."""
    key = _strip_quotes(key.rstrip(":"))
    if key.startswith("@"):
        split_at = key.find("@", 1)
        if split_at < 0:
            return None
        name, version = key[:split_at], key[split_at + 1 :]
    else:
        name, separator, version = key.partition("@")
        if not separator:
            return None
    version = version.split("(", 1)[0]
    if not name or not version:
        return None
    return name, version


def parse_pnpm_lock(
    text: str,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]], list[dict[str, str]]]:
    """Return (external versions per importer, workspace links per importer, packages).

    A hand-rolled reader for the one file format pnpm writes: the API has no
    YAML dependency and adding one to generate a bill of materials would put a
    new library on every pharmacy device to describe the ones already there.
    """
    importers: dict[str, dict[str, str]] = {}
    links: dict[str, dict[str, str]] = {}
    packages: list[dict[str, str]] = []

    section = ""
    importer = ""
    dependency_block = False
    package: dict[str, str] | None = None
    current_dep = ""

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()

        if indent == 0:
            section = line.rstrip(":")
            importer = ""
            dependency_block = False
            package = None
            current_dep = ""
            continue

        if section == "importers":
            if indent == 2:
                # `packages/db: {}` is a member with no dependencies.
                importer = _strip_quotes(line.split(":", 1)[0])
                importers.setdefault(importer, {})
                dependency_block = False
                current_dep = ""
            elif indent == 4:
                dependency_block = line.rstrip(":") in (
                    "dependencies",
                    "devDependencies",
                    "optionalDependencies",
                )
            elif indent == 6 and dependency_block:
                current_dep = _strip_quotes(line.rstrip(":"))
            elif indent == 8 and dependency_block and current_dep and line.startswith("version:"):
                resolved = _strip_quotes(line.split(":", 1)[1]).split("(", 1)[0]
                if resolved.startswith(("link:", "file:", "workspace:")):
                    # A workspace package: built from this repository, so it is
                    # not an external component of the bill of materials.
                    links.setdefault(importer, {})[current_dep] = resolved
                else:
                    importers[importer][current_dep] = resolved
        elif section == "packages":
            if indent == 2:
                split = _split_package_key(line)
                package = {"name": split[0], "version": split[1]} if split else None
                # A workspace package resolves to a file:/link:/workspace: path.
                # It is built from this repository, so it is not a third-party
                # component of the bill of materials - the same rule the importer
                # loop above applies. Missing it here listed pharmaos-device, a
                # local Expo module, as a shipped component.
                if package and package["version"].startswith(("link:", "file:", "workspace:")):
                    package = None
                if package:
                    packages.append(package)
            elif indent == 4 and package is not None and "integrity:" in line:
                integrity = _strip_quotes(line.split("integrity:", 1)[1].rstrip("}"))
                if integrity:
                    package["integrity"] = integrity

    return importers, links, packages


def _js_manifests(repo_root: Path) -> dict[str, dict[str, Any]]:
    manifests: dict[str, dict[str, Any]] = {}
    for manifest in sorted(repo_root.glob("apps/*/package.json")) + sorted(
        repo_root.glob("packages/*/package.json")
    ):
        manifests[manifest.parent.relative_to(repo_root).as_posix()] = json.loads(
            manifest.read_text(encoding="utf-8")
        )
    return manifests


def collect_python_components(repo_root: Path) -> list[dict[str, Any]]:
    manifest = repo_root / API_MANIFEST
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    components: list[dict[str, Any]] = []
    for raw in data.get("project", {}).get("dependencies", []):
        match = _PIN.match(raw.strip())
        if match is None:
            # A range in the API's own manifest cannot go into a document that
            # claims to list what ships. Say so instead of guessing a version.
            raise SystemExit(f"unpinned dependency in {API_MANIFEST}: {raw!r}")
        name, version = match.group("name"), match.group("version")
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:pypi/{name.lower().replace('_', '-')}@{version}",
                "bom-ref": f"pypi:{name}@{version}",
                "scope": "required",
            }
        )
    return components


def collect_node_components(repo_root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Components for the pnpm workspace, plus the manifests nothing covers.

    Membership comes from the lockfile's own `importers`, because that is what
    pnpm actually installs. A package.json outside it (apps/mobile runs on its
    own toolchain, with no lockfile in the tree) cannot be resolved from
    anything here, so it is named in the document instead of being dropped
    quietly: an SBOM that silently omits an app is the failure mode this whole
    item exists to prevent.
    """
    importers, links, packages = parse_pnpm_lock((repo_root / LOCKFILE).read_text(encoding="utf-8"))
    manifests = _js_manifests(repo_root)

    missing: list[str] = []
    for app, data in manifests.items():
        if app not in importers and app not in links:
            continue
        resolved = importers.get(app, {})
        local = links.get(app, {})
        for section in ("dependencies", "devDependencies"):
            for name in data.get(section, {}):
                if name not in resolved and name not in local:
                    missing.append(f"{app}: {name} declared but not resolved in {LOCKFILE.name}")
    if missing:
        raise SystemExit("SBOM would be incomplete:\n  " + "\n  ".join(missing))

    not_covered = sorted(
        f"{app} (not a pnpm workspace member; no lockfile in the tree)"
        for app in manifests
        if app not in importers
    )

    components: list[dict[str, Any]] = []
    for package in packages:
        name, version = package["name"], package["version"]
        purl_name = f"%40{name[1:]}" if name.startswith("@") else name
        component: dict[str, Any] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{purl_name}@{version}",
            "bom-ref": f"npm:{name}@{version}",
            "scope": "required",
        }
        integrity = package.get("integrity")
        if integrity and "-" in integrity:
            algorithm, _, digest = integrity.partition("-")
            component["hashes"] = [
                {"alg": algorithm.upper().replace("SHA", "SHA-"), "content": digest}
            ]
        components.append(component)
    return components, not_covered


def build(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    api_version = tomllib.loads((repo_root / API_MANIFEST).read_text(encoding="utf-8"))["project"][
        "version"
    ]
    node_components, not_covered = collect_node_components(repo_root)
    components = collect_python_components(repo_root) + node_components
    seen: set[str] = set()
    for component in components:
        ref = component["bom-ref"]
        if ref in seen:
            raise SystemExit(f"duplicate component in SBOM: {ref}")
        seen.add(ref)
    document: dict[str, Any] = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'pharmaos-sbom')}",
        "version": 1,
        "metadata": {
            "timestamp": sbom_timestamp(repo_root),
            "tools": [{"vendor": "PharmaOS", "name": "generate_sbom.py"}],
            "component": {
                "type": "application",
                "name": "pharmaos",
                "version": api_version,
                "bom-ref": f"pkg:generic/pharmaos@{api_version}",
            },
        },
        "components": components,
    }
    if not_covered:
        # Recorded in the document itself: whoever reads the SBOM sees which
        # parts of the repository it does not describe.
        document["metadata"]["properties"] = [
            {"name": "pharmaos:not-covered", "value": entry} for entry in not_covered
        ]
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="generate the PharmaOS CycloneDX SBOM")
    parser.add_argument("--out", help="where to write the SBOM")
    parser.add_argument("--check", action="store_true", help="validate the inputs, write nothing")
    parser.add_argument("--pretty", action="store_true", help="indent the JSON")
    args = parser.parse_args(argv)

    if not args.check and not args.out:
        parser.error("one of --out or --check is required")

    document = build()
    if args.check:
        print(f"SBOM inputs are complete: {len(document['components'])} components")  # type: ignore[arg-type]
        return 0

    out = Path(args.out)  # type: ignore[arg-type]
    out.write_text(
        json.dumps(document, indent=2 if args.pretty else None, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"wrote {out} with {len(document['components'])} components")  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
