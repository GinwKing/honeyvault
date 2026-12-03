"""桌面客户端入口。

两种运行形态共用这一个文件：
    源码       python run_client.py            连外部服务端（默认 127.0.0.1:8000）
    打包 exe   双击 HoneyVault.exe              自动在进程内起服务端（127.0.0.1:8765）

打包成 windowed 程序后没有控制台，任何异常都看不见，所以这里统一接管：
写 client.log + 弹窗，避免"双击没反应"这种最难排查的情况。
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from honeyvault import runtime  # noqa: E402

# 必须最早执行：双击 exe 时没有控制台，sys.stdout / stderr 是 None，
# 任何库去碰它们（uvicorn 的日志格式化器就会）都会直接崩在启动阶段。
runtime.patch_std_streams()


def _log(message: str) -> None:
    try:
        with runtime.LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(message.rstrip() + "\n")
    except OSError:
        pass


def main() -> int:
    from honeyvault.config import EMBEDDED_SERVER_PORT

    want_embedded = runtime.is_frozen() or os.environ.get("HV_EMBED_SERVER") == "1"
    if want_embedded:
        from honeyvault import embedded_server

        started = embedded_server.start(EMBEDDED_SERVER_PORT)
        info = embedded_server.status()
        _log(
            "[boot] embedded server started=%s port=%s err=%s db=%s"
            % (started, EMBEDDED_SERVER_PORT, info["error"], info["db"])
        )

    from honeyvault.gui.app import run

    return run()


def _report_crash(exc_text: str) -> None:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        QMessageBox.critical(
            None,
            "金融蜜罐口令库 启动失败",
            "程序遇到未处理的异常，已写入日志：\n%s\n\n%s"
            % (runtime.LOG_PATH, exc_text[-1200:]),
        )
        del app
    except Exception:
        pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        tb = traceback.format_exc()
        _log("[crash]\n" + tb)
        _report_crash(tb)
        raise
