"""生成 macOS 风格的对勾图标（勾选态）。

为什么不用 QSS 画：
    QSS 没有 content / 字形绘制能力，`::indicator` 只能是「背景 + 边框 + 一张图」。
    想要蓝底白勾，只能把图形烘进 PNG，再由 QSS 的 `image:` 引用。

尺寸：按 2 倍图出（32px），QSS 里以 16px 显示，高分屏放大后仍清晰。

    python tools/make_check.py
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "assets"
ACCENT = "#0a7aff"          # macOS systemBlue (light)
WHITE = "#ffffff"


def draw(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # 底板：圆角方块，圆角约边长的 22%（与 macOS 复选框一致，略小于 App 图标）
    radius = size * 0.22
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(ACCENT))
    p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    # 勾：三点折线，线宽约边长 13%，圆头圆角
    pen = QPen(QColor(WHITE))
    pen.setWidthF(size * 0.13)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    path = QPainterPath(QPointF(size * 0.26, size * 0.53))
    path.lineTo(size * 0.43, size * 0.70)
    path.lineTo(size * 0.75, size * 0.32)
    p.drawPath(path)
    p.end()
    return pm


def main() -> None:
    app = QApplication([])  # noqa: F841  QPixmap 需要 QGuiApplication
    for size in (16, 32, 48):
        pm = draw(size)
        path = OUT / f"check_{size}.png"
        pm.save(str(path), "PNG")
        print("已生成", path)
    # QSS 固定引用 32（2 倍图），16/48 备给别处使用


if __name__ == "__main__":
    main()
