"""可复用组件层（macOS HIG 的 Qt 移植）。

每个函数对应一类系统控件，接口只暴露「变体 + 尺寸 + 内容」，不暴露颜色 ——
颜色全部由 style.py 的 token 与属性选择器决定。换主题不用改这里任何一行。

    button("保存", variant="default")        # 六变体：default/secondary/outline/ghost/destructive/link
    icon_button("search", tooltip="搜索")     # 28×28 图标按钮
    card("账号表", "只有加盐哈希")             # 分组面板（白底 + 发丝边 + 轻阴影）
    field("主密码", inp, hint="至少 6 位")     # 标签在上 + 错误态
    badge("在线", tone="success")             # 状态胶囊
    alert("服务端离线，已仅保存到本地", tone="destructive")
    empty_state("还没有凭证", "点「新增」录入第一条")

交互状态统一在组件里处理：
    · hover / pressed / disabled / focus  → QSS 选择器（style.py）
    · loading                            → Button.set_loading(True)
    · error                              → Field.set_error("...") / Input.set_invalid(True)
    · 面板阴影                            → elevate(widget)（QSS 没有 box-shadow）
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from . import style
from .icons import make_icon

# macOS 的字体栈：SF Pro → 系统中文 → Windows 回退。
# 缺 SF 时 PingFang/雅黑接管，字重与字号档位不变，版面不会跳。
UI_FAMILIES = ["SF Pro Text", "PingFang SC", "Microsoft YaHei UI", "Segoe UI"]


class _FocusRingFilter(QObject):
    """只在键盘导航时给控件加焦点环——等价于 CSS 的 `:focus-visible`。

    问题：Qt 没有 `:focus` 与 `:focus-visible` 的区别，鼠标点一下按钮，按钮就
    带着 2px 蓝框一直亮到焦点转移，看起来像"这个按钮被选中了"，与实际流程不符。

    做法：盯着 FocusIn 的 reason——Tab / Shift+Tab / 快捷键才算键盘导航，鼠标
    点击不算。命中时把 `focusRing` 置为 true，QSS 只认这个属性。
    输入框（QLineEdit）不走这套：文本光标在哪，边框亮到哪，是用户要的信息。
    """

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        etype = event.type()
        if etype not in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            return False
        # 应用级过滤器会收到所有 QObject 的事件（样式、布局、定时器…），
        # 只有 QWidget 才有 style() 可 repolish
        if not isinstance(obj, QWidget):
            return False
        if etype == QEvent.Type.FocusIn:
            self._mark(obj, event.reason() in (
                Qt.FocusReason.TabFocusReason,
                Qt.FocusReason.BacktabFocusReason,
                Qt.FocusReason.ShortcutFocusReason,
            ))
        else:
            self._mark(obj, False)
        return False

    @staticmethod
    def _mark(widget, on: bool) -> None:
        # 属性没变就不要 repolish：每敲一次 Tab 都重算样式会闪
        if widget.property("focusRing") == on:
            return
        widget.setProperty("focusRing", on)
        style_ = widget.style()
        style_.unpolish(widget)
        style_.polish(widget)
        widget.update()


_focus_filter: _FocusRingFilter | None = None


def install_focus_ring(app) -> None:
    """挂到 QApplication 上（app.py 里调用一次）。"""
    global _focus_filter
    if _focus_filter is not None:
        return
    _focus_filter = _FocusRingFilter(app)
    app.installEventFilter(_focus_filter)


def variant_icon_color(variant: str) -> str:
    """图标跟随文字颜色。做成函数而不是常量，切换主题后取到的才是新 token。"""
    return {
        "default": style.ACCENT_FG,
        "secondary": style.SECONDARY_FG,
        "outline": style.FG,
        "ghost": style.FG,
        "destructive": style.DESTRUCTIVE,
        "link": style.ACCENT,
    }[variant]

_SIZES = {
    "sm": (style.H_SM, style.FONT_SM),
    "md": (style.H_MD, style.FONT_BASE),
    "lg": (style.H_LG, style.FONT_BASE),
    "icon": (style.ICON_BTN, style.FONT_BASE),
}


def _repolish(widget: QWidget) -> None:
    """动态属性改完后必须重新 polish，否则 QSS 选择器不生效。"""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _set(widget: QWidget, name: str, value) -> None:
    widget.setProperty(name, value)
    _repolish(widget)


def _font(size_px: int, weight: QFont.Weight | None = None) -> QFont:
    f = QFont()
    f.setFamilies(UI_FAMILIES)
    f.setPixelSize(size_px)
    if weight is not None:
        f.setWeight(weight)
    return f


def elevate(widget: QWidget, *, blur: int = 18, dy: int = 2, alpha: int = 26) -> QWidget:
    """分组面板的投影。

    QSS 没有 box-shadow，macOS 那种"卡片浮在灰底上"的层次只能靠 Qt 的阴影特效。
    参数取得很轻（18px 模糊 / 2px 下移 / 10% 黑）：macOS 的分组面板本来就只有
    一道几乎看不见的投影，重了立刻变成网页卡片。
    """
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)
    return widget


# ------------------------------------------------------------------ Button

class Button(QPushButton):
    """带 loading 态的按钮。

    两个细节：
      · loading 时**不禁用**，而是屏蔽信号。禁用会让主按钮变灰，用户会以为
        是"不可用"，而不是"正在进行"；
      · 文案保留原文宽度并追加循环的点，既表达进行中，也不会让按钮忽宽忽窄
        把旁边的「取消」推来推去。
    """

    def __init__(self, text: str = "", *, variant: str = "default",
                 size: str = "md", icon: str | None = None,
                 parent: QWidget | None = None):
        super().__init__(text, parent)
        height, font_size = _SIZES[size]
        self.setProperty("variant", variant)
        self.setFixedHeight(height)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(text) + style.S5)
        self.setFont(_font(font_size, QFont.Weight.Medium))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(text)
        if icon:
            self.setIcon(make_icon(icon, variant_icon_color(variant), 14))
            self.setIconSize(QSize(14, 14))
        if variant == "link":
            self.setFlat(True)
        self._text = text
        self._loading = False
        self._dots = 0
        self._timer: QTimer | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # 默认按钮语义交给调用方：只有对话框里的主操作才 setDefault(True)，
        # 否则窗口里会同时存在多个"回车触发"的按钮。
        self.setAutoDefault(False)

    # -------------------------------------------------- 状态
    def set_loading(self, loading: bool, text: str = "处理中") -> None:
        if loading == self._loading:
            return
        self._loading = loading
        if loading:
            self._text = self.text()
            self.blockSignals(True)          # 拦住点击，但保持主色
            self._base = text
            self._dots = 0
            self.setText(text)
            self.setAccessibleName(text)
            if self._timer is None:
                self._timer = QTimer(self)
                self._timer.setInterval(400)
                self._timer.timeout.connect(self._tick)
            self._timer.start()
        else:
            if self._timer:
                self._timer.stop()
            self.setText(self._text)
            self.setAccessibleName(self._text)
            self.blockSignals(False)

    def _tick(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.setText(self._base + "·" * self._dots)

    def is_loading(self) -> bool:
        return self._loading


def button(text: str = "", *, variant: str = "default", size: str = "md",
           icon: str | None = None, on_click=None, tooltip: str | None = None,
           shortcut: str | None = None, parent: QWidget | None = None) -> Button:
    btn = Button(text, variant=variant, size=size, icon=icon, parent=parent)
    if on_click:
        btn.clicked.connect(lambda: on_click())
    if tooltip:
        btn.setToolTip(tooltip)
        btn.setAccessibleDescription(tooltip)
    if shortcut:
        btn.setShortcut(shortcut)
    return btn


def icon_button(name: str, *, tooltip: str, variant: str = "ghost",
                icon_size: int = 16, stroke: float = 1.5,
                on_click=None, parent: QWidget | None = None) -> QToolButton:
    """28×28 图标按钮。必须给 tooltip —— 纯图标控件的可访问名不能为空。

    icon_size / stroke 留给需要"更重"的场合：对话框右上角的关闭键把它抬到
    18px / 1.7，线更粗、字形更满，才在第一眼看得清。
    """
    btn = QToolButton(parent)
    btn.setIcon(make_icon(name, variant_icon_color(variant), icon_size, stroke))
    btn.setIconSize(QSize(icon_size, icon_size))
    btn.setFixedSize(style.ICON_BTN, style.ICON_BTN)
    btn.setProperty("variant", variant)
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    if on_click:
        btn.clicked.connect(lambda: on_click())
    return btn


# ------------------------------------------------------------------ Account

class AccountButton(QPushButton):
    """页头右侧的账号入口：头像 + 账号名 + 展开箭头。

    为什么不用 `setIcon()`：原生图标只能画在文字左侧，而账号菜单需要在名字
    后面挂一个向下的箭头，表示"点开有菜单"。这里用子控件拼版式，所有子控件
    设为鼠标穿透，点击、悬停、焦点仍然落在按钮本身，键盘 Enter/Space 照常可用。
    """

    def __init__(self, login_id: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("role", "account")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(style.H_MD)
        self.setAccessibleName(f"账号菜单：{login_id}")
        self.setAccessibleDescription("打开账号菜单，可切换账号或退出登录")
        self.setToolTip("账号菜单 · 切换账号 / 退出登录")

        row = QHBoxLayout(self)
        row.setContentsMargins(style.S1, 0, style.S2, 0)
        row.setSpacing(style.S1 + 2)

        avatar = QLabel(login_id[:1].upper() or "?")
        avatar.setProperty("role", "avatar")
        avatar.setFixedSize(22, 22)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)

        name = QLabel(self.fontMetrics().elidedText(
            login_id, Qt.TextElideMode.ElideMiddle, 176))
        name.setObjectName("AccountName")

        chevron = QLabel()
        chevron.setPixmap(make_icon("chevron_down", style.MUTED_FG, 12).pixmap(12, 12))
        chevron.setFixedSize(12, 12)

        for w in (avatar, name, chevron):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)

        self.setFixedWidth(
            style.S1 + 22 + (style.S1 + 2) + name.sizeHint().width()
            + (style.S1 + 2) + 12 + style.S2
        )


# ------------------------------------------------------------------ Card

def card(title: str | None = None, desc: str | None = None,
         *, body_spacing: int = style.S3,
         padding: int = style.S4, shadow: bool = True) -> tuple[QFrame, QVBoxLayout]:
    """分组面板：Header（标题 + 描述）/ Content，调用方往 body 里加内容。

    返回 (容器, body 布局)。macOS 的分组面板是白底 + 发丝边 + 极轻投影，
    投影由 elevate() 挂，QSS 只负责边框与圆角。
    """
    frame = QFrame()
    frame.setObjectName("CardBox")
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(padding, padding, padding, padding)
    outer.setSpacing(style.S3)

    if title:
        head = QVBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("CardTitle")
        head.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("CardDesc")
            d.setWordWrap(True)
            head.addWidget(d)
        outer.addLayout(head)

    body = QVBoxLayout()
    body.setContentsMargins(0, 0, 0, 0)
    body.setSpacing(body_spacing)
    outer.addLayout(body, 1)
    if shadow:
        elevate(frame)
    return frame, body


def section_header(title: str, desc: str | None = None,
                   trailing: QWidget | None = None) -> QWidget:
    """区块标题行：左标题（+ 描述），右侧可挂操作。"""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(style.S3)
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("Section")
    col.addWidget(t)
    if desc:
        d = QLabel(desc)
        d.setObjectName("Hint")
        d.setWordWrap(True)
        col.addWidget(d)
    row.addLayout(col, 1)
    if trailing is not None:
        row.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)
    return box


# ------------------------------------------------------------------ Badge

def badge(text: str, tone: str = "secondary") -> QLabel:
    """tone: default | secondary | outline | success | warning | destructive"""
    lab = QLabel(text)
    lab.setProperty("badge", tone)
    lab.setFont(_font(style.FONT_XS, QFont.Weight.Medium))
    lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lab.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    lab.setAccessibleName(text)
    return lab


# ------------------------------------------------------------------ Field

class Field(QWidget):
    """标签在上、控件在下，下方留一行错误/帮助文字（按需显隐，不占位）。"""

    def __init__(self, label: str, widget: QWidget, *, hint: str | None = None,
                 reserve: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.widget = widget
        self._hint = hint
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(style.S1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(style.S2)
        self.label = QLabel(label)
        self.label.setObjectName("FieldLabel")
        self.label.setFixedHeight(16)
        self._optional = QLabel("")
        self._optional.setObjectName("Muted")
        self._optional.setFixedHeight(16)
        row.addWidget(self.label)
        row.addStretch(1)
        row.addWidget(self._optional)
        lay.addLayout(row)

        widget.setFixedHeight(style.H_MD)
        if isinstance(widget, QLineEdit):
            widget.setAccessibleName(label)
        lay.addWidget(widget)

        # 帮助/错误文字。reserve=True 时始终占一行高度——两列表单里必须有，
        # 否则某一列多出提示、另一列没有时，两列的输入框会错开一行。
        # 单列表单传 reserve=False，省掉空行，间距更紧凑。
        # 水平策略设为 Ignored，长提示不会把所在列撑宽。
        self.msg = QLabel(hint or "")
        self.msg.setObjectName("Hint")
        self.msg.setWordWrap(False)
        self.msg.setFixedHeight(16)
        self.msg.setToolTip(hint or "")
        self.msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.msg)
        self._reserve = reserve
        if not reserve and not hint:
            self.msg.hide()

        self.label.setBuddy(widget)

    # -------------------------------------------------- 状态
    def set_error(self, text: str) -> None:
        self.msg.setText(text)
        self.msg.setToolTip(text)
        self.msg.setObjectName("Warn")
        self.msg.show()
        _repolish(self.msg)
        if isinstance(self.widget, QLineEdit):
            self.widget.setProperty("invalid", "true")
            _repolish(self.widget)

    def clear_error(self) -> None:
        self.msg.setText(self._hint or "")
        self.msg.setObjectName("Hint")
        _repolish(self.msg)
        self.msg.setVisible(self._reserve or bool(self._hint))
        if isinstance(self.widget, QLineEdit):
            self.widget.setProperty("invalid", "false")
            _repolish(self.widget)

    def set_optional(self, text: str) -> None:
        self._optional.setText(text)

    def set_hint(self, text: str) -> None:
        """改帮助文字（例如实时显示口令形态）；处于错误态时不覆盖错误。"""
        self._hint = text
        if self.msg.objectName() != "Warn":
            self.msg.setText(text)
            self.msg.setToolTip(text)


def field(label: str, widget: QWidget, *, hint: str | None = None,
          optional: str | None = None, reserve: bool = True) -> Field:
    f = Field(label, widget, hint=hint, reserve=reserve)
    if optional:
        f.set_optional(optional)
    return f


# ------------------------------------------------------------------ Alert

def alert(text: str, *, tone: str = "default", title: str | None = None,
          icon: str | None = None) -> QFrame:
    frame = QFrame()
    frame.setProperty("alert", tone)
    frame.setAccessibleName(title or text)
    row = QHBoxLayout(frame)
    row.setContentsMargins(style.S3, style.S2, style.S3, style.S2)
    row.setSpacing(style.S2)
    if icon is None:
        icon = "alert" if tone == "destructive" else "info"
    color = {
        "destructive": style.DESTRUCTIVE,
        "success": style.SUCCESS,
        "default": style.MUTED_FG,
    }.get(tone, style.MUTED_FG)
    pic = QLabel()
    pic.setPixmap(make_icon(icon, color, 15).pixmap(15, 15))
    pic.setFixedSize(15, 15)
    row.addWidget(pic, 0, Qt.AlignmentFlag.AlignTop)
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(2)
    if title:
        t = QLabel(title)
        t.setProperty("alertTitle", tone)
        col.addWidget(t)
    body = QLabel(text)
    body.setObjectName("CardDesc")
    body.setWordWrap(True)
    col.addWidget(body)
    row.addLayout(col, 1)
    return frame


def empty_state(title: str, desc: str, *, icon: str = "inbox") -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, style.S5, 0, style.S5)
    lay.setSpacing(style.S2)
    pic = QLabel()
    pic.setPixmap(make_icon(icon, style.TERTIARY_FG, 24).pixmap(24, 24))
    pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(pic)
    t = QLabel(title)
    t.setObjectName("Section")
    t.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(t)
    d = QLabel(desc)
    d.setObjectName("Hint")
    d.setAlignment(Qt.AlignmentFlag.AlignCenter)
    d.setWordWrap(True)
    lay.addWidget(d)
    return box


def skeleton(width: int, height: int, *, radius: int | None = None) -> QWidget:
    """骨架块：加载中占位，形状与最终内容一致，避免布局跳动。"""
    w = QWidget()
    w.setProperty("skeleton", "true")
    w.setFixedSize(width, height)
    if radius is not None:
        w.setStyleSheet(f"border-radius: {radius}px;")
    return w


def divider(horizontal: bool = True) -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    if horizontal:
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    else:
        line.setFixedWidth(1)
        line.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
    return line


def mono_font(size_px: int = style.FONT_BASE) -> QFont:
    """等宽字体：账号、口令、时间等需要逐位对齐的列。"""
    f = QFont()
    f.setFamilies(["SF Mono", "Cascadia Mono", "Consolas", "Courier New"])
    f.setPixelSize(size_px)
    return f
