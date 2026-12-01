"""Width and height from an image file's header, without decoding it (#356).

Covers what the sources publish: PNG, GIF, WebP and SVG. Reads at most a few
KB per file. Returns None when the format is unknown or the header is
damaged; the index then stores no size rather than failing.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

_SVG_ATTR = re.compile(rb'\b(width|height|viewBox)\s*=\s*["\']([^"\']+)["\']')
_SVG_TAG = re.compile(rb"<svg\b[^>]*>", re.S)


def image_size(path: Path) -> tuple[int, int] | None:
    try:
        with path.open("rb") as f:
            head = f.read(64)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                return _webp(head)
            if path.suffix.lower() == ".svg":
                return _svg(head + f.read(4096))
    except (OSError, struct.error):
        return None
    return None


def _webp(head: bytes) -> tuple[int, int] | None:
    chunk = head[12:16]
    if chunk == b"VP8X":
        w = int.from_bytes(head[24:27], "little") + 1
        h = int.from_bytes(head[27:30], "little") + 1
        return w, h
    if chunk == b"VP8L" and head[20] == 0x2F:
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 " and head[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", head[26:30])
        return w & 0x3FFF, h & 0x3FFF
    return None


def _svg(text: bytes) -> tuple[int, int] | None:
    tag = _SVG_TAG.search(text)
    if not tag:
        return None
    attrs = {k.decode(): v.decode().strip() for k, v in _SVG_ATTR.findall(tag.group(0))}

    def length(v: str | None) -> int | None:
        m = re.fullmatch(r"([\d.]+)(px)?", v or "")
        return round(float(m.group(1))) if m else None

    w, h = length(attrs.get("width")), length(attrs.get("height"))
    if w and h:
        return w, h
    box = attrs.get("viewBox", "").replace(",", " ").split()
    if len(box) == 4:
        try:
            return round(float(box[2])), round(float(box[3]))
        except ValueError:
            return None
    return None
