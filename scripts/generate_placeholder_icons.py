"""
Generate placeholder Tauri icons using only the Python stdlib.

Produces:
  src-tauri/icons/32x32.png
  src-tauri/icons/128x128.png
  src-tauri/icons/128x128@2x.png   (256x256)
  src-tauri/icons/tray.png         (32x32)
  src-tauri/icons/icon.ico         (multi-size PNG-in-ICO)
  src-tauri/icons/icon.icns        (single-image ICNS, macOS placeholder)

These are deliberately ugly: a flat indigo square with a single white "C"
rendered as a chunky bitmap. Replace with real branded icons before shipping
(tracked as a Phase 4 task on the Build Board).
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = ROOT / "src-tauri" / "icons"
ICONS_DIR.mkdir(parents=True, exist_ok=True)

BG = (20, 20, 32, 255)         # near-black indigo
FG = (245, 245, 247, 255)      # off-white

# 8x8 bitmap of the letter "C" — scaled up per icon size
GLYPH_C = [
    "..XXXX..",
    ".X....X.",
    "X.......",
    "X.......",
    "X.......",
    "X.......",
    ".X....X.",
    "..XXXX..",
]


def render_pixels(size: int) -> bytes:
    """Return RGBA bytes of size x size with a scaled "C" glyph."""
    pixels = bytearray()
    glyph_h = len(GLYPH_C)
    glyph_w = len(GLYPH_C[0])
    margin = max(2, size // 6)
    inner = size - 2 * margin
    cell = max(1, inner // max(glyph_w, glyph_h))
    glyph_origin_x = (size - cell * glyph_w) // 2
    glyph_origin_y = (size - cell * glyph_h) // 2

    for y in range(size):
        for x in range(size):
            gx = (x - glyph_origin_x) // cell
            gy = (y - glyph_origin_y) // cell
            if (
                0 <= gx < glyph_w
                and 0 <= gy < glyph_h
                and GLYPH_C[gy][gx] == "X"
            ):
                pixels.extend(FG)
            else:
                pixels.extend(BG)
    return bytes(pixels)


def make_png(size: int) -> bytes:
    """Encode a size x size RGBA PNG from raw pixels."""
    raw = render_pixels(size)
    rows = []
    for y in range(size):
        rows.append(b"\x00" + raw[y * size * 4 : (y + 1) * size * 4])
    image_data = b"".join(rows)
    compressed = zlib.compress(image_data, 9)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data)
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    out = bytearray(b"\x89PNG\r\n\x1a\n")
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    out += chunk(b"IHDR", ihdr)
    out += chunk(b"IDAT", compressed)
    out += chunk(b"IEND", b"")
    return bytes(out)


def make_ico(sizes: list[int]) -> bytes:
    """Multi-size PNG-in-ICO file (Vista+ format)."""
    pngs = [(s, make_png(s)) for s in sizes]
    n = len(pngs)
    header = struct.pack("<HHH", 0, 1, n)
    entries = bytearray()
    data = bytearray()
    offset = 6 + n * 16
    for size, png in pngs:
        w = 0 if size >= 256 else size
        h = 0 if size >= 256 else size
        entries += struct.pack(
            "<BBBBHHII",
            w,
            h,
            0,           # color count (0 for >=256 colors)
            0,           # reserved
            1,           # planes
            32,          # bpp
            len(png),
            offset,
        )
        data += png
        offset += len(png)
    return header + bytes(entries) + bytes(data)


def make_icns_placeholder(size: int = 128) -> bytes:
    """
    Write a minimal ICNS that embeds one PNG.

    Format reference: https://en.wikipedia.org/wiki/Apple_Icon_Image_format
    Uses the ic07 (128x128 PNG/JP2) type. Real branded ICNS should replace
    this before macOS distribution.
    """
    png = make_png(size)
    type_block = b"ic07" + struct.pack(">I", 8 + len(png)) + png
    total = 8 + len(type_block)
    return b"icns" + struct.pack(">I", total) + type_block


def write(path: Path, blob: bytes) -> None:
    path.write_bytes(blob)
    print(f"  wrote {path.relative_to(ROOT)}  ({len(blob):,} bytes)")


def main() -> int:
    print(f"Writing placeholder icons to {ICONS_DIR}")
    write(ICONS_DIR / "32x32.png", make_png(32))
    write(ICONS_DIR / "128x128.png", make_png(128))
    write(ICONS_DIR / "128x128@2x.png", make_png(256))
    write(ICONS_DIR / "tray.png", make_png(32))
    write(ICONS_DIR / "icon.ico", make_ico([32, 64, 128, 256]))
    write(ICONS_DIR / "icon.icns", make_icns_placeholder(128))
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
