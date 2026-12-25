"""CLI smoke tests."""

import json
import re

import pytest
from typer.testing import CliRunner

from framesheet.cli import app
from framesheet.render import INSTALL_HINT
from tests.conftest import FIXTURES


class _Runner(CliRunner):
    """Skips the test when the CLI reports a missing Chromium (exit 2)."""

    def invoke(self, *args, **kwargs):
        result = super().invoke(*args, **kwargs)
        if result.exit_code == 2 and INSTALL_HINT in result.output:
            pytest.skip(INSTALL_HINT)
        return result


runner = _Runner()


def _plain(text: str) -> str:
    """`text` as plain words: no ANSI codes, box borders or line wraps.

    Typer styles its errors when FORCE_COLOR is set (as in CI) and wraps them in a box.
    """
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    return " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())


def test_inspect_summary(tmp_path):
    result = runner.invoke(
        app, ["inspect", str(FIXTURES / "non_seamless.svg"), "--out", str(tmp_path), "-n", "6"]
    )
    assert result.exit_code == 0, result.output
    assert "loop: NOT seamless" in result.output
    assert "non-seamless-loop" in result.output
    assert (tmp_path / "sheet.png").is_file()


def test_inspect_json_stdin(tmp_path):
    svg = (FIXTURES / "parked_dot.svg").read_text()
    result = runner.invoke(
        app, ["inspect", "-", "--json", "--out", str(tmp_path), "-n", "4"], input=svg
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["source"] == "-"
    assert any(f["code"] == "parked-at-origin" for f in data["findings"])


def test_errors_set_exit_code(tmp_path):
    bad = tmp_path / "bad.svg"
    bad.write_text('<svg xmlns="http://www.w3.org/2000/svg"><title>x</title></svg>')
    result = runner.invoke(app, ["inspect", str(bad), "--out", str(tmp_path / "o"), "-n", "2"])
    assert result.exit_code == 1
    assert "missing-viewbox" in result.output


def test_multiple_inputs_get_subdirs(tmp_path):
    result = runner.invoke(
        app,
        [
            "inspect",
            str(FIXTURES / "fly_out.svg"),
            str(FIXTURES / "finite.svg"),
            "--out",
            str(tmp_path),
            "-n",
            "3",
        ],
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "fly_out" / "report.json").is_file()
    assert (tmp_path / "finite" / "report.json").is_file()


def test_missing_file_and_bad_size(tmp_path):
    assert runner.invoke(app, ["inspect", str(tmp_path / "nope.svg")]).exit_code == 2
    result = runner.invoke(app, ["inspect", str(FIXTURES / "finite.svg"), "--size", "huge"])
    assert result.exit_code == 2
    # Regression: --size 0x0 crashed with a Playwright traceback (exit 1)
    result = runner.invoke(app, ["inspect", str(FIXTURES / "finite.svg"), "--size", "0x0"])
    assert result.exit_code == 2
    assert "both > 0" in _plain(result.output)


def test_negative_heat_frames_is_rejected(tmp_path):
    # Regression: Python treated a negative value like 0; the npm package rejects it
    result = runner.invoke(
        app,
        ["inspect", str(FIXTURES / "finite.svg"), "--out", str(tmp_path), "--heat-frames", "-1"],
    )
    assert result.exit_code == 2
    assert "heat_frames must be >= 0" in _plain(result.output)


def test_inputs_with_the_same_stem_get_separate_subdirs(tmp_path):
    # Regression: a/x.svg and b/x.svg both wrote to OUT/x, the second overwrote the first.
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x.svg").write_text((FIXTURES / "finite.svg").read_text())
    out = tmp_path / "out"
    result = runner.invoke(
        app,
        ["inspect", str(tmp_path / "a" / "x.svg"), str(tmp_path / "b" / "x.svg"), "--out",
         str(out), "-n", "2", "--json"],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    reports = json.loads(result.output)
    assert [r["images"]["report"] for r in reports] == [
        str(out / "x" / "report.json"),
        str(out / "x_2" / "report.json"),
    ]
    assert (out / "x" / "report.json").is_file()
    assert (out / "x_2" / "report.json").is_file()


def test_invalid_times_and_negative_at(tmp_path):
    result = runner.invoke(app, ["inspect", str(FIXTURES / "square.webm"), "--times", "1,x"])
    assert result.exit_code == 2
    assert "Invalid --times" in _plain(result.output)
    result = runner.invoke(
        app, ["inspect", str(FIXTURES / "finite.svg"), "--out", str(tmp_path), "--at", "-1"]
    )
    assert result.exit_code == 2
    assert "at must be >= 0" in _plain(result.output)


def test_parse_times():
    from framesheet.cli import _parse_times

    assert _parse_times(None) is None
    assert _parse_times(" marks ") == "marks"
    assert _parse_times("1.5, 3,") == [1.5, 3.0]


def test_install_browser_command(monkeypatch):
    import framesheet.cli

    monkeypatch.setattr(framesheet.cli, "install_browser", lambda: 0)
    assert runner.invoke(app, ["install-browser"]).exit_code == 0
    monkeypatch.setattr(framesheet.cli, "install_browser", lambda: 1)
    assert runner.invoke(app, ["install-browser"]).exit_code == 1


def test_missing_browser_exits_2(monkeypatch, tmp_path):
    import framesheet.core
    from framesheet.render import BrowserNotInstalledError

    def missing(*args, **kwargs):
        raise BrowserNotInstalledError

    monkeypatch.setattr(framesheet.core, "inspect", missing)
    result = CliRunner().invoke(app, ["inspect", str(FIXTURES / "finite.svg")])
    assert result.exit_code == 2
    assert "framesheet install-browser" in result.output


def test_invalid_scale_and_playwright_error_exit_2(monkeypatch, tmp_path):
    # Regression (#16): --scale <= 0 and Playwright errors must exit 2 without a traceback.
    from playwright.sync_api import Error as PlaywrightError

    for bad_scale in ("0", "-1"):
        result = runner.invoke(
            app,
            ["inspect", str(FIXTURES / "finite.svg"), "--scale", bad_scale, "--out", str(tmp_path)],
        )
        assert result.exit_code == 2
        assert "scale must be positive" in _plain(result.output)
        assert "Traceback" not in result.output

    import framesheet.core

    def fail_net(*args, **kwargs):
        msg = "Page.goto: net::ERR_CONNECTION_REFUSED at http://127.0.0.1:9/\nCall log:\n  - nav"
        raise PlaywrightError(msg)

    monkeypatch.setattr(framesheet.core, "inspect", fail_net)
    result = CliRunner().invoke(app, ["inspect", "http://127.0.0.1:9/"])
    assert result.exit_code == 2
    assert "ERR_CONNECTION_REFUSED" in result.output
    assert "Call log:" not in result.output
    assert "Traceback" not in result.output


def test_missing_input_continues_and_keeps_json_list_for_others(tmp_path):
    # Regression (#20): one missing input must not abort remaining inputs or drop --json output.
    for name in ("a", "c"):
        (tmp_path / f"{name}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9">'
            '<title>x</title><path d="M1 1h7v7z"/></svg>'
        )
    out = tmp_path / "all"
    result = runner.invoke(
        app,
        [
            "inspect",
            str(tmp_path / "a.svg"),
            str(tmp_path / "missing.svg"),
            str(tmp_path / "c.svg"),
            "--json",
            "-n",
            "2",
            "--heat-frames",
            "0",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 2
    assert (out / "a" / "report.json").is_file()
    assert (out / "c" / "report.json").is_file()
    reports = json.loads(result.stdout)
    assert isinstance(reports, list)
    assert len(reports) == 2
    assert "Input not found" in result.stderr


def test_error_messages_name_the_input_and_the_problem(tmp_path):
    svg = tmp_path / "a.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"/>')
    args = ["inspect", str(svg), "missing.svg", "--scale", "-1", "--json", "--out", str(tmp_path)]
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert f"error: {svg}: scale must be positive" in result.stderr
    assert json.loads(result.stdout) == []
    # the lines after the first one say what is wrong with the marks
    marks = tmp_path / "marks.json"
    marks.write_text('{"points": [{"t": "soon"}]}')
    video = str(FIXTURES / "square.webm")
    args = ["inspect", video, "--marks", str(marks), "--out", str(tmp_path / "video")]
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert "points.0.t" in result.stderr
