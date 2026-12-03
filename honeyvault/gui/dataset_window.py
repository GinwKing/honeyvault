"""模拟数据集窗口：条目浏览、生成、录入、编辑、删除、导入导出、同步。

这一层刻意保持"薄"：
    数据与规则在 `honeyvault.dataset`，合规在 `honeyvault.guard`，
    加密在 `honeyvault.item_crypto`，这里只负责把操作和结果反馈串起来。

视觉沿用主窗口那套 macOS token（灰底页头/工具栏 + 白卡表格 + 状态栏），
不引入新的配色或组件风格。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import generator, guard, runtime
from ..dataset import Dataset
from ..model import CATEGORIES, TAG_GROUPS, Item, ItemError, normalize_tags
from . import components as ui
from . import style
from .dialogs import ConfirmDialog
from .icons import make_logo

MASK = "●●●●●●"

#: 表格列。顺序与 `_row_cells` 一一对应，加列时两处一起改。
COLUMNS = ["机构", "分类", "标签", "账号", "用户名", "口令", "来源", "修改"]


class DatasetWindow(QMainWindow):
    """一个独立的窗口（非模态），从主窗口页头「模拟数据」进入。"""

    def __init__(self, service, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("模拟数据集 · 仅模拟数据")
        self.resize(1120, 720)
        self.service = service
        self.show_pw = False
        self._ids: List[str] = []
        self._hint_timer: QTimer | None = None

        # HV_DATASET 允许测试/演示把数据集指到别处，不污染正式数据目录
        path = Path(os.environ.get("HV_DATASET",
                                   str(runtime.STATE_ROOT / "dataset.json")))
        try:
            self.ds = Dataset(path, service.mpw or "", service.pin or "",
                          namespace=getattr(service, "login_id", ""))
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "无法打开数据集", f"{exc}\n\n请先解锁口令库。")
            raise

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_header())
        lay.addWidget(self._build_toolbar())

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(style.S4, style.S3, style.S4, style.S4)
        body_lay.setSpacing(style.S3)
        card, card_body = ui.card(None, None, padding=style.S2)
        card_body.addWidget(self._build_table())
        body_lay.addWidget(card, 1)
        lay.addWidget(body, 1)
        self.setCentralWidget(root)
        self._build_status()
        self.refresh()
        self._hint("双击行可编辑 · 选中后可复制/显示/删除", "info")

    # ------------------------------------------------------------ 页头

    def _build_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("HeaderRow")
        lay = QHBoxLayout(head)
        lay.setContentsMargins(style.S4, style.S3, style.S4, style.S2)
        lay.setSpacing(style.S3)

        brand = QLabel()
        brand.setPixmap(make_logo(26, ink=style.PRIMARY,
                                  paper=style.PRIMARY_FG).pixmap(26, 26))
        brand.setFixedSize(26, 26)
        lay.addWidget(brand, 0, Qt.AlignmentFlag.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("模拟数据集")
        title.setObjectName("Title")
        self.head_desc = QLabel("")
        self.head_desc.setObjectName("CardDesc")
        col.addWidget(title)
        col.addWidget(self.head_desc)
        lay.addLayout(col, 1)

        lay.addWidget(ui.button("导入…", variant="ghost", size="sm", icon="download",
                                on_click=self._on_import, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(ui.button("导出…", variant="ghost", size="sm", icon="upload",
                                on_click=self._on_export, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(ui.button("生成…", variant="secondary", size="sm", icon="dice",
                                on_click=self._on_generate, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(ui.button("新增条目", variant="default", size="md", icon="add",
                                on_click=self._on_add, parent=self),
                      0, Qt.AlignmentFlag.AlignVCenter)
        return head

    # ------------------------------------------------------------ 工具栏

    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("ToolbarRow")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(style.S4, style.S2, style.S4, style.S3)
        lay.setSpacing(style.S2)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索机构 / 用户名 / 标签")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda _t: self.refresh())
        lay.addWidget(self.search)

        self._cat_value = ""
        self.cat_filter = self._popup(
            "全部分类",
            [("全部分类", "")] + [(label, key) for key, label in CATEGORIES.items()],
            self._on_cat_pick)
        self.cat_filter.setFixedWidth(118)
        lay.addWidget(self.cat_filter)

        self._tag_value = ""
        self.tag_filter = self._popup(
            "全部标签",
            [("全部标签", "")] + [(t, t) for t in TAG_GROUPS["场景"] + TAG_GROUPS["状态"]],
            self._on_tag_pick)
        self.tag_filter.setFixedWidth(112)
        lay.addWidget(self.tag_filter)

        lay.addStretch(1)

        self._btn_copy = ui.icon_button("copy", tooltip="复制口令",
                                        on_click=self._on_copy, parent=self)
        self._btn_show = ui.icon_button("eye", tooltip="显示/隐藏口令",
                                        on_click=self._on_toggle_pw, parent=self)
        self._btn_edit = ui.icon_button("edit", tooltip="编辑选中条目",
                                        on_click=self._on_edit, parent=self)
        self._btn_del = ui.icon_button("trash", tooltip="删除选中条目", variant="destructive",
                                       on_click=self._on_delete, parent=self)
        for b in (self._btn_copy, self._btn_show, self._btn_edit, self._btn_del):
            lay.addWidget(b)

        lay.addSpacing(style.S3)
        lay.addWidget(ui.icon_button("upload", tooltip="同步上传到服务端",
                                     on_click=self._on_push, parent=self))
        lay.addWidget(ui.icon_button("download", tooltip="从服务端拉取",
                                     on_click=self._on_pull, parent=self))
        return bar

    def _popup(self, label: str, items: list[tuple[str, str]], on_pick):
        """「按钮 + 菜单」式的下拉。

        不用 QComboBox：QSS 给它加了边框之后 Qt 不再画下拉箭头，
        看上去和输入框一样，用户不知道可以点。
        """
        btn = ui.button(label, variant="outline", size="sm", parent=self)
        btn.setProperty("align", "left")
        menu = QMenu(btn)
        for text, value in items:
            act = menu.addAction(text)
            act.triggered.connect(
                lambda _checked=False, t=text, v=value: on_pick(t, v))
        btn.setMenu(menu)
        return btn

    def _on_cat_pick(self, label: str, value: str) -> None:
        self._cat_value = value
        self.cat_filter.setText(label)
        self.refresh()

    def _on_tag_pick(self, label: str, value: str) -> None:
        self._tag_value = value
        self.tag_filter.setText(label)
        self.refresh()

    # ------------------------------------------------------------ 表格

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, len(COLUMNS))
        table.setHorizontalHeaderLabels(COLUMNS)
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # 单行 + 省略号：标签多时不该把行撑成两行（会跟固定行高打架）
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.verticalHeader().setDefaultSectionSize(style.ROW_H)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        # 机构列吃剩余宽度（它最长也最需要看清），其余按内容给固定宽度
        widths = {1: 108, 2: 168, 3: 100, 4: 126, 5: 92, 6: 64, 7: 112}
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in widths.items():
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, width)
        table.doubleClicked.connect(lambda _i: self._on_edit())
        table.itemSelectionChanged.connect(self._sync_actions)
        self.table = table
        return table

    def _build_status(self) -> None:
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        bar.setContentsMargins(style.S4, 0, style.S4, 0)
        self.stat_hint = QLabel("")
        self.stat_right = QLabel("")
        self.stat_right.setObjectName("Hint")
        bar.addWidget(self.stat_hint, 1)
        bar.addPermanentWidget(self.stat_right, 0)

    # ------------------------------------------------------------ 刷新

    def refresh(self, keep_id: str | None = None) -> None:
        keep_id = keep_id or self._selected_id()
        items = self.ds.query(
            q=self.search.text() if hasattr(self, "search") else "",
            category=getattr(self, "_cat_value", ""),
            tag=getattr(self, "_tag_value", ""),
        )
        self._ids = [i.id for i in items]
        self.table.setRowCount(0)
        self.table.setRowCount(len(items))
        for row, it in enumerate(items):
            for col, text in enumerate(self._row_cells(it)):
                cell = QTableWidgetItem(text)
                if col in (0, 4, 5):
                    cell.setFont(ui.mono_font(style.FONT_SM))
                if col in (1, 6, 7):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignVCenter |
                                          Qt.AlignmentFlag.AlignLeft)
                self.table.setItem(row, col, cell)

        if keep_id and keep_id in self._ids:
            self.table.selectRow(self._ids.index(keep_id))
        self._sync_actions()
        self._refresh_stats()

    def _row_cells(self, it: Item) -> list[str]:
        return [
            it.institution,
            CATEGORIES.get(it.category, it.category),
            " · ".join(it.tags),
            "**** " + it.account_tail,
            it.username,
            it.secret if self.show_pw else MASK,
            {"generated": "生成", "imported": "导入",
             "manual": "手工", "demo": "示例"}.get(it.source, it.source),
            it.updated_at[5:16] if len(it.updated_at) >= 16 else it.updated_at,
        ]

    def _refresh_stats(self) -> None:
        st = self.ds.stats()
        self.head_desc.setText(
            f"仅模拟数据，禁止录入真实凭证 · 共 {st['total']} 条")
        top = sorted(st["by_category"].items(), key=lambda kv: -kv[1])[:3]
        detail = " · ".join(f"{CATEGORIES.get(k, k)} {v}" for k, v in top)
        self.stat_right.setText(detail or "还没有条目")
        self._sync_actions()

    def _sync_actions(self) -> None:
        has = self._selected_id() is not None
        for b in (self._btn_copy, self._btn_show, self._btn_edit, self._btn_del):
            b.setEnabled(has)

    # ------------------------------------------------------------ 状态

    def _hint(self, text: str, tone: str = "info") -> None:
        self.stat_hint.setText(text)
        self.stat_hint.setProperty("tone", tone)
        self.stat_hint.style().unpolish(self.stat_hint)
        self.stat_hint.style().polish(self.stat_hint)
        if self._hint_timer:
            self._hint_timer.stop()
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(lambda: self.stat_hint.setText(""))
        self._hint_timer.start(6000)

    def _selected_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._ids):
            return None
        if not self.table.selectionModel().hasSelection():
            return None
        return self._ids[row]

    # ------------------------------------------------------------ 操作

    def _on_add(self) -> None:
        dlg = ItemDialog(self, self.ds)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            item = dlg.value()
            self.ds.add(item)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.refresh(keep_id=item.id)
        self._hint("已新增 1 条模拟凭证", "success")

    def _on_edit(self) -> None:
        item_id = self._selected_id()
        if item_id is None:
            self._hint("请先选中一条", "error")
            return
        item = self.ds.get(item_id)
        dlg = ItemDialog(self, self.ds, item=item)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.ds.update(item_id, **dlg.changes())
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.refresh(keep_id=item_id)
        self._hint("已保存，条目版本 +1", "success")

    def _on_delete(self) -> None:
        item_id = self._selected_id()
        if item_id is None:
            self._hint("请先选中一条", "error")
            return
        item = self.ds.get(item_id)
        if not ConfirmDialog.ask(
            self, title="删除条目",
            desc=f"将删除「{item.institution} {item.username}」。删除为软删除，可再次导入恢复。",
            ok_text="删除", destructive=True,
        ):
            return
        self.ds.delete(item_id)
        self.refresh()
        self._hint("已删除 1 条", "success")

    def _on_copy(self) -> None:
        item_id = self._selected_id()
        if item_id is None:
            return
        QGuiApplication.clipboard().setText(self.ds.get(item_id).secret)
        self._hint("口令已复制到剪贴板", "success")

    def _on_toggle_pw(self) -> None:
        self.show_pw = not self.show_pw
        self._btn_show.setToolTip("隐藏口令" if self.show_pw else "显示口令")
        self.refresh()

    def _on_generate(self) -> None:
        dlg = GeneratorDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            items = dlg.build()
        except Exception as exc:
            QMessageBox.warning(self, "生成失败", str(exc))
            return
        added = self.ds.add_many(items)
        self.refresh()
        self._hint(f"已生成并写入 {added} 条（种子 {dlg.seed()}，可复现）", "success")

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要导入的文件", "", "表格或数据 (*.csv *.json)")
        if not path:
            return
        try:
            rows = self.ds.read_file(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "读取失败", str(exc))
            return
        if not rows:
            QMessageBox.information(self, "没有数据", "文件里没有解析到数据行。")
            return
        res = self.ds.import_rows(rows)
        self.refresh()
        if res["errors"]:
            head = "\n".join(f"第 {i} 行：{why}" for i, why in res["errors"][:8])
            more = "" if len(res["errors"]) <= 8 else f"\n…另有 {len(res['errors']) - 8} 行"
            QMessageBox.warning(
                self, "部分行未导入",
                f"成功 {res['added']} 行，失败 {len(res['errors'])} 行。\n\n{head}{more}")
            self._hint(f"导入 {res['added']} 条，{len(res['errors'])} 行有问题", "error")
        else:
            self._hint(f"已导入 {res['added']} 条", "success")

    def _on_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出模拟数据", "dataset.csv", "CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        n = self.ds.export(Path(path))
        self._hint(f"已导出 {n} 条到 {Path(path).name}", "success")

    def _on_push(self) -> None:
        if not self.service.online():
            self._hint("服务端离线，无法上传", "error")
            return
        try:
            msg = self.ds.push(self.service.api)
        except Exception as exc:
            self._hint(f"上传失败：{exc}", "error")
            return
        self._hint(msg, "success")

    def _on_pull(self) -> None:
        if not self.service.online():
            self._hint("服务端离线，无法拉取", "error")
            return
        try:
            msg = self.ds.pull(self.service.api)
        except Exception as exc:
            self._hint(f"拉取失败：{exc}", "error")
            return
        self.refresh()
        self._hint(msg, "success")


# ---------------------------------------------------------------- 录入/编辑


class ItemDialog(QDialog):
    """新增 / 编辑一条模拟凭证。字段与模型一一对应，不做多余装饰。"""

    def __init__(self, parent, ds: Dataset, item: Optional[Item] = None):
        super().__init__(parent)
        self.setWindowTitle("编辑条目" if item else "新增条目")
        self.setObjectName("Sheet")
        self.setFixedWidth(520)
        self.ds = ds
        self.item = item

        lay = QVBoxLayout(self)
        lay.setContentsMargins(style.S5, style.S4, style.S5, style.S4)
        lay.setSpacing(style.S3)

        title = QLabel("编辑条目" if item else "新增模拟条目")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        tip = QLabel("只填模拟数据：账号仅保留后四位，完整卡号会被拒绝。")
        tip.setObjectName("CardDesc")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        grid = QGridLayout()
        grid.setHorizontalSpacing(style.S3)
        grid.setVerticalSpacing(style.S2)

        self._cat_value = item.category if item else next(iter(CATEGORIES))
        self.cat = ui.button(CATEGORIES[self._cat_value], variant="outline",
                             size="md", parent=self)
        self.cat.setProperty("align", "left")
        _menu = QMenu(self.cat)
        for key, label in CATEGORIES.items():
            act = _menu.addAction(label)
            act.triggered.connect(
                lambda _c=False, k=key, l=label: self._pick_cat(k, l))
        self.cat.setMenu(_menu)

        self.institution = QLineEdit()
        self.institution.setPlaceholderText("如：工商银行")
        self.tail = QLineEdit()
        self.tail.setPlaceholderText("后四位，如 4821")
        self.tail.setMaxLength(24)
        self.username = QLineEdit()
        self.username.setPlaceholderText("如：demo_user_01")
        self.secret = QLineEdit()
        self.secret.setPlaceholderText("模拟口令，如 482913")
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("逗号分隔，如：工资卡,启用")
        self.note = QLineEdit()
        self.note.setPlaceholderText("可选")

        rows = [("分类", self.cat), ("机构", self.institution),
                ("账号后四位", self.tail), ("用户名", self.username),
                ("口令", self.secret), ("标签", self.tags), ("备注", self.note)]
        for i, (label, widget) in enumerate(rows):
            lab = QLabel(label)
            lab.setObjectName("FieldLabel")
            grid.addWidget(lab, i, 0)
            grid.addWidget(widget, i, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(ui.button("取消", variant="ghost", size="md",
                                 on_click=self.reject, parent=self))
        ok = ui.button("保存", variant="default", size="md", on_click=self._accept,
                       parent=self)
        ok.setDefault(True)
        foot.addWidget(ok)
        lay.addLayout(foot)

        if item:
            self.institution.setText(item.institution)
            self.tail.setText(item.account_tail)
            self.username.setText(item.username)
            self.secret.setText(item.secret)
            self.tags.setText(",".join(item.tags))
            self.note.setText(item.note)
        else:
            self.tail.setText("0000")
        # 打开就落在第一个可输入字段上，而不是让分类按钮抢焦点
        self.institution.setFocus()

    def _pick_cat(self, key: str, label: str) -> None:
        self._cat_value = key
        self.cat.setText(label)

    def _accept(self) -> None:
        try:
            self.changes()
        except Exception as exc:
            QMessageBox.warning(self, "字段不合法", str(exc))
            return
        self.accept()

    def changes(self) -> dict:
        """校验并返回字段字典。编辑时用于 update，新增时用于建 Item。"""
        tags = normalize_tags(self.tags.text().replace("，", ",").split(","))
        data = {
            "category": self._cat_value,
            "institution": self.institution.text().strip(),
            "account_tail": guard.check_account(self.tail.text()),
            "username": self.username.text().strip(),
            "secret": self.secret.text(),
            "tags": tags,
            "note": self.note.text().strip(),
            "fmt": "pin6" if self.secret.text().isdigit() and len(self.secret.text()) == 6
                   else "alnum",
        }
        # 用模型自身校验一次，保证对话框与存储层口径一致
        probe = Item(**data, source=self.item.source if self.item else "manual")
        return data

    def value(self) -> Item:
        return Item(**self.changes(), source="manual")


# ---------------------------------------------------------------- 生成器


class GeneratorDialog(QDialog):
    """生成参数：条数 / 分类 / 附加标签 / 种子。参数解释写在界面上。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("生成模拟凭证")
        self.setObjectName("Sheet")
        self.setFixedWidth(520)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(style.S5, style.S4, style.S5, style.S4)
        lay.setSpacing(style.S3)

        title = QLabel("生成模拟凭证")
        title.setObjectName("CardTitle")
        lay.addWidget(title)
        tip = QLabel("同一个种子生成同一批数据，便于复现与答辩演示。")
        tip.setObjectName("CardDesc")
        lay.addWidget(tip)

        row1 = QHBoxLayout()
        row1.setSpacing(style.S3)
        self.count = QSpinBox()
        self.count.setRange(1, 200)
        self.count.setValue(24)
        self.seed_box = QSpinBox()
        self.seed_box.setRange(1, 999999)
        self.seed_box.setValue(7)
        row1.addWidget(self._field("条数", self.count))
        row1.addWidget(self._field("随机种子", self.seed_box))
        lay.addLayout(row1)

        lab = QLabel("参与的分类")
        lab.setObjectName("FieldLabel")
        lay.addWidget(lab)
        grid = QGridLayout()
        grid.setHorizontalSpacing(style.S3)
        grid.setVerticalSpacing(style.S1)
        self.cat_boxes: dict[str, QCheckBox] = {}
        for i, (key, label) in enumerate(CATEGORIES.items()):
            box = QCheckBox(label)
            box.setChecked(True)
            self.cat_boxes[key] = box
            grid.addWidget(box, i // 4, i % 4)
        lay.addLayout(grid)

        self._tag_value = ""
        self.tag_btn = ui.button("不额外加标签", variant="outline", size="md",
                                 parent=self)
        self.tag_btn.setProperty("align", "left")
        tag_menu = QMenu(self.tag_btn)
        for text, value in [("不额外加标签", "")] + [(t, t) for t in TAG_GROUPS["场景"]]:
            act = tag_menu.addAction(text)
            act.triggered.connect(
                lambda _c=False, tx=text, v=value: self._pick_tag(tx, v))
        self.tag_btn.setMenu(tag_menu)
        lay.addWidget(self._field("附加场景标签", self.tag_btn))

        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(ui.button("取消", variant="ghost", size="md",
                                 on_click=self.reject, parent=self))
        foot.addWidget(ui.button("生成", variant="default", size="md",
                                 on_click=self.accept, parent=self))
        lay.addLayout(foot)

    def _pick_tag(self, label: str, value: str) -> None:
        self._tag_value = value
        self.tag_btn.setText(label)

    def _field(self, label: str, widget: QWidget) -> QWidget:
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        lab = QLabel(label)
        lab.setObjectName("FieldLabel")
        col.addWidget(lab)
        col.addWidget(widget)
        return box

    def seed(self) -> int:
        return int(self.seed_box.value())

    def build(self) -> list[Item]:
        cats = [k for k, b in self.cat_boxes.items() if b.isChecked()]
        if not cats:
            raise ItemError("至少选择一个分类")
        tag = self._tag_value
        return generator.generate(int(self.count.value()),
                                  categories=cats,
                                  tags=[tag] if tag else [],
                                  seed=int(self.seed_box.value()))
