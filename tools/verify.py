"""Run the same isolated release checks on Windows and Linux."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main():
    python = sys.executable
    npm = "npm.cmd" if os.name == "nt" else "npm"
    packages = ["jobbot", "tools", "tests"]
    checks = [
        [python, "-m", "tools.privacy"],
        [python, "-m", "tools.privacy", "--revision", "HEAD"],
        [python, "-m", "pip", "check"],
        [python, "-m", "ruff", "check", *packages],
        [python, "-m", "ruff", "format", "--check", *packages],
        [npm, "run", "check"],
        [npm, "run", "build"],
        [python, "-m", "pytest", "-q", "--tb=short", "-W", "error", "-p", "no:cacheprovider"],
    ]
    with TemporaryDirectory(prefix="job-bot-verify-") as root:
        env = dict(
            os.environ,
            JOB_BOT_HOME=str(Path(root) / "store"),
            PYTEST_DEBUG_TEMPROOT=root,
            PYTHONUTF8="1",
        )
        for command in checks:
            print("Running", Path(command[0]).name, *command[1:], flush=True)
            result = subprocess.run(command, cwd=ROOT, env=env)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
