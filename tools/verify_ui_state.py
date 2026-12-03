"""验证两件事：点击后不留蓝色选中态、界面状态与服务端返回一致。

分两组断言：

  A. 服务层（不需要界面）
     · 离线 push / pull → last_sync_ok=False、tone=error，不抛异常
     · 在线 push → ok=True、tone=success；再 pull → "已是最新"、tone=info

  B. 界面层（offscreen 渲染，只查属性不查像素）
     · 鼠标点击得到的焦点没有焦点环；Tab 导航得到的有（等价 :focus-visible）
     · 离线同步后状态栏是红色，且**不自动消失**（代表本地与服务端不一致）
     · 重复点击被挡：_syncing 期间再点不会发第二次请求
     · 删除后选中被清空，不会悄悄落到"同一行号的另一条"上
     · 搜索重建表格后，选中的仍是同一条凭证

运行： python tools/verify_ui_state.py
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="hv_uistate_"))
# 服务端数据库隔离在临时目录；必须在 import honeyvault.server 之前设好
os.environ["HV_DB"] = str(TMP / "server.db")
os.environ["HV_SECRET"] = "verify-secret"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from honeyvault import embedded_server  # noqa: E402
from honeyvault.gui import style  # noqa: E402
from honeyvault.gui.components import install_focus_ring  # noqa: E402
from honeyvault.gui.main_window import MainWindow  # noqa: E402
from honeyvault.service import VaultService, demo_credentials  # noqa: E402

CASES: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CASES.append((name, bool(ok), detail))
    print(f"  {'✓' if ok else '✗'} {name}" + (f"  {detail}" if detail else ""))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- A. 服务层

def check_service(port: int) -> None:
    print("\nA. 服务层同步结论")
    offline = VaultService("off@test", server_url="http://127.0.0.1:9", data_dir=TMP)
    offline.create("Master#2026", "246810", demo_credentials(3), push=False)

    msg = offline.push()
    check("离线 push 记录 error", offline.last_sync_ok is False
          and offline.last_sync_tone == "error" and "离线" in msg, msg)

    msg = offline.pull()
    check("离线 pull 不抛异常且是 error", offline.last_sync_ok is False
          and offline.last_sync_tone == "error" and "离线" in msg, msg)

    live = VaultService("on@test", server_url=f"http://127.0.0.1:{port}", data_dir=TMP)
    live.register("Master#2026", "246810")
    live.create("Master#2026", "246810", demo_credentials(5), push=False)
    msg = live.push()
    check("在线 push 记录 success", live.last_sync_ok is True
          and live.last_sync_tone == "success" and "已上传" in msg, msg)

    msg = live.pull()
    check("拉取已最新时是 info 而非错误", live.last_sync_ok is True
          and live.last_sync_tone == "info" and "最新" in msg, msg)

    # 别家的高版本：本地 v1，服务端已有 v2 → 拉取应换成新版本
    other = VaultService("on@test", server_url=f"http://127.0.0.1:{port}", data_dir=TMP)
    other.load_local()
    other.unlock("Master#2026", "246810")
    other.login("Master#2026", "246810")      # 新会话要重新登录拿 token
    other.add(demo_credentials(1)[0])
    msg = live.pull()
    check("服务端版本更高时能拉下来", "已拉取 v2" in msg and live.vault.version == 2, msg)


# ---------------------------------------------------------------- B. 界面层

def check_ui() -> None:
    print("\nB. 界面交互状态")
    app = QApplication([])
    app.setStyleSheet(style.QSS)
    install_focus_ring(app)

    svc = VaultService("ui@test", server_url="http://127.0.0.1:9", data_dir=TMP)
    svc.create("Master#2026", "246810", demo_credentials(6), push=False)
    win = MainWindow(svc)
    win.show()
    app.processEvents()

    # --- 焦点环：鼠标 vs Tab
    btn = win._push_btn
    btn.setFocus(Qt.FocusReason.MouseFocusReason)
    app.processEvents()
    check("鼠标点过的按钮没有焦点环", btn.property("focusRing") is False)
    btn.clearFocus()
    btn.setFocus(Qt.FocusReason.TabFocusReason)
    app.processEvents()
    check("Tab 导航的按钮保留焦点环", btn.property("focusRing") is True)
    btn.clearFocus()
    app.processEvents()
    check("失焦后焦点环清除", btn.property("focusRing") is False)

    # --- 离线同步：红色、常驻
    QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
    app.processEvents()
    check("离线同步后状态栏为错误红", win.stat_hint.property("tone") == "error",
          win.stat_hint.text())
    win.stat_hint.ensurePolished()
    color = win.stat_hint.palette().color(QPalette.ColorRole.WindowText).name()
    check("错误提示用的是系统红而非灰字", color.lower() == style.DESTRUCTIVE.lower(), color)
    check("离线提示不自动消失", win._hint_timer is not None
          and not win._hint_timer.isActive())
    check("点击后按钮仍无焦点环", btn.property("focusRing") is False)

    # --- 成功同步：绿色、4 秒后自动消失
    def fake_ok_push() -> str:
        svc.last_sync_message = "已上传 v2"
        svc.last_sync_ok = True
        svc.last_sync_tone = "success"
        return svc.last_sync_message

    svc.push = fake_ok_push            # type: ignore[assignment]
    win._on_push()
    app.processEvents()
    win.stat_hint.ensurePolished()
    ok_color = win.stat_hint.palette().color(QPalette.ColorRole.WindowText).name()
    check("成功同步后变成系统绿", win.stat_hint.property("tone") == "success"
          and ok_color.lower() == style.SUCCESS.lower(), ok_color)
    check("成功提示会自动消失", win._hint_timer is not None and win._hint_timer.isActive())

    # --- 重复点击被挡住
    calls = {"n": 0}
    real_push = svc.push

    def fake_push() -> str:
        calls["n"] += 1
        return "已上传 v1"

    svc.push = fake_push            # type: ignore[assignment]
    win._syncing = True
    win._on_push()
    win._syncing = False
    check("同步进行中重复点击不再发请求", calls["n"] == 0)
    win._on_push()
    check("结束后可再次发起", calls["n"] == 1)
    svc.push = real_push            # type: ignore[assignment]

    # --- 删除后不误选中
    win.table.selectRow(1)
    app.processEvents()
    count = len(win.service.creds)
    check("删除前确有选中", win._current_index() is not None)
    win.service.delete(1)
    win.refresh(None)          # 与 _on_delete 的调用保持一致
    app.processEvents()
    check("删除后选中被清空", win._current_index() is None
          and not win.table.selectionModel().hasSelection())
    check("删除后条目数减一", len(win.service.creds) == count - 1)

    # --- 搜索重建后选中不漂移
    win.table.selectRow(2)
    app.processEvents()
    before = win.service.creds[win._rows[2]]
    bank = before.bank[:2]
    win.search.setText(bank)
    app.processEvents()
    after = win._current_index()
    same = after is not None and win.service.creds[after] == before
    check("搜索重建后仍选中同一条", same, f"筛选「{bank}」")

    win.close()
    app.processEvents()
    return app


def check_logout(app: QApplication) -> None:
    print("\nC. 退出登录 / 切换账号")
    from PySide6.QtWidgets import QLineEdit

    from honeyvault.gui.unlock_window import UnlockWindow

    svc = VaultService("out@test", server_url="http://127.0.0.1:9", data_dir=TMP)
    svc.create("Master#2026", "246810", demo_credentials(3), push=False)
    win = MainWindow(svc)
    win.show()
    app.processEvents()
    got: dict[str, bool] = {}
    win.logout_requested.connect(lambda keep: got.setdefault("keep", keep))
    win._request_logout(keep_login=True)
    check("退出登录先抹掉内存里的密钥",
          svc.mpw is None and svc.pin is None and svc.creds == [])
    check("退出登录把 keep_login=True 传出去", got.get("keep") is True)
    win.close()

    unlock = UnlockWindow()
    unlock.login_id.setText("a@b.c")
    unlock.mpw.setText("Master#2026")
    unlock.pin.setText("246810")
    unlock.show_pw.setChecked(True)
    unlock.show()
    app.processEvents()
    unlock.prepare(keep_login=True)
    check("退出登录保留账号名、清空主密码与 PIN",
          unlock.login_id.text() == "a@b.c" and unlock.mpw.text() == ""
          and unlock.pin.text() == "")
    check("「显示输入」复位成密码态",
          unlock.show_pw.isChecked() is False
          and unlock.mpw.echoMode() == QLineEdit.EchoMode.Password)
    unlock.prepare(keep_login=False)
    check("切换账号清空账号名", unlock.login_id.text() == "")
    unlock.close()


def main() -> int:
    port = free_port()
    ok = embedded_server.start(port, wait=8.0)
    print(f"内嵌服务端 {'已启动' if ok else '未启动'}  :{port}")
    try:
        check_service(port)
    finally:
        app = check_ui()
        check_logout(app)

    failed = [c for c in CASES if not c[1]]
    print(f"\n{len(CASES) - len(failed)}/{len(CASES)} 项通过")
    if failed:
        print("失败：" + "；".join(c[0] for c in failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
