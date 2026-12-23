"""Select an isolated test browser on developer machines and CI runners."""

import os
import shutil
import subprocess
import sys


def options():
    if sys.platform == "win32":
        return {"channel": "chrome"}
    if sys.platform == "linux" and os.getenv("JOB_BOT_BUNDLED_CHROMIUM") != "1":
        for name in ("chromium", "chromium-browser", "google-chrome"):
            if path := shutil.which(name):
                return {"executable_path": path}
    return {}


if __name__ == "__main__":
    if path := options().get("executable_path"):
        subprocess.run([path, "--version"], check=True)
    else:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
