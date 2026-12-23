"""Prepare an owner-imported Windows logon definition. Never register a task."""

import os
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from .db import ROOT, Problem, require


def export(store, port):
    require(os.name == "nt", "Export startup settings on the Windows computer.")
    import pywintypes
    import win32api
    import win32com.client
    import win32con
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        owner = win32security.ConvertSidToStringSid(sid)
    finally:
        token.Close()
    try:
        service = win32com.client.Dispatch("Schedule.Service")
        service.Connect()
        task = service.NewTask(0)
        task.RegistrationInfo.Description = "Run Job Bot for the signed-in Windows user."
        task.Principal.UserId = owner
        task.Principal.LogonType = 3
        task.Principal.RunLevel = 0
        settings = task.Settings
        settings.MultipleInstances = 2
        settings.StartWhenAvailable = True
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.ExecutionTimeLimit = "PT0S"
        settings.RestartInterval = "PT2M"
        settings.RestartCount = 3
        trigger = task.Triggers.Create(9)
        trigger.UserId = owner
        trigger.Delay = "PT30S"
        action = task.Actions.Create(0)
        action.Path = str(Path(win32api.GetSystemDirectory()) / "WindowsPowerShell/v1.0/powershell.exe")
        action.WorkingDirectory = str(ROOT)
        action.Arguments = subprocess.list2cmdline(
            [
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(ROOT / "jobbot.ps1"),
                "Serve",
                "-DataDir",
                str(store.root),
                "-Port",
                str(port),
            ]
        )
        xml = task.XmlText
    except pywintypes.com_error as exc:
        raise Problem("Windows Task Scheduler could not prepare the startup template.") from exc
    with NamedTemporaryFile(
        dir=store.root,
        prefix="jobbot-logon-",
        suffix=".xml",
        mode="w",
        encoding="utf-16",
        delete=False,
    ) as file:
        file.write(xml)
    return {"template": file.name, "registered": False}
