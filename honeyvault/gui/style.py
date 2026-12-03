"""设计令牌（design tokens）：macOS 人机界面指南的语义层，桌面端唯一颜色来源。

三条规则，改样式时不要破坏：

1. **颜色只走语义 token**。组件里不写 hex，只引用 `style.FG` / `style.ACCENT` /
   `style.MUTED_FG` 这类语义名。换主题只改 THEMES 表，组件一行不动。
2. **尺寸只有一个源**。控件高、行高、圆角、间距都在下面这几个常量里，
   QSS 里不出现裸数字。
3. **亮暗双主题同时定义**。dark 不是"把颜色反过来"，而是按 macOS 深色模式
   独立给值（窗口更深、卡片略亮、边框用透明白）。

与上一版（shadcn/ui）的关系：
    结构没变，仍是「语义 token → 组件 → 窗口」三层；变的是**取值**。
    shadcn 是网页的灰阶体系（纯黑白、无彩色），macOS 是
    「中性灰底 + 系统色点缀」——主按钮是系统蓝，破坏性操作是系统红，
    成功态是系统绿，其余全部收敛到 label / secondaryLabel / separator 三级灰。

配色依据（macOS 11+ 系统色，sRGB）：
    systemBlue    #0A7AFF      systemRed     #FF3B30（文字用 #D70015）
    systemGreen   #34C759      systemOrange  #FF9F0A
    windowBackground      #ECECEC
    controlBackground     #FFFFFF
    label / secondaryLabel / tertiaryLabel  #1D1D1F / #6E6E73 / #8E8E93

Qt 的能力边界（如实近似，不假装做到）：
  · QSS 没有 box-shadow。面板阴影用 `QGraphicsDropShadowEffect`（见 components.elevate），
    焦点环没有半透明外发光，用 2px 系统蓝边框代替——宽度在控件内部，不引起位移；
  · QSS 没有 color-mix()，半透明叠加（accent 12%、hover 6%）在生成样式表时预计算成实色。
"""
from __future__ import annotations

import os
from string import Template

# ---------------------------------------------------------------- 主题令牌

_RADIUS = 10                      # 卡片圆角基准（macOS 分组面板 ≈ 10）
SPACE_UNIT = 4                    # 间距基准：1 = 4px

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#ececec",           # windowBackgroundColor
        "fg": "#1d1d1f",           # labelColor
        "card": "#ffffff",         # controlBackgroundColor
        "card_fg": "#1d1d1f",
        "popover": "#ffffff",
        "popover_fg": "#1d1d1f",
        "primary": "#1d1d1f",      # 品牌色 / 最高对比面（按钮组里的"重"）
        "primary_fg": "#ffffff",
        "secondary": "#f2f2f4",    # 次级填充（分段控件底、卡片内浅块）
        "secondary_fg": "#1d1d1f",
        "muted": "#f0f0f2",
        "muted_fg": "#6e6e73",     # secondaryLabelColor
        "tertiary_fg": "#8e8e93",  # tertiaryLabelColor
        "accent": "#0a7aff",       # systemBlue：主按钮、选中、焦点
        "accent_fg": "#ffffff",
        "destructive": "#d70015",  # systemRed 深一档，白底上才有 4.5:1
        "destructive_fill": "#ff3b30",
        "success": "#248a3d",      # systemGreen 深一档
        "success_fill": "#34c759",
        "warning": "#c93400",
        "border": "#dcdcde",       # separatorColor（不透明版）
        "hairline": "#ececee",     # 表格行分隔，比边框更淡
        "input": "#d5d5d8",        # 输入框描边
        "field": "#ffffff",        # 输入框底
        "ring": "#0a7aff",
    },
    "dark": {
        "bg": "#1e1e1e",
        "fg": "#f5f5f7",
        "card": "#2c2c2e",
        "card_fg": "#f5f5f7",
        "popover": "#2c2c2e",
        "popover_fg": "#f5f5f7",
        "primary": "#f5f5f7",
        "primary_fg": "#1e1e1e",
        "secondary": "#3a3a3c",
        "secondary_fg": "#f5f5f7",
        "muted": "#3a3a3c",
        "muted_fg": "#a1a1a6",
        "tertiary_fg": "#8e8e93",
        "accent": "#0a84ff",
        "accent_fg": "#ffffff",
        "destructive": "#ff6961",
        "destructive_fill": "#ff453a",
        "success": "#30d158",
        "success_fill": "#30d158",
        "warning": "#ff9f0a",
        "border": "#3d3d40",
        "hairline": "#38383a",
        "input": "#4a4a4d",
        "field": "#1f1f21",
        "ring": "#0a84ff",
    },
}

# ---------------------------------------------------------------- 尺寸体系
# macOS 控件比网页紧凑：常规按钮 30、小按钮 26、行高 32
H_SM, H_MD, H_LG = 26, 30, 34
ROW_H = 32
ICON_BTN = 28
CLOSE_BTN = 32        # 对话框关闭键的热区：比常规图标按钮更宽，投屏时好点

# 间距档位：1=4 2=8 3=12 4=16 5=24 6=32
S1, S2, S3, S4, S5, S6 = (SPACE_UNIT * n for n in (1, 2, 3, 4, 6, 8))

# 圆角：小控件 5、按钮与输入框 6、卡片 10、弹层 12（macOS 的实际档位）
R_SM = 5
R_MD = 6
R_LG = _RADIUS
R_XL = 12

FONT_XS, FONT_SM, FONT_BASE = 11, 12, 13
FONT_TITLE = 21


# ---------------------------------------------------------------- 颜色工具

def _rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(fg_color: str, bg_color: str, alpha: float) -> str:
    """等价于 CSS 的 `color / alpha` 叠加在底色上，预计算成实色。

    macOS 里大量出现 `systemBlue 12%`（选中行）、`label 6%`（hover），
    QSS 不支持 alpha 语法，所以在生成样式表时算好。
    """
    fr, fg_, fb = _rgb(fg_color)
    br, bg_, bb = _rgb(bg_color)
    out = (round(fr * alpha + br * (1 - alpha)),
           round(fg_ * alpha + bg_ * (1 - alpha)),
           round(fb * alpha + bb * (1 - alpha)))
    return "#%02x%02x%02x" % out


# ---------------------------------------------------------------- 当前主题

_active = "light"
if os.environ.get("HV_THEME", "").lower() == "dark":
    _active = "dark"


def active_theme() -> str:
    return _active


def _palette(name: str | None = None) -> dict[str, str]:
    """基础 token + 派生色。派生色是 QSS 的必需品（见 mix 的说明），
    放在同一张表里，`build_qss` 与模块级常量才不会各算一套。"""
    t = dict(THEMES[name or _active])
    # 主按钮（系统蓝）的 hover / pressed：同色系加深，不做透明度叠加
    t["accent_hover"] = mix("#000000", t["accent"], 0.10)
    t["accent_pressed"] = mix("#000000", t["accent"], 0.20)
    # 破坏性按钮的 hover 底：系统红 8%
    t["destructive_soft"] = mix(t["destructive_fill"], t["card"], 0.10)
    t["destructive_hover"] = mix("#000000", t["destructive_fill"], 0.12)
    # 成功/警告的浅底
    t["success_soft"] = mix(t["success_fill"], t["card"], 0.14)
    t["warning_soft"] = mix(t["warning"], t["card"], 0.12)
    # 选中行：系统蓝 14%（macOS 列表选中在有焦点时就是这种浅蓝）
    t["selection"] = mix(t["accent"], t["card"], 0.14)
    # hover 行 / 按钮：label 4%
    t["row_hover"] = mix(t["fg"], t["card"], 0.045)
    t["control_hover"] = mix(t["fg"], t["card"], 0.05)
    t["control_pressed"] = mix(t["fg"], t["card"], 0.09)
    # 图标按钮的按下态：比普通控件再深一档，"点到了"要看得出来
    t["control_active"] = mix(t["fg"], t["card"], 0.14)
    t["muted_half"] = mix(t["muted"], t["card"], 0.55)
    t["muted_soft"] = mix(t["muted"], t["card"], 0.70)
    t["focus_ring"] = mix(t["accent"], t["card"], 0.35)
    # 滚动条滑块：三级灰与卡片之间取中，白底上才看得见
    t["scroll"] = mix(t["tertiary_fg"], t["card"], 0.45)
    return t


def tokens() -> dict[str, str]:
    return _palette()


def set_theme(name: str) -> None:
    """切换主题；切换后需要重新 setStyleSheet(style.QSS)。"""
    global _active, QSS
    if name not in THEMES:
        raise ValueError(f"未知主题 {name!r}，可选 {list(THEMES)}")
    _active = name
    _sync_globals()
    QSS = build_qss()


def _sync_globals() -> None:
    """把 token 暴露成模块级常量，组件直接 `style.FG` 引用，读起来比字典轻。"""
    g = globals()
    t = _palette()

    for key, name in (
        ("bg", "BG"), ("fg", "FG"), ("card", "CARD"), ("card_fg", "CARD_FG"),
        ("popover", "POPOVER"), ("popover_fg", "POPOVER_FG"),
        ("primary", "PRIMARY"), ("primary_fg", "PRIMARY_FG"),
        ("secondary", "SECONDARY"), ("secondary_fg", "SECONDARY_FG"),
        ("muted", "MUTED"), ("muted_fg", "MUTED_FG"), ("tertiary_fg", "TERTIARY_FG"),
        ("accent", "ACCENT"), ("accent_fg", "ACCENT_FG"),
        ("accent_hover", "ACCENT_HOVER"), ("accent_pressed", "ACCENT_PRESSED"),
        ("destructive", "DESTRUCTIVE"), ("destructive_fill", "DESTRUCTIVE_FILL"),
        ("success", "SUCCESS"), ("success_fill", "SUCCESS_FILL"),
        ("warning", "WARNING"),
        ("border", "BORDER"), ("hairline", "HAIRLINE"),
        ("input", "INPUT"), ("field", "FIELD"), ("ring", "RING"),
        ("destructive_soft", "DESTRUCTIVE_SOFT"),
        ("success_soft", "SUCCESS_SOFT"), ("warning_soft", "WARNING_SOFT"),
        ("selection", "SELECTION"),
        ("row_hover", "ROW_HOVER"), ("control_hover", "CONTROL_HOVER"),
        ("control_pressed", "CONTROL_PRESSED"),
        ("control_active", "CONTROL_ACTIVE"),
        ("muted_half", "MUTED_HALF"), ("muted_soft", "MUTED_SOFT"),
        ("focus_ring", "FOCUS_RING"), ("scroll", "SCROLL"),
    ):
        g[name] = t[key]

    # ---- 兼容旧名（其他模块可能还在用），逐步替换后删除
    g["INK"] = t["fg"]
    g["T1"] = t["fg"]
    g["T2"] = t["muted_fg"]
    g["T3"] = t["tertiary_fg"]
    g["SURFACE"] = t["card"]
    g["SURFACE_2"] = t["muted"]
    g["HOVER"] = t["control_hover"]
    g["ACTIVE"] = t["control_pressed"]
    g["LINE"] = t["border"]
    g["LINE_2"] = t["input"]
    g["DANGER"] = t["destructive"]
    g["OK"] = t["success"]


# ---------------------------------------------------------------- 对勾资源

def _check_rule(accent: str) -> str:
    """勾选态指示器：蓝底白勾的图片（`tools/make_check.py` 生成）。

    QSS 没有字形绘制能力，只能引用图片；图片缺失时退化成"实心蓝方块"，
    功能不受影响，只是少了那道勾。
    """
    try:
        from ..runtime import RESOURCE_ROOT

        path = RESOURCE_ROOT / "assets" / "check_32.png"
        if path.exists():
            return (f'image: url("{path.as_posix()}"); '
                    "background: transparent; border: none;")
    except Exception:
        pass
    return f"background: {accent}; border: 1px solid {accent};"


# ---------------------------------------------------------------- 样式表

_QSS = Template("""
/* macOS 的排版基准是 13pt 正文 / 11pt 辅助，字重比网页克制（Medium 只用在按钮） */
* {
    font-family: "SF Pro Text", "SF Pro Display", "PingFang SC",
                 "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: ${font_base}px;
}
QWidget { color: ${fg}; }
QMainWindow { background: ${bg}; }
QWidget#Page { background: ${bg}; }
QWidget#Sheet, QDialog { background: ${card}; }

/* ---------------------------------------------------------- 排版层级
   largeTitle 21 / title3 15 / body 13 / footnote 12 / caption 11 */
QLabel#Title       { font-size: ${font_title}px; font-weight: 600; color: ${fg}; }
QLabel#CardTitle   { font-size: 15px; font-weight: 600; color: ${fg}; }
QLabel#CardDesc    { font-size: ${font_sm}px; color: ${muted_fg}; }
QLabel#Section     { font-size: ${font_sm}px; font-weight: 600; color: ${fg}; }
QLabel#FieldLabel  { font-size: ${font_sm}px; font-weight: 500; color: ${muted_fg}; }
QLabel#Hint        { font-size: ${font_xs}px; color: ${muted_fg}; }
QLabel#Muted       { font-size: ${font_xs}px; color: ${tertiary_fg}; }
QLabel#Warn        { font-size: ${font_xs}px; color: ${destructive}; }
QLabel#Mono        { font-family: "SF Mono", "Cascadia Mono", "Consolas", monospace; }

/* ---------------------------------------------------------- 输入控件
   macOS text field：白底、1px 描边、圆角 6、左侧 8 内边距；
   聚焦时描边加粗到 2px 并变系统蓝——宽度在内部，不会把布局挤动。 */
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {
    background: ${field};
    border: 1px solid ${input};
    border-radius: ${r_md}px;
    padding: 0 ${s2}px;
    color: ${fg};
    selection-background-color: ${accent};
    selection-color: ${accent_fg};
}
QLineEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QComboBox:hover {
    border-color: ${tertiary_fg};
}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 2px solid ${accent};
    padding: 0 ${s2_minus1}px;
}
QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled {
    background: ${muted};
    color: ${tertiary_fg};
    border-color: ${border};
}
QLineEdit[readOnly="true"] {
    background: ${muted};
    color: ${muted_fg};
}
QLineEdit[readOnly="true"]:focus {
    border: 1px solid ${input};
    padding: 0 ${s2}px;
}
QLineEdit[invalid="true"] { border-color: ${destructive}; }
QLineEdit[invalid="true"]:focus {
    border: 2px solid ${destructive};
    padding: 0 ${s2_minus1}px;
}
QLineEdit::placeholder { color: ${tertiary_fg}; }

QComboBox::drop-down { border: none; width: 20px; }
/* 数字输入框的上下箭头是平台原生的方块，与这套皮肤不搭；
   隐藏后靠键盘/滚轮调值，输入体验不变 */
QSpinBox::up-button, QSpinBox::down-button { width: 0; border: none; }
QComboBox::down-arrow { width: 8px; height: 8px; }
QComboBox QAbstractItemView {
    border: 1px solid ${border};
    background: ${popover};
    selection-background-color: ${selection};
    selection-color: ${fg};
    outline: none;
    padding: ${s1}px;
}

/* ---------------------------------------------------------- 按钮
   变体：default(系统蓝) / secondary(浅灰) / outline(白底描边) /
         ghost(无底) / destructive(红字) / link(蓝字)
   尺寸：sm 26 / md 30 / lg 34，由组件工厂 setFixedHeight 落位 */
QPushButton {
    background: ${card};
    border: 1px solid ${input};
    border-radius: ${r_md}px;
    padding: 0 ${s3}px;
    color: ${fg};
    font-weight: 500;
}
QPushButton:hover   { background: ${control_hover}; }
QPushButton:pressed { background: ${control_pressed}; }

QPushButton[variant="default"] {
    background: ${accent}; border-color: ${accent}; color: ${accent_fg};
}
QPushButton[variant="default"]:hover {
    background: ${accent_hover}; border-color: ${accent_hover};
}
QPushButton[variant="default"]:pressed {
    background: ${accent_pressed}; border-color: ${accent_pressed};
}

QPushButton[variant="secondary"] {
    background: ${secondary}; border-color: transparent; color: ${secondary_fg};
}
QPushButton[variant="secondary"]:hover {
    background: ${control_pressed}; border-color: transparent;
}

QPushButton[variant="outline"] {
    background: ${card}; border-color: ${input}; color: ${fg};
}
QPushButton[variant="outline"]:hover   { background: ${control_hover}; }
QPushButton[variant="outline"]:pressed { background: ${control_pressed}; }

QPushButton[variant="ghost"] {
    background: transparent; border-color: transparent; color: ${fg};
}
QPushButton[variant="ghost"]:hover   { background: ${control_hover}; }
QPushButton[variant="ghost"]:pressed { background: ${control_pressed}; }

/* 工具栏里的破坏性操作只是红字，不加描边——相邻都是无底按钮，
   单独给它一个白框会让它显得比"主操作"还重 */
QPushButton[variant="destructive"] {
    background: transparent; border-color: transparent; color: ${destructive};
}
QPushButton[variant="destructive"]:hover {
    background: ${destructive_soft}; border-color: ${destructive}; color: ${destructive};
}
QPushButton[variant="destructive"]:pressed {
    background: ${destructive_soft}; border-color: ${destructive}; color: ${destructive};
}

/* 危险操作作为弹窗里的主按钮时用实底红（macOS 的 destructive alert 就是红按钮）；
   工具栏里的危险操作则只有红字，见上一条——两种语境不同，不能共用一套 */
QPushButton[variant="destructive"][emphasis="solid"] {
    background: ${destructive_fill}; border-color: ${destructive_fill}; color: #ffffff;
}
QPushButton[variant="destructive"][emphasis="solid"]:hover {
    background: ${destructive_hover}; border-color: ${destructive_hover}; color: #ffffff;
}
QPushButton[variant="destructive"][emphasis="solid"]:pressed {
    background: ${destructive_hover}; border-color: ${destructive_hover}; color: #ffffff;
}

QPushButton[variant="link"] {
    background: transparent; border-color: transparent;
    color: ${accent}; font-weight: 400; padding: 0 ${s1}px;
}
QPushButton[variant="link"]:hover { color: ${accent_hover}; }

/* 整行可点的列表型按钮（选择项、导航项）：左对齐 + 左内边距与字段齐平 */
QPushButton[align="left"] {
    text-align: left;
    padding-left: ${s3}px;
    padding-right: ${s5}px;      /* 右侧留给菜单指示箭头 */
}
QPushButton[align="left"]::menu-indicator { subcontrol-position: right center; right: ${s3}px; }

/* 禁用态放在所有变体之后，并显式列出变体：
   否则 [variant="default"] 会盖掉 :disabled，按钮看起来还能点 */
QPushButton:disabled,
QPushButton[variant="default"]:disabled,
QPushButton[variant="secondary"]:disabled,
QPushButton[variant="outline"]:disabled,
QPushButton[variant="ghost"]:disabled,
QPushButton[variant="destructive"]:disabled,
QPushButton[variant="link"]:disabled {
    background: ${muted};
    color: ${tertiary_fg};
    border-color: transparent;
}

/* 焦点：macOS 只在键盘导航时画焦点环，鼠标点击不留痕。
   QSS 没有 :focus-visible，所以用 components 的焦点过滤器写 focusRing 属性：
   传 `[focusRing="true"]` 而不是 `:focus` —— 否则点过的按钮会一直挂着蓝框，
   看起来像"选中态"，与实际流程不符。 */
QPushButton[focusRing="true"] { outline: none; border: 2px solid ${ring}; }
QPushButton[variant="default"][focusRing="true"] {
    border: 2px solid ${accent_pressed};
}
QPushButton[variant="ghost"][focusRing="true"],
QPushButton[variant="link"][focusRing="true"] { border: 2px solid ${ring}; }

/* ---------------------------------------------------------- 工具按钮 */
QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: ${r_md}px;
    padding: 0 ${s2}px;
    color: ${fg};
}
QToolButton:hover   { background: ${control_hover}; }
QToolButton:pressed { background: ${control_pressed}; }
QToolButton:disabled { color: ${tertiary_fg}; }
QToolButton[variant="destructive"] { color: ${destructive}; }
QToolButton[variant="destructive"]:hover { background: ${destructive_soft}; }
QToolButton[focusRing="true"] { border: 2px solid ${ring}; }

/* 对话框右上角的关闭键（role=close）：32×32 热区 + 18px 图标。
   底色只出现在 hover / pressed 上，静止时是一枚干净的叉，不抢标题；
   焦点用 2px 系统蓝描边代替外发光（QSS 画不出半透明环）。 */
QToolButton[role="close"] {
    border-radius: 8px;
    background: transparent;
    border: 1px solid transparent;
}
QToolButton[role="close"]:hover {
    background: ${control_pressed};
    border-color: transparent;
}
QToolButton[role="close"]:pressed {
    background: ${control_active};
    border-color: transparent;
}
QToolButton[role="close"][focusRing="true"] {
    border: 2px solid ${ring};
}

/* ---------------------------------------------------------- 账号入口
   页头右侧的账号胶囊：静息无底，hover 才浮出一层浅灰，与工具栏里的 ghost
   按钮同一套反馈节奏。内部子控件全部鼠标穿透，所以 hover 不会闪。 */
QPushButton[role="account"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: ${r_md}px;
    padding: 0;
}
QPushButton[role="account"]:hover  { background: ${control_hover}; }
QPushButton[role="account"]:pressed { background: ${control_pressed}; }
QPushButton[role="account"][focusRing="true"] { border: 2px solid ${ring}; }
QLabel[role="avatar"] {
    background: ${primary};
    color: ${primary_fg};
    border-radius: 11px;
    font-size: ${font_xs}px;
    font-weight: 600;
}
QLabel#AccountName {
    font-size: ${font_sm}px;
    font-weight: 500;
    color: ${fg};
}

/* ---------------------------------------------------------- 容器
   分组面板（macOS System Settings 的白卡）：白底 + 1px 发丝边 + 圆角 10 */
QWidget#CardBox {
    background: ${card};
    border: 1px solid ${border};
    border-radius: ${r_lg}px;
}
QWidget#Strip {
    background: ${muted_soft};
    border-top: 1px solid ${border};
}
QWidget#SheetFooter {
    background: ${card};
    border-top: 1px solid ${hairline};
}
QWidget#Divider { background: ${hairline}; }
QWidget#ToolbarRow {
    background: ${bg};
    border-bottom: 1px solid ${border};
}
QWidget#HeaderRow {
    background: ${bg};
}

/* ---------------------------------------------------------- 徽章 Badge
   macOS 的状态标签是"浅色底 + 同色文字 + 圆角胶囊"，不是重色块 */
QLabel[badge="default"] {
    background: ${selection}; color: ${accent};
    border: 1px solid transparent; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}
QLabel[badge="secondary"] {
    background: ${secondary}; color: ${muted_fg};
    border: 1px solid transparent; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}
QLabel[badge="outline"] {
    background: transparent; color: ${muted_fg};
    border: 1px solid ${border}; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}
QLabel[badge="success"] {
    background: ${success_soft}; color: ${success};
    border: 1px solid transparent; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}
QLabel[badge="warning"] {
    background: ${warning_soft}; color: ${warning};
    border: 1px solid transparent; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}
QLabel[badge="destructive"] {
    background: ${destructive_soft}; color: ${destructive};
    border: 1px solid transparent; border-radius: ${r_sm}px;
    padding: 1px ${s2}px; font-size: ${font_xs}px; font-weight: 500;
}

/* ---------------------------------------------------------- 提示条 Alert */
QFrame[alert="default"] {
    background: ${muted_soft}; border: 1px solid ${border};
    border-radius: ${r_lg}px;
}
QFrame[alert="success"] {
    background: ${success_soft}; border: 1px solid transparent;
    border-radius: ${r_lg}px;
}
QFrame[alert="destructive"] {
    background: ${destructive_soft}; border: 1px solid transparent;
    border-radius: ${r_lg}px;
}
QLabel[alertTitle="default"] { font-size: ${font_sm}px; font-weight: 600; color: ${fg}; }
QLabel[alertTitle="success"] { font-size: ${font_sm}px; font-weight: 600; color: ${success}; }
QLabel[alertTitle="destructive"] { font-size: ${font_sm}px; font-weight: 600; color: ${destructive}; }

/* ---------------------------------------------------------- 骨架屏 */
QWidget[skeleton="true"] {
    background: ${muted};
    border: none;
    border-radius: ${r_md}px;
}

/* ---------------------------------------------------------- 表格
   macOS 列表：无竖线、行分隔是发丝线、选中是系统蓝 14% 浅底、表头 11px 辅助色 */
QTableWidget {
    background: ${card};
    border: none;
    gridline-color: transparent;
    selection-background-color: ${selection};
    selection-color: ${fg};
    outline: none;
}
QTableWidget::item {
    padding: 0 ${s3}px;
    border-bottom: 1px solid ${hairline};
}
QTableWidget::item:selected { background: ${selection}; color: ${fg}; }
QHeaderView::section {
    background: ${card};
    color: ${muted_fg};
    border: none;
    border-bottom: 1px solid ${border};
    padding: 0 ${s3}px;
    min-height: ${row_h}px;
    font-size: ${font_xs}px;
    font-weight: 500;
}
QTableCornerButton::section { background: ${card}; border: none; }

/* ---------------------------------------------------------- 状态栏
   macOS 窗口底部是同一块材质的延伸，只留一条发丝线 */
QStatusBar {
    background: ${bg};
    color: ${muted_fg};
    border-top: 1px solid ${border};
    padding: 0 ${s4}px;
    min-height: 28px;
    font-size: ${font_xs}px;
}
QStatusBar QLabel { color: ${muted_fg}; font-size: ${font_xs}px; }
QStatusBar QLabel[tone="success"] { color: ${success}; }
/* error 与 destructive 都收：调用侧写 tone="error" 更贴近语义，
   早先的代码写的是 destructive，两个都认，避免"红字其实是灰的"这种事故 */
QStatusBar QLabel[tone="error"],
QStatusBar QLabel[tone="destructive"] { color: ${destructive}; }
QStatusBar::item { border: none; }

/* ---------------------------------------------------------- 复选框（对勾）
   未勾选：白底圆角小方框 + 1px 描边
   勾选：蓝底白勾的图片（tools/make_check.py），圆角已烘在图里
   4px 的 indicator 圆角与 macOS 复选框一致 */
QCheckBox { color: ${muted_fg}; font-size: ${font_sm}px; spacing: ${s2}px; }
QCheckBox::indicator {
    width: 15px; height: 15px;
    border: 1px solid ${input};
    border-radius: 4px;
    background: ${field};
}
QCheckBox::indicator:hover { border-color: ${accent}; }
QCheckBox::indicator:checked {
    ${check_rule}
}
QCheckBox:focus { outline: none; color: ${fg}; }
QCheckBox:disabled { color: ${tertiary_fg}; }
QCheckBox::indicator:disabled,
QCheckBox::indicator:checked:disabled {
    image: none;
    background: ${muted};
    border: 1px solid ${border};
}

/* ---------------------------------------------------------- 滚动条
   macOS 覆盖式滚动条：极细、无轨道、hover 才加深 */
QScrollBar:vertical { background: transparent; width: 11px; margin: 0; }
QScrollBar::handle:vertical {
    background: ${scroll}; border-radius: 4px; min-height: 28px;
    margin: 2px 3px 2px 3px;
}
QScrollBar::handle:vertical:hover { background: ${muted_fg}; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 0; }
QScrollBar::handle:horizontal {
    background: ${scroll}; border-radius: 4px; min-width: 28px;
    margin: 3px 2px 3px 2px;
}
QScrollBar::handle:horizontal:hover { background: ${muted_fg}; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: none; }

/* ---------------------------------------------------------- 弹出层 */
QListView, QListWidget {
    background: ${popover};
    border: 1px solid ${border};
    border-radius: ${r_md}px;
    selection-background-color: ${selection};
    selection-color: ${fg};
    outline: none;
    padding: ${s1}px;
}
QMenu {
    background: ${popover}; border: 1px solid ${border};
    border-radius: ${r_xl}px; padding: ${s1}px;
}
QMenu::item { padding: 5px ${s3}px; border-radius: ${r_sm}px; color: ${popover_fg}; }
QMenu::item:selected { background: ${selection}; }

QToolTip {
    background: ${popover}; color: ${fg};
    border: 1px solid ${border}; border-radius: ${r_sm}px;
    padding: 3px ${s2}px; font-size: ${font_sm}px;
}
""")


def build_qss(theme: str | None = None) -> str:
    """由 token 表生成 QSS。换主题时重新调用即可。"""
    t = _palette(theme)
    dims = dict(
        font_xs=FONT_XS, font_sm=FONT_SM, font_base=FONT_BASE, font_title=FONT_TITLE,
        s1=S1, s2=S2, s3=S3, s4=S4, s5=S5, s6=S6, s2_minus1=S2 - 1,
        r_sm=R_SM, r_md=R_MD, r_lg=R_LG, r_xl=R_XL,
        row_h=ROW_H,
        check_rule=_check_rule(t["accent"]),
    )
    return _QSS.substitute(**dims, **t)


_sync_globals()
QSS = build_qss()
