"""スクリーンショットをストアの寸法に合わせる。

    python tools/fit_screenshots.py 撮った画像のフォルダ
    python tools/fit_screenshots.py shot1.png shot2.png --size 640x400

Chrome Web Store は 1280×800 か 640×400 のどちらか**厳密に**しか受け付けない。

引き伸ばさない。縦横比を保ったまま収め、余った所を余白で埋める。
文字が主役の画像を非等倍で伸ばすと読めなくなるので、そこは譲らない。
元が収まる大きさなら拡大もしない — 拡大した文字は必ずぼやける。

余白の色は四隅から多数決で決める。背景に馴染むので、
明るい画面にも暗い画面にも継ぎ目が出にくい。

## 依存について

画像ライブラリは使わない。PNG の読み書きを標準ライブラリだけで行う。
そのぶん遅い（1920×1080 の一枚で数十秒かかる）。一度きりの作業なので、
依存を増やさないほうを選んだ。

## 扱える PNG

8bit の非インターレース。色種別 0/2/3/4/6。
画面の撮影物はこれに収まる。外れていれば、その旨を言って止まる。
"""

import argparse
import struct
import sys
import zlib
from collections import Counter
from pathlib import Path

CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


# --------------------------------------------------------------------------
# 読む
# --------------------------------------------------------------------------


def _chunks(raw):
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("PNG ではありません")
    position = 8
    while position < len(raw):
        (length,) = struct.unpack(">I", raw[position:position + 4])
        kind = raw[position + 4:position + 8]
        body = raw[position + 8:position + 8 + length]
        yield kind, body
        position += 12 + length


def _unfilter(data, width, height, bpp):
    stride = width * bpp
    out = bytearray()
    previous = bytearray(stride)
    position = 0
    for _ in range(height):
        kind = data[position]
        position += 1
        line = bytearray(data[position:position + stride])
        position += stride

        if kind == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = previous[i]
                c = previous[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predictor = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + predictor) & 0xFF
        elif kind != 0:
            raise ValueError(f"知らないフィルタ種別です: {kind}")

        out += line
        previous = line
    return bytes(out)


def read_png(path):
    """(width, height, RGB のバイト列) を返す。"""
    raw = path.read_bytes()
    header = palette = None
    body = bytearray()

    for kind, payload in _chunks(raw):
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"PLTE":
            palette = payload
        elif kind == b"IDAT":
            body += payload
        elif kind == b"IEND":
            break

    if header is None:
        raise ValueError("IHDR がありません")
    width, height, depth, color, _, _, interlace = header
    if depth != 8:
        raise ValueError(f"8bit の PNG だけ扱えます（この画像は {depth}bit）")
    if interlace:
        raise ValueError("インターレース PNG は扱えません")
    if color not in CHANNELS:
        raise ValueError(f"扱えない色種別です: {color}")

    bpp = CHANNELS[color]
    flat = _unfilter(zlib.decompress(bytes(body)), width, height, bpp)

    # どの色種別でも RGB に均す
    rgb = bytearray(width * height * 3)
    for index in range(width * height):
        source = index * bpp
        if color == 2 or color == 6:
            pixel = flat[source:source + 3]
        elif color == 0 or color == 4:
            value = flat[source]
            pixel = bytes((value, value, value))
        else:                                     # 色種別 3（パレット）
            offset = flat[source] * 3
            pixel = palette[offset:offset + 3]
        rgb[index * 3:index * 3 + 3] = pixel
    return width, height, bytes(rgb)


# --------------------------------------------------------------------------
# 書く
# --------------------------------------------------------------------------


def _chunk(kind, payload):
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))


def write_png(path, width, height, rgb):
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


# --------------------------------------------------------------------------
# 合わせる
# --------------------------------------------------------------------------


def box_scale(width, height, rgb, target_width, target_height):
    """面積平均で縮める。文字が主役なので、間引きではなく平均を取る。"""
    out = bytearray(target_width * target_height * 3)
    for oy in range(target_height):
        y0 = oy * height // target_height
        y1 = max(y0 + 1, (oy + 1) * height // target_height)
        for ox in range(target_width):
            x0 = ox * width // target_width
            x1 = max(x0 + 1, (ox + 1) * width // target_width)
            red = green = blue = count = 0
            for sy in range(y0, y1):
                base = (sy * width + x0) * 3
                for _ in range(x1 - x0):
                    red += rgb[base]
                    green += rgb[base + 1]
                    blue += rgb[base + 2]
                    base += 3
                    count += 1
            index = (oy * target_width + ox) * 3
            out[index] = red // count
            out[index + 1] = green // count
            out[index + 2] = blue // count
    return bytes(out)


def pad_colour(width, height, rgb, choice="auto"):
    """余白の色。

    既定は四隅の多数決。余白は画像の縁に接するので、縁と同じ色にすれば
    継ぎ目が見えない。ただし画像自体に枠が付いていると枠の色が続くので、
    意図と違うときは --bg で上書きできる。
    """
    if choice and choice != "auto":
        named = {"white": "ffffff", "black": "000000"}
        value = named.get(choice.lower(), choice.lstrip("#"))
        if len(value) != 6:
            raise SystemExit("--bg は auto / white / black / RRGGBB で指定してください")
        try:
            return bytes.fromhex(value)
        except ValueError:
            raise SystemExit(f"色として読めません: {choice}")

    corners = []
    for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        index = (y * width + x) * 3
        corners.append(bytes(rgb[index:index + 3]))
    return Counter(corners).most_common(1)[0][0]


def fit(path, target_width, target_height, out_dir, background="auto"):
    width, height, rgb = read_png(path)

    # 収まるなら拡大しない。拡大した文字はぼやける
    if width > target_width or height > target_height:
        ratio = min(target_width / width, target_height / height)
        scaled_width = max(1, int(width * ratio))
        scaled_height = max(1, int(height * ratio))
        rgb = box_scale(width, height, rgb, scaled_width, scaled_height)
        width, height = scaled_width, scaled_height

    colour = pad_colour(width, height, rgb, background)
    canvas = bytearray(colour * (target_width * target_height))

    left = (target_width - width) // 2
    top = (target_height - height) // 2
    for y in range(height):
        source = y * width * 3
        destination = ((top + y) * target_width + left) * 3
        canvas[destination:destination + width * 3] = rgb[source:source + width * 3]

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{path.stem}-{target_width}x{target_height}.png"
    write_png(target, target_width, target_height, bytes(canvas))
    return target, (left, top, width, height)


def main(argv=None):
    parser = argparse.ArgumentParser(description="スクリーンショットをストアの寸法に合わせる")
    parser.add_argument("paths", nargs="+", help="PNG か、PNG の入ったフォルダ")
    parser.add_argument("--size", default="1280x800", help="既定 1280x800（640x400 も可）")
    parser.add_argument("--out", default=None, help="出力先（既定 dist/screenshots）")
    parser.add_argument(
        "--bg", default="auto",
        help="余白の色。auto（四隅から推測）/ white / black / RRGGBB",
    )
    args = parser.parse_args(argv)

    try:
        target_width, target_height = (int(n) for n in args.size.lower().split("x"))
    except ValueError:
        raise SystemExit("--size は 1280x800 のように指定してください")

    root = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out) if args.out else root / "dist" / "screenshots"

    sources = []
    for name in args.paths:
        path = Path(name)
        if path.is_dir():
            sources.extend(sorted(path.glob("*.png")))
        else:
            sources.append(path)
    if not sources:
        raise SystemExit("PNG が見つかりません")

    for path in sources:
        try:
            target, (left, top, width, height) = fit(
                path, target_width, target_height, out_dir, args.bg
            )
        except (ValueError, OSError) as exc:
            print(f"{path.name}: {exc}", file=sys.stderr)
            continue
        print(f"{path.name} → {target.name}  中身 {width}x{height} を ({left},{top}) に配置")
    return 0


if __name__ == "__main__":
    sys.exit(main())
