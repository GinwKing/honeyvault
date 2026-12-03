"""生成 exe 图标：蜂窝 + 锁孔。

寓意：六边形蜂窝 = 蜜罐（honeypot）的诱饵库结构，锁孔 = 口令库本体。
用 4 倍超采样画完再缩放，避免 Pillow 的多边形边缘锯齿。
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
S = 1024       # 超采样画布
SS = 4         # 超采样倍率
BASE = S * SS


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def hex_points(cx, cy, r, rot=-math.pi / 2):
    return [(cx + r * math.cos(rot + i * math.pi / 3), cy + r * math.sin(rot + i * math.pi / 3)) for i in range(6)]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 1) 圆角底板（竖直渐变）
    pad = int(BASE * 0.02)
    radius = int(BASE * 0.22)
    panel = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    top, bottom = (26, 38, 54), (11, 18, 27)
    for y in range(pad, BASE - pad):
        t = (y - pad) / max(1, BASE - 2 * pad)
        pd.line([(pad, y), (BASE - pad, y)], fill=lerp(top, bottom, t) + (255,))
    mask = Image.new("L", (BASE, BASE), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, BASE - pad, BASE - pad], radius=radius, fill=255)
    img.paste(panel, (0, 0), mask)

    # 2) 外圈淡淡的蜂窝六边形（装饰）
    for r, w, alpha in ((BASE * 0.395, 6 * SS, 48), (BASE * 0.455, 3 * SS, 26)):
        d.line(hex_points(BASE / 2, BASE / 2, r) + [hex_points(BASE / 2, BASE / 2, r)[0]],
               fill=(240, 180, 41, alpha), width=int(w), joint="curve")

    # 3) 主体六边形：深色实心 + 金色描边（半透明填充会随背景变化，任务栏上会糊掉）
    r_main = BASE * 0.30
    pts = hex_points(BASE / 2, BASE / 2, r_main)
    d.polygon(pts, fill=(31, 44, 61, 255))
    d.line(pts + [pts[0]], fill=(242, 190, 56, 255), width=int(11 * SS), joint="curve")

    # 4) 锁孔（圆 + 下窄上宽的锁孔体）
    cx, cy = BASE / 2, BASE / 2
    kr = BASE * 0.072
    d.ellipse([cx - kr, cy - kr - BASE * 0.018, cx + kr, cy + kr - BASE * 0.018], fill=(245, 197, 66, 255))
    d.polygon([(cx - kr * 0.42, cy + kr * 0.15), (cx + kr * 0.42, cy + kr * 0.15),
               (cx + kr * 0.78, cy + BASE * 0.105), (cx - kr * 0.78, cy + BASE * 0.105)],
              fill=(245, 197, 66, 255))

    # 5) 右上角一小撮"诱饵"点，暗示诱饵库
    for i, (dx, dy, rr, a) in enumerate(((0.245, -0.235, 0.016, 210), (0.30, -0.30, 0.011, 150),
                                         (0.345, -0.215, 0.008, 100))):
        x, y = BASE / 2 + BASE * dx, BASE / 2 + BASE * dy
        d.ellipse([x - BASE * rr, y - BASE * rr, x + BASE * rr, y + BASE * rr], fill=(242, 190, 56, a))

    icon = img.resize((S, S), Image.LANCZOS)
    icon.save(OUT / "icon.png")
    icon.save(OUT / "icon.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print("saved", OUT / "icon.ico", icon.size)


if __name__ == "__main__":
    main()
