"""主窗口：凭证列表 + 操作。

版式（macOS 窗口 + 分组面板）：
    Header    品牌 + 标题 + 账号菜单 / 服务端状态 / 主操作
    Toolbar   搜索 + 次级操作（编辑/删除/复制/显示/同步）
    Table     卡片内表格，行 hover 用极浅灰，选中用系统蓝 14%
    Footer    左侧规模信息，右侧加密方式 + 服务端状态

所有按钮都走 components 的变体，所有颜色都走 style 的 token，
这里不出现任何硬编码颜色与圆角。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..service import VaultService
from ..vault import Credential
from . import components as ui
from . import style
from .dialogs import ConfirmDialog, CredentialDialog, ModalDialog
from .icons import make_icon, make_logo

MASK = "●" * 6

# refresh(keep=...) 的默认值：沿用当前选中（凭证列表没被改过时才安全）
_AUTO = object()

HELP_SECTIONS = [
    ("1. 蜜罐加密",
     "口令先由马尔可夫模型编码成数字种子，再用 AES-CTR 加密。用错的主密码解密不会"
     "失败，而是解出一份符合真实分布的诱饵口令库——攻击者无法判断哪次“成功”了。"),
    ("2. 逻辑膨胀",
     "凭证与口令的配对关系由「主密码 + 6 位 PIN」派生的置换打乱。只拿到主密码、"
     "没猜中 PIN 的攻击者，会得到真口令但配错机构。"),
    ("3. 物理膨胀",
     "整个库复制成 T 份，每份每一格用不同密钥加密。字典里任何一条口令都可能打开"
     "某一格，于是“解开一个”不能证明猜对了主密码。"),
    ("4. 零知识服务端",
     "服务端只存密文、版本号和失败计数，拿不到主密码与 PIN，也无法解密。"
     "被拖库的损失与本地文件被偷走同量级。"),
]


class MainWindow(QMainWindow):
    # 参数为 True 表示"退出登录"（账号名留在解锁页），False 表示"切换账号"（清空重填）
    logout_requested = Signal(bool)

    def __init__(self, service: VaultService):
        super().__init__()
        self.service = service
        self.show_pw = False
        self._rows: list[int] = []
        self._clip_timer: QTimer | None = None
        self._hint_timer: QTimer | None = None
        self._menu: QMenu | None = None
        # 同步请求进行中：挡住重复点击，避免同一个版本连发两次 PUT
        self._syncing = False

        self.setWindowTitle(f"金融蜜罐口令库 · {service.login_id}")
        self.resize(1000, 620)

        central = QWidget()
        central.setObjectName("Page")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        root.addWidget(self._build_toolbar())

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(style.S4, style.S4, style.S4, style.S3)
        body_lay.setSpacing(0)

        self.card = QFrame()
        self.card.setObjectName("CardBox")
        # macOS 的分组面板浮在窗口灰底上，靠一道极轻的投影分层（QSS 没有 box-shadow）
        ui.elevate(self.card, blur=20, dy=2, alpha=22)
        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(1, 1, 1, 1)
        card_lay.setSpacing(0)

        self.table = self._build_table()
        self.empty_page = QWidget()
        self.empty_host = QVBoxLayout(self.empty_page)
        self.empty_host.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_page)
        card_lay.addWidget(self.stack)

        body_lay.addWidget(self.card, 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self._build_status()
        self.account.clicked.connect(self._on_account)
        self.table.setFocus()

        self.refresh()
        self._refresh_stats()

    # ------------------------------------------------------------------ 构建

    def _build_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("HeaderRow")
        lay = QHBoxLayout(head)
        lay.setContentsMargins(style.S4, style.S3, style.S4, style.S2)
        lay.setSpacing(style.S3)

        brand = QLabel()
        brand.setPixmap(make_logo(26, ink=style.PRIMARY, paper=style.PRIMARY_FG)
                        .pixmap(26, 26))
        brand.setFixedSize(26, 26)
        lay.addWidget(brand, 0, Qt.AlignmentFlag.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("口令库")
        title.setObjectName("Title")
        # 账号名不再在这里重复一遍——它归账号菜单，标题下面只放规模信息
        self.header_desc = QLabel("")
        self.header_desc.setObjectName("CardDesc")
        col.addWidget(title)
        col.addWidget(self.header_desc)
        lay.addLayout(col, 1)

        # 身份 → 状态 → 操作：账号菜单在最左，紧挨着服务端徽章
        self.account = ui.AccountButton(self.service.login_id, parent=self)
        lay.addWidget(self.account, 0, Qt.AlignmentFlag.AlignVCenter)

        self.server_badge = ui.badge("服务端离线", "outline")
        lay.addWidget(self.server_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        lay.addWidget(ui.button("机制说明", variant="ghost", size="sm",
                                icon="info", on_click=self._on_help, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        # 模拟数据集是独立窗口：口令库主界面管"整库解锁/膨胀"，它管"条目 + 分类标签"，
        # 两者共用一个 VaultService，但互不干扰。
        lay.addWidget(ui.button("模拟数据", variant="ghost", size="sm",
                                icon="layers", on_click=self._on_dataset, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(ui.button("新增凭证", variant="default", size="md",
                                icon="add", on_click=self._on_add, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        return head

    # ------------------------------------------------------------------ 账号

    def _build_account_menu(self) -> QMenu:
        """账号菜单：只做两件事——换个身份进来，或者离开。

        `exec()` 返回被选中的 action，而不是把处理函数直接连到 triggered：
        退出登录会销毁这个窗口，等菜单真正关闭后再动手才安全。
        """
        menu = QMenu(self)
        self._act_switch = menu.addAction(make_icon("swap", style.FG, 14), "切换账号…")
        self._act_switch.setStatusTip("回到解锁页并清空账号名")
        self._act_logout = menu.addAction(make_icon("logout", style.FG, 14), "退出登录")
        self._act_logout.setStatusTip("回到解锁页，账号名保留")
        return menu

    def _on_account(self) -> None:
        if self._menu is None:
            self._menu = self._build_account_menu()
        pos = self.account.mapToGlobal(QPoint(0, self.account.height() + style.S1))
        chosen = self._menu.exec(pos)
        if chosen is self._act_switch:
            self._request_logout(keep_login=False)
        elif chosen is self._act_logout:
            self._request_logout(keep_login=True)

    def _request_logout(self, *, keep_login: bool) -> None:
        """退出登录：先把密钥从内存里抹掉，再通知外层换窗口。

        顺序不能反——先 `lock()` 再关窗，即使还有别处引用着 service，
        也拿不到主密码与 PIN。
        """
        if self._hint_timer:
            self._hint_timer.stop()
        self.service.lock()
        self.show_pw = False
        self.logout_requested.emit(keep_login)

    def _build_toolbar(self) -> QWidget:
        """工具栏：搜索在左，操作分三组，组内 4px、组间 16px。

        不用 QToolBar —— 它把所有子项按同一个 spacing 排开，组间距做不出来，
        还会在窗口不够宽时塞一个「…」溢出按钮。
        """
        row = QWidget()
        row.setObjectName("ToolbarRow")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(style.S4, style.S2, style.S4, style.S2)
        lay.setSpacing(style.S1)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索机构 / 账号 / 用户名 / 备注")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(260)
        self.search.setFixedHeight(style.H_MD)
        self.search.setAccessibleName("搜索凭证")
        self.search.setAccessibleDescription("按机构、账号、用户名或备注筛选凭证")
        # textChanged 会带一个 str 参数，直接连 refresh 会被当成 keep 传进去
        self.search.textChanged.connect(lambda _text: self.refresh())
        self.search.returnPressed.connect(lambda: self.table.setFocus())
        lay.addWidget(self.search)

        def add(text: str, icon_name: str, slot, variant: str = "ghost") -> ui.Button:
            btn = ui.button(text, variant=variant, size="md", icon=icon_name,
                            on_click=slot, parent=self)
            lay.addWidget(btn)
            return btn

        lay.addSpacing(style.S3)
        add("编辑", "edit", self._on_edit)
        add("删除", "trash", self._on_delete, variant="destructive")
        lay.addSpacing(style.S3)
        add("复制口令", "copy", self._on_copy)
        self._eye_btn = add("显示口令", "eye", self._on_toggle_pw)
        lay.addSpacing(style.S3)
        # 同步类操作要能进 loading 态（网络慢时用户得看到"在传"），
        # 所以留住引用，而不是 add() 完就丢。
        self._push_btn = add("同步上传", "upload", self._on_push)
        self._pull_btn = add("服务端拉取", "download", self._on_pull)
        lay.addStretch(1)
        return row

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["机构", "账号", "用户名", "口令", "备注", "最近修改"])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(style.ROW_H)
        table.setShowGrid(False)
        table.setMouseTracking(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(False)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setAccessibleName("凭证列表")
        table.doubleClicked.connect(self._on_edit)
        table.itemSelectionChanged.connect(self._on_selection_changed)

        header = table.horizontalHeader()
        header.setFixedHeight(style.ROW_H - 4)
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for col, width in ((0, 148), (1, 168), (2, 104), (3, 120)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(col, width)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(5, 118)
        return table

    def _build_status(self) -> None:
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        # QSS 的 padding 只作用于左侧起点，右侧的 permanent widget 仍会贴边，
        # 窗口一窄就把"服务端在线"最后几个字裁掉。这里显式留出右侧内边距。
        bar.setContentsMargins(style.S4, 0, style.S4, 0)
        self.stat_left = QLabel("")
        # 中间的瞬时提示：macOS 不弹 toast，状态栏就是它的落点。
        # 成功用系统绿、失败用系统红，4 秒后自动消失。
        self.stat_hint = QLabel("")
        self.stat_hint.setProperty("tone", "info")
        self.stat_right = QLabel("")
        self.stat_right.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar.addWidget(self.stat_left)
        bar.addWidget(self.stat_hint, 1)
        bar.addPermanentWidget(self.stat_right)
        self._hint_timer: QTimer | None = None

    # ------------------------------------------------------------------ 数据

    def refresh(self, keep=_AUTO) -> None:
        """重建表格。

        keep 的三种取值：
          · `_AUTO`（默认）：沿用当前选中——只在"凭证列表本身没变"时用
            （搜索过滤、显示/隐藏口令），此时行号与凭证的对应关系没动过；
          · 一个 key：按内容恢复选中——增删改 / 拉取之前先取 key，重建后按它找回；
          · `None`：清空选中——删除、拉取覆盖之后，宁可没有选中，也不能让
            选中悄悄落到"同一行号的另一条"上。
        """
        if keep is _AUTO:
            keep = self._selected_key()
        query = self.search.text()
        creds = self.service.creds
        visible: list[tuple[int, Credential]] = [
            (i, c) for i, c in enumerate(creds) if _match(c, query)
        ]
        self._rows = [i for i, _ in visible]
        self.table.setRowCount(len(visible))

        mono = ui.mono_font()
        for row, (_, cred) in enumerate(visible):
            bank_item = QTableWidgetItem(cred.bank)
            bank_item.setToolTip(cred.bank)
            self.table.setItem(row, 0, bank_item)
            for col, text in ((1, cred.account), (2, cred.username)):
                item = QTableWidgetItem(text)
                item.setFont(mono)
                self.table.setItem(row, col, item)
            pw_item = QTableWidgetItem(cred.password if self.show_pw else MASK)
            pw_item.setFont(mono)
            self.table.setItem(row, 3, pw_item)
            self.table.setItem(row, 4, QTableWidgetItem(cred.note))
            stamp = cred.updated_at or "—"
            time_item = QTableWidgetItem(stamp[5:] if len(stamp) > 5 else stamp)
            time_item.setFont(mono)
            time_item.setToolTip(stamp)
            self.table.setItem(row, 5, time_item)

        # 空态：库本身为空 与 搜索无结果 是两件事，文案要分开
        if not visible:
            self._show_empty(query)
        self.stack.setCurrentIndex(0 if visible else 1)
        if keep is None:
            self._clear_selection()
        else:
            self._restore_selection(keep)

        if query.strip():
            self.header_desc.setText(
                f"共 {len(creds)} 条凭证 · 匹配 {len(visible)} 条"
            )
        else:
            self.header_desc.setText(f"本地口令库 · 共 {len(creds)} 条凭证")

    # ------------------------------------------------------------------ 选中

    def _selected_key(self) -> tuple[str, ...] | None:
        """当前选中的凭证内容（不是行号）。重建表格后按它找回同一条。"""
        idx = self._current_index()
        if idx is None:
            return None
        c = self.service.creds[idx]
        return (c.bank, c.account, c.username, c.password, c.note)

    def _restore_selection(self, key: tuple[str, ...] | None) -> None:
        """按内容恢复选中；找不到就清空，绝不退回到"同一行号的另一条"。"""
        if key is None:
            self._clear_selection()
            return
        for row, idx in enumerate(self._rows):
            c = self.service.creds[idx]
            if (c.bank, c.account, c.username, c.password, c.note) == key:
                self.table.selectRow(row)
                return
        self._clear_selection()

    def _clear_selection(self) -> None:
        self.table.clearSelection()
        self.table.setCurrentItem(None)
        self._on_selection_changed()

    def _show_empty(self, query: str) -> None:
        while self.empty_host.count():
            item = self.empty_host.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if query.strip():
            block = ui.empty_state("没有匹配的凭证", f"没有包含「{query.strip()}」的记录，换个关键词试试。")
        else:
            block = ui.empty_state("口令库还是空的", "点右上角「新增凭证」录入第一条，或从服务端拉取。")
        self.empty_host.addWidget(block)

    def _refresh_stats(self) -> None:
        st = self.service.stats()
        if not st:
            return
        # 物理膨胀系数 T 不在状态栏展示（信息密度过高，答辩时口头说明即可），
        # 这里只保留三项：版本、凭证条数、文件大小。
        self.stat_left.setText(
            f"v{st['version']} · {st['count']} 条凭证 · 文件 {st['size_mb']} MB"
        )
        online = self.service.online()
        self.stat_right.setText(f"加密 {st['provider']} · 服务端{'在线' if online else '离线'}")
        # 在线用系统绿点明"成功态"，离线保持中性灰，不制造警报感
        self.stat_right.setProperty("tone", "success" if online else "info")
        self.stat_right.style().unpolish(self.stat_right)
        self.stat_right.style().polish(self.stat_right)
        self._set_server_badge(online)

    def _set_server_badge(self, online: bool) -> None:
        # 在线是"成功态"，用系统绿的浅底胶囊；离线退回中性灰
        self.server_badge.setText("服务端在线" if online else "服务端离线")
        self.server_badge.setProperty("badge", "success" if online else "outline")
        self.server_badge.style().unpolish(self.server_badge)
        self.server_badge.style().polish(self.server_badge)

    def _current_index(self) -> int | None:
        """只有"真的选中了一行"才算有当前凭证。

        只点一下单元格，currentRow 就有值，但未必落在选中行上——用 currentRow
        直接取，会让编辑 / 删除作用到用户没选的那条上。所以先确认有选中。
        """
        if not self.table.selectionModel().hasSelection():
            return None
        row = self.table.currentRow()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def _on_selection_changed(self) -> None:
        idx = self._current_index()
        if idx is None:
            self.stat_right.setToolTip("")
            return
        cred = self.service.creds[idx]
        self.stat_right.setToolTip(f"当前选中：{cred.bank} {cred.account}")

    def _hint(self, text: str, tone: str = "info") -> None:
        """轻量提示走状态栏，不打断操作。

        tone: info 中性 / success 成功（系统绿）/ error 失败（系统红）。
        成功与中性 4 秒后自动清空；**失败不清**——它代表"本地和服务端不一致"，
        自动消失会让人以为已经同步好了。下一次操作会把它替换掉。
        """
        self.stat_hint.setText(text)
        self.stat_hint.setProperty("tone", tone)
        self.stat_hint.style().unpolish(self.stat_hint)
        self.stat_hint.style().polish(self.stat_hint)

        if self._hint_timer is None:
            self._hint_timer = QTimer(self)
            self._hint_timer.setSingleShot(True)
            self._hint_timer.timeout.connect(lambda: self.stat_hint.setText(""))
        self._hint_timer.stop()
        if tone != "error":
            self._hint_timer.start(4000)

    # ------------------------------------------------------------------ 动作

    def _on_add(self) -> None:
        dlg = CredentialDialog(self)
        if dlg.exec() != CredentialDialog.DialogCode.Accepted:
            return
        keep = self._selected_key()
        try:
            self.service.add(dlg.value())
        except Exception as exc:
            self._fail("保存失败", str(exc))
            return
        self.refresh(keep)
        self._refresh_stats()
        self._after_commit("已新增 1 条凭证")

    def _on_edit(self) -> None:
        idx = self._current_index()
        if idx is None:
            self._hint("请先选中一条凭证", "error")
            return
        cred = self.service.creds[idx]
        dlg = CredentialDialog(self, cred=cred, index=idx)
        if dlg.exec() != CredentialDialog.DialogCode.Accepted:
            return
        value = dlg.value()
        value.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        # 改完之后这条的身份变了（口令/备注可能都换了），按新值取 key
        keep = (value.bank, value.account, value.username, value.password, value.note)
        try:
            self.service.update(idx, value)
        except Exception as exc:
            self._fail("保存失败", str(exc))
            return
        self.refresh(keep)
        self._refresh_stats()
        self._after_commit("已保存，整库重新加密")

    def _on_delete(self) -> None:
        idx = self._current_index()
        if idx is None:
            self._hint("请先选中一条凭证", "error")
            return
        cred = self.service.creds[idx]
        if not ConfirmDialog.ask(
            self, title="删除凭证",
            desc=f"将删除「{cred.bank} {cred.account}」。删除后整库会重新加密，此操作不可撤销。",
            ok_text="删除", destructive=True,
        ):
            return
        try:
            self.service.delete(idx)
        except Exception as exc:
            self._fail("删除失败", str(exc))
            return
        # 删掉的那条不该"接位"给下一条：明确清空选中
        self.refresh(None)
        self._refresh_stats()
        self._after_commit("已删除 1 条凭证")

    def _on_copy(self) -> None:
        idx = self._current_index()
        if idx is None:
            self._hint("请先选中一条凭证", "error")
            return
        QGuiApplication.clipboard().setText(self.service.creds[idx].password)
        self._hint("口令已复制，30 秒后自动清空剪贴板", "success")
        if self._clip_timer:
            self._clip_timer.stop()
        self._clip_timer = QTimer(self)
        self._clip_timer.setSingleShot(True)
        self._clip_timer.timeout.connect(self._clear_clipboard)
        self._clip_timer.start(30_000)

    def _clear_clipboard(self) -> None:
        QGuiApplication.clipboard().clear()
        self._refresh_stats()
        self._hint("剪贴板已清空", "success")

    def _on_toggle_pw(self) -> None:
        self.show_pw = not self.show_pw
        if self._eye_btn is not None:
            self._eye_btn.setText("隐藏口令" if self.show_pw else "显示口令")
            self._eye_btn.setIcon(
                make_icon("eye_off" if self.show_pw else "eye", style.FG)
            )
        self.refresh()

    def _on_push(self) -> None:
        self._run_sync(self._push_btn, "上传中", self.service.push)

    def _on_pull(self) -> None:
        # 拉取可能整库换掉，必须重建表格；push 不改本地数据，不需要
        self._run_sync(self._pull_btn, "拉取中", self.service.pull, refresh=True)

    def _run_sync(self, btn: ui.Button, busy: str, action, *,
                  refresh: bool = False) -> None:
        """跑一次同步请求：按钮进 loading、挡住重复点击、按结果上色。

        三个容易出错的地方都在这里收口：
          · 重复点击 → `_syncing` + 按钮屏蔽信号，不会连发两次；
          · 阻塞调用 → 先 processEvents 把"上传中…"画出来，否则界面像卡死；
          · 状态上色 → 用 service 记录的结论，而不是"点了就报成功"。
        """
        if self._syncing:
            return
        self._syncing = True
        keep = self._selected_key()      # 变更前取：变更后行号与凭证的对应关系已变
        btn.set_loading(True, busy)
        QApplication.processEvents()
        try:
            msg = action()
        except Exception as exc:          # 网络之外的意外也要落成提示，不是 traceback
            msg, tone = f"同步失败：{exc}", "error"
        else:
            tone = self.service.last_sync_tone
        finally:
            btn.set_loading(False)
            self._syncing = False
        if refresh:
            self.refresh(keep)
        self._refresh_stats()
        self._hint(msg, tone)

    def _after_commit(self, local_text: str) -> None:
        """本地写入成功后统一给反馈：本地一定成功，服务端不一定。

        add / update / delete 内部都会顺手 push，所以这里读它留下的结论。
        离线时磁盘上已经改了、服务端还是旧版本，这时候报绿色"已保存"就是在骗人。
        """
        ok, msg = self.service.last_sync_ok, self.service.last_sync_message
        if ok is True:
            self._hint(f"{local_text} · {msg}", "success")
        elif ok is False:
            self._hint(f"{local_text}；{msg}", "error")
        else:
            self._hint(local_text, "success")

    def _on_dataset(self) -> None:
        """打开模拟数据集窗口（单例）。数据文件在 STATE_ROOT/dataset.json。"""
        from .dataset_window import DatasetWindow

        win = getattr(self, "_dataset_win", None)
        if win is not None:
            win.raise_()
            win.activateWindow()
            return
        try:
            win = DatasetWindow(self.service, self)
        except Exception as exc:                 # 未解锁 / 数据文件损坏 / 权限问题
            self._fail("无法打开模拟数据集", str(exc))
            return
        self._dataset_win = win
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        win.destroyed.connect(lambda _o=None: setattr(self, "_dataset_win", None))
        geo = self.geometry()
        win.move(geo.center().x() - win.width() // 2,
                 max(0, geo.center().y() - win.height() // 2))
        win.show()

    def _on_help(self) -> None:
        dlg = self._build_help()
        dlg.exec()

    def _build_help(self) -> ModalDialog:
        """机制说明。单独拆出来，截图自检脚本才能在不阻塞的情况下渲染它。"""
        dlg = ModalDialog(self, title="这套口令库做了什么",
                          desc="四层机制叠加，目标是让离线撞库失去可观测的反馈。",
                          width=560)
        for head, body in HELP_SECTIONS:
            block = QWidget()
            lay = QVBoxLayout(block)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(2)
            h = QLabel(head)
            h.setObjectName("Section")
            b = QLabel(body)
            b.setObjectName("CardDesc")
            b.setWordWrap(True)
            lay.addWidget(h)
            lay.addWidget(b)
            dlg.body.addWidget(block)
        foot = QLabel("结果：攻击者无法在离线状态下筛掉错误猜测，只能逐条去银行试——"
                      "连续 3 次错误即锁卡，这正是本方案在金融场景下的成本放大器。")
        foot.setObjectName("Hint")
        foot.setWordWrap(True)
        dlg.body.addWidget(ui.divider())
        dlg.body.addWidget(foot)
        dlg.add_primary("知道了", on_click=dlg.accept)
        dlg.finalize()
        return dlg

    def _fail(self, title: str, detail: str) -> None:
        dlg = ModalDialog(self, title=title, desc=detail, width=440)
        dlg.add_primary("关闭", on_click=dlg.reject)
        dlg.finalize()
        dlg.exec()


def _match(cred: Credential, query: str) -> bool:
    q = (query or "").strip().lower()
    if not q:
        return True
    return q in cred.searchable()
