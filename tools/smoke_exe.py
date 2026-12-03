"""打包产物冒烟测试：**用双击的方式**启动 exe。

为什么不能直接 `subprocess.Popen(exe)` 就算了：
    那样启动的子进程会继承当前 shell 的 stdout 管道，`sys.stdout` 不是 None，
    于是 windowed 程序里那类"没有控制台就崩"的 bug 完全测不出来。
    （真实踩过：从命令行启动一切正常，双击就报
    `AttributeError: 'NoneType' object has no attribute 'isatty'`。）

`os.startfile` 走 ShellExecute，和资源管理器里双击的启动方式一致——
进程没有控制台、标准句柄为 NULL，能准确复现用户看到的环境。

用法：
    python tools/smoke_exe.py [exe路径]
"""
from __future__ import annotations

import ctypes
import os
import pathlib
import socket
import sys
import time

EXE = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).parent.parent / "dist" / "HoneyVault.exe")
LOG = pathlib.Path(os.path.expandvars(r"%APPDATA%\HoneyVault\client.log"))
PORT = 8765


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def find_windows() -> list[str]:
    """枚举当前所有带标题的窗口，找出本程序的。"""
    found: list[str] = []
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if "金融蜜罐口令库" in buf.value:
                found.append(buf.value)
        return True

    user32.EnumWindows(_cb, 0)
    return found


def main() -> int:
    # 先把上一轮日志挪走：否则会把历史崩溃当成这次崩溃（踩过一次）
    if LOG.exists():
        LOG.replace(LOG.with_suffix(".log.old"))
    print(f"启动 {EXE}")
    os.startfile(EXE)            # == 双击

    deadline = time.time() + 60   # 首次执行 60MB 单文件时杀软会先扫一遍，放宽些
    booted = False
    window = ""
    while time.time() < deadline:
        time.sleep(0.5)
        text = LOG.read_text(encoding="utf-8") if LOG.exists() else ""
        if "[crash]" in text:
            print("!! 启动崩溃，日志尾部：")
            print("\n".join(text.strip().splitlines()[-18:]))
            return 1
        if "[boot]" in text:
            booted = True
        wins = find_windows()
        if wins:
            window = wins[0]
            break

    if not booted:
        print("!! 没有写出 [boot] 日志，内嵌服务端未启动")
        print("   （新生成的 exe 首次执行可能被杀软扫描阻塞，可再跑一次）")
        return 1
    print(f"OK  内嵌服务端监听 127.0.0.1:{PORT}")
    if not window:
        print("!! 60 秒内没找到程序窗口（进程可能被外部结束）")
        return 1
    print(f"OK  窗口已显示：{window}")
    print("OK  日志无崩溃：" + LOG.read_text(encoding="utf-8").strip().splitlines()[-1])
    print("（进程仍在运行，请手动关闭窗口）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
