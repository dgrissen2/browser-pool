"""Exclusive, crash-safe leases on local CDP ports."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import stat
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Protocol

DEFAULT_PORTS = tuple(range(9222, 9230))
DEFAULT_LEASE_DIR = Path(os.environ.get("BROWSER_POOL_LEASE_DIR", "/tmp/browser-pool-leases"))
Probe = Callable[[str, int, float], bool]


class ShuffleSource(Protocol):
    """Anything that can shuffle a list in place, such as ``random.Random``."""

    def shuffle(self, values: list[int]) -> None: ...


class NoPortAvailableError(RuntimeError):
    """Raised when no configured CDP endpoint can be leased."""


class UnsafeLeaseError(RuntimeError):
    """Raised when a lease path could be controlled by someone else."""


@dataclass
class PortLease:
    """An exclusive port lease whose lifetime is tied to an open file lock."""

    host: str
    port: int
    path: Path
    _file: IO[str] | None

    @property
    def cdp_url(self) -> str:
        """The HTTP CDP endpoint of the leased browser."""
        return f"http://{self.host}:{self.port}"

    def release(self) -> None:
        """Release the lease. Safe to call more than once."""
        if self._file is None:
            return
        fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        self._file.close()
        self._file = None

    def __enter__(self) -> PortLease:
        return self

    def __exit__(self, *_args: object) -> None:
        self.release()


def parse_ports(value: str) -> tuple[int, ...]:
    """Parse a comma-separated port list, preserving order and removing duplicates.

    Args:
        value: Text such as ``"9222,9223"``.

    Returns:
        The unique ports in their original order.

    Raises:
        ValueError: If the list is empty or contains an invalid port.
    """
    raw_ports = [item.strip() for item in value.split(",") if item.strip()]
    if not raw_ports:
        raise ValueError("At least one browser pool port is required")

    ports: list[int] = []
    for raw_port in raw_ports:
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(f"Invalid browser pool port: {raw_port!r}") from exc
        if not 1 <= port <= 65535:
            raise ValueError(f"Browser pool port is out of range: {port}")
        if port not in ports:
            ports.append(port)
    return tuple(ports)


def candidate_ports(ports: Sequence[int], excluded_ports: Iterable[int]) -> list[int]:
    """Return unique, non-excluded ports.

    Raises:
        NoPortAvailableError: If nothing remains.
    """
    excluded = set(excluded_ports)
    candidates = list(dict.fromkeys(port for port in ports if port not in excluded))
    if not candidates:
        raise NoPortAvailableError("No browser pool ports remain after exclusions")
    return candidates


def is_cdp_endpoint_live(host: str, port: int, timeout_seconds: float) -> bool:
    """Return whether an endpoint exposes Chrome's CDP version document."""
    try:
        with urllib.request.urlopen(
            f"http://{host}:{port}/json/version", timeout=timeout_seconds
        ) as response:
            payload = json.load(response)
        return bool(payload.get("webSocketDebuggerUrl"))
    except (json.JSONDecodeError, OSError, TimeoutError, urllib.error.URLError):
        return False


def _prepare_lease_dir(lease_dir: Path) -> None:
    """Create the lease directory and refuse one that others could tamper with."""
    lease_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = lease_dir.lstat()
    if stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise UnsafeLeaseError(
            f"Refusing lease directory {lease_dir}: it must be a real directory that you own "
            "and that only you can write to. Set BROWSER_POOL_LEASE_DIR to another path."
        )


def _open_lease_file(path: Path) -> IO[str]:
    """Open a lease file for owner-only access without following symlinks."""
    try:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise UnsafeLeaseError(f"Could not safely open lease file {path}: {exc}") from exc
    return os.fdopen(descriptor, "r+", encoding="utf-8")


def acquire_port_lease(
    port: int,
    *,
    host: str = "127.0.0.1",
    lease_dir: Path = DEFAULT_LEASE_DIR,
    owner: str | None = None,
) -> PortLease | None:
    """Try to lease one port without waiting.

    Args:
        port: CDP port to lease.
        host: Host the browser listens on.
        lease_dir: Directory shared by every cooperating process.
        owner: Diagnostic label written to the lock file.

    Returns:
        The lease, or ``None`` if another holder has it.
    """
    if not 1 <= port <= 65535:
        raise ValueError(f"Browser pool port is out of range: {port}")

    _prepare_lease_dir(lease_dir)
    safe_host = host.replace(":", "_").replace("/", "_")
    path = lease_dir / f"{safe_host}-{port}.lock"
    lease_file = _open_lease_file(path)
    try:
        fcntl.flock(lease_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lease_file.close()
        return None

    metadata = {
        "acquired_at": datetime.now(timezone.utc).isoformat(),
        "host": host,
        "owner": owner or Path(sys.argv[0]).name,
        "pid": os.getpid(),
        "port": port,
    }
    lease_file.seek(0)
    lease_file.truncate()
    json.dump(metadata, lease_file, sort_keys=True)
    lease_file.write("\n")
    lease_file.flush()
    os.fsync(lease_file.fileno())
    return PortLease(host=host, port=port, path=path, _file=lease_file)


def acquire_random_port_lease(
    ports: Sequence[int] = DEFAULT_PORTS,
    *,
    excluded_ports: Iterable[int] = (),
    host: str = "127.0.0.1",
    lease_dir: Path = DEFAULT_LEASE_DIR,
    owner: str | None = None,
    wait_seconds: float = 0,
    poll_seconds: float = 0.25,
    probe_timeout_seconds: float = 0.5,
    probe: Probe | None = None,
    rng: ShuffleSource | None = None,
) -> PortLease:
    """Randomly lease one live, non-excluded endpoint from the pool.

    Args:
        ports: Ports that make up the pool.
        excluded_ports: Ports to skip.
        host: Host the browsers listen on.
        lease_dir: Directory shared by every cooperating process.
        owner: Diagnostic label written to the lock file.
        wait_seconds: How long to wait for a port to free up.
        poll_seconds: Delay between attempts while waiting.
        probe_timeout_seconds: Timeout for each liveness check.
        probe: Liveness check, replaceable in tests.
        rng: Shuffle source, replaceable in tests.

    Returns:
        A held lease.

    Raises:
        NoPortAvailableError: If no live port could be leased in time.
    """
    candidates = candidate_ports(ports, excluded_ports)
    if wait_seconds < 0:
        raise ValueError("wait_seconds cannot be negative")

    endpoint_probe = probe or is_cdp_endpoint_live
    shuffle_source = rng or secrets.SystemRandom()
    deadline = time.monotonic() + wait_seconds

    while True:
        randomized = candidates.copy()
        shuffle_source.shuffle(randomized)
        live_ports = []
        for port in randomized:
            if not endpoint_probe(host, port, probe_timeout_seconds):
                continue
            live_ports.append(port)
            lease = acquire_port_lease(port, host=host, lease_dir=lease_dir, owner=owner)
            if lease is not None:
                return lease

        if time.monotonic() >= deadline:
            live_summary = ", ".join(map(str, live_ports)) or "none"
            raise NoPortAvailableError(
                f"Browser pool has no free live port (candidates={candidates}, live={live_summary})"
            )
        time.sleep(min(poll_seconds, max(0, deadline - time.monotonic())))
