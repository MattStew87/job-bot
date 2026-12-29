import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .db import Problem, dump, private_path, require

NAMES = {"gmail-read", "gmail-send", "gmail-labels", "openai"}


def _path(root: Path, name: str) -> Path:
    require(name in NAMES, "Unknown connection.")
    return private_path(root / f"{name}.dpapi")


def put(root: Path, name: str, value: dict):
    path = _path(root, name)
    require(os.name == "nt", "Live credentials require Windows user protection.")
    import win32crypt

    data = win32crypt.CryptProtectData(dump(value).encode(), name, None, None, None, 1)
    with NamedTemporaryFile(dir=root, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    Path(tmp.name).replace(path)


def get(root: Path, name: str):
    path = _path(root, name)
    if not path.exists():
        return None
    require(os.name == "nt", "Reconnect on Windows.")
    import pywintypes
    import win32crypt

    try:
        description, data = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
        require(description == name, "Credential belongs to another connection.")
        return json.loads(data)
    except pywintypes.error:
        raise Problem("This Windows user must reconnect the account.") from None
