from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import browser_pool
from browser_pool import launcher


def make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_launch_browser_and_acquire_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    chrome = make_executable(tmp_path / "chrome")
    launched: list[tuple[list[str], dict[str, Any]]] = []
    profile_root = tmp_path / "profiles"
    registrations = profile_root / "External Extensions"
    registrations.mkdir(parents=True)
    registration = registrations / "test-extension.json"
    registration.write_text('{"external_update_url": "https://example.com"}', encoding="utf-8")
    extension_dir = profile_root / "9229" / "External Extensions"
    extension_dir.mkdir(parents=True)
    unrelated = extension_dir / "unrelated.json"
    unrelated.write_text("{}", encoding="utf-8")

    def fake_popen(command: list[str], **kwargs: Any) -> SimpleNamespace:
        assert (extension_dir / registration.name).read_bytes() == registration.read_bytes()
        assert unrelated.read_text(encoding="utf-8") == "{}"
        launched.append((command, kwargs))
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)

    lease = browser_pool.launch_browser_and_acquire_lease(
        ports=(9229,),
        lease_dir=tmp_path / "leases",
        chrome_path=str(chrome),
        profile_root=profile_root,
        probe=lambda _host, _port, _timeout: bool(launched),
    )
    with lease:
        command, kwargs = launched[0]
        assert lease.port == 9229
        assert command[0] == str(chrome)
        assert "--remote-debugging-port=9229" in command
        assert f"--user-data-dir={profile_root / '9229'}" in command
        assert kwargs["start_new_session"] is True


def test_mac_launch_is_hidden_and_waits_after_open_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    executable = make_executable(tmp_path / "Chrome.app/Contents/MacOS/Chrome")
    commands: list[list[str]] = []
    probes = 0

    def fake_popen(command: list[str], **_kwargs: Any) -> SimpleNamespace:
        commands.append(command)
        return SimpleNamespace(poll=lambda: 0)

    def probe(_host: str, _port: int, _timeout: float) -> bool:
        nonlocal probes
        probes += 1
        return probes >= 4

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    lease = browser_pool.launch_browser_and_acquire_lease(
        ports=(9229,),
        lease_dir=tmp_path / "leases",
        profile_root=tmp_path / "profiles",
        chrome_path=str(executable),
        probe=probe,
        poll_seconds=0.001,
    )
    with lease:
        assert commands[0][:7] == [
            "/usr/bin/open", "-g", "-j", "-n", "-a", str(tmp_path / "Chrome.app"), "--args",
        ]  # fmt: skip
        assert "--no-startup-window" in commands[0]
        assert "about:blank" not in commands[0]
        assert probes >= 4


def test_mac_nonbundle_launch_fails_instead_of_using_foreground_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    with pytest.raises(browser_pool.BackgroundBrowserError):
        browser_pool.build_chrome_launch_command(tmp_path / "chrome", [])


def test_playwright_chromium_is_used_when_no_system_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundled = make_executable(tmp_path / "ms-playwright/chrome")
    monkeypatch.setattr(launcher, "DEFAULT_CHROME_PATHS", ())
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: None)
    monkeypatch.setattr(launcher, "find_playwright_chromium", lambda: bundled)
    assert browser_pool.find_chrome_executable() == bundled


def test_missing_browser_error_says_how_to_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher, "DEFAULT_CHROME_PATHS", ())
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: None)
    monkeypatch.setattr(launcher, "find_playwright_chromium", lambda: None)
    with pytest.raises(FileNotFoundError, match="playwright install chromium"):
        browser_pool.find_chrome_executable()


def test_lease_browser_does_not_launch_unless_asked(tmp_path: Path) -> None:
    with pytest.raises(browser_pool.NoPortAvailableError):
        browser_pool.lease_browser(
            ports=(9229,), lease_dir=tmp_path / "leases", probe=lambda *_args: False
        )


def test_chrome_path_environment_variable_applies_to_library_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured = make_executable(tmp_path / "custom-chrome")
    monkeypatch.setenv("BROWSER_POOL_CHROME_PATH", str(configured))
    assert browser_pool.find_chrome_executable() == configured
