"""核对打包后 exe 的**窗口标题栏图标**（左上角那 16px）。

为什么单独写一个：
    `QWidget.grab()` 只截客户区，截不到 Windows 画的标题栏；
    标题栏图标由 QWindow 的 icon 决定，属于非客户区，只能屏幕抓图。
    所以这里启动 exe、把窗口摆到固定位置、只抓标题栏那一条。

    python tools/verify_titlebar.py [exe路径]
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

EXE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent.parent / "dist" / "HoneyVault.exe"
OUT = Path(__file__).parent.parent / "experiments" / "results"
TITLE = "金融蜜罐口令库 · 解锁"
PORT = int(os.environ.get("HV_TEST_PORT", "8779"))

u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.c_uint]
u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def find_window(title: str) -> int:
    exact = u.FindWindowW(None, title)
    if exact:
        return exact
    hits: list[int] = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        if not u.IsWindowVisible(hwnd):
            return True
        n = u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.startswith(title):
            hits.append(hwnd)
            return False
        return True

    u.EnumWindows(proto(cb), None)
    return hits[0] if hits else 0


def main() -> int:
    if not EXE.exists():
        print(f"找不到 {EXE}")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)

    env = {**os.environ, "HV_PORT": str(PORT)}
    proc = subprocess.Popen(
        [str(EXE)], cwd=str(EXE.parent), env=env,
        creationflags=0x00000008,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    hwnd, deadline = 0, time.time() + 60
    while time.time() < deadline:
        time.sleep(0.7)
        hwnd = find_window(TITLE)
        if hwnd:
            break
        if proc.poll() is not None:
            print(f"!! 进程提前退出，退出码 {proc.returncode}")
            return 1

    if not hwnd:
        print("!! 60 秒内窗口没出现")
        proc.terminate()
        return 1

    HWND_TOPMOST, HWND_NOTOPMOST, SWP_NOSIZE = -1, -2, 0x0001
    u.ShowWindow(ctypes.c_void_p(hwnd), 5)
    u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                   80, 80, 0, 0, SWP_NOSIZE)
    u.SetForegroundWindow(ctypes.c_void_p(hwnd))
    time.sleep(1.6)

    r = RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    print(f"窗口矩形 {r.left},{r.top} → {r.right},{r.bottom}  "
          f"({r.right - r.left}x{r.bottom - r.top})")

    from PIL import ImageGrab

    ImageGrab.grab(bbox=(r.left, r.top, r.left + 460, r.top + 40),
                   all_screens=True).save(OUT / "ui_titlebar.png")
    ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom),
                   all_screens=True).save(OUT / "ui_exe_window.png")
    print("已保存 ui_titlebar.png（标题栏 460x40）与 ui_exe_window.png（整窗）")

    u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_NOTOPMOST),
                   0, 0, 0, 0, SWP_NOSIZE)
    time.sleep(0.5)
    if proc.poll() is None:
        proc.terminate()
        print("已结束进程")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
