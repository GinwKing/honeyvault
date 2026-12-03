"""对话框组件：shadcn Dialog 的 Qt 移植。

统一结构（不要在别处另写一套）：

    ┌─────────────────────────────┐
    │ 标题            [×]          │   Header
    │ 描述（muted，可选）           │
    ├─────────────────────────────┤
    │ 内容                          │   Body
    ├─────────────────────────────┤
    │              [取消] [确认]    │   Footer（muted 底 + 上边框，主操作在右）
    └─────────────────────────────┘

三条约定：
  · 主操作永远在右下角，且整窗只有它是重色块；
  · 破坏性操作（删除）用 destructive 变体，不用系统原生弹窗；
  · 校验失败就地显示在字段下方，不弹二次对话框。
"""
from __future__ import annotations

import random
import string

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QCompleter, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ..service import BANKS, NOTES
from ..vault import Credential, mask_account
from . import components as ui
from . import style
from .icons import make_icon


class ModalDialog(QDialog):
    """所有对话框的骨架。子类只需要往 self.body 里塞内容。"""

    def __init__(self, parent=None, *, title: str = "", desc: str = "",
                 width: int = 460):
        super().__init__(parent)
        self.setObjectName("Sheet")
        self.setWindowTitle(title)
        self.setFixedWidth(width)
        self.setModal(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        # ---- header
        head = QWidget()
        h_lay = QVBoxLayout(head)
        # 上边距压到 8：关闭键做成 32×32 热区后，靠 32 与标题居中对齐，
        # 不再靠外边距"看起来对齐"。右侧只留 8，按钮自带内边距，视觉位置不变。
        h_lay.setContentsMargins(style.S5, style.S2, style.S2, style.S3)
        h_lay.setSpacing(style.S1)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(style.S3)
        self._title = QLabel(title)
        self._title.setObjectName("CardTitle")
        title_row.addWidget(self._title, 1)
        # 关闭键：18px / 1.7 描边的叉 + 32×32 热区。原来的 16px 图标装在 24px
        # 按钮里，笔画细、可点范围小，投屏时几乎要瞄准才点得到。
        close = ui.icon_button("close", tooltip="关闭（Esc）", icon_size=18, stroke=1.7,
                              on_click=self.reject, parent=self)
        close.setFixedSize(style.CLOSE_BTN, style.CLOSE_BTN)
        close.setProperty("role", "close")
        close.setAccessibleDescription("关闭对话框，等同于按 Esc")
        title_row.addWidget(close, 0, Qt.AlignmentFlag.AlignVCenter)
        h_lay.addLayout(title_row)
        self._desc = QLabel(desc)
        self._desc.setObjectName("CardDesc")
        self._desc.setWordWrap(True)
        h_lay.addWidget(self._desc)
        self._desc.setVisible(bool(desc))
        self._root.addWidget(head)

        # ---- body
        body_host = QWidget()
        body_host.setSizePolicy(QSizePolicy.Policy.Preferred,
                               QSizePolicy.Policy.Maximum)
        self.body = QVBoxLayout(body_host)
        self.body.setContentsMargins(style.S5, 0, style.S5, style.S4)
        self.body.setSpacing(style.S3)
        self._root.addWidget(body_host, 0)

        # ---- footer
        self._footer_widget = QWidget()
        self._footer_widget.setObjectName("SheetFooter")
        self.footer = QHBoxLayout(self._footer_widget)
        self.footer.setContentsMargins(style.S5, style.S2, style.S5, style.S2)
        self.footer.setSpacing(style.S2)
        self._root.addWidget(self._footer_widget)

    # ------------------------------------------------------------------
    def add_primary(self, text: str, *, on_click=None, variant: str = "default",
                    icon: str | None = None) -> ui.Button:
        btn = ui.button(text, variant=variant, icon=icon, on_click=on_click,
                        parent=self)
        self._primary = btn
        self.footer.addWidget(btn)
        return btn

    def add_cancel(self, text: str = "取消") -> ui.Button:
        btn = ui.button(text, variant="outline", on_click=self.reject, parent=self)
        self.footer.addWidget(btn)
        return btn

    def set_desc(self, text: str) -> None:
        self._desc.setText(text)
        self._desc.setVisible(bool(text))

    def finalize(self) -> None:
        """内容加完后调用：按内容调整尺寸并居中到父窗口。"""
        self.adjustSize()
        self._center_on_parent()

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        geo = parent.geometry()
        self.move(
            geo.center().x() - self.width() // 2,
            geo.center().y() - self.height() // 2,
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 关闭键是 Tab 链里的第一个控件，Qt 会在显示时把初始焦点给它，
        # 于是每个对话框一出来右上角就挂着一圈蓝色焦点环，看起来像"关闭是主操作"。
        # 这里在事件循环下一轮检查一次：只有当焦点确实落在关闭键上时才收回给对话框，
        # 已经指定了焦点（输入框、取消键）的对话框不受影响。
        QTimer.singleShot(0, self._settle_focus)

    def _settle_focus(self) -> None:
        if isinstance(self.focusWidget(), QToolButton):
            self.setFocus()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class ConfirmDialog(ModalDialog):
    """替掉 QMessageBox.question / critical —— 系统弹窗的按钮样式不受 QSS 控制。"""

    def __init__(self, parent, *, title: str, desc: str, ok_text: str = "确认",
                 cancel_text: str = "取消", destructive: bool = False):
        super().__init__(parent, title=title, desc=desc, width=420)
        # macOS 的 sheet：取消在左、主操作在右，整体靠右
        self.footer.insertStretch(0, 1)
        cancel = self.add_cancel(cancel_text)
        primary = self.add_primary(
            ok_text,
            variant="destructive" if destructive else "default",
            on_click=self.accept,
        )
        if destructive:
            # 实底红：弹窗里的"删除"是主操作，但语义是危险，不能是蓝色
            primary.setProperty("emphasis", "solid")
            primary.style().unpolish(primary)
            primary.style().polish(primary)
        # 回车 = 点主按钮（破坏性操作不设默认，避免误触）
        primary.setDefault(not destructive)
        # 用对象引用而不是 layout 下标：下标会被上面的 stretch 挤位
        (cancel if destructive else primary).setFocus()
        self.finalize()

    @classmethod
    def ask(cls, parent, *, title: str, desc: str, ok_text: str = "确认",
            destructive: bool = False) -> bool:
        dlg = cls(parent, title=title, desc=desc, ok_text=ok_text,
                  destructive=destructive)
        return dlg.exec() == QDialog.DialogCode.Accepted


class ChoiceDialog(ModalDialog):
    """从几个选项中选一个。选项做成整行可点的 outline 按钮，左对齐。"""

    def __init__(self, parent, *, title: str, desc: str,
                 options: list[tuple[str, str, str]]):
        """options: [(key, 主文案, 说明)]"""
        super().__init__(parent, title=title, desc=desc, width=430)
        self._chosen: str | None = None
        for key, label, note in options:
            btn = ui.button(label, variant="outline", on_click=None, parent=self)
            btn.setMinimumHeight(style.H_LG)
            btn.setProperty("align", "left")
            btn.clicked.connect(lambda _=False, k=key: self._pick(k))
            self.body.addWidget(btn)
            if note:
                hint = QLabel(note)
                hint.setObjectName("Muted")
                hint.setContentsMargins(style.S3, 0, 0, 0)
                self.body.addWidget(hint)
        self.body.addSpacing(style.S1)
        self.add_cancel("取消")
        self.finalize()

    def _pick(self, key: str) -> None:
        self._chosen = key
        self.accept()

    @property
    def chosen(self) -> str | None:
        return self._chosen


class CredentialDialog(ModalDialog):
    """新增 / 编辑凭证：两列栅格，标签在上，底部操作条为次级面。"""

    def __init__(self, parent=None, cred: Credential | None = None,
                 index: int | None = None):
        super().__init__(
            parent,
            title="编辑凭证" if cred else "新增凭证",
            desc="机构与账号至少填一项。口令形态由内容自动判定。",
            width=470,
        )
        self._cred = cred

        self.bank = QLineEdit()
        self.bank.setPlaceholderText("银行 / 支付机构")
        self._attach_completer(self.bank, BANKS)

        self.account = QLineEdit()
        self.account.setPlaceholderText("建议只填后四位，例如 6222 **** 1234")
        self.username = QLineEdit()
        self.username.setPlaceholderText("户名 / 登录名")

        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("6 位数字，或网银登录口令")
        self._eye = self.password.addAction(
            make_icon("eye", style.MUTED_FG, 14), QLineEdit.ActionPosition.TrailingPosition
        )
        self._eye.setToolTip("显示口令")
        self._eye.triggered.connect(self._toggle_echo)

        self.note = QLineEdit()
        self.note.setPlaceholderText("用途，例如 工资卡")
        self._attach_completer(self.note, NOTES)

        self.f_bank = ui.field("机构", self.bank)
        self.f_account = ui.field("账号", self.account)
        self.f_user = ui.field("用户名", self.username, optional="可选")
        self.f_pw = ui.field("口令", self.password, hint="形态：自动识别")
        self.f_note = ui.field("备注", self.note, optional="可选")

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(style.S3)
        grid.setVerticalSpacing(style.S1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        # 标签行对齐：左右两列同高，输入框上边缘落在同一条线
        grid.addWidget(self.f_bank, 0, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.f_account, 0, 1, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.f_user, 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.f_pw, 1, 1, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.f_note, 2, 0, 1, 2, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(grid)

        self._gen = ui.button("随机生成", variant="outline", size="sm",
                              icon="dice", on_click=self._generate, parent=self)
        self._gen.setToolTip("按当前形态生成口令：纯数字给 6 位，否则 10 位字母数字")

        self.footer.addWidget(self._gen, 0, Qt.AlignmentFlag.AlignLeft)
        self.footer.addStretch(1)
        self.add_cancel()
        self._save = self.add_primary("保存", on_click=self._on_accept)

        self.password.textChanged.connect(self._update_hint)
        # 表单里任一字段回车都提交：macOS 的表单不需要用户去点按钮
        for w in (self.bank, self.account, self.username, self.password, self.note):
            w.returnPressed.connect(self._on_accept)
        self._save.setDefault(True)
        if cred:
            self.bank.setText(cred.bank)
            self.account.setText(cred.account)
            self.username.setText(cred.username)
            self.password.setText(cred.password)
            self.note.setText(cred.note)
        self._update_hint()
        self.finalize()
        self.bank.setFocus()

    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802
        """弹出后取消默认的全选：整段高亮看起来像「即将被覆盖」。"""
        super().showEvent(event)
        # QLineEdit 在 focusIn 时会 selectAll，而 focusIn 可能晚于 showEvent，
        # 所以延到事件循环下一轮再取消选择，光标落到末尾。
        QTimer.singleShot(0, self._focus_end)

    def _focus_end(self) -> None:
        self.bank.deselect()
        self.bank.setCursorPosition(len(self.bank.text()))

    def _attach_completer(self, widget: QLineEdit, items: list[str]) -> None:
        completer = QCompleter(items, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        widget.setCompleter(completer)

    def _toggle_echo(self, *_args) -> None:
        hidden = self.password.echoMode() == QLineEdit.EchoMode.Password
        self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password
        )
        self._eye.setIcon(make_icon("eye_off" if hidden else "eye", style.MUTED_FG, 14))
        self._eye.setToolTip("隐藏口令" if hidden else "显示口令")
        self.password.setFocus()

    def _generate(self) -> None:
        if self.password.text().isdigit() or not self.password.text():
            self.password.setText("%06d" % random.randint(0, 999999))
        else:
            alphabet = string.ascii_letters + string.digits
            self.password.setText("".join(random.choice(alphabet) for _ in range(10)))

    def _update_hint(self) -> None:
        pw = self.password.text()
        if not pw:
            self.f_pw.set_hint("形态：自动识别")
        elif pw.isdigit() and len(pw) == 6:
            self.f_pw.set_hint("形态：pin6 · 6 位数字，走数字模型")
        else:
            self.f_pw.set_hint(f"形态：alnum · {len(pw)} 位，走字母数字模型")

    def _on_accept(self) -> None:
        self.f_pw.clear_error()
        self.f_bank.clear_error()
        if not self.password.text():
            self.f_pw.set_error("口令不能为空")
            self.password.setFocus()
            return
        if not (self.bank.text().strip() or self.account.text().strip()):
            self.f_bank.set_error("机构或账号至少填一项")
            self.bank.setFocus()
            return
        self.accept()

    def value(self) -> Credential:
        old = self._cred or Credential()
        return Credential(
            bank=self.bank.text().strip(),
            account=mask_account(self.account.text().strip()) or old.account,
            username=self.username.text().strip(),
            password=self.password.text(),
            note=self.note.text().strip(),
            fmt=old.fmt if (old.fmt and old.password == self.password.text()) else "",
        )
