"""生成 HoneyVault 的专属标识：蜂窝一格 + 锁孔。

设计约束（与界面同一套语言）：
  · 单色几何，**无渐变、无发光、无装饰环**——上一版那圈金色描边和诱饵小点
    属于"AI 味"，与现在的中性灰阶界面不搭；
  · 深底 + 白图形：桌面壁纸无论深浅都能辨；
  · 只讲一件事：蜂窝的一格（蜜罐/诱饵库结构）里锁着一个口令库。

几何以 256 为基准，与 `assets/logo.svg` 完全一致：
    底板    圆角矩形，圆角 56
    六边形  正六边形，中心 (128,128)，外接圆半径 84，尖朝上
    锁孔    圆 r=27（圆心 128,112） + 梯形（上宽 26，下宽 42，至 y=172）

小尺寸另做一版"加粗锁孔"：16px 时按比例缩会糊成一团，必须单独调。

    python tools/make_logo.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
INK = (23, 23, 23, 255)        # #171717，与 gui/style.py 的 primary 一致
PAPER = (250, 250, 250, 255)   # #fafafa，primary-foreground


def hex_points(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """尖朝上的正六边形（角度从 -90° 起，每 60° 一个顶点）。"""
    return [
        (cx + r * math.cos(math.radians(-90 + i * 60)),
         cy + r * math.sin(math.radians(-90 + i * 60)))
        for i in range(6)
    ]


def draw_logo(size: int, *, bold_keyhole: bool = False,
              simple: bool = False) -> Image.Image:
    """按最终尺寸直接画（不放大再缩），保证小尺寸边缘干净。

    simple=True 时只画锁孔、不画六边形——16px 下六边形和内孔会挤成一团，
    实测要 32px 以上才分得清，所以最小的两档换更简的图形。
    """
    img = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    scale = 4

    def P(v: float) -> float:
        return v * size / 256 * scale

    # 1) 圆角底板
    d.rounded_rectangle([0, 0, size * scale - 1, size * scale - 1],
                        radius=P(56), fill=INK)

    if simple:
        # 只留锁孔，白色实心：16px 下仍能看出"钥匙孔"
        d.ellipse([P(128 - 46), P(96 - 46), P(128 + 46), P(96 + 46)], fill=PAPER)
        d.polygon([(P(128 - 18), P(120)), (P(128 + 18), P(120)),
                   (P(128 + 40), P(196)), (P(128 - 40), P(196))], fill=PAPER)
        return img.resize((size, size), Image.LANCZOS)

    # 2) 白色六边形
    pts = [(P(x), P(y)) for x, y in hex_points(128, 128, 84)]
    d.polygon(pts, fill=PAPER)

    # 3) 镂空锁孔（用底板色挖出来）
    kr = 30 if bold_keyhole else 27
    d.ellipse([P(128 - kr), P(112 - kr), P(128 + kr), P(112 + kr)], fill=INK)
    top_half = (16 if bold_keyhole else 13)
    bottom_half = (24 if bold_keyhole else 21)
    d.polygon(
        [(P(128 - top_half), P(112 + kr * 0.6)),
         (P(128 + top_half), P(112 + kr * 0.6)),
         (P(128 + bottom_half), P(172)),
         (P(128 - bottom_half), P(172))],
        fill=INK,
    )

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big = draw_logo(256)
    big.save(OUT / "icon.png")
    big.save(OUT / "logo_256.png")

    # 16/24/32 单独画并加粗锁孔，否则缩下去只剩一个白点
    frames = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        img = draw_logo(size, bold_keyhole=size <= 32, simple=size <= 16)
        img.save(OUT / f"logo_{size}.png")
        frames.append(img)

    frames[-1].save(
        OUT / "icon.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        append_images=frames[:-1],
    )
    print("已生成", OUT / "icon.ico")
    for p in sorted(OUT.glob("logo_*.png")):
        print("   ", p.name, Image.open(p).size)


if __name__ == "__main__":
    main()
