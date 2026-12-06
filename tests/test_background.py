from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

import browser_pool


def background_context(reject: bool = False) -> tuple[Any, Any, list[tuple[str, Any]]]:
    calls: list[tuple[str, Any]] = []
    session = SimpleNamespace(detach=lambda: calls.append(("detach", None)))

    def send(method: str, params: Any = None) -> dict[str, Any]:
        calls.append((method, params))
        if reject:
            raise RuntimeError("Background targets unsupported")
        if method == "Target.createTarget":
            return {"targetId": "background-tab"}
        return {"targetInfo": {"targetId": "background-tab"}}

    session.send = send
    browser = SimpleNamespace(new_browser_cdp_session=lambda: session)
    context = SimpleNamespace(
        browser=browser, pages=[object()], new_cdp_session=lambda _page: session
    )
    page = SimpleNamespace(context=context)
    context.expect_page = lambda **_kwargs: nullcontext(SimpleNamespace(value=page))
    browser.contexts = [context]
    return context, page, calls


def test_new_page_is_created_in_background_without_activation() -> None:
    context, expected, calls = background_context()
    assert browser_pool.new_background_page(context) is expected
    assert calls[0] == (
        "Target.createTarget",
        {"url": "about:blank", "background": True, "focus": False, "newWindow": False},
    )
    assert not any(method in {"Target.activateTarget", "Page.bringToFront"} for method, _ in calls)


def test_unsupported_background_creation_has_no_foreground_fallback() -> None:
    context, _page, calls = background_context(reject=True)
    with pytest.raises(browser_pool.BackgroundBrowserError):
        browser_pool.new_background_page(context)
    assert len([method for method, _ in calls if method == "Target.createTarget"]) == 1


def test_first_tab_uses_an_explicitly_minimized_background_window() -> None:
    context, expected, calls = background_context()
    context.pages = []
    assert browser_pool.new_background_page(context) is expected
    assert calls[0] == (
        "Target.createTarget",
        {
            "url": "about:blank",
            "background": True,
            "focus": False,
            "newWindow": True,
            "windowState": "minimized",
        },
    )


def test_background_page_rejects_nondefault_context() -> None:
    context, _page, calls = background_context()
    context.browser.contexts = [SimpleNamespace(), context]
    with pytest.raises(browser_pool.BackgroundBrowserError):
        browser_pool.new_background_page(context)
    assert calls == []
