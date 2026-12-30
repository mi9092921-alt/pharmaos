#!/usr/bin/env python
"""Plan and package a licence-key rotation as a BRIDGE release.

A rotation is two releases. The bridge adds the new licence kid to the trust set and still signs with the
old one; it is packaged with the OLD update key, because the devices that need it are exactly the ones
that do not trust anything new. The release after the bridge may sign with the new kid.

This tool refuses the one-release version of that plan (see licensing/key_rotation.py for why a joint
rotation bricks a device) and produces the two artifacts the bridge release needs:

  * a rewritten `vendor_key.py` with both kids trusted and the signing kid unchanged, and
  * the bridge package's signed manifest, signed with the update key the previous release already accepts.

Usage:
  python scripts/rotate_licence_key.py \\
      --previous-ref origin/main \\
      --new-licence-kid 4e7a1b02 --new-licence-public-key C:\\keys\\next-licence.pub.pem \\
      --old-update-key-file C:\\keys\\pharmaos-update-key.pem --old-update-kid 3f9a1c2d \\
      --version 1.2.0 --build 20261221120000 --min-from-version 1.1.0 \\
      --schema-version 20261221120000 --package-dir dist --file PharmaOS-Setup-1.2.0.exe \\
      --out-vendor-key build/vendor_key.py --out-manifest dist/1.2.0.manifest.json

  # the release after the bridge: sign with the new kid, no --new-licence-kid
  python scripts/rotate_licence_key.py --previous-ref v1.2.0 --signing-licence-kid 4e7a1b02 ...

Every refusal names the two releases involved and what to do instead.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pharmaos_api.licensing import key_rotation
from pharmaos_api.licensing.update_manifest import build_manifest_body, sign_update_manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="plan a licence-key rotation as a bridge release")
    parser.add_argument("--previous-ref", required=True, help="the release already in the field")
    parser.add_argument(
        "--repo-root",
        default=None,
        help="the checkout whose history holds the previous release (default: this script's repo)",
    )
    parser.add_argument("--new-licence-kid", default=None, help="the kid being introduced")
    parser.add_argument(
        "--new-licence-public-key", default=None, help="PEM file of the kid being introduced"
    )
    parser.add_argument("--new-update-kid", default=None, help="the update kid being introduced, if any")
    parser.add_argument("--new-update-public-key", default=None, help="PEM file of that update kid")
    parser.add_argument(
        "--signing-licence-kid",
        default=None,
        help="the release after the bridge: sign with this kid, already trusted by --previous-ref",
    )
    parser.add_argument("--old-update-key-file", required=True, help="private half of the OLD update key")
    parser.add_argument("--old-update-kid", required=True, help="kid of the OLD update key")
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--channel", default="stable", choices=["stable", "beta"])
    parser.add_argument("--min-from-version", required=True)
    parser.add_argument("--schema-version", required=True)
    parser.add_argument("--package-dir", required=True)
    parser.add_argument("--file", action="append", required=True)
    parser.add_argument("--out-vendor-key", required=True, help="where to write the bridge vendor_key.py")
    parser.add_argument("--out-manifest", default=None)
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root) if args.repo_root else Path(__file__).resolve().parents[3]
    try:
        previous = key_rotation.read_release_keys(args.previous_ref, repo_root=repo_root)
        source = (repo_root / key_rotation.VENDOR_KEY_PATH).read_text(encoding="utf-8")
    except key_rotation.RotationError as exc:
        print(f"refusing to plan a rotation: {exc}", file=sys.stderr)
        return 3
    current = key_rotation.parse_release_keys(source, ref="this tree", version=args.version)

    if args.old_update_kid not in previous.update_kids:
        print(
            f"refusing to sign the bridge: update kid {args.old_update_kid} is not one that "
            f"{previous.ref} (PharmaOS {previous.version or 'unversioned'}) accepts "
            f"({', '.join(sorted(previous.update_kids)) or 'none'}). The bridge is only a route forward if "
            "the device in the field can verify it, so it has to be signed with a key that release already "
            "trusts.",
            file=sys.stderr,
        )
        return 3

    if args.signing_licence_kid:
        # The release AFTER the bridge: it may sign with the new kid because the bridge taught it.
        current = key_rotation.ReleaseKeys(
            ref="this tree",
            version=args.version,
            licence_kids=previous.licence_kids,
            signing_licence_kid=args.signing_licence_kid,
            update_kids=previous.update_kids,
            update_pem_baked=previous.update_pem_baked,
        )
        refusal = key_rotation.rotation_refusal(
            previous, current, signing_update_kid=args.old_update_kid
        )
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return 3
        print(f"accepted: {previous.ref} already trusts {args.signing_licence_kid}, so this release signs with it.")
        return 0

    if not args.new_licence_kid or not args.new_licence_public_key:
        print("refusing to plan a rotation: --new-licence-kid and --new-licence-public-key are required", file=sys.stderr)
        return 2

    # The joint case is refused HERE, before any artifact exists.
    joint = key_rotation.rotation_refusal(
        previous, current, signing_update_kid=args.new_update_kid or args.old_update_kid
    )
    if args.new_update_kid is not None and joint is not None and "AND the update signing key" in joint:
        print(joint, file=sys.stderr)
        return 3
    licence_refusal = key_rotation.rotation_refusal(
        previous, current, signing_update_kid=None
    )
    if licence_refusal is not None and not args.signing_licence_kid:
        # Expected: the tree already names the new kid as its signing kid. The bridge is what fixes that,
        # so the plan is only refused when the tree's signing kid is NOT the one being introduced.
        if current.signing_licence_kid != args.new_licence_kid:
            print(licence_refusal, file=sys.stderr)
            return 3

    try:
        plan = key_rotation.bridge_plan(
            previous, new_licence_kid=args.new_licence_kid, new_update_kid=args.new_update_kid
        )
    except key_rotation.RotationError as exc:
        print(f"refusing to plan a rotation: {exc}", file=sys.stderr)
        return 3

    new_pem = Path(args.new_licence_public_key).read_text(encoding="utf-8")
    update_pem = (
        Path(args.new_update_public_key).read_text(encoding="utf-8")
        if args.new_update_public_key
        else None
    )
    bridged = key_rotation.bake_vendor_key(
        source,
        licence_keys={
            previous.signing_licence_kid: _pem_from_source(source, previous.signing_licence_kid),
            plan.new_licence_kid: new_pem,
        },
        vendor_kid=plan.signing_licence_kid,
        update_public_pem=update_pem,
        update_kids=plan.update_kids,
    )
    out_vendor_key = Path(args.out_vendor_key)
    out_vendor_key.parent.mkdir(parents=True, exist_ok=True)
    out_vendor_key.write_text(bridged, encoding="utf-8")

    key = serialization.load_pem_private_key(Path(args.old_update_key_file).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        print("the update key must be Ed25519", file=sys.stderr)
        return 2
    body = build_manifest_body(
        version=args.version,
        build=args.build,
        channel=args.channel,
        kid=plan.signing_update_kid,
        min_from_version=args.min_from_version,
        schema_version=args.schema_version,
        package_dir=Path(args.package_dir),
        files=list(args.file),
    )
    signed = sign_update_manifest(body, private_key=key, kid=plan.signing_update_kid)
    out_manifest = (
        Path(args.out_manifest)
        if args.out_manifest
        else Path(args.package_dir) / f"{args.version}.manifest.json"
    )
    out_manifest.parent.mkdir(parents=True, exist_ok=True)
    out_manifest.write_text(json.dumps(json.loads(signed), indent=2, ensure_ascii=False), encoding="utf-8")

    print(plan.note)
    print(f"wrote {out_vendor_key} (bridge trust set, signing kid {plan.signing_licence_kid})")
    print(
        f"wrote {out_manifest} signed with update kid {plan.signing_update_kid} - the key "
        f"{previous.ref} already accepts"
    )
    return 0


def _pem_from_source(source: str, kid: str) -> str:
    """The PEM already baked for ``kid`` in this tree, or an error naming the gap."""
    start = source.find(f'"{kid}"')
    if start < 0:
        raise key_rotation.RotationError(
            f"this tree has no public key for {kid}; the bridge has to keep the retiring key in its trust "
            "set, so bake it before planning the rotation"
        )
    quote = source.find('"""', start)
    if quote < 0:
        raise key_rotation.RotationError(
            f"the entry for {kid} in vendor_key.py is not a triple-quoted PEM; the bridge cannot copy it"
        )
    end = source.find('"""', quote + 3)
    return source[quote + 3 : end]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
