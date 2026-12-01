"""Classifying ``<img>`` tags found in announcement HTML.

Announcements embed images as base64 ``data:`` URIs (pasted into the Quill
editor), and many of them also contain 1x1 transparent GIF spacers that are
leftovers from copy-pasting out of Word/Outlook. Spacers render as nothing on
the website, so they are dropped. Everything else is a visible image.
"""

from __future__ import annotations

import base64
import binascii
import re
import struct
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote, urljoin

from bs4 import Tag

# An image at most this many pixels in both dimensions is considered invisible.
SPACER_MAX_PX = 2
# Images up to this size are inline icons/emoji (e.g. pasted from Facebook or
# Gmail with alt="‼️"); they are replaced by their alt text.
ICON_MAX_PX = 32

# Formats Discord can display inside an embed.
_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}

_DATA_URI = re.compile(r"^data:(?P<mime>[\w.+-]+/[\w.+-]+)?(?P<params>(?:;[^;,]*)*?)(?P<b64>;base64)?,(?P<data>.*)$", re.S | re.I)
_CSS_PX = re.compile(r"(?:^|;)\s*(?P<prop>width|height)\s*:\s*(?P<value>[\d.]+)px", re.I)


@dataclass(frozen=True)
class Image:
    """A visible image, numbered in document order starting from 1."""

    number: int
    alt: str
    url: str | None = None  # set for http(s) images
    data: bytes | None = None  # set for data: URI images
    mime: str | None = None

    @property
    def filename(self) -> str:
        ext = _EXTENSIONS.get(self.mime or "", "bin")
        return f"image{self.number}.{ext}"

    @property
    def uploadable(self) -> bool:
        """True if the image can be uploaded to Discord and shown in an embed."""
        return self.data is not None and (self.mime or "") in _EXTENSIONS

    @property
    def embeddable(self) -> bool:
        return self.url is not None or self.uploadable


def parse_data_uri(src: str) -> tuple[str, bytes] | None:
    match = _DATA_URI.match(src.strip())
    if not match:
        return None
    mime = (match["mime"] or "text/plain").lower()
    payload = match["data"]
    try:
        if match["b64"]:
            data = base64.b64decode(re.sub(r"\s+", "", payload), validate=False)
        else:
            data = unquote(payload).encode("latin-1", errors="replace")
    except (binascii.Error, ValueError):
        return None
    return mime, data


def image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read the pixel size from the image header (GIF, PNG, JPEG, WebP)."""
    try:
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data[:2] == b"\xff\xd8":
            return _jpeg_dimensions(data)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return _webp_dimensions(data)
    except struct.error:
        return None
    return None


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    if chunk == b"VP8 ":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def _declared_size(el: Tag) -> tuple[int | None, int | None]:
    """Size declared via width/height attributes or inline CSS, in px."""
    size: dict[str, int | None] = {"width": None, "height": None}
    for prop in size:
        value = str(el.get(prop) or "").strip().removesuffix("px")
        if value.replace(".", "", 1).isdigit():
            size[prop] = int(float(value))
    for match in _CSS_PX.finditer(str(el.get("style") or "")):
        size[match["prop"].lower()] = int(float(match["value"]))
    return size["width"], size["height"]


def _fits(width: int | None, height: int | None, limit: int) -> bool:
    return width is not None and height is not None and width <= limit and height <= limit


def is_emoji(text: str) -> bool:
    """True for short text made only of symbols, e.g. "👉" or "‼️" (not ":name:" or words)."""
    return 0 < len(text) <= 10 and all(
        unicodedata.category(char).startswith(("S", "M")) or char in "‍️" for char in text
    )


def _small_image_text(width: int | None, height: int | None, alt: str) -> str | None:
    """Replacement text for spacers ("") and icons (their alt), None for real images."""
    if _fits(width, height, SPACER_MAX_PX):
        return ""
    if _fits(width, height, ICON_MAX_PX):
        return alt
    return None


def classify_image(el: Tag, base_url: str, number: int) -> Image | str:
    """Classify an ``<img>``.

    Returns an :class:`Image` for a real, visible image, otherwise the text to
    put in its place: "" for spacers and unusable images, the alt text for
    inline icons and emoji.
    """
    src = str(el.get("src") or "").strip()
    alt = str(el.get("alt") or "").strip()
    if not src:
        return ""

    if is_emoji(alt):
        return alt  # emoji rendered as an image by Gmail/Facebook

    declared = _small_image_text(*_declared_size(el), alt)
    if declared is not None:
        return declared

    if src.lower().startswith("data:"):
        parsed = parse_data_uri(src)
        if parsed is None:
            return ""
        mime, data = parsed
        dimensions = image_dimensions(data)
        if dimensions is not None:
            intrinsic = _small_image_text(*dimensions, alt)
            if intrinsic is not None:
                return intrinsic
        return Image(number=number, alt=alt, data=data, mime=mime)

    url = urljoin(base_url + "/", src)
    if not url.lower().startswith(("http://", "https://")):
        return ""
    return Image(number=number, alt=alt, url=url)
