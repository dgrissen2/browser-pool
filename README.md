# browser-pool

Share a handful of local Chrome/Chromium browsers between scripts and AI agents without them
colliding, and without browser windows jumping in front of your work.

- **Leases:** each consumer gets exclusive use of one CDP port. The lock is an OS file lock, so it
  is freed even if the process crashes or is killed.
- **Persistent profiles:** each port has its own profile, so logins and extensions survive restarts.
- **Background only:** browsers launch without taking focus, and new tabs open in the background.
- **Self-launch on request:** `--launch-if-needed` starts a browser when none is free.

## Requirements

- macOS (tested) or Linux with a desktop session (**not yet tested**; headless servers are not
  supported). Windows is not supported because leases use `fcntl`.
- Python 3.10 or newer.
- Chrome or Chromium (see below).

## 1. Install

```bash
git clone https://github.com/dgrissen2/browser-pool.git
cd browser-pool
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

This installs the `browser-pool` command, the `browser_pool` Python package, and Playwright.

## 2. Install Chromium

### Option A: Playwright's Chromium (recommended)

With the virtual environment active:

```bash
python -m playwright install chromium
```

On Debian or Ubuntu, this also installs the system libraries it needs (it will ask for `sudo`):

```bash
python -m playwright install --with-deps chromium
```

### Option B: a browser you install yourself

- **macOS:** install [Google Chrome](https://www.google.com/chrome/). Do not rely on
  `brew install --cask chromium`; Homebrew disabled that cask on 2026-09-01.
- **Debian:** `sudo apt install chromium`

### Which browser gets launched

The first match wins:

1. `--chrome-path` or `BROWSER_POOL_CHROME_PATH`
2. Google Chrome or Chromium in `/Applications` (macOS)
3. `google-chrome`, `google-chrome-stable`, `chromium` or `chromium-browser` on `PATH`
4. Playwright's Chromium

So if Chrome is already installed, it is used. To force Playwright's Chromium instead:

```bash
export BROWSER_POOL_CHROME_PATH="$(python -c 'from browser_pool import find_playwright_chromium as f; print(f())')"
```

On macOS the browser must be inside an `.app` bundle; a bare binary is refused because it cannot
be launched in the background.

## 3. Quick start

Launch a pooled browser if needed, lease it, and run the example:

```bash
browser-pool --launch-if-needed -- python examples/open_page.py https://example.com
```

It prints `Example Domain`. No browser window comes to the front. The browser keeps running
afterwards so the next command can reuse it.

**macOS keychain prompt:** on first launch, macOS may ask to let the browser use a "Safe Storage"
keychain item (the key that encrypts saved cookies). This is likely if you have run another
Chromium build before. Pages will not load until you answer, so the first command can time out.
Answer the dialog (**Always Allow** if you trust the build, to avoid being asked again), then run
the command again. It can reappear after the browser is updated.

`browser-pool` holds the lease while your command runs, returns its exit code, and sets:

| Variable | Value |
|---|---|
| `BROWSER_CDP_PORT` | Leased port, e.g. `9224` |
| `BROWSER_CDP_URL` | e.g. `http://127.0.0.1:9224` |
| `BROWSER_POOL_LEASE_PATH` | The lock file |

Any language or tool that can connect over CDP can use these.

### Options

| Option | Meaning |
|---|---|
| `--launch-if-needed` | Launch a browser when no live port can be leased |
| `--ports 9222,9223` | Ports that make up the pool (default `9222`–`9229`) |
| `--exclude-port 9222` | Skip a port; repeatable |
| `--wait-seconds 30` | Wait for a busy browser before giving up or launching another |
| `--debug` | Debug logging |

Options go before `--`. Run `browser-pool --help` for the rest.

## 4. Use it from Python

```python
from playwright.sync_api import sync_playwright

from browser_pool import lease_browser, new_background_page

with lease_browser(launch_if_needed=True) as lease:
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(lease.cdp_url)
        context = browser.contexts[0]
        page = context.pages[0] if context.pages else new_background_page(context)
        page.goto("https://example.com")
        print(page.title())
    # Playwright disconnects here, before the lease is released.
```

To stay in the background, create tabs with `new_background_page(context)`. Do not call
`context.new_page()`, `browser.new_page()` or `page.bring_to_front()`.

## Logging in to sites

Cookies are stored per port, so log in once on a fixed port and keep using that port:

1. `browser-pool --ports 9222 --launch-if-needed -- python examples/open_page.py https://site.example/login`
2. Select the pooled browser yourself (Dock or taskbar), restore its window and log in.
3. Later, pass `--ports 9222` to reuse that session.

Check that your script is actually logged in before it acts: a live port does not prove that.

To keep that profile out of general use, pass `--exclude-port 9222` everywhere else.

## Where things live

| What | Default | Override |
|---|---|---|
| Profiles (macOS) | `~/Library/Application Support/browser-pool/profiles/<port>` | `BROWSER_POOL_PROFILE_ROOT` |
| Profiles (Linux) | `~/.local/share/browser-pool/profiles/<port>` | `BROWSER_POOL_PROFILE_ROOT` |
| Lease files | `/tmp/browser-pool-leases` | `BROWSER_POOL_LEASE_DIR` |
| Pool ports | `9222`–`9229` | `BROWSER_CDP_PORTS` (command line); `ports=` (Python) |

Every cooperating process must use the same lease directory.

**Extensions:** to register an external extension in every new profile, put its JSON registration
file in `<profile-root>/External Extensions/`. You may need to enable it once per profile.

## Stopping a pooled browser

Quit it like any other application, or stop one port by its profile path:

```bash
pkill -f -- "browser-pool/profiles/9222"
```

## Security

Read this before using a pooled browser with real accounts.

- **A CDP port is full control of the browser.** Any program running on your machine can connect
  to it and read cookies, page contents and logged-in sessions. There is no password.
- **Do not expose these ports** to a network, and do not forward them.
- **Do not use this on a shared machine** with accounts you care about.
- **Use the pool's own profiles**, not your everyday browser profile. Recent Chrome versions ignore
  remote debugging on the default profile anyway.
- **Leases are cooperative.** They stop well-behaved consumers from colliding; they do not stop a
  program that connects to a port directly.
- Lease files record the child command line. They are readable only by you, but avoid passing
  secrets as command-line arguments.

## Troubleshooting

| Message | Fix |
|---|---|
| `Chrome/Chromium executable not found` | Run `python -m playwright install chromium` |
| `Browser pool has no free live port` | Add `--launch-if-needed` or `--wait-seconds`, or start more browsers |
| First `page.goto` times out on macOS | Look for a keychain dialog, answer it, run again |
| `CDP did not become ready` | Check `chrome.log` in the profile folder; try `--launch-timeout-seconds 60` |
| `Refusing lease directory` | Another user owns it or can write to it; set `BROWSER_POOL_LEASE_DIR` |
| Wrong or missing login | Pin the port you logged in on with `--ports` |

## Use as an agent skill

[`skills/browser-pool/SKILL.md`](skills/browser-pool/SKILL.md) teaches a coding agent to use the
pool. Install the package first, then copy the skill into your agent's skills folder. For Claude
Code, from the repository root (this replaces any skill already named `browser-pool`):

```bash
mkdir -p ~/.claude/skills
cp -R skills/browser-pool ~/.claude/skills/
```

The `browser-pool` command must be on the agent's `PATH`.

## Development

```bash
pip install -e '.[dev]'
pytest
ruff check . && ruff format --check .
mypy
```

## License

[MIT](LICENSE)
