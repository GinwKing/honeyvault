"""线性图标：内联 SVG，统一 16×16 视框与 1.5px 描边。

设计规范：整套图标只有一套线性风格，无填充、无底衬、无颜色区分（危险操作除外）。
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

INK = "#1C1C1A"
MUTED = "#B4B4B0"
DANGER = "#9B2C2C"

# 每个图标只描述路径，颜色与描边在 _svg() 里统一注入
_PATHS: dict[str, str] = {
    "add": '<path d="M8 3.5v9M3.5 8h9"/>',
    "edit": '<path d="M3 13l.6-2.6 6.6-6.6a1.2 1.2 0 011.7 0l.4.4a1.2 1.2 0 010 1.7L5.6 12.4 3 13z"/>',
    "trash": '<path d="M3.5 5h9M6.5 5V3.6h3V5M5.2 5l.5 7.4h4.6L10.8 5"/>',
    "copy": '<rect x="5.5" y="5.5" width="7" height="7" rx="1"/>'
            '<path d="M3.5 10.5V4a.5.5 0 01.5-.5h6.5"/>',
    "eye": '<path d="M1.8 8S4.2 4.2 8 4.2 14.2 8 14.2 8 11.8 11.8 8 11.8 1.8 8 1.8 8z"/>'
           '<circle cx="8" cy="8" r="1.7"/>',
    "eye_off": '<path d="M2.2 8s2.4-3.8 5.8-3.8c1 0 1.9.3 2.7.7M14 8s-2 3.2-5 3.7"/>'
               '<path d="M3 3l10 10"/>',
    "upload": '<path d="M8 11.5V3.5M4.8 6.7L8 3.5l3.2 3.2M3.5 13h9"/>',
    "download": '<path d="M8 3.5v8M4.8 8.3L8 11.5l3.2-3.2M3.5 13h9"/>',
    "info": '<circle cx="8" cy="8" r="5.5"/><path d="M8 7.2v4"/><path d="M8 5.2v.1"/>',
    "search": '<circle cx="7" cy="7" r="4.2"/><path d="M10.2 10.2L13.5 13.5"/>',
    "lock": '<rect x="3" y="7" width="10" height="6.5" rx="1.2"/>'
            '<path d="M5.5 7V5.4a2.5 2.5 0 015 0V7"/>',
    "dice": '<rect x="3" y="3" width="10" height="10" rx="1.4"/>'
            '<path d="M5.8 5.8v.1M10.2 5.8v.1M8 8v.1M5.8 10.2v.1M10.2 10.2v.1"/>',
    "back": '<path d="M9.5 3.5A4.5 4.5 0 019.5 12.5"/><path d="M6.4 5.6L4 8l2.4 2.4"/>',
    "check": '<path d="M3.5 8.5l3 3 6-7"/>',
    "refresh": '<path d="M13 8a5 5 0 01-8.5 3.6M3 8a5 5 0 018.5-3.6"/>'
               '<path d="M11.5 2.6v2.2h-2.2M4.5 13.4v-2.2h2.2"/>',
    # ---- 以下供 shadcn 组件层使用（Card 头部、Alert、空状态、外链）
    "server": '<rect x="2.5" y="3" width="11" height="4.2" rx="1"/>'
              '<rect x="2.5" y="8.8" width="11" height="4.2" rx="1"/>'
              '<path d="M4.8 5.1v.1M4.8 10.9v.1"/>',
    "shield": '<path d="M8 2.4l4.6 1.7v3.6c0 2.6-1.9 4.5-4.6 5.9-2.7-1.4-4.6-3.3-4.6-5.9V4.1L8 2.4z"/>'
              '<path d="M6.2 8l1.4 1.4 2.4-2.6"/>',
    "key": '<circle cx="6.2" cy="6.2" r="2.4"/>'
           '<path d="M7.9 7.9l5 5M10.6 10.6l1.2-1.2M12.2 12.2l1.2-1.2"/>',
    "inbox": '<path d="M2.5 8.5h3l1 1.8h3l1-1.8h3"/>'
             '<path d="M3.7 3.5h8.6l1.2 5v3.4a1 1 0 01-1 1H3.5a1 1 0 01-1-1V8.5l1.2-5z"/>',
    "alert": '<path d="M8 2.8l5.4 9.4H2.6L8 2.8z"/><path d="M8 6.6v2.6"/>'
             '<path d="M8 11v.1"/>',
    "close": '<path d="M4 4l8 8M12 4l-8 8"/>',
    "external": '<path d="M9.5 2.5h4v4"/><path d="M13.5 2.5L7.8 8.2"/>'
                '<path d="M12 9.6v3a1 1 0 01-1 1H3.5a1 1 0 01-1-1V5a1 1 0 011-1h3"/>',
    "chevron_down": '<path d="M4 6.5L8 10.5l4-4"/>',
    "chevron_right": '<path d="M6 4l4 4-4 4"/>',
    # ---- 账号菜单、分组卡片抬头
    "user": '<circle cx="8" cy="5.6" r="2.6"/>'
            '<path d="M2.9 13.4c0-2.5 2.3-3.9 5.1-3.9s5.1 1.4 5.1 3.9"/>',
    "logout": '<path d="M6.2 3.5H4.4a1 1 0 00-1 1v7a1 1 0 001 1h1.8"/>'
              '<path d="M10 5.4L12.6 8 10 10.6"/><path d="M12.4 8H6.6"/>',
    "swap": '<path d="M3 5.5h7.5M8.4 3.3L10.6 5.5 8.4 7.7"/>'
            '<path d="M13 10.5H5.5M7.6 8.3L5.5 10.5l2.1 2.2"/>',
    "layers": '<path d="M8 2.8l5.2 2.6L8 8 2.8 5.4 8 2.8z"/>'
              '<path d="M2.8 8.4L8 11l5.2-2.6"/>',
    "clock": '<circle cx="8" cy="8" r="5.3"/><path d="M8 4.9V8l2.3 1.5"/>',
    "monitor": '<rect x="2.4" y="3.4" width="11.2" height="7.2" rx="1.1"/>'
               '<path d="M6.2 13h3.6M8 10.6V13"/>',
}


def _svg(body: str, color: str, width: float = 1.5) -> bytes:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" '
        f'fill="none" stroke="{color}" stroke-width="{width}" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</svg>"
    ).encode("utf-8")


def _pixmap(body: str, color: str, size: int, scale: int, width: float) -> QPixmap:
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_svg(body, color, width)))
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pm.setDevicePixelRatio(scale)
    return pm


# 品牌标识：与 assets/logo.svg、exe 图标同一几何。
# 它是有填充的图形，不能走上面的描边管线，所以单独一段模板。
_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">'
    '<rect width="256" height="256" rx="56" fill="{ink}"/>'
    '<polygon points="128,44 200.7,86 200.7,170 128,212 55.3,170 55.3,86" fill="{paper}"/>'
    '<circle cx="128" cy="112" r="27" fill="{ink}"/>'
    '<path d="M115 130h26l8 42h-42z" fill="{ink}"/></svg>'
)


def make_logo(size: int = 24, ink: str = INK, paper: str = "#fafafa") -> QIcon:
    """蜂窝一格 + 锁孔。桌面端与网页端共用同一个图形。"""
    data = QByteArray(_LOGO_SVG.format(ink=ink, paper=paper).encode("utf-8"))
    icon = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.GlobalColor.transparent)
        renderer = QSvgRenderer(data)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
        painter.end()
        pm.setDevicePixelRatio(scale)
        icon.addPixmap(pm, QIcon.Mode.Normal, QIcon.State.Off)
    return icon


# 标题栏 / 任务栏 / Alt-Tab 会按 DPI 取不同尺寸（100% 取 16，150% 取 24，200% 取 32…），
# 所以应用图标必须把这些尺寸都备齐，让系统自己挑，而不是只给一张 256 让系统缩小。
_APP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def app_icon() -> QIcon:
    """应用级图标：窗口标题栏左上角、任务栏、Alt-Tab 共用这一个。

    优先读 `assets/logo_<n>.png`。这几张是 `tools/make_logo.py` **逐尺寸单独画**的
    （16px 只画锁孔、24/32 加粗锁孔），缩到 16px 仍能辨认；如果只拿 256 的图让系统
    缩小，六边形和内孔会糊成一团。文件不在时回退到 SVG 渲染，保证永远有图标。
    """
    from ..runtime import RESOURCE_ROOT

    icon = QIcon()
    for size in _APP_ICON_SIZES:
        path = RESOURCE_ROOT / "assets" / f"logo_{size}.png"
        if path.exists():
            pm = QPixmap(str(path))
            if not pm.isNull():
                icon.addPixmap(pm)

    if icon.isNull():
        for size in _APP_ICON_SIZES:
            icon.addPixmap(make_logo(size).pixmap(size, size))

    return icon


def make_icon(name: str, color: str = INK, size: int = 16, width: float = 1.5) -> QIcon:
    """返回带 2 倍图与禁用态的多分辨率图标。"""
    body = _PATHS[name]
    icon = QIcon()
    for scale in (1, 2):
        icon.addPixmap(_pixmap(body, color, size, scale, width),
                       QIcon.Mode.Normal, QIcon.State.Off)
        icon.addPixmap(_pixmap(body, MUTED, size, scale, width),
                       QIcon.Mode.Disabled, QIcon.State.Off)
    return icon
