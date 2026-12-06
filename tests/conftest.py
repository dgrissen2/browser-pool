import pytest


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's pool settings from changing test results."""
    monkeypatch.delenv("BROWSER_POOL_CHROME_PATH", raising=False)
    monkeypatch.delenv("BROWSER_CDP_PORTS", raising=False)
