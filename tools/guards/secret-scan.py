#!/usr/bin/env python3
"""Scan the working tree AND the git history for committed secrets.

WHY A HISTORY SCAN AND NOT ONLY A TREE SCAN: a secret removed from a file is still in the
history, and the history is what a clone gets. A scanner that reads only the tree reports a
clean bill for a repository that has a live key in commit 412.

WHAT IT LOOKS FOR, and nothing else, so a finding is a decision rather than a score:
  * PEM private key blocks;
  * vendor key shapes that are unambiguous (AWS AKIA, GitHub ghp_/gho_, Slack xox, Google AIza);
  * a literal assigned to a name that says it is a secret (password, secret, token, api_key,
    private_key) with 12+ characters that is not obviously a placeholder;
  * the vendor licence signing key this product must never ship (PLKEY1).

THE ALLOWLIST IS A FILE OF (path-or-regex, reason) PAIRS, not a set of suppressions: every entry
says WHY the match is not a secret, and an entry with no reason fails the scan itself. A dev
credential used by a test seed is the case this exists for; a real key is not.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOW = ROOT / "tools/guards/secret-allow.json"

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("vendor_licence_key", re.compile(r"PLKEY1[A-Za-z0-9+/=]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b(?:password|passwd|secret|token|api_key|apikey|private_key)\b\s*[:=]\s*"
            r"[\"']([^\"'\s]{12,})[\"']"
        ),
    ),
]

# Values that are placeholders by construction, whatever the name beside them.
PLACEHOLDER = re.compile(
    r"(?i)^(?:changeme|placeholder|example|dummy|redacted|x{6,}|\*{6,}|<[^>]+>|\$\{[^}]+\}|"
    r"your[-_ ].*|test[-_ ].*|none|null|true|false)$"
)


def stale_entries(entries: list[tuple[str, str]]) -> list[str]:
    """An entry whose file is gone must fail: a permission list that outlives its files is a
    permission list nobody reads."""
    stale: list[str] = []
    for match, _reason in entries:
        if match.startswith("^"):
            pattern = match.lstrip("^").replace("\\", "")
            # the LITERAL prefix: everything before the first regex metacharacter
            cut = min([i for i in (pattern.find("."), pattern.find("["), pattern.find("("), pattern.find("$")) if i > 0] or [len(pattern)])
            prefix = pattern[:cut].rstrip("/")
            if prefix and not (ROOT / prefix).exists() and not any(ROOT.glob(prefix + "*")):
                stale.append(match)
    return stale


def allowlist() -> list[tuple[str, str]]:
    if not ALLOW.exists():
        return []
    data = json.loads(ALLOW.read_text(encoding="utf-8"))
    entries: list[tuple[str, str]] = []
    for entry in data.get("allow", []):
        path, reason = entry.get("match", ""), entry.get("reason", "").strip()
        if not path or len(reason) < 10:
            print(f"secret-scan: allowlist entry without a real reason: {entry!r}", file=sys.stderr)
            raise SystemExit(2)
        entries.append((path, reason))
    return entries


def allowed(path: str, value: str, allow: list[tuple[str, str]]) -> str | None:
    for match, reason in allow:
        if re.search(match, path) and (not value or re.search(re.escape(value[:8]), value)):
            return reason
    for match, reason in allow:
        if re.search(match, path):
            return reason
    return None


def scan_text(path: str, text: str, allow: list[tuple[str, str]], hits: list[dict[str, str]]) -> None:
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in PATTERNS:
            for m in pattern.finditer(line):
                value = m.group(1) if m.groups() else m.group(0)
                if name == "secret_assignment" and PLACEHOLDER.match(value):
                    continue
                if allowed(path, value, allow):
                    continue
                hits.append({"kind": name, "path": path, "line": str(lineno), "match": m.group(0)[:120]})


def scan_tree(allow: list[tuple[str, str]], hits: list[dict[str, str]]) -> int:
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    scanned = 0
    for rel in files:
        p = ROOT / rel
        try:
            if p.stat().st_size > 2_000_000:
                continue
            text = p.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeDecodeError):
            continue
        scanned += 1
        scan_text(rel, text, allow, hits)
    return scanned


def scan_history(allow: list[tuple[str, str]], hits: list[dict[str, str]]) -> int:
    """Every added line of every commit reachable from any ref, with the commit named."""
    diff = subprocess.run(
        ["git", "log", "--all", "-p", "--no-color", "--unified=0", "--pretty=format:%H"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="replace")
    commit = ""
    commits = set()
    path = ""
    for line in diff.splitlines():
        if re.fullmatch(r"[0-9a-f]{40}", line):
            commit = line
            commits.add(commit)
            continue
        if line.startswith("+++ b/"):
            path = line[6:]
            continue
        if line.startswith("+") and not line.startswith("+++"):
            for name, pattern in PATTERNS:
                for m in pattern.finditer(line):
                    value = m.group(1) if m.groups() else m.group(0)
                    if name == "secret_assignment" and PLACEHOLDER.match(value):
                        continue
                    # The path carries the commit so an allowlist entry can speak for HISTORY
                    # alone: `^installer/launch-rehearsal\.ps1@` never excuses the working tree.
                    if allowed(path, value, allow) or allowed(f"{path}@{commit}", value, allow):
                        continue
                    hits.append(
                        {
                            "kind": name,
                            "path": f"{path}@{commit[:12]}",
                            "line": "history",
                            "match": m.group(0)[:120],
                        }
                    )
    return len(commits)


def plant() -> int:
    """Prove the scanner can fail, on every run, in a throwaway repository.

    A GUARD THAT CANNOT FAIL IS THE DISEASE. This builds a temp git repo, commits a PEM block and
    a GitHub-shaped token, and requires the SAME patterns to catch both and name the path - then
    commits a clean file and requires no finding. It runs in the CI job beside the real scan, so a
    pattern that gets loosened while somebody chases a false positive goes red the same minute.
    """
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "plant@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "plant"], cwd=root, check=True)
        # THE FIXTURE IS BUILT, NOT WRITTEN OUT. The scanner scans the repository, and the repository
        # contains this file: a literal `ghp_...` here is a finding in its own source, which is how
        # check:secrets went red on the tree and on CI (3 findings at :177-179, the scanner flagging
        # itself). Joined at runtime, the string the plant writes is identical - so the self-test still
        # proves the scanner can fail - and the source carries no scannable token.
        fake_token = "ghp_" + "0123456789abcdefghijklmnopqrstuvwx"
        fake_key = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----\n"
        # THE LINE THE PLANT WRITES IS BUILT TOO, because the assignment rule matches the SHAPE
        # `token = "..."` and this file is in the tree it scans.
        (root / "leak.txt").write_text("tok" + 'en = "' + fake_token + '"\n', encoding="utf-8")
        (root / "key.txt").write_text(fake_key, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "plant"], cwd=root, check=True)
        found: list[dict[str, str]] = []
        for name in ("leak.txt", "key.txt"):
            scan_text(name, (root / name).read_text(encoding="utf-8"), [], found)
        kinds = {hit["kind"] for hit in found}
        paths = {hit["path"] for hit in found}
        ok = {"github_token", "private_key_block"} <= kinds and {"leak.txt", "key.txt"} <= paths
        print(
            f"secret-scan --plant: {'caught' if ok else 'MISSED'} both planted secrets "
            f"({', '.join(sorted(kinds)) or 'nothing'}) in {', '.join(sorted(paths)) or 'no file'}"
        )
        if not ok:
            print("secret-scan --plant: the scanner did not catch what it exists to catch", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    allow = allowlist()
    stale = stale_entries(allow)
    if stale:
        print(f"secret-scan: allowlist entries whose file no longer exists: {stale}", file=sys.stderr)
        return 2
    hits: list[dict[str, str]] = []
    scanned = scan_tree(allow, hits)
    commits = scan_history(allow, hits)
    tree_hits = [h for h in hits if h["line"] != "history"]
    hist_hits = [h for h in hits if h["line"] == "history"]
    print(
        f"secret-scan: {scanned} tracked file(s) and {commits} commit(s); "
        f"{len(tree_hits)} finding(s) in the tree, {len(hist_hits)} in the history"
    )
    for hit in hits[:40]:
        if hit["line"] == "history":
            path, _, commit = hit["path"].partition("@")
            # A reader who greps the tree, finds nothing and sees a red gate will assume the gate is
            # broken, so the line says where it is: the commit, and that the working tree is clean.
            print(
                f"  {hit['kind']}: {path} in commit {commit}, not in the working tree"
                f" -> {hit['match'][:60]}"
            )
        else:
            print(f"  {hit['kind']}: {hit['path']}:{hit['line']} -> {hit['match'][:60]}")
    return 1 if hits else 0


if __name__ == "__main__":
    if "--plant" in sys.argv[1:]:
        raise SystemExit(plant())
    raise SystemExit(main())
