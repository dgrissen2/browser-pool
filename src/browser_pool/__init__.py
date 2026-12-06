"""Lease Chrome/Chromium CDP browsers from a shared local pool."""

from browser_pool.background import BackgroundBrowserError, new_background_page
from browser_pool.launcher import (
    build_chrome_launch_command,
    find_chrome_executable,
    find_playwright_chromium,
    launch_browser_and_acquire_lease,
    lease_browser,
)
from browser_pool.lease import (
    DEFAULT_PORTS,
    NoPortAvailableError,
    PortLease,
    UnsafeLeaseError,
    acquire_port_lease,
    acquire_random_port_lease,
    is_cdp_endpoint_live,
    parse_ports,
)

__all__ = [
    "DEFAULT_PORTS",
    "BackgroundBrowserError",
    "NoPortAvailableError",
    "PortLease",
    "UnsafeLeaseError",
    "acquire_port_lease",
    "acquire_random_port_lease",
    "build_chrome_launch_command",
    "find_chrome_executable",
    "find_playwright_chromium",
    "is_cdp_endpoint_live",
    "launch_browser_and_acquire_lease",
    "lease_browser",
    "new_background_page",
    "parse_ports",
]
