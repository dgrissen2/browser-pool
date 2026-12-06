---
name: browser-pool
description: Leases a Chrome/Chromium browser from a shared local CDP pool, optionally launching an isolated pooled instance when explicitly requested, and connects Playwright to it. Use when the user says "get a browser", "connect to chrome", "grab a browser from the pool", "browser pool", or needs an authenticated browser session for automation.
allowed-tools: "Bash(browser-pool:*), Bash(python:*)"
metadata:
  version: 2.1.0
---

# Browser Pool

Lease a pooled browser over the Chrome DevTools Protocol (CDP). Never hardcode a port or connect
without a lease.

Requires the `browser-pool` package. If `browser-pool --help` fails, install it from this
repository (see its README, which also covers installing Chromium).

## Background-only invariant

Never bring a pool window or tab to the foreground: not when launching, connecting, opening tabs,
navigating, clicking, typing, scrolling or taking screenshots.

- Reuse existing pages. When a new tab is needed, call `new_background_page(context)`.
- Do not use `context.new_page()`, `browser.new_page()`, `page.bring_to_front()`,
  `Page.bringToFront`, `Target.activateTarget`, native tab clicks, AppleScript `activate` or a
  foreground browser launch.
- If a background operation fails, stop. Do not try a foreground fallback.
- If login or anything else needs a visible window, ask the user to select the browser.

## Instructions

### Step 1: Check the pool

```bash
lsof -nP -iTCP:9222-9229 -sTCP:LISTEN
```

Add `--launch-if-needed` only when the user asked to open, launch or get a browser. Otherwise, if
nothing is listening, ask them. Use only configured pool ports.

### Step 2: Run your script under a lease

```bash
browser-pool --launch-if-needed -- python /absolute/path/to/script.py
```

The script receives `BROWSER_CDP_URL` and `BROWSER_CDP_PORT`:

```python
import os

from playwright.sync_api import sync_playwright

from browser_pool import new_background_page

with sync_playwright() as playwright:
    browser = playwright.chromium.connect_over_cdp(os.environ["BROWSER_CDP_URL"])
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else new_background_page(context)
    page.set_default_timeout(60000)
    # Confirm the profile is logged in to the target site before changing anything.
    page.goto("https://example.com")
```

To manage the lease inside Python instead, use
`with lease_browser(launch_if_needed=True) as lease:` and connect to `lease.cdp_url`.

### Step 3: Clean up

Leave the browser and its tabs open. Let the Playwright block exit (disconnect) before the lease is
released. Never close a pooled browser you did not start for this task.

## Authenticated sessions

Logins are stored per port. For a task that needs one, pin the port (`--ports 9222`) and verify the
session. A newly launched profile is not logged in. If a profile is wrong, release it and try
another; never modify it.

## Troubleshooting

| Symptom | Action |
|---|---|
| No free live port | `--wait-seconds 30`, or `--launch-if-needed` if authorized |
| Browser executable not found | `python -m playwright install chromium` |
| Need detail | Add `--debug` before `--` |
