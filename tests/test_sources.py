"""Input resolution and the browser session lifecycle (no browser needed)."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from typing import TYPE_CHECKING, Any

import pytest

from framesheet import render, sources


if TYPE_CHECKING:
    from collections.abc import Iterator


# svg_size / default_size ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("svg", "size"),
    [
        ('<svg width="200" height="100"/>', (200, 100)),
        ('<svg viewBox="0 0 300 150"/>', (300, 150)),
        ('<svg width="600" viewBox="0 0 300 150"/>', (600, 300)),
        ('<svg height="50px" viewBox="0,0,300,150"/>', (100, 50)),
        ('<svg width="210mm" height="297mm" viewBox="0 0 210 297"/>', (794, 1123)),
        ('<svg width="10cm" height="5cm"/>', (378, 189)),
        ('<svg width="2in" height="1in"/>', (192, 96)),
        ('<svg width="72pt" height="6pc"/>', (96, 96)),
        ('<svg width="40Q" height="40q"/>', (38, 38)),
        ('<svg width="100%" viewBox="0 0 300 150"/>', (300, 150)),
        ("<svg/>", None),
        ("not xml", None),
    ],
)
def test_svg_size(svg, size):
    assert sources.svg_size(svg) == size


@pytest.mark.parametrize(
    "viewbox", ["0 0 100 auto", "0 0 1e999 10", "0 0 none", "a b c d", "0 0 nan 10"]
)
def test_svg_size_ignores_invalid_viewbox(viewbox):
    # Regression: float() on a non-numeric viewBox raised ValueError (and 1e999 an
    # OverflowError), so `framesheet inspect` failed on an SVG the browser renders.
    assert sources.svg_size(f'<svg viewBox="{viewbox}"/>') is None
    assert sources.svg_size(f'<svg width="40" height="30" viewBox="{viewbox}"/>') == (40, 30)


def test_svg_size_uses_valid_viewbox_size_despite_bad_origin():
    # Like the npm port: only the viewBox width/height have to be numbers.
    assert sources.svg_size('<svg viewBox="x 0 300 150"/>') == (300, 150)


def test_default_size(tmp_path):
    svg = sources.snippet('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 32"/>', tmp_path)
    assert svg.kind == "svg"
    assert sources.default_size(svg) == (64, 32)
    html = sources.snippet("<p>hi</p>", tmp_path)
    assert html.kind == "html"
    assert "<html>" in (html.text or "")
    assert sources.default_size(html) == sources.DEFAULT_HTML_SIZE


def test_snippet_accepts_relative_workdir(tmp_path, monkeypatch):
    # Regression (#11): relative workdir paths failed.
    from pathlib import Path

    monkeypatch.chdir(tmp_path)
    src = sources.snippet(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>', Path("out")
    )
    assert src.url == f"{sources.VIDEO_ORIGIN}/input.svg"
    assert (tmp_path / "out" / "input.svg").is_file()


def test_parse_size():
    assert sources.parse_size(" 1280 x 720 ") == (1280, 720)
    assert sources.parse_size("10X20") == (10, 20)
    with pytest.raises(ValueError, match="WIDTHxHEIGHT"):
        sources.parse_size("huge")
    # Regression: a zero size passed and Playwright failed later with a traceback
    for value in ("0x0", "0x720", "1280x0"):
        with pytest.raises(ValueError, match="both > 0"):
            sources.parse_size(value)


def test_looks_like_svg():
    assert sources.looks_like_svg('<?xml version="1.0"?>\n<!-- c --><svg/>')
    assert sources.looks_like_svg("<!DOCTYPE svg><svg/>")
    assert not sources.looks_like_svg("<!DOCTYPE html><html></html>")


def test_looks_like_svg_after_long_comment_and_bom():
    # Regression: only the first 4 KB were searched, so a long license comment made
    # an SVG snippet (stdin, markup string) an HTML page
    header = "<!--" + "license text " * 400 + "-->\n"
    assert sources.looks_like_svg(header + "<svg/>")
    assert sources.looks_like_svg('<?xml version="1.0"?>\n' + header + "<!-- c --><svg/>")
    assert sources.looks_like_svg("\ufeff<svg/>")
    assert not sources.looks_like_svg(header + "<html></html>")
    assert not sources.looks_like_svg("<!-- unclosed <svg/>")


# resolve --------------------------------------------------------------------------------


def test_resolve_files(tmp_path):
    svg = tmp_path / "a.svg"
    svg.write_text("<svg/>")
    html = tmp_path / "b.htm"
    html.write_text("<p>x</p>")
    other = tmp_path / "c.txt"
    other.write_text("<svg/>")
    assert sources.resolve(svg, tmp_path).kind == "svg"
    assert sources.resolve(str(html), tmp_path).kind == "html"
    assert sources.resolve(other, tmp_path).kind == "svg"  # sniffed from the content
    with pytest.raises(FileNotFoundError, match="Input not found"):
        sources.resolve(tmp_path / "missing.svg", tmp_path)


def test_resolve_video_by_magic_bytes(tmp_path):
    clip = tmp_path / "clip.bin"
    clip.write_bytes(b"GIF89a" + b"\0" * 32)
    src = sources.resolve(clip, tmp_path)
    assert (src.kind, src.container) == ("video", "gif")
    assert src.url.startswith(sources.VIDEO_ORIGIN)


# URLs -----------------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/truncated"):
            # Promises 1000 bytes, sends 5 and closes: http.client.IncompleteRead.
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"<svg ")
            return
        if self.path.startswith("/missing"):
            self.send_error(404)
            return
        body = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 4"/>'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_resolve_url(server, tmp_path):
    src = sources.resolve(f"{server}/drawing", tmp_path)
    assert (src.kind, src.url) == ("svg", f"{server}/drawing")
    assert sources.default_size(src) == (8, 4)
    assert sources.fetch_text(f"{server}/missing") is None


def test_fetch_survives_truncated_response(server):
    # Regression: IncompleteRead is an http.client.HTTPException, not an OSError, so the
    # "best effort" fetch_text crashed the inspection instead of returning None.
    assert sources.fetch_text(f"{server}/truncated") is None
    with pytest.raises(FileNotFoundError, match="Cannot download"):
        sources.fetch_bytes(f"{server}/truncated.webm")


# Session lifecycle ----------------------------------------------------------------------


class _FakeBrowser:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def new_context(self, **kwargs: Any) -> Any:
        msg = "context failed"
        raise RuntimeError(msg)

    def close(self) -> None:
        self.log.append("browser.close")


class _FakePlaywright:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.chromium = self

    def start(self) -> _FakePlaywright:
        return self

    def launch(self, **kwargs: Any) -> _FakeBrowser:
        return _FakeBrowser(self.log)

    def stop(self) -> None:
        self.log.append("pw.stop")


def test_session_cleans_up_when_setup_fails(monkeypatch, tmp_path):
    # Regression: an error after the launch (new_context / new_page) skipped __exit__,
    # leaking the Chromium process and the Playwright driver.
    import playwright.sync_api

    log: list[str] = []
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: _FakePlaywright(log))
    src = sources.snippet("<p>x</p>", tmp_path)
    session = render.Session(src, size=(100, 100))
    with pytest.raises(RuntimeError, match="context failed"), session:
        pass
    assert log == ["browser.close", "pw.stop"]


# Range requests (video media is served from bytes) --------------------------------------


class _Request:
    def __init__(self, range_header: str | None) -> None:
        self.headers = {"range": range_header} if range_header is not None else {}


class _Route:
    def __init__(self, range_header: str | None) -> None:
        self.request = _Request(range_header)
        self.response: dict[str, Any] = {}

    def fulfill(self, **kwargs: Any) -> None:
        self.response = kwargs


@pytest.mark.parametrize(
    ("header", "status", "body", "content_range"),
    [
        (None, 200, b"0123456789", None),
        ("bytes=2-5", 206, b"2345", "bytes 2-5/10"),
        ("bytes=7-", 206, b"789", "bytes 7-9/10"),
        ("bytes=8-99", 206, b"89", "bytes 8-9/10"),
        ("bytes=-4", 206, b"6789", "bytes 6-9/10"),
        ("bytes=-20", 206, b"0123456789", "bytes 0-9/10"),
        ("bytes=-0", 416, None, "bytes */10"),
        ("bytes=-", 200, b"0123456789", None),
        ("bytes=10-", 416, None, "bytes */10"),
        ("bytes=5-2", 416, None, "bytes */10"),
        ("items=1-2", 200, b"0123456789", None),
    ],
)
def test_serve_range_requests(header, status, body, content_range):
    route = _Route(header)
    render._serve(b"0123456789", "video/webm")(route)
    assert route.response["status"] == status
    assert route.response.get("body") == body
    assert route.response["headers"].get("Content-Range") == content_range


def test_install_browser_runs_playwright(monkeypatch):
    calls = []

    class _Done:
        returncode = 3

    def fake_run(cmd, check):
        calls.append(cmd)
        return _Done()

    monkeypatch.setattr(render.subprocess, "run", fake_run)
    assert render.install_browser() == 3
    assert calls[0][1:] == ["-m", "playwright", "install", "chromium"]
