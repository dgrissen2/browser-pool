"""Run a command while holding a lease on a pooled CDP browser."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from browser_pool.background import BackgroundBrowserError
from browser_pool.launcher import DEFAULT_PROFILE_ROOT, lease_browser
from browser_pool.lease import (
    DEFAULT_LEASE_DIR,
    DEFAULT_PORTS,
    NoPortAvailableError,
    PortLease,
    UnsafeLeaseError,
    parse_ports,
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(prog="browser-pool", description=__doc__)
    parser.add_argument(
        "--ports",
        default=os.environ.get("BROWSER_CDP_PORTS", ",".join(map(str, DEFAULT_PORTS))),
        help="Comma-separated CDP pool ports",
    )
    parser.add_argument("--exclude-port", action="append", type=int, default=[])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--lease-dir", type=Path, default=DEFAULT_LEASE_DIR)
    parser.add_argument("--wait-seconds", type=float, default=0)
    parser.add_argument("--probe-timeout-seconds", type=float, default=0.5)
    parser.add_argument(
        "--launch-if-needed",
        action="store_true",
        help="Launch a browser on a free pool port when no live endpoint can be leased",
    )
    parser.add_argument(
        "--chrome-path",
        default=os.environ.get("BROWSER_POOL_CHROME_PATH"),
        help="Chrome/Chromium executable used by --launch-if-needed",
    )
    parser.add_argument(
        "--profile-root",
        type=Path,
        default=DEFAULT_PROFILE_ROOT,
        help="Root for isolated per-port browser profiles",
    )
    parser.add_argument("--launch-timeout-seconds", type=float, default=15)
    parser.add_argument(
        "--skip-live-check",
        action="store_true",
        help="Lease without requiring a responding CDP endpoint (primarily for tests)",
    )
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- followed by a command")
    return parser.parse_args(argv)


def _lease_from_args(args: argparse.Namespace, command: list[str]) -> PortLease:
    skip = args.skip_live_check
    return lease_browser(
        parse_ports(args.ports),
        launch_if_needed=args.launch_if_needed and not skip,
        excluded_ports=args.exclude_port,
        host=args.host,
        lease_dir=args.lease_dir,
        owner=" ".join(command),
        wait_seconds=args.wait_seconds,
        probe_timeout_seconds=args.probe_timeout_seconds,
        probe=(lambda _host, _port, _timeout: True) if skip else None,
        chrome_path=args.chrome_path,
        profile_root=args.profile_root,
        launch_timeout_seconds=args.launch_timeout_seconds,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Lease a browser, run the child command, and return its exit code."""
    args = parse_args(argv)
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
        print("[debug] browser-pool debug logging enabled", file=sys.stderr)

    command = list(args.command)
    if command and command[0] == "--":
        command.pop(0)
    if not command:
        print("A child command is required after --", file=sys.stderr)
        return 2

    try:
        lease = _lease_from_args(args, command)
    except (
        BackgroundBrowserError,
        FileNotFoundError,
        NoPortAvailableError,
        UnsafeLeaseError,
        ValueError,
    ) as exc:
        print(f"Browser pool lease failed: {exc}", file=sys.stderr)
        return 1

    with lease:
        env = os.environ.copy()
        env["BROWSER_CDP_PORT"] = str(lease.port)
        env["BROWSER_CDP_URL"] = lease.cdp_url
        env["BROWSER_POOL_LEASE_PATH"] = str(lease.path)
        try:
            return subprocess.run(command, env=env, check=False).returncode
        except FileNotFoundError as exc:
            print(f"Browser pool child command failed: {exc}", file=sys.stderr)
            return 127


if __name__ == "__main__":
    raise SystemExit(main())
