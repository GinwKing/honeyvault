"""解锁 / 建库窗口。

版式（shadcn auth 页形态）：
    图标 → 标题 → 描述 → 字段组 → 主操作 → 状态 → 分隔线 → 次级入口

约束：
  · 单列左对齐，所有控件左边缘落在同一条基线；
  · 「解锁」是唯一重色块，其余入口一律 ghost / link；
  · 校验错误用 Alert 就地显示，不再弹第二个对话框；
  · 建库要 5 秒，期间按钮进 loading 态，用户看得到"在做事"。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QVBoxLayout, QWidget,
)

from ..api_client import ApiError
from ..config import DEFAULT_SERVER
from ..service import VaultService, demo_credentials
from ..vault import Credential
from . import components as ui
from . import style
from .dialogs import ChoiceDialog, ConfirmDialog
from .icons import make_icon, make_logo


class UnlockWindow(QWidget):
    unlocked = Signal(object)   # VaultService

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("金融蜜罐口令库 · 解锁")
        self.setObjectName("Page")
        self.setFixedWidth(408)

        # ---- 头部
        mark = QLabel()
        mark.setPixmap(make_logo(28, ink=style.PRIMARY, paper=style.PRIMARY_FG)
                       .pixmap(28, 28))
        mark.setFixedSize(28, 28)

        title = QLabel("解锁口令库")
        title.setObjectName("Title")
        desc = QLabel("主密码与交易 PIN 共同派生根密钥。")
        desc.setObjectName("CardDesc")

        # ---- 字段
        self.login_id = QLineEdit()
        self.login_id.setPlaceholderText("账号名")
        self.mpw = QLineEdit()
        self.mpw.setEchoMode(QLineEdit.EchoMode.Password)
        self.mpw.setPlaceholderText("至少 6 位")
        self.pin = QLineEdit()
        self.pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin.setMaxLength(6)
        self.pin.setPlaceholderText("6 位数字")

        self.f_login = ui.field("账号", self.login_id, reserve=False)
        self.f_mpw = ui.field("主密码", self.mpw, reserve=False)
        self.f_pin = ui.field("交易 PIN", self.pin, reserve=False)

        self.show_pw = QCheckBox("显示输入")
        self.show_pw.toggled.connect(self._toggle_echo)

        # ---- 服务端（折叠，默认用内置地址）
        self.server = QLineEdit(DEFAULT_SERVER)
        self.f_server = ui.field("服务端地址", self.server,
                                 hint=f"默认连本机 {DEFAULT_SERVER}，可改为局域网地址")
        self.adv_box = QWidget()
        adv_lay = QVBoxLayout(self.adv_box)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        adv_lay.setSpacing(0)
        adv_lay.addWidget(self.f_server)
        self.adv_box.hide()

        self.btn_adv = ui.button(
            "连接设置", variant="link", size="sm", icon="chevron_down",
            on_click=self._toggle_adv, parent=self,
        )

        # ---- 动作
        self.btn_unlock = ui.button("解锁", variant="default", size="lg",
                                    on_click=self._on_unlock, parent=self)
        self.btn_create = ui.button("新建口令库", variant="ghost", size="sm",
                                    on_click=self._on_create, parent=self)
        self.btn_demo = ui.button("载入演示数据", variant="ghost", size="sm",
                                  on_click=self._on_demo, parent=self)

        # ---- 状态区（Alert 按需替换）
        self.status_host = QVBoxLayout()
        self.status_host.setContentsMargins(0, 0, 0, 0)
        self.status_host.setSpacing(0)

        tip = QLabel("主密码错误不会报错，会打开另一份诱饵库。")
        tip.setObjectName("Muted")
        tip.setWordWrap(True)

        # ---- 组装
        lay = QVBoxLayout(self)
        lay.setContentsMargins(style.S6, style.S5, style.S6, style.S5)
        lay.setSpacing(0)
        lay.addWidget(mark)
        lay.addSpacing(style.S4)
        lay.addWidget(title)
        lay.addSpacing(style.S1)
        lay.addWidget(desc)
        lay.addSpacing(style.S5)
        for f in (self.f_login, self.f_mpw, self.f_pin):
            lay.addWidget(f)
            lay.addSpacing(style.S3)
        lay.addWidget(self.show_pw)
        lay.addSpacing(style.S4)
        lay.addWidget(self.btn_unlock)
        lay.addSpacing(style.S3)
        lay.addLayout(self.status_host)
        lay.addSpacing(style.S3)
        lay.addWidget(ui.divider())
        lay.addSpacing(style.S3)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(style.S1)
        actions.addWidget(self.btn_create)
        actions.addWidget(self.btn_demo)
        actions.addStretch(1)
        actions.addWidget(self.btn_adv)
        lay.addLayout(actions)
        lay.addSpacing(style.S2)
        lay.addWidget(self.adv_box)
        lay.addSpacing(style.S4)
        lay.addWidget(tip)

        for w in (self.login_id, self.mpw, self.pin, self.server):
            w.returnPressed.connect(self._on_unlock)
        self.login_id.setFocus()

    # ------------------------------------------------------------------ UI

    def prepare(self, *, keep_login: bool = True) -> None:
        """退出登录 / 切换账号后，把解锁页恢复成"没解过锁"的样子。

        主密码与 PIN 必须清空：它们决定本次会话的密钥，留在输入框里等于把
        会话恢复了一半；"显示输入"也要复位，避免下一个人一眼看到明文输入。
        keep_login=True 保留账号名（退出登录），False 清空（切换账号）。
        """
        if not keep_login:
            self.login_id.clear()
        self.mpw.clear()
        self.pin.clear()
        self.show_pw.setChecked(False)      # 触发 _toggle_echo，回到密码态
        self.f_login.clear_error()
        self.f_mpw.clear_error()
        self.f_pin.clear_error()
        self._alert()
        (self.mpw if keep_login else self.login_id).setFocus()

    def _toggle_adv(self) -> None:
        show = not self.adv_box.isVisible()
        self.adv_box.setVisible(show)
        self.btn_adv.setText("收起设置" if show else "连接设置")
        self.btn_adv.setIcon(make_icon("chevron_down", style.MUTED_FG))
        if show:
            self.server.setFocus()
        self.adjustSize()

    def _toggle_echo(self, on: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
        self.mpw.setEchoMode(mode)
        self.pin.setEchoMode(mode)

    def _alert(self, text: str = "", *, tone: str = "destructive") -> None:
        while self.status_host.count():
            item = self.status_host.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if text:
            self.status_host.addWidget(ui.alert(text, tone=tone))

    def _busy(self, btn: ui.Button, on: bool, text: str = "处理中…") -> None:
        btn.set_loading(on, text)
        if on:
            QApplication.processEvents()

    # ------------------------------------------------------------------ 校验

    def _collect(self) -> tuple[str, str, str, str] | None:
        self.f_login.clear_error()
        self.f_mpw.clear_error()
        self.f_pin.clear_error()
        self._alert()

        login_id = self.login_id.text().strip()
        mpw = self.mpw.text()
        pin = self.pin.text().strip()
        server = self.server.text().strip() or DEFAULT_SERVER

        if not login_id:
            self.f_login.set_error("请填写账号名")
            self.login_id.setFocus()
            return None
        if "@" not in login_id and " " in login_id:
            self.f_login.set_error("账号名不能包含空格")
            self.login_id.setFocus()
            return None
        if len(mpw) < 6:
            self.f_mpw.set_error("主密码至少 6 位")
            self.mpw.setFocus()
            return None
        if not (pin.isdigit() and len(pin) == 6):
            self.f_pin.set_error("必须是 6 位数字")
            self.pin.setFocus()
            return None
        return server, login_id, mpw, pin

    def _make_service(self, server: str, login_id: str) -> VaultService:
        return VaultService(login_id, server_url=server)

    # ------------------------------------------------------------------ 动作

    def _on_unlock(self) -> None:
        vals = self._collect()
        if not vals:
            return
        server, login_id, mpw, pin = vals
        service = self._make_service(server, login_id)
        if not service.exists_local():
            self._alert(f"本地还没有账号 {login_id} 的口令库，请新建，或先在主界面从服务端拉取。")
            return
        try:
            service.load_local()
            try:
                service.login(mpw, pin)
            except (ApiError, Exception):
                pass  # 服务端不可用不影响本地解锁
            service.unlock(mpw, pin)
        except Exception as exc:
            self._alert(f"解锁失败：{exc}")
            return
        self.unlocked.emit(service)

    def _on_create(self) -> None:
        vals = self._collect()
        if not vals:
            return
        server, login_id, mpw, pin = vals
        service = self._make_service(server, login_id)
        if service.exists_local() and not ConfirmDialog.ask(
            self, title="覆盖现有口令库",
            desc=f"本机已存在账号 {login_id} 的口令库。新建会覆盖它，旧数据不可恢复。",
            ok_text="覆盖新建",
        ):
            return
        creds = self._ask_credentials()
        if creds is None:
            return
        self._busy(self.btn_create, True, "建库中")
        try:
            try:
                service.register(mpw, pin)
            except ApiError as exc:
                if exc.status == 409:
                    service.login(mpw, pin)
                else:
                    self._alert(f"服务端注册失败，本次只保存到本地：{exc}")
            service.create(mpw, pin, creds)
        except Exception as exc:
            self._alert(f"建库失败：{exc}")
            return
        finally:
            self._busy(self.btn_create, False)
        self.unlocked.emit(service)

    def _on_demo(self) -> None:
        """一步到位：注册 + 建库 + 载入 24 条演示凭证。"""
        if not self.login_id.text().strip():
            self.login_id.setText("demo@honeyvault.local")
        if not self.mpw.text():
            self.mpw.setText("Master#2026")
        if not self.pin.text():
            self.pin.setText("246810")
        vals = self._collect()
        if not vals:
            return
        server, login_id, mpw, pin = vals
        service = self._make_service(server, login_id)
        self._busy(self.btn_demo, True, "建库中")
        try:
            try:
                service.register(mpw, pin)
            except ApiError as exc:
                if exc.status == 409:
                    service.login(mpw, pin)
            except Exception:
                pass
            service.create(mpw, pin, demo_credentials(24))
        except Exception as exc:
            self._alert(f"建库失败：{exc}")
            return
        finally:
            self._busy(self.btn_demo, False)
        self.unlocked.emit(service)

    def _ask_credentials(self) -> list[Credential] | None:
        dlg = ChoiceDialog(
            self, title="初始数据",
            desc="新口令库要以什么内容开始？建库时会按 T 份副本整体加密。",
            options=[
                ("demo", "载入 24 条演示凭证", "银行、支付、证券、信用卡混合样本，答辩演示用这份"),
                ("csv", "从 CSV 导入", "列顺序：机构, 账号, 用户名, 口令, 备注"),
                ("empty", "一条空白凭证", "先建一个只有占位记录的库，自己录入"),
            ],
        )
        if dlg.exec() != ChoiceDialog.DialogCode.Accepted or not dlg.chosen:
            return None
        if dlg.chosen == "demo":
            return demo_credentials(24)
        if dlg.chosen == "empty":
            return [Credential(bank="示例银行", account="**** 0000", username="demo",
                               password="123456", note="可删除后重建")]
        path, _ = QFileDialog.getOpenFileName(self, "选择 CSV", "", "CSV 文件 (*.csv)")
        if not path:
            return None
        creds = _import_csv(Path(path))
        if not creds:
            self._alert("CSV 里没有解析到有效凭证。列顺序：机构,账号,用户名,口令,备注")
            return None
        return creds


def _import_csv(path: Path) -> list[Credential]:
    import csv

    out: list[Credential] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if not row or len(row) < 2:
                    continue
                if row[0].strip() in ("机构", "bank", "银行"):
                    continue
                cells = [c.strip() for c in row] + [""] * 5
                out.append(
                    Credential(
                        bank=cells[0], account=cells[1], username=cells[2],
                        password=cells[3], note=cells[4],
                    )
                )
    except OSError:
        return []
    return [c for c in out if c.password]
