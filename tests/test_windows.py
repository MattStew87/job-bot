import json
import os
import shutil
import subprocess

import pytest
from factory import posting

from jobbot import jobs

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell commands")


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_tool_pipeline_preserves_multiline_unicode_and_uses_the_selected_home(shell, store, tmp_path):
    if not shutil.which(shell):
        pytest.skip("Shell is not installed.")
    requested = posting(company="Café Example", title="Ingénieur systèmes")
    path = tmp_path / "example job.json"
    path.write_text(json.dumps({"job": requested}, indent=2, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$ErrorActionPreference='Stop'; Get-Content -Encoding utf8 -LiteralPath $env:JOB_FILE | "
            ".\\jobbot.ps1 Tool -Tool import_job -DataDir $env:SELECTED_HOME",
        ],
        capture_output=True,
        timeout=45,
        env=dict(
            os.environ,
            JOB_FILE=str(path),
            SELECTED_HOME=str(store.root),
            JOB_BOT_HOME=str(tmp_path / "other"),
        ),
    )
    assert result.returncode == 0, result.stderr
    job_id = json.loads(result.stdout)["job_id"]
    with store.tx(write=False) as db:
        job = jobs.job_data(db, job_id)
        assert job["company"] == requested["company"] and job["title"] == requested["title"]
    assert not (tmp_path / "other").exists()


def test_windows_can_read_private_logon_template_without_registering_it(tmp_path):
    from pathlib import Path

    import win32com.client

    from jobbot.db import ROOT

    home = tmp_path / "private example & test"
    run = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            ".\\jobbot.ps1",
            "ExportStartup",
            "-DataDir",
            str(home),
            "-Port",
            "8811",
        ],
        capture_output=True,
        timeout=45,
    )
    assert run.returncode == 0, run.stderr
    (xml,) = home.glob("jobbot-logon-*.xml")
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    template = service.NewTask(0)
    template.XmlText = xml.read_text(encoding="utf-16")
    assert template.Principal.RunLevel == 0 and template.Principal.LogonType == 3
    assert template.Triggers.Count == 1 and template.Triggers.Item(1).Type == 9
    assert template.Triggers.Item(1).UserId == template.Principal.UserId
    assert template.Settings.MultipleInstances == 2
    assert template.Settings.ExecutionTimeLimit == "PT0S" and template.Settings.RestartCount > 0
    assert template.Actions.Count == 1
    action = template.Actions.Item(1)
    assert Path(action.Path).name.lower() == "powershell.exe"
    assert Path(action.WorkingDirectory) == ROOT
    assert action.Arguments == subprocess.list2cmdline(
        [
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(ROOT / "jobbot.ps1"),
            "Serve",
            "-DataDir",
            str(home),
            "-Port",
            "8811",
        ]
    )
