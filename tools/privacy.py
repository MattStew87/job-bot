"""Inspect staged or committed Git objects without printing the matched data."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_PATH = re.compile(
    r"(^|/)(?:\.(?:audit|worktrees|aws|azure|ssh|codex)|node_modules|private|runtime|data|exports|"
    r"backups|credentials|secrets|profiles?|resumes?|documents|evidence|screenshots|browser-data|"
    r"contacts|mail|inbox-data|user-data)(?:/|\.json\b|$)|"
    r"(^|/)(?:(?:config|answers)\.json|id_(?:rsa|dsa|ecdsa|ed25519))(?=\.|/|$)|"
    r"(^|/)[^/]*(?:client[_-]?secret|cookie|(?:credentials?|token|session)[^/]*\.json)|"
    r"\.(?:env|local|db|db-[^/]+|sqlite\d*(?:-[^/]+)?|dump|bak|pem|pfx|p12|key|kdbx|dpapi|pdf|"
    r"doc[xm]?|xls[xmb]?|rtf|eml|msg|mbox|log|zip|7z|tar|gz|csv|tsv|jsonl|jpe?g|png|webp|webm|mp4)"
    r"(?=\.|/|$)",
    re.I,
)
RULES = {
    "API token": r"\b(?:sk-[a-zA-Z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{20,}|github_pat_\w{20,}|"
    r"AIza[\w-]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16}|ya29\.[\w.-]{15,}|GOCSPX-[\w-]{20,}|"
    r"1//[\w-]{20,}|xox[baprs]-[\w-]{10,}|glpat-[\w-]{20,}|eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{12,})",
    "private key": r"-----BEGIN (?:\w+ )?PRIVATE KEY-----",
    "credential": r"(?i)\b(?:[a-z\d]+[_-]){0,8}(?:api[_-]?key|password|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|secret[_-]access[_-]key|(?:github|session)[_-]token|authorization|secret)"
    r"""["']?\s*[:=]\s*(?:["'][^"']{8,}["']|[\w./+=!@#$%^&*~-]{8,}\s*(?:[,};#]|$))|"""
    r"\b(?:bearer|basic)\s+[\w./+=-]{15,}|\b[a-z][\w+.-]{0,31}://[^/\s:@]+:[^/\s@]+@",
    "local path": r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/(?:home|Users)/)(?!Public\b)[a-z0-9._-]+[\\/]",
    "phone number": r"(?<![\w.])(?:\+[1-9]\d{9,14}|(?:\+?1[ .-]?)?"
    r"(?:\([2-9]\d{2}\)\s*|[2-9]\d{2}[ .-])\d{3}[ .-]\d{4})\b|"
    r"""(?i:^\s*|["']|\b(?:phone|tel|mobile)["']?\s*[:=]\s*)1?[2-9]\d{2}[2-9]\d{6}\b""",
    "personal email": r"(?i)(?<![\w.+-])[\w.+-]+@(?!(?:[\w.-]+\.)?(?:example\.(?:com|net|org)|"
    r"example|test|invalid|localhost|users\.noreply\.github\.com)(?![\w-]|\.[\w-]))[\w.-]+\.[a-z]{2,}\b",
}
PATTERNS = [(label, re.compile(expr)) for label, expr in RULES.items()]


def findings(path: str, data: bytes):
    normalized = "/".join(part.rstrip(" .") for part in path.replace("\\", "/").split("/"))
    if path != ".env.example" and (
        PRIVATE_PATH.search(normalized) or any(rule.search(path) for _, rule in PATTERNS)
    ):
        yield "private path"
    if len(data) > 2_000_000 or b"\0" in data:
        yield "binary or oversized file"
        return
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeError:
        yield "non-UTF8 data"
        return
    for number, line in enumerate(lines, 1):
        for label, rule in PATTERNS:
            if rule.search(line):
                yield f"{number}: {label}"


def git(*args: str, data=None) -> bytes:
    return subprocess.run(
        ["git", "-c", f"safe.directory={ROOT.as_posix()}", *args],
        cwd=ROOT,
        input=data,
        capture_output=True,
        check=True,
    ).stdout


def scan(revision: str | None):
    index = git("ls-tree", "-r", "-z", revision) if revision else git("ls-files", "--stage", "-z")
    files = []
    for entry in index.split(b"\0"):
        if not entry:
            continue
        attr, name = entry.split(b"\t", 1)
        mode, second, third = attr.split()
        if mode not in {b"100644", b"100755"} or (revision is None and third != b"0"):
            raise ValueError("Refusing a link, submodule or unresolved index entry")
        files.append((name.decode(), third if revision else second))
    if not files:
        raise ValueError("Empty Git tree")
    payload = git("cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid in files))
    errors = []
    offset = 0
    for position, (path, oid) in enumerate(files, 1):
        end = payload.index(b"\n", offset)
        actual, kind, count = payload[offset:end].split()
        if actual != oid or kind != b"blob":
            raise ValueError("Unexpected object in Git tree")
        data = payload[end + 1 : end + 1 + int(count)]
        issues = list(findings(path, data))
        location = f"Git entry #{position}" if "private path" in issues else path
        errors.extend(f"{location}: {issue}" for issue in issues)
        offset = end + 2 + int(count)
    print(f"Checked {len(files)} files in {revision or 'the Git index'}. {len(errors)} findings.")
    for error in errors:
        print(error)
    return bool(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", choices=["HEAD"])
    sys.exit(scan(parser.parse_args().revision))
