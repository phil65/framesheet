"""Input handling: files, stdin snippets and URLs."""

from dataclasses import dataclass
import http.client
import math
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING
import urllib.request
import xml.etree.ElementTree as ET

from framesheet import media


if TYPE_CHECKING:
    from framesheet.models import SourceKind


DEFAULT_HTML_SIZE = (1280, 720)
DEFAULT_SVG_SIZE = (960, 540)
_UNIT_PX: dict[str, float] = {
    "": 1.0,
    "px": 1.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "q": 96.0 / 101.6,
    "pt": 96.0 / 72.0,
    "pc": 16.0,
}
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(px|in|cm|mm|q|pt|pc)?\s*$", re.IGNORECASE)


@dataclass
class Source:
    """A resolved input."""

    label: str
    """What the user passed (path, ``-`` or URL)."""
    kind: SourceKind
    url: str
    """What the browser navigates to."""
    text: str | None
    """Source text if available locally (used for static checks and size detection)."""
    body: str | None = None
    """Markup given as text, served at ``url`` (files and URLs are loaded by the browser)."""
    media: bytes | None = None
    """Video/animated image bytes (``kind == "video"``), served to the wrapper page."""
    container: str | None = None
    """Video container (``mp4``, ``webm``, ``gif``, ...) for video sources."""


VIDEO_ORIGIN = "https://framesheet.invalid"
"""Video wrapper pages, media and markup given as text are served from this virtual (secure)
origin, never from disk: unlike a ``file://`` page, it can't show local files."""
VIDEO_PAGE = (
    "<!DOCTYPE html><html><head><meta charset='utf-8'><title>framesheet video</title>"
    "</head><body></body></html>"
)


def video_source(label: str, data: bytes, container: str | None = None) -> Source:
    """A video/animated image, played in a wrapper page on :data:`VIDEO_ORIGIN`."""
    kind = media.sniff(data) or container
    if kind is None:
        msg = f"Not a supported video or animated image: {label}"
        raise ValueError(msg)
    return Source(
        label=label, kind="video", url=f"{VIDEO_ORIGIN}/video.html", text=None, media=data,
        container=kind,
    )  # fmt: skip


def _video_ext(name: str) -> str | None:
    return media.VIDEO_EXTENSIONS.get(Path(name.split("?", maxsplit=1)[0]).suffix.lower())


_PROLOG = re.compile(r"\s*(?:<\?xml.*?\?>|<!--.*?-->)", re.S)


def looks_like_svg(text: str) -> bool:
    """Whether the first element (after BOM, XML declaration and comments) is ``<svg>``.

    Leading comments count at any length (license headers can exceed a few KB).
    """
    pos = 1 if text.startswith("\ufeff") else 0
    while match := _PROLOG.match(text, pos):
        pos = match.end()
    head = text[pos : pos + 64].lstrip().lower()
    return head.startswith(("<svg", "<!doctype svg"))


def resolve(source: str | Path, workdir: Path) -> Source:
    """Turn a path, ``-`` (stdin) or URL into a :class:`Source`.

    Stdin snippets are also written to ``workdir``.
    """
    if isinstance(source, str) and source == "-":
        text = sys.stdin.read()
        return snippet(text, workdir, label="-")
    if isinstance(source, str) and re.match(r"^https?://", source):
        if container := _video_ext(source):
            return video_source(source, fetch_bytes(source), container)
        text = fetch_text(source)
        by_name = source.split("?")[0].lower().endswith(".svg")
        is_svg = by_name or bool(text and looks_like_svg(text))
        kind: SourceKind = "svg" if is_svg else "html"
        return Source(label=source, kind=kind, url=source, text=text)
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        msg = f"Input not found: {source}"
        raise FileNotFoundError(msg)
    with path.open("rb") as fh:
        head = fh.read(64)
    if (container := _video_ext(path.name)) or media.sniff(head):
        return video_source(str(source), path.read_bytes(), container)
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".svg":
        kind = "svg"
    elif path.suffix.lower() in {".html", ".htm", ".xhtml"}:
        kind = "html"
    else:
        kind = "svg" if looks_like_svg(text) else "html"
    return Source(label=str(source), kind=kind, url=path.as_uri(), text=text)


def fetch_text(url: str, timeout: float = 15.0) -> str | None:
    """Best-effort download of a URL's body (for static checks and SVG size detection)."""
    request = urllib.request.Request(url, headers={"User-Agent": "framesheet"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except OSError, ValueError, http.client.HTTPException:
        return None


def fetch_bytes(url: str, timeout: float = 60.0) -> bytes:
    """Download a video URL (errors are raised: there is nothing to inspect without it)."""
    request = urllib.request.Request(url, headers={"User-Agent": "framesheet"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        msg = f"Cannot download {url}: {exc}"
        raise FileNotFoundError(msg) from None


def snippet(text: str, workdir: Path, *, label: str = "<snippet>") -> Source:
    """Wrap an in-memory SVG/HTML snippet as a source (a copy is written to ``workdir``)."""
    kind: SourceKind = "svg" if looks_like_svg(text) else "html"
    if kind == "html" and "<html" not in text.lower():
        text = (
            f"<!DOCTYPE html>\n<html><head><meta charset='utf-8'></head><body>{text}</body></html>"
        )
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / f"input.{kind}"
    path.write_text(text, encoding="utf-8")
    return Source(label=label, kind=kind, url=f"{VIDEO_ORIGIN}/{path.name}", text=text, body=text)


def _length(value: str | None) -> float | None:
    if value is None:
        return None
    match = _LENGTH.match(value)
    if not match:
        return None
    return float(match.group(1)) * _UNIT_PX[(match.group(2) or "").lower()]


def _number(value: str) -> float:
    """A viewBox number; NaN if invalid or not finite (NaN fails every ``> 0`` check)."""
    try:
        number = float(value)
    except ValueError:
        return math.nan
    return number if math.isfinite(number) else math.nan


def svg_size(text: str) -> tuple[int, int] | None:
    """Intrinsic size of an SVG: absolute width/height attributes, else the viewBox."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    width, height = _length(root.get("width")), _length(root.get("height"))
    box = [_number(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if v]
    if len(box) == 4 and box[2] > 0 and box[3] > 0:  # noqa: PLR2004
        vb_w, vb_h = box[2], box[3]
        if width and not height:
            height = width * vb_h / vb_w
        elif height and not width:
            width = height * vb_w / vb_h
        width, height = width or vb_w, height or vb_h
    if width and height:
        return max(1, round(width)), max(1, round(height))
    return None


def default_size(src: Source) -> tuple[int, int]:
    if src.kind == "svg" and src.text and (size := svg_size(src.text)):
        return size
    return DEFAULT_SVG_SIZE if src.kind == "svg" else DEFAULT_HTML_SIZE


def parse_size(value: str) -> tuple[int, int]:
    """Parse ``WxH`` (e.g. ``1280x720``)."""
    match = re.fullmatch(r"\s*(\d+)\s*[xX*]\s*(\d+)\s*", value)
    if not match or not (int(match.group(1)) > 0 and int(match.group(2)) > 0):
        msg = f"Invalid size {value!r}; expected WIDTHxHEIGHT (both > 0), e.g. 1280x720"
        raise ValueError(msg)
    return int(match.group(1)), int(match.group(2))
