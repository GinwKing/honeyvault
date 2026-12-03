"""界面自检：用真实平台渲染一次，截图后自动退出。

离屏（offscreen）环境没有字体库，截图全是方块，只能验证布局；
这个脚本用真实窗口渲染，用来确认字形、配色、间距。

运行： python experiments/gui_shot.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("HV_SERVER", "http://127.0.0.1:8765")

from PySide6.QtCore import QPoint, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from honeyvault.gui.main_window import MainWindow  # noqa: E402
from honeyvault.gui.dialogs import CredentialDialog  # noqa: E402
from honeyvault.gui import style  # noqa: E402
from honeyvault.gui.components import install_focus_ring  # noqa: E402
from honeyvault.gui.unlock_window import UnlockWindow  # noqa: E402
from honeyvault.service import VaultService, demo_credentials  # noqa: E402

OUT = ROOT / "experiments" / "results"
SUFFIX = "" if style.active_theme() == "light" else "_" + style.active_theme()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setStyleSheet(style.QSS)
    install_focus_ring(app)

    unlock = UnlockWindow()
    unlock.show()

    import tempfile

    tmp = Path(tempfile.mkdtemp())
    svc = VaultService("shot@local", server_url="http://127.0.0.1:9", data_dir=tmp)
    svc.create("Master#2026", "246810", demo_credentials(12), push=False)
    win = MainWindow(svc)

    def snap() -> None:
        unlock.grab().save(str(OUT / f"ui_unlock{SUFFIX}.png"))
        win.show()
        QTimer.singleShot(300, snap2)

    def snap2() -> None:
        win.table.selectRow(1)          # 让截图里带上"选中行"，便于核对系统蓝浅底
        QTimer.singleShot(120, lambda: _snap_main(win))

    def _snap_main(win) -> None:
        win.grab().save(str(OUT / f"ui_main{SUFFIX}.png"))
        # 页头账号菜单：菜单是独立弹层，只能单独 grab
        menu = win._build_account_menu()
        menu.popup(win.account.mapToGlobal(QPoint(0, win.account.height() + 4)))
        app.processEvents()
        menu.grab().save(str(OUT / f"ui_account_menu{SUFFIX}.png"))
        menu.close()
        QTimer.singleShot(150, lambda: snap_help(win))

    def snap_help(win) -> None:
        dlg = win._build_help()
        dlg.show()
        QTimer.singleShot(300, lambda: snap3(win, dlg))

    def snap3(win, help_dlg) -> None:
        help_dlg.grab().save(str(OUT / f"ui_help{SUFFIX}.png"))
        help_dlg.close()
        dlg = CredentialDialog(win, cred=svc.creds[0])
        dlg.show()
        QTimer.singleShot(300, lambda: snap4(dlg))

    def snap4(dlg) -> None:
        dlg.grab().save(str(OUT / f"ui_dialog{SUFFIX}.png"))
        print("已保存",
              OUT / f"ui_unlock{SUFFIX}.png", OUT / f"ui_main{SUFFIX}.png",
              OUT / f"ui_dialog{SUFFIX}.png", OUT / f"ui_help{SUFFIX}.png",
              OUT / f"ui_account_menu{SUFFIX}.png")
        app.quit()

    QTimer.singleShot(400, snap)
    app.exec()


if __name__ == "__main__":
    main()
