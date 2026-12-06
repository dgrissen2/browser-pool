"""Open a URL in the leased browser and print its title.

Run it through the allocator so a lease is held and BROWSER_CDP_URL is set:

    browser-pool --launch-if-needed -- python examples/open_page.py https://example.com
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from playwright.sync_api import sync_playwright

from browser_pool import new_background_page

logger = logging.getLogger("open_page")


def main() -> int:
    """Navigate the leased browser to a URL without stealing focus."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="https://example.com")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    if args.debug:
        logging.basicConfig(level=logging.DEBUG)
        print("[debug] open_page debug logging enabled", file=sys.stderr)

    cdp_url = os.environ.get("BROWSER_CDP_URL")
    if not cdp_url:
        print("BROWSER_CDP_URL is not set; run this through `browser-pool`.", file=sys.stderr)
        return 2

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else new_background_page(context)
        logger.debug("Connected to %s", cdp_url)
        page.goto(args.url)
        print(page.title())
    # Leaving the block disconnects Playwright; the pooled browser keeps running.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
