"""The npm package in js/ is released with the Python package: same version."""

import json
from pathlib import Path
import tomllib


ROOT = Path(__file__).parent.parent


def test_npm_package_version_matches_pyproject() -> None:
    """js/package.json and its lock file carry the version of pyproject.toml."""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    package = json.loads((ROOT / "js" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "js" / "package-lock.json").read_text(encoding="utf-8"))
    assert package["version"] == version
    assert lock["version"] == version
    assert lock["packages"][""]["version"] == version
