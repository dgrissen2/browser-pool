import sys
from pathlib import Path

import pytest

from browser_pool.cli import main


def run_cli(tmp_path: Path, *extra: str, code: str) -> int:
    return main(
        [
            "--ports",
            "9229",
            "--lease-dir",
            str(tmp_path / "leases"),
            "--skip-live-check",
            *extra,
            "--",
            sys.executable,
            "-c",
            code,
        ]
    )


def test_child_receives_lease_environment(tmp_path: Path) -> None:
    code = "import os, sys; sys.exit(0 if os.environ['BROWSER_CDP_PORT'] == '9229' else 3)"
    assert run_cli(tmp_path, code=code) == 0


def test_child_exit_code_is_returned(tmp_path: Path) -> None:
    assert run_cli(tmp_path, code="raise SystemExit(5)") == 5


def test_debug_flag_prints_indicator(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli(tmp_path, "--debug", code="pass") == 0
    assert "debug logging enabled" in capsys.readouterr().err


def test_missing_command_is_a_usage_error() -> None:
    assert main([]) == 2
