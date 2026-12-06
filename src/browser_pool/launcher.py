"""Find Chrome/Chromium and launch it, in the background, on a leased port."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Iterable, Sequence
from pathlib import Path

from browser_pool.background import BackgroundBrowserError
from browser_pool.lease import (
    DEFAULT_LEASE_DIR,
    DEFAULT_PORTS,
    NoPortAvailableError,
    PortLease,
    Probe,
    ShuffleSource,
    acquire_port_lease,
    acquire_random_port_lease,
    candidate_ports,
    is_cdp_endpoint_live,
)

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_ROOT = Path(
    os.environ.get(
        "BROWSER_POOL_PROFILE_ROOT",
        str(Path.home() / "Library/Application Support/browser-pool/profiles")
        if sys.platform == "darwin"
        else str(Path.home() / ".local/share/browser-pool/profiles"),
    )
).expanduser()
DEFAULT_CHROME_PATHS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
)
PATH_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
# Empty sys.path entries are removed so a stray ./playwright cannot be imported.
_PLAYWRIGHT_PATH_SCRIPT = """\
import sys
sys.path = [entry for entry in sys.path if entry]
from playwright.sync_api import sync_playwright
with sync_playwright() as playwright:
    print(playwright.chromium.executable_path)
"""


def build_chrome_launch_command(executable: Path, arguments: Sequence[str]) -> list[str]:
    """Build a windowless launch; macOS also uses hidden, nonactivating LaunchServices.

    Args:
        executable: Chrome or Chromium binary.
        arguments: Chrome command-line switches.

    Returns:
        The full command to execute.

    Raises:
        BackgroundBrowserError: If a macOS binary is not inside an ``.app`` bundle.
    """
    arguments = [*arguments, "--no-startup-window"]
    if sys.platform != "darwin":
        return [str(executable), *arguments]
    bundle = next((parent for parent in executable.parents if parent.suffix == ".app"), None)
    if bundle is None:
        raise BackgroundBrowserError(
            "Background-only macOS launch requires a Chrome/Chromium .app bundle; "
            "refusing a direct executable launch"
        )
    return ["/usr/bin/open", "-g", "-j", "-n", "-a", str(bundle), "--args", *arguments]


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def find_playwright_chromium() -> Path | None:
    """Return Playwright's downloaded Chromium, or ``None`` if it is not installed."""
    try:
        result = subprocess.run(
            [sys.executable, "-c", _PLAYWRIGHT_PATH_SCRIPT],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Could not ask Playwright for its Chromium path: %s", exc)
        return None
    output = result.stdout.strip()
    return Path(output) if output and _is_executable(Path(output)) else None


def find_chrome_executable(configured_path: str | None = None) -> Path:
    """Resolve a Chrome/Chromium executable.

    Order: ``configured_path`` or ``BROWSER_POOL_CHROME_PATH``, system installs, ``PATH``,
    then Playwright's Chromium.

    Args:
        configured_path: Explicit binary to use.

    Returns:
        Path to an executable browser.

    Raises:
        FileNotFoundError: If no usable browser is found.
    """
    configured_path = configured_path or os.environ.get("BROWSER_POOL_CHROME_PATH")
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if _is_executable(candidate):
            return candidate
        raise FileNotFoundError(f"Chrome executable is not usable: {candidate}")

    for candidate in DEFAULT_CHROME_PATHS:
        if _is_executable(candidate):
            return candidate

    for name in PATH_NAMES:
        resolved = shutil.which(name)
        if resolved:
            return Path(resolved)

    bundled = find_playwright_chromium()
    if bundled:
        return bundled
    raise FileNotFoundError(
        "Chrome/Chromium executable not found. Run `python -m playwright install chromium`, "
        "or set BROWSER_POOL_CHROME_PATH."
    )


def _prepare_profile(profile_root: Path, port: int) -> Path:
    """Create the per-port profile and copy external extension registrations into it."""
    profile_dir = profile_root / str(port)
    profile_dir.mkdir(parents=True, exist_ok=True)
    for registration in (profile_root / "External Extensions").glob("*.json"):
        extension_dir = profile_dir / "External Extensions"
        extension_dir.mkdir(exist_ok=True)
        shutil.copy2(registration, extension_dir / registration.name)
    return profile_dir


def _start_chrome(
    executable: Path, port: int, profile_dir: Path
) -> tuple[subprocess.Popen[bytes], Path]:
    """Start a detached Chrome and return the process and its log path."""
    log_path = profile_dir / "chrome.log"
    command = build_chrome_launch_command(
        executable,
        [
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
        ],
    )
    logger.debug("Launching %s on port %s", executable, port)
    with log_path.open("ab") as log_file:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return process, log_path


def _wait_for_cdp(
    process: subprocess.Popen[bytes],
    is_live: Probe,
    host: str,
    port: int,
    *,
    timeout_seconds: float,
    poll_seconds: float,
    probe_timeout_seconds: float,
) -> str | None:
    """Wait for CDP to answer; return ``None`` on success or a failure description."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if is_live(host, port, probe_timeout_seconds):
            return None
        exit_code = process.poll()
        # On macOS, `open` exits successfully while Chrome is still starting.
        if exit_code is not None and (exit_code != 0 or sys.platform != "darwin"):
            return f"Chrome exited with {exit_code}"
        time.sleep(min(poll_seconds, max(0, deadline - time.monotonic())))
    return f"CDP did not become ready within {timeout_seconds:g}s"


def launch_browser_and_acquire_lease(
    ports: Sequence[int] = DEFAULT_PORTS,
    *,
    excluded_ports: Iterable[int] = (),
    host: str = "127.0.0.1",
    lease_dir: Path = DEFAULT_LEASE_DIR,
    owner: str | None = None,
    chrome_path: str | None = None,
    profile_root: Path = DEFAULT_PROFILE_ROOT,
    launch_timeout_seconds: float = 15,
    poll_seconds: float = 0.25,
    probe_timeout_seconds: float = 0.5,
    probe: Probe | None = None,
    rng: ShuffleSource | None = None,
) -> PortLease:
    """Launch Chrome on a locked pool port and return its lease once CDP is ready.

    Args:
        ports: Ports that make up the pool.
        excluded_ports: Ports to skip.
        host: Must be local.
        lease_dir: Directory shared by every cooperating process.
        owner: Diagnostic label written to the lock file.
        chrome_path: Browser binary; auto-detected when omitted.
        profile_root: Root of the persistent per-port profiles.
        launch_timeout_seconds: Time allowed for CDP to answer.
        poll_seconds: Delay between readiness checks.
        probe_timeout_seconds: Timeout for each liveness check.
        probe: Liveness check, replaceable in tests.
        rng: Shuffle source, replaceable in tests.

    Returns:
        A held lease. The browser keeps running after the lease is released.

    Raises:
        NoPortAvailableError: If no browser could be launched.
    """
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Self-launch only supports a local browser pool host")
    if launch_timeout_seconds <= 0:
        raise ValueError("launch_timeout_seconds must be positive")

    randomized = candidate_ports(ports, excluded_ports)
    executable = find_chrome_executable(chrome_path)
    endpoint_probe = probe or is_cdp_endpoint_live
    (rng or secrets.SystemRandom()).shuffle(randomized)
    errors = []

    for port in randomized:
        lease = acquire_port_lease(port, host=host, lease_dir=lease_dir, owner=owner)
        if lease is None:
            continue
        try:
            # A browser may have appeared between the initial pool probe and lock.
            if endpoint_probe(host, port, probe_timeout_seconds):
                return lease
            process, log_path = _start_chrome(
                executable, port, _prepare_profile(profile_root, port)
            )
            failure = _wait_for_cdp(
                process,
                endpoint_probe,
                host,
                port,
                timeout_seconds=launch_timeout_seconds,
                poll_seconds=poll_seconds,
                probe_timeout_seconds=probe_timeout_seconds,
            )
        except Exception:
            lease.release()
            raise
        if failure is None:
            return lease
        errors.append(f"port {port}: {failure}; log={log_path}")
        lease.release()

    detail = "; ".join(errors) or "all candidate ports are leased"
    raise NoPortAvailableError(f"Could not self-launch a pooled browser ({detail})")


def lease_browser(
    ports: Sequence[int] = DEFAULT_PORTS,
    *,
    launch_if_needed: bool = False,
    excluded_ports: Iterable[int] = (),
    host: str = "127.0.0.1",
    lease_dir: Path = DEFAULT_LEASE_DIR,
    owner: str | None = None,
    wait_seconds: float = 0,
    probe_timeout_seconds: float = 0.5,
    probe: Probe | None = None,
    chrome_path: str | None = None,
    profile_root: Path = DEFAULT_PROFILE_ROOT,
    launch_timeout_seconds: float = 15,
) -> PortLease:
    """Lease a live pooled browser, optionally launching one when none is free.

    Args:
        ports: Ports that make up the pool.
        launch_if_needed: Launch a browser if no live port can be leased.
        excluded_ports: Ports to skip.
        host: Host the browsers listen on.
        lease_dir: Directory shared by every cooperating process.
        owner: Diagnostic label written to the lock file.
        wait_seconds: How long to wait for a live port before giving up or launching.
        probe_timeout_seconds: Timeout for each liveness check.
        probe: Liveness check, replaceable in tests.
        chrome_path: Browser binary used when launching.
        profile_root: Root of the persistent per-port profiles.
        launch_timeout_seconds: Time allowed for a launched browser to answer.

    Returns:
        A held lease.

    Raises:
        NoPortAvailableError: If no browser could be leased.
    """
    excluded = tuple(excluded_ports)
    try:
        return acquire_random_port_lease(
            ports,
            excluded_ports=excluded,
            host=host,
            lease_dir=lease_dir,
            owner=owner,
            wait_seconds=wait_seconds,
            probe_timeout_seconds=probe_timeout_seconds,
            probe=probe,
        )
    except NoPortAvailableError:
        if not launch_if_needed:
            raise
    return launch_browser_and_acquire_lease(
        ports,
        excluded_ports=excluded,
        host=host,
        lease_dir=lease_dir,
        owner=owner,
        chrome_path=chrome_path,
        profile_root=profile_root,
        launch_timeout_seconds=launch_timeout_seconds,
        probe_timeout_seconds=probe_timeout_seconds,
        probe=probe,
    )
