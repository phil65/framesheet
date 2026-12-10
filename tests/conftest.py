from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import framesheet
from framesheet.render import BrowserNotInstalledError


if TYPE_CHECKING:
    from framesheet import InspectionResult


TESTS_DIR = Path(__file__).parent
FIXTURES = TESTS_DIR / "fixtures"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item):
    """Tests that need Playwright's Chromium skip when it is not installed."""
    try:
        return (yield)
    except BrowserNotInstalledError as exc:
        pytest.skip(str(exc))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    try:
        return (yield)
    except BrowserNotInstalledError as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def inspected(tmp_path_factory: pytest.TempPathFactory):
    """Inspect a fixture once per session (keyed by name and options)."""
    cache: dict[tuple, InspectionResult] = {}

    def run(name: str, **kwargs) -> InspectionResult:
        key = (name, tuple(sorted(kwargs.items())))
        if key not in cache:
            out = tmp_path_factory.mktemp(Path(name).stem)
            cache[key] = framesheet.inspect(FIXTURES / name, out=out, **kwargs)
        return cache[key]

    return run
