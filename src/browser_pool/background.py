"""Background tab creation shared by pooled browser consumers without module-name conflicts."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page


class BackgroundBrowserError(RuntimeError):
    """Raised instead of falling back to a potentially activating browser action."""


def new_background_page(context: BrowserContext, *, timeout_ms: int = 15000) -> Page:
    """Create an authenticated background tab, or a minimized first window.

    Do not replace a failure with context.new_page(), browser.new_page(), or a focus call.
    """
    browser = context.browser
    if browser is None or not browser.contexts or browser.contexts[0] is not context:
        raise BackgroundBrowserError("Background tabs require the existing default CDP context")
    session = browser.new_browser_cdp_session()
    try:
        parameters = {
            "url": "about:blank",
            "background": True,
            "focus": False,
            "newWindow": not bool(context.pages),
        }
        if parameters["newWindow"]:
            parameters["windowState"] = "minimized"
        with context.expect_page(timeout=timeout_ms) as created:
            target = session.send("Target.createTarget", parameters)
        page = created.value
        page_session = context.new_cdp_session(page)
        try:
            info = page_session.send("Target.getTargetInfo")
            if info["targetInfo"]["targetId"] != target["targetId"]:
                raise BackgroundBrowserError("The created background target did not match the tab")
        finally:
            page_session.detach()
        return page
    except Exception as exc:
        raise BackgroundBrowserError(
            "Could not create a background tab; no foreground fallback was attempted"
        ) from exc
    finally:
        session.detach()
