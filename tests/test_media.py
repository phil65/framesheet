"""Container probing (media.py) on synthetic and truncated inputs (no browser)."""

import io

from PIL import Image
import pytest

from framesheet import media
from tests.conftest import FIXTURES


def _frames() -> list[Image.Image]:
    return [Image.new("RGB", (33, 17), (i * 40, 0, 0)) for i in range(3)]


def _webp(**kwargs) -> bytes:
    buf = io.BytesIO()
    frames = _frames()
    frames[0].save(buf, "WEBP", **kwargs)
    return buf.getvalue()


def test_animated_webp():
    frames = _frames()
    buf = io.BytesIO()
    frames[0].save(
        buf, "WEBP", save_all=True, append_images=frames[1:], duration=[100, 200, 300], loop=0
    )
    probe = media.probe(buf.getvalue())
    assert (probe.container, probe.codec, probe.width, probe.height) == ("webp", "webp", 33, 17)
    assert (probe.frame_count, probe.duration) == (3, 0.6)
    assert probe.animated_image
    assert probe.mime == "image/webp"


@pytest.mark.parametrize("lossless", [True, False])
def test_still_webp(lossless):
    probe = media.probe(_webp(lossless=lossless))
    assert (probe.width, probe.height, probe.frame_count, probe.duration) == (33, 17, 1, None)


def test_sniff_variants():
    webm = (FIXTURES / "square.webm").read_bytes()
    assert media.sniff(webm) == "webm"
    assert media.sniff(webm[:4] + webm[4:64].replace(b"webm", b"xxxx")) == "mkv"
    mp4 = (FIXTURES / "square_h264.mp4").read_bytes()
    assert media.sniff(mp4) == "mp4"
    assert media.sniff(mp4[:8] + b"qt  " + mp4[12:]) == "mov"
    assert media.sniff(b"<svg/>") is None
    assert media.sniff(b"") is None


def test_truncated_containers_are_best_effort():
    # Headers cut short: no exception, unknown fields stay None.
    mp4 = media.probe((FIXTURES / "square_h264.mp4").read_bytes()[:200])
    assert (mp4.container, mp4.codec, mp4.width, mp4.fps) == ("mp4", None, None, None)
    webm = media.probe((FIXTURES / "square.webm").read_bytes()[:300])
    assert (webm.container, webm.codec, webm.width) == ("webm", None, None)
    gif = media.probe(b"GIF89a\x01")
    assert (gif.container, gif.width) == ("gif", None)


def test_container_hint_for_unsniffable_data():
    assert media.probe(b"\0" * 16, "mp4").container == "mp4"
