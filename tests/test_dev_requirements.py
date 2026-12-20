"""The development lock that blucommand --run-code-tests looks for is where it expects."""

from pathlib import Path

from blucommand.main import DEV_REQUIREMENTS

ROOT = Path(__file__).resolve().parents[1]


def test_run_code_tests_finds_the_lock_at_the_repository_root() -> None:
    assert (ROOT / DEV_REQUIREMENTS).is_file()


def test_the_lock_pins_every_package_with_a_hash() -> None:
    lines = (ROOT / DEV_REQUIREMENTS).read_text().splitlines()
    pins = [line for line in lines if line and not line.startswith((" ", "#"))]
    assert pins
    assert all("==" in line for line in pins)
    assert sum("--hash=sha256:" in line for line in lines) >= len(pins)
