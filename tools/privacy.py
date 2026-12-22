"""Inspect staged or committed Git objects without printing the matched data."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_PATH = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.audit|\.worktrees|(?:node_modules|private|runtime|data|exports|backups|"
    r"credentials|secrets|profiles?|resumes?|documents|evidence|screenshots|browser-data|contacts|mail)"
    r"(?:/|\.json|$)|[^/]*(?:credentials|client_secret|oauth_token|cookies)[^/]*\.json)|"
    r"\.(?:db|db-.+|sqlite\d*(?:-.+)?|dump|bak|pem|pfx|p12|key|dpapi|pdf|docx?|eml|msg|mbox|"
    r"log|zip|7z|csv|tsv|jsonl|jpe?g|png|webp|webm|mp4)$",
    re.I,
)
RULES = {
    "API token": r"\b(?:sk-[a-zA-Z0-9_-]{20,}|gh[pousr]_[a-zA-Z0-9]{20,}|github_pat_\w{20,}|"
    r"AIza[\w-]{30,}|AKIA[A-Z0-9]{16}|ya29\.[\w.-]{15,}|xox[baprs]-[\w-]{10,})",
    "private key": r"-----BEGIN (?:\w+ )?PRIVATE KEY-----",
    "credential": r"""(?i)\b(?:api[_-]?key|password|access[_-]?token|refresh[_-]?token|client_secret|"""
    r"""authorization|secret)["']?\s*[:=]\s*["']?[\w./+=-]{8,}["']?\s*(?:[,}]|$)|"""
    r"""\bbearer\s+[\w./+=-]{15,}|https?://[^/\s]+:[^/\s]+@""",
    "local path": r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/(?:home|Users)/)(?!Public\b)[a-z0-9._-]+[\\/]",
    "phone number": r"(?<![\w.])(?:\+?1[ .-])?(?:\([2-9]\d{2}\)\s*|[2-9]\d{2}[ .-])\d{3}[ .-]\d{4}\b",
    "personal email": r"(?i)[\w.+-]+@(?!(?:[\w.-]+\.)?(?:example\.(?:com|net|org)|example|test|invalid|"
    r"localhost|users\.noreply\.github\.com)\b)[\w.-]+\.[a-z]{2,}\b",
}
PATTERNS = [(label, re.compile(expr)) for label, expr in RULES.items()]


def findings(path: str, data: bytes):
    if path != ".env.example" and PRIVATE_PATH.search(path):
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
    for path, oid in files:
        end = payload.index(b"\n", offset)
        actual, kind, count = payload[offset:end].split()
        if actual != oid or kind != b"blob":
            raise ValueError("Unexpected object in Git tree")
        data = payload[end + 1 : end + 1 + int(count)]
        errors.extend(f"{path}: {issue}" for issue in findings(path, data))
        offset = end + 2 + int(count)
    print(f"Checked {len(files)} files in {revision or 'the Git index'}. {len(errors)} findings.")
    for error in errors:
        print(error)
    return bool(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", choices=["HEAD"])
    sys.exit(scan(parser.parse_args().revision))
