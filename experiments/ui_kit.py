"""组件总览：把 components.py 的每个变体摆一屏，用于验收、截图与文档。

不是产品界面，不进 exe 主流程；只用来证明「组件拆分清晰、状态覆盖完整」。

运行：
    python experiments/ui_kit.py               # 亮色，输出 ui_kit.png
    HV_THEME=dark python experiments/ui_kit.py # 暗色，输出 ui_kit_dark.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QVBoxLayout, QWidget,
)

from honeyvault.gui import components as ui  # noqa: E402
from honeyvault.gui import style  # noqa: E402

OUT = ROOT / "experiments" / "results"
VARIANTS = [("default", "主操作"), ("secondary", "次级"), ("outline", "描边"),
            ("ghost", "幽灵"), ("destructive", "危险"), ("link", "链接")]


def _label(text: str, kind: str = "Hint") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(kind)
    return lab


def _row(*widgets) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(style.S2)
    for w in widgets:
        lay.addWidget(w)
    lay.addStretch(1)
    return box


def _section(title: str, desc: str) -> tuple[QWidget, QVBoxLayout]:
    frame, body = ui.card(title, desc, padding=style.S5)
    body.setSpacing(style.S3)
    return frame, body


def build() -> QWidget:
    root = QWidget()
    root.setObjectName("Page")
    root.setWindowTitle("组件库 · macOS")
    lay = QVBoxLayout(root)
    lay.setContentsMargins(style.S6, style.S5, style.S6, style.S6)
    lay.setSpacing(style.S4)

    # ---------------- 页头
    head = QVBoxLayout()
    head.setSpacing(2)
    head.addWidget(_label("组件库", "Title"))
    head.addWidget(_label(
        "macOS HIG 语义 token 在 PySide6 上的移植 · 全部颜色来自 style.THEMES，"
        "组件本身不写任何色值", "CardDesc"))
    lay.addLayout(head)
    lay.addWidget(ui.divider())

    # ---------------- Button
    btn_card, btn_body = _section("Button", "六种变体 / 四种尺寸 / 状态：hover、pressed、focus、disabled、loading")
    btn_body.addWidget(_label("变体 · variant", "FieldLabel"))
    variant_row = _row(*[ui.button(label, variant=key) for key, label in VARIANTS])
    btn_body.addWidget(variant_row)
    btn_body.addWidget(ui.divider())
    btn_body.addWidget(_label("尺寸 · size（sm 26 / md 30 / lg 34 / icon 28）", "FieldLabel"))
    small = ui.button("小按钮", variant="outline", size="sm")
    mid = ui.button("默认按钮", variant="outline", size="md")
    big = ui.button("大按钮", variant="outline", size="lg")
    icon_only = ui.icon_button("refresh", tooltip="刷新")
    btn_body.addWidget(_row(small, mid, big, icon_only))
    btn_body.addWidget(ui.divider())
    btn_body.addWidget(_label("状态 · state", "FieldLabel"))
    loading = ui.button("保存", variant="default", size="md")
    loading.set_loading(True, "正在保存…")
    disabled = ui.button("同步上传", variant="default", size="md")
    disabled.setEnabled(False)
    focused = ui.button("键盘聚焦", variant="outline", size="md")
    danger_disabled = ui.button("删除", variant="destructive", size="md")
    danger_disabled.setEnabled(False)
    btn_body.addWidget(_row(loading, disabled, focused, danger_disabled))
    btn_body.addStretch(1)
    lay.addWidget(btn_card)

    # ---------------- Input
    in_card, in_body = _section("Input", "默认 / 只读 / 禁用 / 错误；错误信息就地显示在字段下方")
    g = QGridLayout()
    g.setHorizontalSpacing(style.S4)
    g.setVerticalSpacing(style.S3)

    normal = QLineEdit()
    normal.setPlaceholderText("机构名称")
    focus = QLineEdit("**** 0791 · 只读")
    focus.setReadOnly(True)
    disabled_in = QLineEdit("禁用态")
    disabled_in.setEnabled(False)
    invalid = QLineEdit("13800")
    invalid.setProperty("invalid", "true")
    invalid.setPlaceholderText("手机号")

    g.addWidget(ui.field("默认", normal, hint="占位符用 tertiary-label，不抢正文"), 0, 0)
    g.addWidget(ui.field("只读", focus, hint="可选中复制，不可编辑"), 0, 1)
    g.addWidget(ui.field("禁用", disabled_in, hint="底色 muted，文字降为禁用灰"), 1, 0)
    err_field = ui.field("错误", invalid)
    err_field.set_error("必须是 11 位手机号")
    g.addWidget(err_field, 1, 1)
    in_body.addLayout(g)
    in_body.addWidget(ui.divider())
    in_body.addWidget(_label("复选框 · 勾选态为蓝底白勾（QSS 引用 assets/check_32.png）", "FieldLabel"))
    off = QCheckBox("显示输入")
    on = QCheckBox("显示输入")
    on.setChecked(True)
    lock = QCheckBox("禁用")
    lock.setChecked(True)
    lock.setEnabled(False)
    in_body.addWidget(_row(off, on, lock))
    in_body.addStretch(1)
    lay.addWidget(in_card)

    # ---------------- Badge / Alert
    mix_row = QHBoxLayout()
    mix_row.setSpacing(style.S4)

    badge_card, badge_body = _section("Badge", "五种语义：中性 / 描边 / 成功 / 警告 / 危险")
    badge_body.addWidget(_row(ui.badge("强调", "default"), ui.badge("中性", "secondary"),
                              ui.badge("描边", "outline"), ui.badge("成功", "success"),
                              ui.badge("警告", "warning"), ui.badge("危险", "destructive")))
    badge_body.addWidget(_label("浅底 + 同色字，只用系统色，不做重色块。"))
    badge_body.addStretch(1)
    mix_row.addWidget(badge_card, 1)

    alert_card, alert_body = _section("Alert", "三种语气：中性 / 成功 / 危险")
    alert_body.addWidget(ui.alert("服务端离线，改动仅保存到本地，恢复后点「同步上传」。"))
    alert_body.addWidget(ui.alert("已同步到服务端，当前为 v3。",
                                  tone="success", title="上传成功", icon="check"))
    alert_body.addWidget(ui.alert("主密码与 PIN 不匹配，本次尝试已计入失败次数。",
                                  tone="destructive", title="解锁失败"))
    alert_body.addStretch(1)
    mix_row.addWidget(alert_card, 1)
    lay.addLayout(mix_row)

    # ---------------- Skeleton / Empty
    state_row = QHBoxLayout()
    state_row.setSpacing(style.S4)
    sk_card, sk_body = _section("Skeleton", "加载占位，形状与最终内容一致")
    sk_body.addWidget(ui.skeleton(180, 14))
    sk_body.addWidget(ui.skeleton(260, 14))
    sk_body.addWidget(ui.skeleton(140, 14))
    sk_body.addStretch(1)
    state_row.addWidget(sk_card, 1)

    em_card, em_body = _section("Empty state", "空数据与无搜索结果分开写文案")
    em_body.addWidget(ui.empty_state("还没有凭证", "点「新增凭证」录入第一条"))
    em_body.addStretch(1)
    state_row.addWidget(em_card, 1)
    lay.addLayout(state_row)

    # ---------------- Card
    demo_card, demo_body = _section("Card", "分组面板：白底 + 1px 发丝边 + 极轻投影，对应 macOS 的 inset grouped")
    demo_body.addWidget(_label("卡片内部的第一行正文。次级信息用 muted-foreground，不靠缩小字号硬压。"))
    demo_body.addWidget(ui.divider())
    demo_body.addWidget(_row(ui.button("次要", variant="outline"),
                              ui.button("主要", variant="default")))
    demo_body.addStretch(1)
    lay.addWidget(demo_card)

    lay.addStretch(1)
    root._focus_target = focused       # noqa: SLF001  截图前由 main 设置焦点
    return root


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setStyleSheet(style.QSS)
    win = build()
    win.show()
    # 窗口未激活时 setFocus 会被忽略，必须等它真正显示出来再设
    QTimer.singleShot(120, win._focus_target.setFocus)

    suffix = "" if style.active_theme() == "light" else "_" + style.active_theme()

    def snap() -> None:
        path = OUT / f"ui_kit{suffix}.png"
        win.grab().save(str(path))
        print("已保存", path, win.size().width(), "x", win.size().height())
        app.quit()

    QTimer.singleShot(500, snap)
    app.exec()


if __name__ == "__main__":
    main()
