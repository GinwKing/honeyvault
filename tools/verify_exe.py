"""验证打包后的 exe：模拟双击（无控制台）启动，等到窗口出现，截图，关闭。

为什么不用 os.startfile + 后续命令：
    工具调用结束后，它启动的 GUI 进程会被回收，下一次 tasklist 就查不到了，
    看起来像"启动即退出"。所以启动、等待、截图、清理必须在同一个进程里完成。

创建方式用 DETACHED_PROCESS：没有控制台、标准句柄为 NULL，
和资源管理器里双击的可执行环境一致（这正是之前翻车的那个差别）。

主界面截图不在这里做——它需要点「载入演示数据」并等建模库，
按坐标点击在窗口改版后必然失效。主界面由 experiments/gui_shot.py 用
同一套界面代码渲染，视觉一致且分辨率更高。

    python tools/verify_exe.py [exe路径]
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
# 用户可能正开着客户端占着 8765，验证时换端口并用独立数据目录
PORT = int(os.environ.get("HV_TEST_PORT", "8765"))

u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
# 64 位下不声明 argtypes 的话，HWND 参数会按 32 位 int 传，-1 被截断，
# SetWindowPos 的 HWND_TOPMOST 就会静默失效（截图照样被别的窗口盖住）。
u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.c_uint]
u.SetWindowPos.restype = ctypes.c_bool
u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
u.SetForegroundWindow.restype = ctypes.c_bool


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def find_window(title: str) -> int:
    """先精确匹配，失败再按前缀枚举。

    Windows 上 Qt 可能把 applicationDisplayName 追加到标题末尾
    （"… · 解锁 — 金融蜜罐口令库"），精确匹配会漏掉。
    """
    exact = u.FindWindowW(None, title)
    if exact:
        return exact

    hits: list[int] = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _lparam):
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


def window_rect(hwnd: int) -> RECT:
    """窗口刚创建时 GetWindowRect 可能还是 0，等到拿到有效矩形为止。"""
    for _ in range(20):
        r = RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        if r.right - r.left > 100 and r.bottom - r.top > 100:
            return r
        time.sleep(0.3)
    return r


def shot(hwnd: int, path: Path) -> tuple[int, int]:
    from PIL import ImageGrab

    # 仅 SetForegroundWindow 常被系统拒绝（前台锁），别的窗口会盖上来，
    # 截出来的图一半是微信。先临时置顶，截完再恢复。
    HWND_TOPMOST, HWND_NOTOPMOST, SWP_NOSIZE = -1, -2, 0x0001
    # 先显式显示并把窗口挪到屏幕左上角固定位置：窗口若有部分在屏幕外，
    # 按 rect 抓图会抓到那块区域底下别的程序。
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.ShowWindow(ctypes.c_void_p(hwnd), 5)          # SW_SHOW
    u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                   80, 80, 0, 0, SWP_NOSIZE)
    u.SetForegroundWindow(ctypes.c_void_p(hwnd))
    time.sleep(1.5)

    im = None
    for _ in range(3):
        r = window_rect(hwnd)
        grabbed = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
        if grabbed.width > 100 and grabbed.height > 100:
            im = grabbed
            break
        time.sleep(0.8)

    u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_NOTOPMOST),
                   0, 0, 0, 0, SWP_NOSIZE)
    if im is None:
        return (0, 0)
    im.save(path)
    return im.size


def main() -> int:
    if not EXE.exists():
        print(f"找不到 {EXE}")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"启动 {EXE.name}（DETACHED，等价双击）")
    env = {**os.environ, "HV_PORT": str(PORT)}
    if os.environ.get("HV_TEST_APPDATA"):
        env["APPDATA"] = os.environ["HV_TEST_APPDATA"]
    proc = subprocess.Popen(
        [str(EXE)], cwd=str(EXE.parent), env=env,
        creationflags=0x00000008,          # DETACHED_PROCESS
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

    size = shot(hwnd, OUT / "ui_exe_unlock.png")
    if size == (0, 0):
        print("!! 窗口截图为空（窗口可能未完成绘制）")
    else:
        print(f"OK 窗口出现，截图 {size[0]}x{size[1]} -> ui_exe_unlock.png")

    # 内嵌服务端是否就绪
    import httpx
    for _ in range(30):
        try:
            info = httpx.get(f"http://127.0.0.1:{PORT}/api/health", timeout=1).json()
            print(f"OK 内嵌服务端 {info}")
            break
        except Exception:
            time.sleep(0.4)
    else:
        print("!! 内嵌服务端无响应")

    # 中文服务端控制台
    try:
        r = httpx.get(f"http://127.0.0.1:{PORT}/panel", timeout=3)
        blocks = r.text.count("<details")
        folded = 'data-key="audit">' in r.text        # 审计日志默认收起（无 open 属性）
        print(f"OK /panel {r.status_code}，中文内容={'服务端控制台' in r.text}，"
              f"折叠区块={blocks}，审计日志默认折叠={folded}")
        frag = httpx.get(f"http://127.0.0.1:{PORT}/panel?fragment=1", timeout=3)
        print(f"OK /panel?fragment=1 {frag.status_code}，"
              f"片段长度={len(frag.text)}，含 html 外壳={'<!DOCTYPE' in frag.text}")
    except Exception as exc:
        print(f"!! /panel 异常 {exc}")

    time.sleep(1)
    if proc.poll() is None:
        proc.terminate()
        print("已结束进程")
    else:
        print(f"进程已自行退出，退出码 {proc.returncode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
