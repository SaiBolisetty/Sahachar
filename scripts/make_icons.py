"""Draw the app's icons: a haldi tile with an ink speech bubble, the same mark as in the app.

Run:  python scripts/make_icons.py
Needs nothing beyond Python. Each pixel is sampled nine times so the edges are smooth.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "channels" / "web" / "static" / "icons"
HALDI, INK = (0xFF, 0xC2, 0x1A), (0x1A, 0x16, 0x11)


def in_round_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def in_triangle(x: float, y: float, a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    def side(p: tuple[float, float], q: tuple[float, float]) -> float:
        return (x - q[0]) * (p[1] - q[1]) - (p[0] - q[0]) * (y - q[1])
    d1, d2, d3 = side(a, b), side(b, c), side(c, a)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def colour_at(x: float, y: float, corner: float, scale: float) -> tuple[int, int, int, int]:
    """The colour at a point of the unit square. `scale` shrinks the mark towards the middle."""
    if not in_round_rect(x, y, 0, 0, 1, 1, corner):
        return (0, 0, 0, 0)
    u, v = 0.5 + (x - 0.5) / scale, 0.5 + (y - 0.5) / scale
    if in_round_rect(u, v, 0.38, 0.425, 0.62, 0.485, 0.03):
        return (*HALDI, 255)
    if in_round_rect(u, v, 0.23, 0.26, 0.77, 0.65, 0.10) or in_triangle(u, v, (0.33, 0.60), (0.33, 0.80), (0.52, 0.64)):
        return (*INK, 255)
    return (*HALDI, 255)


def draw(size: int, corner: float, scale: float) -> bytes:
    rows = bytearray()
    steps = (1 / 6, 3 / 6, 5 / 6)
    for py in range(size):
        rows.append(0)
        for px in range(size):
            total = [0, 0, 0, 0]
            for sy in steps:
                for sx in steps:
                    r, g, b, a = colour_at((px + sx) / size, (py + sy) / size, corner, scale)
                    total[0] += r * a
                    total[1] += g * a
                    total[2] += b * a
                    total[3] += a
            alpha = total[3] // 9
            rows += bytes((total[0] // total[3], total[1] // total[3], total[2] // total[3], alpha) if total[3] else (0, 0, 0, 0))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    # name, size, corner radius, mark scale. A maskable icon is cropped by the phone, so it has
    # square corners and a smaller mark. Apple rounds the corners itself.
    for name, size, corner, scale in [("icon-192.png", 192, 0.22, 1.0), ("icon-512.png", 512, 0.22, 1.0),
                                      ("maskable-512.png", 512, 0.0, 0.78), ("apple-touch-icon.png", 180, 0.0, 0.9)]:
        (OUT / name).write_bytes(draw(size, corner, scale))
        print("wrote", name)
