"""拡張機能のアイコンを作る。

    python tools/make_icons.py

出来上がりを extension/icons/ に置く。PNG は標準ライブラリだけで書く —
このためだけに画像ライブラリを足すのは、依存ゼロという方針に合わない。

図柄は角丸の四角に白い C。字体を持ち込まずに済むよう、
円環の右側を角度で切り欠いて C にしている。16px でも潰れない形を選んだ。

輪郭は 4 倍の解像度で描いてから縮めて滑らかにする。縮めるときは
アルファを乗じた値で平均する（そうしないと縁が暗く濁る）。
"""

import math
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "extension" / "icons"

SIZES = (16, 32, 48, 96, 128)
SUPERSAMPLE = 4

BACKGROUND = (0x1B, 0x3A, 0x42)     # 深い青緑。明るい側でも暗い側でも沈まない
GLYPH = (0xF4, 0xF8, 0xF9)          # ほぼ白

CORNER = 0.22        # 角丸の半径（辺の長さに対する割合）
OUTER = 0.345        # C の外径
INNER = 0.200        # C の内径
GAP = math.radians(38)   # 右側の切り欠きの半角


def _in_rounded_square(x, y, radius):
    """角丸の四角の内側か。x, y は 0..1。"""
    cx = min(max(x, radius), 1.0 - radius)
    cy = min(max(y, radius), 1.0 - radius)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= radius * radius


def _in_c(x, y):
    dx, dy = x - 0.5, y - 0.5
    distance = math.hypot(dx, dy)
    if not (INNER <= distance <= OUTER):
        return False
    # 右向き（+x）に口を開ける
    return abs(math.atan2(dy, dx)) >= GAP


def _sample(x, y):
    """その一点の色。背景の外は透明。"""
    if _in_c(x, y):
        return GLYPH + (255,)
    if _in_rounded_square(x, y, CORNER):
        return BACKGROUND + (255,)
    return (0, 0, 0, 0)


def render(size):
    """size × size の RGBA を返す。"""
    span = size * SUPERSAMPLE
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            red = green = blue = alpha = 0
            for sy in range(SUPERSAMPLE):
                for sx in range(SUPERSAMPLE):
                    x = (px * SUPERSAMPLE + sx + 0.5) / span
                    y = (py * SUPERSAMPLE + sy + 0.5) / span
                    r, g, b, a = _sample(x, y)
                    # アルファを乗じて足す。縁が濁らないように
                    red += r * a
                    green += g * a
                    blue += b * a
                    alpha += a
            if alpha == 0:
                row += bytes((0, 0, 0, 0))
            else:
                count = SUPERSAMPLE * SUPERSAMPLE
                row += bytes((
                    round(red / alpha), round(green / alpha), round(blue / alpha),
                    round(alpha / count),
                ))
        rows.append(bytes(row))
    return rows


def _chunk(kind, payload):
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))


def write_png(path, rows):
    height = len(rows)
    width = len(rows[0]) // 4
    # 各行の先頭にフィルタ種別 0 を置くのが PNG の決まり
    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)   # 8bit RGBA
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for size in SIZES:
        path = OUT / f"icon{size}.png"
        write_png(path, render(size))
        print(f"{path.relative_to(HERE.parent)}  {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
