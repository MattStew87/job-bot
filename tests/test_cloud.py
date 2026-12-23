from tools import chromium


def test_windows_uses_installed_chrome(monkeypatch):
    monkeypatch.setattr(chromium.sys, "platform", "win32")
    assert chromium.options() == {"channel": "chrome"}


def test_linux_uses_system_chromium_unless_bundled_requested(monkeypatch):
    monkeypatch.setattr(chromium.sys, "platform", "linux")
    monkeypatch.delenv("JOB_BOT_BUNDLED_CHROMIUM", raising=False)
    monkeypatch.setattr(chromium.shutil, "which", {"chromium": "/usr/bin/chromium"}.get)
    assert chromium.options() == {"executable_path": "/usr/bin/chromium"}
    monkeypatch.setenv("JOB_BOT_BUNDLED_CHROMIUM", "1")
    assert chromium.options() == {}
    monkeypatch.delenv("JOB_BOT_BUNDLED_CHROMIUM")
    monkeypatch.setattr(chromium.shutil, "which", {}.get)
    assert chromium.options() == {}
