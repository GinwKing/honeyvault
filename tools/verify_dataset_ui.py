"""数据集窗口的界面级验收：筛选、选中、复制、显隐、离线反馈。

跑法（无需人工点）：
    python tools/verify_dataset_ui.py

不弹真实对话框：编辑/删除要确认，属于人工验收；这里只验证
"控件 → 数据 → 界面反馈"这条链是通的。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
TMP = Path(tempfile.mkdtemp(prefix="hv_ui_"))
os.environ["HV_DATASET"] = str(TMP / "ui_dataset.json")

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from honeyvault import generator  # noqa: E402
from honeyvault.gui import components as ui  # noqa: E402
from honeyvault.gui import style  # noqa: E402
from honeyvault.gui.dataset_window import MASK, DatasetWindow  # noqa: E402
from honeyvault.gui.main_window import MainWindow  # noqa: E402
from honeyvault.service import VaultService, demo_credentials  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail="") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(style.QSS)
    ui.install_focus_ring(app)

    svc = VaultService("ui@test", server_url="http://127.0.0.1:9",
                       data_dir=Path(tempfile.mkdtemp()))
    svc.create("Master#2026", "246810", demo_credentials(4), push=False)
    main_win = MainWindow(svc)
    main_win.show()
    app.processEvents()

    main_win._on_dataset()
    app.processEvents()
    win = main_win._dataset_win
    check("主窗口「模拟数据」入口能打开窗口", win is not None)
    if win is None:
        return 1

    win.ds.add_many(generator.generate(24, seed=31))
    win.refresh()
    app.processEvents()
    check("生成后表格行数与数据一致", win.table.rowCount() == 24, win.table.rowCount())
    check("页头副标题显示总数", "24" in win.head_desc.text())

    # 分类筛选
    win._on_cat_pick("银行卡", "bank")
    app.processEvents()
    bank_rows = win.table.rowCount()
    expect = len(win.ds.query(category="bank"))
    check("分类筛选行数正确", bank_rows == expect and 0 < bank_rows < 24,
          f"{bank_rows}/{expect}")

    # 关键字 + 分类叠加
    win.search.setText("不存在的机构xyz")
    app.processEvents()
    check("搜索无结果时表格为 0 行", win.table.rowCount() == 0)
    win.search.setText("")
    win._on_cat_pick("全部分类", "")
    app.processEvents()
    check("清空筛选后恢复全部", win.table.rowCount() == 24)

    # 选中 → 操作可用
    win.table.selectRow(0)
    app.processEvents()
    check("选中后操作按钮可用", win._btn_edit.isEnabled() and win._btn_copy.isEnabled())
    first_id = win._selected_id()
    check("能取到选中条目的 id", first_id is not None)

    # 复制口令
    win._on_copy()
    app.processEvents()
    clip = QGuiApplication.clipboard().text()
    check("复制的是真实口令而不是遮罩",
          clip == win.ds.get(first_id).secret and clip != MASK, clip[:4])
    check("复制后状态栏有成功提示", win.stat_hint.property("tone") == "success",
          win.stat_hint.text())

    # 显示/隐藏口令
    before = win.table.item(0, 5).text()
    win._on_toggle_pw()
    app.processEvents()
    after = win.table.item(0, 5).text()
    check("切换显示后口令列变化", before != after and after != MASK)
    win._on_toggle_pw()
    app.processEvents()
    check("再切回遮罩", win.table.item(0, 5).text() == MASK)

    # 离线同步反馈
    win._on_push()
    app.processEvents()
    check("离线时上传给出错误反馈", win.stat_hint.property("tone") == "error",
          win.stat_hint.text())
    win._on_pull()
    app.processEvents()
    check("离线时拉取同样提示", "离线" in win.stat_hint.text())

    # 空筛选下不允许误操作
    win.search.setText("不存在的机构xyz")
    app.processEvents()
    win._on_edit()
    app.processEvents()
    check("无选中时编辑只提示不崩溃", win._selected_id() is None)

    print(f"\n结果： {PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
