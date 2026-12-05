#!/usr/bin/env python3
"""Android 用の仮素材（丸角四角の枠線画像）を対話式で生成するツール。

- 実行ディレクトリに placeholder_output/<名前>/ を作成（既存ならそのまま使う）
- SVG: placeholder_output/<名前>/<名前>.svg
- PNG: placeholder_output/<名前>/drawable-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/<名前>.png

サイズ・マージン・角丸・線幅の入力単位:
- PNG: hdpi の px（内部で ÷1.5 して dp に換算し、各密度の倍率で出力。端数は四捨五入）
- SVG: dp
外部ライブラリ不要（Python 3 標準ライブラリのみ）。
"""

from __future__ import annotations

import math
import os
import re
import struct
import sys
import zlib

DENSITIES = [
    ("mdpi", 1.0),
    ("hdpi", 1.5),
    ("xhdpi", 2.0),
    ("xxhdpi", 3.0),
    ("xxxhdpi", 4.0),
]

BASE_SCALE = 1.5  # PNG の入力単位（hdpi px）の倍率

OUTPUT_DIR = "placeholder_output"  # 実行ディレクトリ直下に作る出力用ディレクトリ

DEFAULT_STROKE_DP = 2.0
DEFAULT_COLOR = "#888888"
MARGIN_RATIO = 0.05  # 短辺に対するマージン比率
RADIUS_RATIO = 0.10  # 短辺に対する角丸半径比率

# 5x7 ビットマップフォント（サイズ表示用）
FONT = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "x": ["00000", "00000", "10001", "01010", "00100", "01010", "10001"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
}
FONT_W, FONT_H = 5, 7

NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


# ---------------------------------------------------------------- 入力系

def ask(prompt: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    try:
        value = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        print()
        sys.exit("入力が中断されました。")
    return value if value else (default or "")


def ask_name() -> str:
    while True:
        name = ask("素材の名前（英小文字・数字・_、先頭は英字）")
        if NAME_RE.match(name):
            return name
        print("  → Android のリソース名として使える名前を入力してください（例: icon_placeholder）")


def ask_float(prompt: str, default: float | None = None, minimum: float = 0.0,
              allow_zero: bool = False) -> float:
    default_str = fmt(default) if default is not None else None
    while True:
        raw = ask(prompt, default_str)
        try:
            value = float(raw)
        except ValueError:
            print("  → 数値を入力してください")
            continue
        if value < minimum or (value == 0 and not allow_zero):
            print(f"  → {'0 以上' if allow_zero else '0 より大きい'}値を入力してください")
            continue
        return value


def ask_choice(prompt: str, choices: list[str], default: str) -> str:
    while True:
        value = ask(f"{prompt} ({'/'.join(choices)})", default).lower()
        if value in choices:
            return value
        print(f"  → {', '.join(choices)} のいずれかを入力してください")


def ask_color(prompt: str, default: str) -> str:
    while True:
        value = ask(prompt, default)
        if COLOR_RE.match(value):
            return "#" + value.lstrip("#").upper()
        print("  → #RRGGBB または #AARRGGBB 形式で入力してください")


def ask_yes_no(prompt: str, default: bool) -> bool:
    d = "Y/n" if default else "y/N"
    while True:
        value = ask(f"{prompt} ({d})").lower()
        if not value:
            return default
        if value in ("y", "yes"):
            return True
        if value in ("n", "no"):
            return False


def fmt(v: float) -> str:
    """1.0 -> '1', 1.5 -> '1.5'"""
    return f"{v:.2f}".rstrip("0").rstrip(".")


def round_half_up(v: float) -> int:
    """四捨五入（Python の round() は偶数丸めのため使わない）。"""
    return math.floor(v + 0.5 + 1e-9)


def parse_color(color: str) -> tuple[int, int, int, int]:
    """#RRGGBB / #AARRGGBB -> (r, g, b, a)"""
    h = color.lstrip("#")
    if len(h) == 6:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255
    return int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16), int(h[0:2], 16)


# ---------------------------------------------------------------- 描画系

class Spec:
    def __init__(self, name, width, height, margin, radius, stroke, color, show_text,
                 label: str | None = None):
        self.name = name
        self.width = width
        self.height = height
        self.margin = margin
        self.radius = radius
        self.stroke = stroke
        self.color = color
        self.show_text = show_text
        self._label = label  # 枠内に表示する文字列（None なら dp の幅x高さ）

    @property
    def label(self) -> str:
        if self._label is not None:
            return self._label
        return f"{fmt(self.width)}x{fmt(self.height)}"

    def rect(self, scale: float = 1.0):
        """枠線の中心線が通る矩形 (x, y, w, h, r)。線が素材内に収まるよう stroke/2 内側に置く。"""
        inset = self.margin + self.stroke / 2
        w = self.width - inset * 2
        h = self.height - inset * 2
        r = min(self.radius, w / 2, h / 2)
        return inset * scale, inset * scale, w * scale, h * scale, max(r, 0) * scale


def build_svg(spec: Spec) -> str:
    x, y, w, h, r = spec.rect()
    r_, g_, b_, a_ = parse_color(spec.color)
    hex_rgb = f"#{r_:02X}{g_:02X}{b_:02X}"
    opacity = "" if a_ == 255 else f' stroke-opacity="{fmt(a_ / 255)}"'
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{fmt(spec.width)}" '
        f'height="{fmt(spec.height)}" viewBox="0 0 {fmt(spec.width)} {fmt(spec.height)}">',
        f'  <rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" '
        f'rx="{fmt(r)}" ry="{fmt(r)}" fill="none" stroke="{hex_rgb}"{opacity} '
        f'stroke-width="{fmt(spec.stroke)}"/>',
    ]
    if spec.show_text:
        font_size = text_font_size_dp(spec)
        if font_size > 0:
            fill_opacity = "" if a_ == 255 else f' fill-opacity="{fmt(a_ / 255)}"'
            lines.append(
                f'  <text x="{fmt(spec.width / 2)}" y="{fmt(spec.height / 2)}" '
                f'font-family="sans-serif" font-size="{fmt(font_size)}" fill="{hex_rgb}"{fill_opacity} '
                f'text-anchor="middle" dominant-baseline="central">{spec.label}</text>'
            )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def text_font_size_dp(spec: Spec) -> float:
    """SVG 用フォントサイズ。内側領域に収まる範囲で、内側の高さの 20% 程度。"""
    _, _, w, h, _ = spec.rect()
    inner_w = w - spec.stroke * 2
    inner_h = h - spec.stroke * 2
    size = min(inner_h * 0.2, inner_w / (len(spec.label) * 0.6) * 0.8)
    return round(size, 1) if size >= 4 else 0


def render_png(spec: Spec, scale: float) -> tuple[int, int, bytearray]:
    width = max(1, round_half_up(spec.width * scale))
    height = max(1, round_half_up(spec.height * scale))
    cr, cg, cb, ca = parse_color(spec.color)
    pixels = bytearray(width * height * 4)  # 透明で初期化

    x, y, w, h, r = spec.rect(scale)
    half = spec.stroke * scale / 2
    cx, cy = x + w / 2, y + h / 2
    hx, hy = w / 2 - r, h / 2 - r  # 角丸の中心までの半幅
    band = half + 1.0  # アンチエイリアス込みで描画が必要な幅

    def coverage(px: float, py: float) -> float:
        # 角丸矩形（中心線）への符号付き距離
        qx = abs(px - cx) - hx
        qy = abs(py - cy) - hy
        outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
        inside = min(max(qx, qy), 0.0)
        d = outside + inside - r
        return min(max(half - abs(d) + 0.5, 0.0), 1.0)

    def put(ix: int, iy: int, a: float):
        if a <= 0:
            return
        i = (iy * width + ix) * 4
        pixels[i] = cr
        pixels[i + 1] = cg
        pixels[i + 2] = cb
        pixels[i + 3] = round(ca * a)

    top, bottom = y - band, y + h + band
    left, right = x - band, x + w + band
    for iy in range(max(0, math.floor(top)), min(height, math.ceil(bottom))):
        py = iy + 0.5
        # 上下の辺・角付近は全幅、それ以外は左右の辺付近だけ計算する
        if py < y + r + band or py > y + h - r - band:
            ranges = [(left, right)]
        else:
            ranges = [(x - band, x + band), (x + w - band, x + w + band)]
        for x0, x1 in ranges:
            for ix in range(max(0, math.floor(x0)), min(width, math.ceil(x1))):
                put(ix, iy, coverage(ix + 0.5, py))

    if spec.show_text:
        draw_label(spec, scale, pixels, width, height, (cr, cg, cb, ca))

    return width, height, pixels


def draw_label(spec: Spec, scale: float, pixels: bytearray, width: int, height: int, rgba):
    text = spec.label
    _, _, w, h, _ = spec.rect(scale)
    inner_w = w - spec.stroke * scale * 2
    inner_h = h - spec.stroke * scale * 2
    text_cols = len(text) * (FONT_W + 1) - 1
    # 内側の高さの 20%・幅の 80% に収まる最大の整数倍率
    px_size = int(min(inner_h * 0.2 / FONT_H, inner_w * 0.8 / text_cols))
    if px_size < 1:
        return  # 小さすぎて描けない
    tw, th = text_cols * px_size, FONT_H * px_size
    ox = (width - tw) // 2
    oy = (height - th) // 2
    cr, cg, cb, ca = rgba
    for ci, ch in enumerate(text):
        glyph = FONT[ch]
        gx = ox + ci * (FONT_W + 1) * px_size
        for row, bits in enumerate(glyph):
            for col, bit in enumerate(bits):
                if bit != "1":
                    continue
                for dy in range(px_size):
                    yy = oy + row * px_size + dy
                    if not 0 <= yy < height:
                        continue
                    for dx in range(px_size):
                        xx = gx + col * px_size + dx
                        if 0 <= xx < width:
                            i = (yy * width + xx) * 4
                            pixels[i:i + 4] = bytes((cr, cg, cb, ca))


def encode_png(width: int, height: int, pixels: bytearray) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: None
        raw += pixels[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8bit RGBA
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- 出力系

def confirm_overwrite(path: str, state: dict) -> bool:
    if not os.path.exists(path):
        return True
    if state.get("overwrite_all"):
        return True
    answer = ask(f"  {path} は既に存在します。上書きしますか？ (y/N/a=以降すべて上書き)").lower()
    if answer == "a":
        state["overwrite_all"] = True
        return True
    return answer in ("y", "yes")


def write_file(path: str, data: bytes, state: dict):
    if not confirm_overwrite(path, state):
        print(f"  スキップ: {path}")
        return
    with open(path, "wb") as f:
        f.write(data)
    print(f"  作成: {path}")


def main():
    print("=== Android 仮素材ジェネレーター（丸角四角の枠線） ===")
    name = ask_name()
    kind = ask_choice("素材の種類", ["png", "svg"], "png")
    # PNG は hdpi px、SVG は dp で入力する
    unit_scale = BASE_SCALE if kind == "png" else 1.0
    unit = "hdpi px" if kind == "png" else "dp"
    width = ask_float(f"幅 ({unit})")
    height = ask_float(f"高さ ({unit})")

    short = min(width, height)
    margin = ask_float(f"マージン ({unit})", round(short * MARGIN_RATIO, 1), allow_zero=True)
    radius = ask_float(f"角丸の半径 ({unit})", round(short * RADIUS_RATIO, 1), allow_zero=True)
    stroke = ask_float(f"線幅 ({unit})", DEFAULT_STROKE_DP * unit_scale)
    color = ask_color("線の色 (#RRGGBB / #AARRGGBB)", DEFAULT_COLOR)
    show_text = ask_yes_no("枠内にサイズを表示しますか？", True)

    if margin * 2 + stroke * 2 >= short:
        sys.exit("エラー: マージンと線幅が大きすぎて枠を描けません。")

    # 入力値を dp に換算（SVG は unit_scale=1 なのでそのまま）。表示ラベルは入力値で出す。
    spec = Spec(name, width / unit_scale, height / unit_scale, margin / unit_scale,
                radius / unit_scale, stroke / unit_scale, color, show_text,
                label=f"{fmt(width)}x{fmt(height)}")

    base = os.path.join(os.getcwd(), OUTPUT_DIR, name)
    if os.path.isdir(base):
        print(f"ディレクトリは既に存在します: {base}")
    else:
        os.makedirs(base)
        print(f"ディレクトリを作成: {base}")

    state: dict = {}
    if kind == "svg":
        write_file(os.path.join(base, f"{name}.svg"), build_svg(spec).encode("utf-8"), state)
    else:
        for qualifier, scale in DENSITIES:
            d = os.path.join(base, f"drawable-{qualifier}")
            os.makedirs(d, exist_ok=True)
            w, h, px = render_png(spec, scale)
            path = os.path.join(d, f"{name}.png")
            write_file(path, encode_png(w, h, px), state)
            exact_w = width * scale / BASE_SCALE
            exact_h = height * scale / BASE_SCALE
            note = ""
            if abs(exact_w - w) > 1e-6 or abs(exact_h - h) > 1e-6:
                note = f" ※端数を四捨五入 (計算値 {fmt(exact_w)}x{fmt(exact_h)}px)"
            print(f"    ({qualifier}: {w}x{h}px){note}")

    print("完了しました。")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n中断しました。")
        sys.exit(130)
