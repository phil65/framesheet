"""End-to-end tests: real Chromium, deliberately flawed fixtures."""

import json

from PIL import Image
import pytest

import framesheet
from framesheet import compose
from tests.conftest import FIXTURES


def _codes(result, check: str | None = None) -> set[str]:
    return {f.code for f in result.findings if check is None or f.check == check}


def test_parked_dot_before_positive_begin(inspected):
    result = inspected("parked_dot.svg")
    assert {"positive-begin", "parked-at-origin"} <= _codes(result)
    parked = next(f for f in result.findings if f.code == "parked-at-origin")
    assert parked.element == "circle#dot"
    assert parked.times is not None
    assert parked.times[0] == 0.0
    assert all(t < 1.0 for t in parked.times)  # moves onto its path once begin=1s fires
    # Duration = 1s warm-up + 2s loop period.
    assert result.duration.seconds == pytest.approx(3.0)
    assert result.duration.method == "detected"


def test_text_overflowing_its_card(inspected):
    result = inspected("text_overflow.svg")
    finding = next(f for f in result.findings if f.code == "text-overflow")
    assert finding.element is not None
    assert finding.element.startswith("text#label")
    assert "rect#card" in finding.message


def test_element_flying_outside_viewbox_mid_animation(inspected):
    result = inspected("fly_out.svg")
    finding = next(f for f in result.findings if f.code == "outside-bounds")
    assert finding.element == "rect#box"
    assert finding.times is not None
    assert 0.0 not in finding.times  # inside at the start ...
    assert any(0.8 <= t <= 1.2 for t in finding.times)  # ... outside mid-cycle
    assert result.loop.seamless is True


def test_non_seamless_loop(inspected):
    result = inspected("non_seamless.svg")
    assert "non-seamless-loop" in _codes(result)
    assert result.loop.checked
    assert result.loop.seamless is False
    assert result.loop.seam_ratio is not None
    assert result.loop.step_ratio is not None
    assert result.loop.seam_ratio > result.loop.step_ratio


def test_css_rotation_without_transform_box(inspected):
    result = inspected("rotate_no_box.svg")
    assert "transform-without-box" in _codes(result, "static")
    assert "svg-transform-box" in _codes(result, "render")
    # The square swings around (0,0) and leaves the canvas: visible in geometry too.
    assert "outside-bounds" in _codes(result)


def test_raf_canvas_animation_is_frame_accurate(inspected):
    result = inspected("raf_canvas.html")
    assert result.duration.method == "fallback"
    assert "js-driven-motion" in _codes(result)
    assert "--duration" in result.loop.detail
    assert any(f.changed_ratio > 0 for f in result.frames[1:])


def test_raf_canvas_position_matches_virtual_time(tmp_path):
    result = framesheet.inspect(
        FIXTURES / "raf_canvas.html", frames=3, duration=2.0, at=1.0, out=tmp_path, heat_frames=0
    )
    full = Image.open(result.images.full).convert("RGB")
    # The dot is at x = 320 + 220*cos(pi*t): at t=1.0s it is leftmost, centred on x=100.
    green = [x for x in range(640) if full.getpixel((x, 180))[1] > 150]
    assert green
    centre = (green[0] + green[-1]) / 2
    assert centre == pytest.approx(100, abs=4)


def test_clean_fixture_has_no_warnings(inspected):
    result = inspected("pipeline.svg")
    assert [f for f in result.findings if f.severity != "info"] == []
    assert result.duration.seconds == pytest.approx(4.0)  # LCM of 2s and 4s
    assert result.loop.seamless is True
    elements = {e.element for e in result.elements}
    assert "rect.pl-spin[4]" in elements


def test_web_animation_alternate_period(inspected):
    result = inspected("waapi.html")
    kinds = {a.kind for a in result.duration.animations}
    assert kinds == {"web-animation"}
    assert result.duration.seconds == pytest.approx(3.0)  # alternate: 2 x 1.5s
    assert result.loop.seamless is True


def test_finite_animation(inspected):
    result = inspected("finite.svg")
    assert result.duration.looping is False
    assert result.duration.seconds == pytest.approx(2.0)  # begin 0.5s + dur 1.5s
    assert result.loop.checked is False
    track = next(e for e in result.elements if e.element == "rect#bar")
    first, last = track.boxes[0], track.boxes[-1]
    assert first is None or first[2] < 1
    assert last is not None
    assert last[2] > 250


def test_html_text_overflow(inspected):
    result = inspected("html_overflow.html")
    finding = next(f for f in result.findings if f.code == "text-overflow")
    assert finding.element is not None
    assert finding.element.startswith("div.badge")


def test_sheet_geometry(inspected):
    result = inspected("fly_out.svg")
    sheet = Image.open(result.images.sheet)
    frames = len(result.times)
    assert frames == 12
    aspect = 400 / 200
    cols = compose.default_columns(frames, aspect)
    rows = -(-frames // cols)
    tile = compose.auto_tile(cols)
    pad, gap, label = compose.PAD, compose.GAP, compose.LABEL_H
    assert sheet.width == 2 * pad + cols * (tile + 2) + (cols - 1) * gap
    tile_h = round(tile / aspect)
    assert sheet.height == (
        compose.HEADER_H + 2 * pad + rows * (tile_h + 2 + label) + (rows - 1) * gap
    )
    assert sheet.width <= compose.MAX_SHEET_WIDTH
    # Last tile is one 60 fps frame before the cycle end.
    assert result.times[-1] == pytest.approx(2.0 - 1 / 60, abs=1e-3)


def test_custom_frames_and_columns(tmp_path):
    result = framesheet.inspect(
        FIXTURES / "fly_out.svg", frames=4, columns=4, tile=100, out=tmp_path, heat_frames=0
    )
    sheet = Image.open(result.images.sheet)
    assert len(result.times) == 4
    assert sheet.width == max(2 * compose.PAD + 4 * 102 + 3 * compose.GAP, 560)
    assert sheet.height == compose.HEADER_H + 2 * compose.PAD + 50 + 2 + compose.LABEL_H


def test_report_json_and_paths(inspected):
    result = inspected("parked_dot.svg")
    for path in (result.images.full, result.images.sheet, result.images.heatmap):
        assert path.is_file()
    data = json.loads(result.images.report.read_text())
    assert data["duration"]["seconds"] == pytest.approx(3.0)
    assert len(data["frames"]) == len(result.times)
    full = Image.open(result.images.full)
    assert full.size == (400, 200)


def test_deterministic_output(tmp_path):
    a = framesheet.inspect(FIXTURES / "pipeline.svg", out=tmp_path / "a")
    b = framesheet.inspect(FIXTURES / "pipeline.svg", out=tmp_path / "b")
    for name in ("full", "sheet", "heatmap"):
        assert getattr(a.images, name).read_bytes() == getattr(b.images, name).read_bytes(), name


def test_deterministic_js_driven_output(tmp_path):
    """rAF/canvas frames depend on the fake clock's tick origin: it must not drift."""
    runs = [
        framesheet.inspect(
            FIXTURES / "raf_canvas.html", frames=4, heat_frames=0, out=tmp_path / name
        )
        for name in ("a", "b")
    ]
    a, b = (r.images.sheet.read_bytes() for r in runs)
    assert a == b
    assert [f.changed_ratio for f in runs[0].frames] == [f.changed_ratio for f in runs[1].frames]


def test_local_files_belong_to_input_files_only(tmp_path):
    # A file shows the images and frames next to it, markup given as text shows no local files.
    red = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80">'
        '<rect width="80" height="80" fill="red"/></svg>'
    )
    (tmp_path / "red.svg").write_text(red, encoding="utf-8")
    (tmp_path / "red.html").write_text("<body style='background: red'>", encoding="utf-8")
    page = "<!DOCTYPE html><img src='{0}red.svg'><iframe src='{0}red.html'></iframe>"
    path = tmp_path / "page.html"
    path.write_text(page.format(""), encoding="utf-8")

    def red_pixels(source, out: str) -> int:
        result = framesheet.inspect(
            source, frames=2, heat_frames=0, size=(500, 200), out=tmp_path / out
        )
        with Image.open(result.images.full) as image:
            return sum(n for n, c in image.getcolors(500 * 200) or [] if c == (255, 0, 0))

    assert red_pixels(path, "file") > 80 * 80 * 2  # the image and the frame
    assert red_pixels(page.format(f"{tmp_path.as_uri()}/"), "text") == 0


def test_snippet_and_size(tmp_path):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><title>x</title>'
        '<rect width="100" height="50" fill="red"/></svg>'
    )
    result = framesheet.inspect(svg, out=tmp_path, size=(200, 100), frames=2, heat_frames=0)
    assert result.kind == "svg"
    assert result.viewport == (200, 100)
    assert "no-motion" in _codes(result)
    assert Image.open(result.images.full).size == (200, 100)


def test_small_svg_is_auto_scaled(tmp_path):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><title>i</title>'
        '<circle cx="12" cy="12" r="8"/></svg>'
    )
    result = framesheet.inspect(svg, out=tmp_path, frames=2, heat_frames=0)
    assert result.device_scale_factor > 1
    full = Image.open(result.images.full)
    assert full.width == round(24 * result.device_scale_factor)


def test_negative_at_is_rejected(tmp_path):
    # Regression: at < 0 surfaced as "Cannot seek backwards" from the session.
    with pytest.raises(ValueError, match="at must be >= 0"):
        framesheet.inspect(FIXTURES / "pipeline.svg", out=tmp_path, at=-1)


def test_centered_viewbox_origin_is_not_false_parked(tmp_path):
    # Regression (#15): a pulsing element centred on (0,0) in viewBox="-100 -100 200 200"
    # is intended, whereas an element that parks at (0,0) and later moves away is still flagged.
    centered = tmp_path / "centered.svg"
    centered.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-100 -100 200 200"><title>x</title>'
        '<circle r="15" fill="red">'
        '<animate attributeName="r" values="15;10;15" dur="2s" repeatCount="indefinite"/>'
        "</circle></svg>",
        encoding="utf-8",
    )
    r_ok = framesheet.inspect(centered, frames=4, heat_frames=0, out=tmp_path / "ok")
    assert "parked-at-origin" not in _codes(r_ok)

    ripple = centered.read_text("utf-8").replace("15;10;15", "5;90")  # no longer small
    r_ripple = framesheet.inspect(ripple, frames=4, heat_frames=0, out=tmp_path / "ripple")
    assert "parked-at-origin" not in _codes(r_ripple)

    parked = tmp_path / "centered_parked.svg"
    parked.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-100 -100 200 200"><title>x</title>'
        '<defs><path id="p" d="M 40 40 L 80 80"/></defs>'
        '<circle id="dot" r="8" fill="red">'
        '<animateMotion dur="2s" begin="1s" repeatCount="indefinite">'
        '<mpath href="#p"/></animateMotion>'
        "</circle></svg>",
        encoding="utf-8",
    )
    r_bad = framesheet.inspect(parked, frames=4, heat_frames=0, out=tmp_path / "bad")
    assert "parked-at-origin" in _codes(r_bad)


def test_keep_frames_cleans_stale_frames_from_previous_run(tmp_path):
    # Regression (#24): re-running --keep-frames with fewer frames must remove old frame_*.png
    # while preserving unrelated files in frames/.
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><title>x</title>'
        '<path d="M9 9h7v7z"/></svg>'
    )
    out = tmp_path / "out"
    framesheet.inspect(svg, frames=6, heat_frames=0, keep_frames=True, out=out)
    other = out / "frames" / "notes.txt"
    other.write_text("keep me", encoding="utf-8")
    (out / "frames" / "frame_final.png").write_bytes(b"not one of ours")
    framesheet.inspect(svg, frames=3, heat_frames=0, keep_frames=True, out=out)
    assert sorted(p.name for p in (out / "frames").iterdir()) == [
        "frame_000.png",
        "frame_001.png",
        "frame_002.png",
        "frame_final.png",
        "notes.txt",
    ]


def test_lazy_image_below_fold_does_not_hang(tmp_path):
    # Regression (#2): off-screen loading="lazy" images never complete and used to hang forever.
    html = (
        "<!doctype html>"
        "<style>@keyframes a{to{transform:translateX(200px)}}"
        "#b{width:40px;height:40px;background:red;animation:a 1s linear infinite}</style>"
        '<div id="b"></div><div style="height:6000px"></div>'
        '<img loading="lazy" width="50" height="50" '
        "src=\"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'/>\">"
    )
    page = tmp_path / "lazy.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, frames=4, heat_frames=0, timeout=5.0, out=tmp_path / "out")
    assert result.duration.seconds == pytest.approx(1.0)
    assert any(f.changed_ratio > 0 for f in result.frames[1:])


def test_hanging_image_respects_timeout(tmp_path):
    # Regression (#2): an image whose server never responds must hit timeout instead of hanging.
    import http.server
    import threading

    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    release = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/hang.png":
                release.wait(10)
                return
            body = (
                b"<!doctype html><script>"
                b"window.addEventListener('load',()=>{const i=new Image();i.src='/hang.png';"
                b"document.body.appendChild(i);});</script>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(PlaywrightTimeoutError):
            framesheet.inspect(
                f"http://127.0.0.1:{port}/",
                frames=2,
                heat_frames=0,
                timeout=1.0,
                out=tmp_path / "out",
            )
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_scroll_driven_animation_does_not_crash(tmp_path):
    # Regression (#3): ScrollTimeline/ViewTimeline animations reject numeric currentTime.
    html = (
        "<!doctype html>"
        "<style>@keyframes grow{from{width:0}to{width:100%}}"
        "#bar{position:fixed;top:0;left:0;height:8px;background:red;"
        "animation:grow linear;animation-timeline:scroll()}</style>"
        '<div id="bar"></div><div style="height:3000px">text</div>'
    )
    page = tmp_path / "scroll.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, frames=4, heat_frames=0, out=tmp_path / "out")
    assert result.images.sheet.is_file()
    assert result.duration.animations == []


def test_animation_paused_playback_rate_and_reverse(tmp_path):
    # Regression (#4): paused animations stay still; playbackRate and reverse() are respected.
    html = (
        "<!doctype html>"
        "<style>@keyframes a{to{transform:translateX(400px)}}"
        "div{width:40px;height:40px;background:red;margin:0 0 9px}"
        "#paused{animation:a 2s linear infinite paused}</style>"
        '<div id="paused"></div><div id="rate1"></div>'
        '<div id="rate2"></div><div id="reversed"></div>'
        "<script>"
        "const k=[{transform:'none'},{transform:'translateX(400px)'}];"
        "const o={duration:2000,fill:'both'};"
        "rate1.animate(k,o); rate2.animate(k,o).playbackRate=2; reversed.animate(k,o).reverse();"
        "</script>"
    )
    page = tmp_path / "state.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, frames=5, heat_frames=0, out=tmp_path / "out")
    # Paused animation is excluded from timings, so duration is 2s (rate1 & reversed), not infinite.
    assert result.duration.looping is False
    assert result.duration.seconds == pytest.approx(2.0)
    by_el = {e.element: [round(b[0]) for b in e.boxes if b] for e in result.elements}
    assert "div#paused" not in by_el
    assert by_el["div#rate1"][0] < by_el["div#rate1"][2] < by_el["div#rate1"][-1]
    # rate2 (duration 2s at rate 2 -> finishes at 1.0s) reaches x=408 by frame 2 (t=1.0s).
    assert by_el["div#rate2"][2] == pytest.approx(408, abs=2)
    assert by_el["div#rate2"][3] == pytest.approx(408, abs=2)
    # reversed starts at x=408 and moves left toward x=8.
    assert by_el["div#reversed"][0] == pytest.approx(408, abs=2)
    assert by_el["div#reversed"][2] == pytest.approx(208, abs=2)
    assert by_el["div#reversed"][-1] < 30


def test_animation_onfinish_and_finished_promise_fire(tmp_path):
    # Regression (#5): seek() calls finish() past endTime so onfinish and await finished run.
    html = (
        "<!doctype html><style>div{width:40px;height:40px;background:red;margin:0 0 9px}</style>"
        '<div id="one"></div><div id="two"></div><div id="three"></div>'
        "<script>"
        "const k=[{transform:'none'},{transform:'translateX(400px)'}],o={duration:500,fill:'both'};"
        "const a=one.animate(k,o);"
        "a.onfinish=()=>{three.style.transform='translateX(300px)'};"
        "(async()=>{await a.finished; two.animate(k,o)})();"
        "</script>"
    )
    page = tmp_path / "steps.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, duration=1.6, frames=9, heat_frames=0, out=tmp_path / "out")
    by_el = {e.element: [round(b[0]) for b in e.boxes if b] for e in result.elements}
    assert "div#two" in by_el
    assert "div#three" in by_el
    assert by_el["div#three"][-1] == pytest.approx(308, abs=2)
    assert by_el["div#two"][-1] == pytest.approx(408, abs=2)


def test_chained_animationend_is_deterministic(tmp_path):
    # Regression (#6): animation started from animationend must be pinned at its first frame.
    html = (
        "<!doctype html><style>@keyframes a{to{transform:translateX(400px)}}"
        "div{width:40px;height:40px;background:red}"
        "#one,#two.go{animation:a .5s linear both}</style>"
        '<div id="one"></div><div id="two"></div>'
        "<script>one.addEventListener('animationend',()=>two.classList.add('go'))</script>"
    )
    page = tmp_path / "chain.html"
    page.write_text(html, encoding="utf-8")
    a = framesheet.inspect(
        page, duration=1.6, frames=9, heat_frames=0, keep_frames=True, out=tmp_path / "a"
    )
    framesheet.inspect(
        page, duration=1.6, frames=9, heat_frames=0, keep_frames=True, out=tmp_path / "b"
    )
    assert (tmp_path / "a" / "frames" / "frame_003.png").read_bytes() == (
        tmp_path / "b" / "frames" / "frame_003.png"
    ).read_bytes()
    two = next(e for e in a.elements if e.element == "div#two")
    xs = [round(box[0]) for box in two.boxes if box]
    assert xs == sorted(xs)  # monotonic, never jumps backward on frame 4


def test_staggered_delays_intro_and_long_period_are_not_false_loop_jumps(tmp_path):
    # Regression (#8): staggered delays, finite intro + loop, and >60s period must not
    # trigger false non-seamless-loop warnings.
    rm = "@media (prefers-reduced-motion:reduce){*{animation:none}}"
    dots = tmp_path / "dots.html"
    dots.write_text(
        f"<!doctype html><style>{rm} @keyframes p{{0%,100%{{transform:scale(1)}}"
        "50%{transform:scale(2)}} i{display:inline-block;width:60px;height:60px;margin:60px;"
        "background:red;animation:p 1.2s ease-in-out infinite}</style>"
        '<i></i><i style="animation-delay:.2s"></i><i style="animation-delay:.4s"></i>',
        encoding="utf-8",
    )
    r_dots = framesheet.inspect(dots, frames=6, heat_frames=0, out=tmp_path / "out_dots")
    assert r_dots.loop.checked is True
    assert r_dots.loop.seamless is True
    assert "non-seamless-loop" not in _codes(r_dots)

    intro = tmp_path / "intro.html"
    intro.write_text(
        f"<!doctype html><style>{rm} @keyframes r{{to{{transform:rotate(1turn)}}}}"
        " @keyframes f{from{opacity:0}}"
        "#s{width:160px;height:100px;margin:80px;background:linear-gradient(red,blue);"
        "animation:r 2.2s linear infinite} h1{font-size:90px;animation:f 3s both}</style>"
        '<div id="s"></div><h1>Hello</h1>',
        encoding="utf-8",
    )
    r_intro = framesheet.inspect(intro, frames=6, heat_frames=0, out=tmp_path / "out_intro")
    assert r_intro.loop.checked is True
    assert r_intro.loop.seamless is True
    assert "non-seamless-loop" not in _codes(r_intro)

    slow = tmp_path / "slow.html"
    slow.write_text(
        f"<!doctype html><style>{rm} @keyframes r{{to{{transform:rotate(1turn)}}}}"
        "#s{width:300px;height:200px;margin:80px;background:linear-gradient(red,blue);"
        'animation:r 100s linear infinite}</style><div id="s"></div>',
        encoding="utf-8",
    )
    r_slow = framesheet.inspect(slow, frames=4, heat_frames=0, out=tmp_path / "out_slow")
    assert r_slow.loop.checked is False
    assert "non-seamless-loop" not in _codes(r_slow)


def test_jump_of_a_loop_with_another_start_is_found(tmp_path):
    # The boxes restart at 1 s and 1.5 s: only the first one jumps, in the middle of the cycle
    page = (
        "<!doctype html><style>@media (prefers-reduced-motion:reduce){*{animation:none}}"
        "@keyframes m{to{transform:translateX(600px)}} @keyframes p{50%{opacity:.2}}"
        "i{display:block;width:90px;height:90px;margin:20px;background:red}"
        "#a{animation:m 1s linear infinite} #b{animation:p 1s linear .5s infinite}</style>"
        "<i id=a></i><i id=b></i>"
    )
    result = framesheet.inspect(page, frames=4, heat_frames=0, out=tmp_path)
    assert result.loop.seamless is False
    [jump] = [f for f in result.findings if f.code == "non-seamless-loop"]
    assert jump.times == [0.99, 1.0001]


def test_short_jumping_loop_295ms_is_detected(tmp_path):
    # Regression (#18): a 295 ms jumping loop must not round to 300 ms and look seamless.
    svg = tmp_path / "l295.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 100" width="400" height="100">'
        '<title>x</title><rect y="20" width="60" height="60" fill="red">'
        '<animate attributeName="x" values="0;340" dur="295ms" repeatCount="indefinite"/>'
        "</rect></svg>",
        encoding="utf-8",
    )
    r = framesheet.inspect(svg, frames=4, heat_frames=0, out=tmp_path / "out")
    assert r.duration.seconds == pytest.approx(0.295)
    assert r.loop.checked is True
    assert r.loop.seamless is False
    assert "non-seamless-loop" in _codes(r)


@pytest.mark.parametrize("hidden", ['<div style="display:none">', "<details><summary>x</summary>"])
def test_lazy_image_that_is_not_rendered_does_not_time_out(tmp_path, hidden):
    # A lazy image in a closed tab, dialog or <details> never loads and has no box.
    html = (
        "<!doctype html>"
        "<style>@keyframes a{to{transform:translateX(200px)}}"
        "#b{width:40px;height:40px;background:red;animation:a 1s linear infinite}</style>"
        f'<div id="b"></div>{hidden}<img loading="lazy" width="50" height="50" '
        "src=\"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'/>\">"
    )
    page = tmp_path / "hidden.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, frames=2, heat_frames=0, timeout=5.0, out=tmp_path / "out")
    assert result.duration.seconds == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # started again after its end (each new run begins at the first sample that sees it)
        ("a.onfinish=()=>a.play()", [8, 168, 328, 8, 168, 328, 8, 168]),
        ("a.onfinish=()=>a.reverse()", [8, 168, 328, 408, 248, 88, 8, 168]),
        ("setTimeout(()=>a.play(),1000)", [8, 168, 328, 408, 408, 8, 168, 328]),
        # changed on the way: goes on from the current position
        ("setTimeout(()=>a.reverse(),300)", [8, 168, 328, 168, 8, 8, 8, 8]),
        ("setTimeout(()=>{a.playbackRate=.5},100)", [8, 168, 248, 328, 408, 408, 408, 408]),
        (
            "a.pause();a.currentTime=250;setTimeout(()=>a.play(),300)",
            [208, 208, 208, 368, 408, 408, 408, 408],
        ),
    ],
)
def test_animation_controlled_by_the_page(tmp_path, script, expected):
    html = (
        "<!doctype html><style>div{width:40px;height:40px;background:red}</style>"
        '<div id="x"></div><script>'
        "const a=x.animate([{transform:'none'},{transform:'translateX(400px)'}],"
        f"{{duration:500,fill:'both'}});{script}</script>"
    )
    page = tmp_path / "control.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(page, duration=1.6, frames=9, heat_frames=0, out=tmp_path / "out")
    boxes = next(e for e in result.elements if e.element == "div#x").boxes
    xs = [round(box[0]) for box in boxes if box]
    assert xs[:-1] == pytest.approx(expected, abs=2)  # every 0.2 s; the last tile is not


def _red_x(path) -> int | None:
    """Left edge of the red shape in a frame, or None."""
    image = Image.open(path).convert("RGB")
    box = image.getchannel("G").point(lambda v: 255 if v < 128 else 0).getbbox()
    return box[0] if box else None


@pytest.mark.parametrize(
    "script",
    [
        "setTimeout(insert,400)",
        # in an event handler, i.e. while framesheet waits for the frame
        "h.animate([{opacity:0},{opacity:1}],400).onfinish=insert",
    ],
)
def test_smil_in_inserted_svg_starts_at_its_insertion(tmp_path, script):
    # The timeline of an <svg> starts when it is inserted, not at t=0.
    html = (
        "<!doctype html><style>body{margin:0}svg{display:block}</style><div id='h'></div><script>"
        'function insert(){h.innerHTML=\'<svg width="400" height="40">'
        '<rect width="40" height="40" fill="red"><animate attributeName="x" from="0" to="300" '
        'dur="1s" fill="freeze"/></rect></svg>\'}'
        f"{script}</script>"
    )
    page = tmp_path / "inserted.html"
    page.write_text(html, encoding="utf-8")
    result = framesheet.inspect(
        page, duration=1.6, frames=9, heat_frames=0, keep_frames=True, out=tmp_path / "out"
    )
    xs = [_red_x(frame.path) for frame in result.frames]
    assert xs[:2] == [None, None]
    assert xs[2:-1] == pytest.approx([0, 60, 120, 180, 240, 300], abs=2)


_TOAST = '<div id="toast" style="position:absolute;left:{x}px;width:90px;height:20px">Saved</div>'


def test_elements_added_by_a_script_are_checked(tmp_path):
    page = tmp_path / "toast.html"
    page.write_text(
        "<!doctype html><style>body{margin:0}</style><p>a</p><script>setTimeout(()=>"
        f"document.body.insertAdjacentHTML('beforeend','{_TOAST.format(x=350)}<p>b</p>'),100)"
        "</script>",
        encoding="utf-8",
    )
    result = framesheet.inspect(
        page, size=(400, 300), duration=1, frames=3, heat_frames=0, out=tmp_path / "out"
    )
    finding = next(f for f in result.findings if f.code == "outside-bounds")
    assert finding.element == 'div#toast "Saved"'
    assert finding.times == result.times[1:]
    by_el = {e.element: e.boxes for e in result.elements}
    toast = by_el['div#toast "Saved"']
    assert [box and (box[0], box[2]) for box in toast] == [None, (350, 90), (350, 90)]
    assert 'p[2] "b"' in by_el  # numbered after the ones that were there at load


def test_elements_rendered_anew_for_every_frame_are_one_element(tmp_path):
    page = tmp_path / "render.html"
    toast = _TOAST.format(x="${350+n}")
    page.write_text(
        "<!doctype html><style>body{margin:0}</style><div id='h'></div><script>let n=0;"
        f"const draw=()=>{{h.innerHTML=`<section>{toast}</section>`;n+=10}};"
        "draw();setInterval(draw,300)</script>",
        encoding="utf-8",
    )
    result = framesheet.inspect(
        page, size=(400, 300), duration=1, frames=5, heat_frames=0, out=tmp_path / "out"
    )
    outside = [f for f in result.findings if f.code == "outside-bounds"]
    assert [f.times for f in outside] == [result.times]
    track = next(e for e in result.elements if e.element == 'div#toast "Saved"')
    assert [box and box[0] for box in track.boxes] == [350, 350, 360, 370, 380]


_H1 = '<h1 id="{id}" style="margin:0;font:700 48px/{lh} sans-serif;{css}">Typo<b>graphy</b></h1>'


def test_small_line_height_is_no_text_overflow(tmp_path):
    # The font box is higher than a line with line-height: 1, but nothing is cut off.
    page = tmp_path / "headings.html"
    page.write_text(
        "<!doctype html>"
        + _H1.format(id="one", lh="1", css="")
        + _H1.format(id="less", lh=".9", css="transform:scale(.5)")
        + _H1.format(id="low", lh="1", css="height:30px")
        + _H1.format(id="cut", lh="1", css="overflow:hidden;height:44px"),
        encoding="utf-8",
    )
    result = framesheet.inspect(page, frames=2, heat_frames=0, out=tmp_path / "out")
    overflow = [f.element for f in result.findings if f.code == "text-overflow"]
    assert overflow == ["h1#low", "h1#cut"]


def test_references_to_ids_that_a_script_adds_are_not_broken(tmp_path):
    page = tmp_path / "sprite.html"
    page.write_text(
        "<!doctype html><svg width='50' height='50'><use href='#early'/><use href='#late'/>"
        "<use href='#gone'/></svg><script>const add=(id)=>document.body.insertAdjacentHTML("
        "'beforeend',`<svg width='0' height='0'><symbol id='${id}'><path d=''/></symbol></svg>`);"
        "add('early');setTimeout(()=>{early.remove();add('late')},500)</script>",
        encoding="utf-8",
    )
    result = framesheet.inspect(page, duration=1, frames=3, heat_frames=0, out=tmp_path / "out")
    broken = [f.message for f in result.findings if f.code == "broken-ref"]
    assert broken == ["Broken internal reference '#gone' (no matching id)."]
