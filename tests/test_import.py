"""Smoke test: the package imports and reports its version."""

import framesheet


def test_package_imports() -> None:
    """The package can be imported and exposes a version string."""
    assert isinstance(framesheet.__version__, str)


def test_get_logger() -> None:
    from framesheet.log import get_logger

    logger = get_logger("x", "DEBUG")
    assert logger.name == "framesheet.x"
    assert logger.level == 10
