"""数据集窗口截图自检（无头）。

跑法：
    QT_QPA_PLATFORM=offscreen python experiments/dataset_shot.py

会依次：建库 → 主窗口 → 打开模拟数据集 → 生成 16 条 → 截图 → 打开生成器/录入对话框截图。
任何布局或属性错误都会在这里直接抛出来，不用靠人工点。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 数据集写到临时位置，别污染正式数据目录
os.environ.setdefault("HV_DATASET", str(ROOT / "experiments/results/_shot_dataset.json"))
# 注意：不要设 QT_QPA_PLATFORM=offscreen —— offscreen 平台拿不到系统字体，
# 中文会渲染成方框，截图看起来像坏了，其实只是没有 fontconfig。

from PySide6.QtWidgets import QApplication  # noqa: E402

from honeyvault import generator  # noqa: E402
from honeyvault.gui import style  # noqa: E402
from honeyvault.gui import components as ui  # noqa: E402
from honeyvault.gui.main_window import MainWindow  # noqa: E402
from honeyvault.gui.dataset_window import GeneratorDialog, ItemDialog  # noqa: E402
from honeyvault.service import VaultService, demo_credentials  # noqa: E402

OUT = ROOT / "experiments/results"


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(style.QSS)
    ui.install_focus_ring(app)

    svc = VaultService("ds@shot", server_url="http://127.0.0.1:9",
                       data_dir=Path(tempfile.mkdtemp()))
    svc.create("Master#2026", "246810", demo_credentials(4), push=False)

    win = MainWindow(svc)
    win.show()
    app.processEvents()

    win._on_dataset()
    app.processEvents()
    ds_win = win._dataset_win
    assert ds_win is not None, "数据集窗口没打开"

    added = ds_win.ds.add_many(generator.generate(16, seed=11))
    ds_win.refresh()
    app.processEvents()
    ds_win.grab().save(str(OUT / "ui_dataset.png"))
    print(f"数据集窗口：新增 {added} 条，表格 {ds_win.table.rowCount()} 行，"
          f"右侧统计「{ds_win.stat_right.text()}」")

    gen = GeneratorDialog(ds_win)
    gen.show()
    app.processEvents()
    gen.grab().save(str(OUT / "ui_dataset_generate.png"))
    gen.close()

    item = ItemDialog(ds_win, ds_win.ds, item=ds_win.ds.query()[0])
    item.show()
    app.processEvents()
    item.grab().save(str(OUT / "ui_dataset_item.png"))
    item.close()

    win.grab().save(str(OUT / "ui_main.png"))
    print("已保存 ui_dataset.png / ui_dataset_generate.png / ui_dataset_item.png / ui_main.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
