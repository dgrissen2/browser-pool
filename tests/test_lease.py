import json
import random
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import browser_pool


def test_parse_ports_deduplicates_in_order() -> None:
    assert browser_pool.parse_ports("9222, 9229,9222") == (9222, 9229)


@pytest.mark.parametrize("value", ["", "abc", "0", "70000"])
def test_parse_ports_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValueError):
        browser_pool.parse_ports(value)


def test_random_lease_excludes_ports_and_skips_dead_endpoints(tmp_path: Path) -> None:
    lease = browser_pool.acquire_random_port_lease(
        ports=(9222, 9223, 9229),
        excluded_ports=(9222,),
        lease_dir=tmp_path / "leases",
        probe=lambda _host, port, _timeout: port == 9229,
        rng=random.Random(7),
    )
    with lease:
        assert lease.port == 9229
        assert json.loads(lease.path.read_text(encoding="utf-8"))["pid"] > 0


def test_port_cannot_be_leased_twice(tmp_path: Path) -> None:
    first = browser_pool.acquire_port_lease(9229, lease_dir=tmp_path / "leases")
    assert first is not None
    with first:
        assert browser_pool.acquire_port_lease(9229, lease_dir=tmp_path / "leases") is None


def test_lease_files_are_private_to_the_owner(tmp_path: Path) -> None:
    lease = browser_pool.acquire_port_lease(9229, lease_dir=tmp_path / "leases")
    assert lease is not None
    with lease:
        assert stat.S_IMODE(lease.path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(lease.path.stat().st_mode) == 0o600


def test_symlinked_lease_file_is_refused_and_target_untouched(tmp_path: Path) -> None:
    lease_dir = tmp_path / "leases"
    lease_dir.mkdir(mode=0o700)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    (lease_dir / "127.0.0.1-9229.lock").symlink_to(victim)

    with pytest.raises(browser_pool.UnsafeLeaseError):
        browser_pool.acquire_port_lease(9229, lease_dir=lease_dir)
    assert victim.read_text(encoding="utf-8") == "keep me"


def test_symlinked_lease_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(browser_pool.UnsafeLeaseError):
        browser_pool.acquire_port_lease(9229, lease_dir=tmp_path / "link")


def test_world_writable_lease_directory_is_refused(tmp_path: Path) -> None:
    lease_dir = tmp_path / "leases"
    lease_dir.mkdir()
    lease_dir.chmod(0o777)
    with pytest.raises(browser_pool.UnsafeLeaseError):
        browser_pool.acquire_port_lease(9229, lease_dir=lease_dir)


def test_sigkill_expires_lease(tmp_path: Path) -> None:
    lease_dir = tmp_path / "leases"
    child_code = f"""
import time
from pathlib import Path
from browser_pool import acquire_port_lease
lease = acquire_port_lease(9229, lease_dir=Path({str(lease_dir)!r}))
assert lease is not None
print('leased', flush=True)
time.sleep(60)
"""
    child = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "leased"
        assert browser_pool.acquire_port_lease(9229, lease_dir=lease_dir) is None

        child.kill()
        child.wait(timeout=5)

        replacement = browser_pool.acquire_port_lease(9229, lease_dir=lease_dir)
        assert replacement is not None
        replacement.release()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
