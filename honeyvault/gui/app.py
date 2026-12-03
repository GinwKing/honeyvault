"""GUI 入口。

主题：默认 light，设 `HV_THEME=dark` 可切到 shadcn 暗色 token（style.THEMES["dark"]）。
样式表由 style 模块从 token 生成，这里只负责挂上去，不写任何颜色。
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import style
from .components import install_focus_ring
from .icons import app_icon
from .main_window import MainWindow
from .unlock_window import UnlockWindow


def _center(widget) -> None:
    """把窗口挪到当前屏幕中央：解锁窗很小，落在屏幕左上角会像没装好。"""
    screen = widget.screen()
    if screen is None:
        return
    geo = screen.availableGeometry()
    frame = widget.frameGeometry()
    widget.move(
        geo.center().x() - frame.width() // 2,
        geo.center().y() - frame.height() // 2,
    )


class App:
    def __init__(self, argv: list[str] | None = None):
        self.qapp = QApplication(argv or sys.argv)
        self.qapp.setApplicationName("金融蜜罐口令库")
        # 标题栏左上角那个小图标由 QWindow 的图标决定，不是某个控件画出来的。
        # 之前一直没设置，Windows 就画了 Qt 内置的默认图标（绿色小方块），
        # 和品牌标识完全无关。必须在创建任何窗口之前挂上，否则先建出来的窗口
        # 仍会沿用旧图标。
        self.qapp.setWindowIcon(app_icon())
        self.qapp.setStyleSheet(style.QSS)
        # 焦点环只在键盘导航时出现（鼠标点过的按钮不留蓝框）
        install_focus_ring(self.qapp)
        self.unlock = UnlockWindow()
        self.main: MainWindow | None = None
        self.unlock.unlocked.connect(self._on_unlocked)

    def _on_unlocked(self, service) -> None:
        if self.main is not None:
            self.main.deleteLater()
        self.main = MainWindow(service)
        # 账号菜单里的"切换账号 / 退出登录"回到解锁页：主窗只负责把密钥抹掉，
        # 换窗口这件事由 App 统一做——否则两个窗口会各自维护一份会话。
        self.main.logout_requested.connect(self._on_logout)
        self.main.show()
        _center(self.main)
        self.unlock.close()

    def _on_logout(self, keep_login: bool) -> None:
        """回到解锁页。先亮出新窗口，再拆旧窗口，中途不会出现"零个窗口"。"""
        self.unlock.prepare(keep_login=keep_login)
        self.unlock.show()
        _center(self.unlock)
        self.unlock.raise_()
        self.unlock.activateWindow()
        main, self.main = self.main, None
        if main is not None:
            main.hide()
            main.deleteLater()

    def run(self) -> int:
        self.unlock.show()
        QTimer.singleShot(0, lambda: _center(self.unlock))
        return self.qapp.exec()


def run() -> int:
    return App().run()
