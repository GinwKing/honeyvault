"""验证新 exe：能否启动、内嵌服务端是否带 /panel 中文控制台。

关键约束（踩过的坑，必须遵守）：
  · 必须用 DETACHED_PROCESS + 独立进程启动，等价于双击；
    用 subprocess 继承 stdout 会掩盖 windowed 程序的 None-stream 崩溃。
  · 用环境变量 APPDATA 指向临时目录，避免污染用户真实的 %APPDATA%\\HoneyVault。
  · 用 HV_PORT 换端口，避免和用户正开着的客户端抢 8765。
  · 启动、探测、截图、清理必须在**同一个进程内**完成，
    否则工具调用一结束，子进程会被回收。

    python tools/verify_panel.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "dist" / "HoneyVault.exe"
PORT = int(os.environ.get("HV_TEST_PORT", "8775"))
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def get(url: str, timeout: float = 3.0) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def main() -> int:
    if not EXE.exists():
        print(f"找不到 {EXE}")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="hv_verify_"))
    env = os.environ.copy()
    env["APPDATA"] = str(tmp)          # 数据目录隔离
    env["HV_PORT"] = str(PORT)         # 端口隔离

    print(f"启动 {EXE.name}  (APPDATA={tmp}, HV_PORT={PORT})")
    t0 = time.time()
    proc = subprocess.Popen(
        [str(EXE)], env=env, cwd=str(EXE.parent), close_fds=True,
        creationflags=DETACHED, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    base = f"http://127.0.0.1:{PORT}"
    ok_panel = False
    try:
        for _ in range(120):  # 最长等 60 秒（首次解压 + 杀软扫描）
            try:
                code, body = get(f"{base}/api/health", 1.5)
                if code == 200:
                    print(f"  服务端就绪 {time.time() - t0:.1f}s  {body.decode()}")
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("  ✗ 服务端没起来")
            return 3

        code, html = get(f"{base}/panel")
        text = html.decode("utf-8")
        checks = ["服务端控制台", "账号表", "密文版本链", "审计日志", "登录设备"]
        missing = [c for c in checks if c not in text]
        # macOS 四视图版：五个独立页面 + 侧栏切换 + 每页搜索与分页
        views = text.count('<section class="view"')
        navs = text.count("data-nav-view=")
        searches = text.count("data-search-input=")
        pagers = text.count('class="pager" data-pager=')
        has_shell = all(t in text for t in ('class="window"', 'class="sidebar"',
                                            'class="kpis"', 'class="card-head"'))
        ok_views = (views == 5 and navs == 5 and searches == 4 and pagers == 4
                    and has_shell)
        # 时间范围修复的端到端证据：exe 内嵌的面板必须带「近 3 天」，
        # 且四个按钮都是相对查询串（不能残留 /panel 站点绝对路径，
        # 否则静态快照/预览面板点击又会白屏）。
        rng_missing = [r for r in ("全部", "近 3 天", "近 7 天", "近 30 天")
                       if r not in text]
        seg_count = text.count('data-since="')
        no_abs = ('href="/panel"' not in text and 'action="/panel"' not in text
                  and "fetch('?fragment=1'" in text)
        ok_range = not rng_missing and seg_count == 4 and no_abs
        ok_panel = (code == 200 and not missing and ok_views and ok_range)
        print(f"  /panel  {code}  {len(html):,} 字节  "
              f"{'中文内容齐全' if not missing else '缺：' + str(missing)}")
        print(f"  独立页面 {views}/5  侧栏入口 {navs}/5  搜索栏 {searches}/4  "
              f"分页控件 {pagers}/4  仪表盘结构={has_shell}")
        print(f"  时间范围 四档位齐全={not rng_missing} 按钮数={seg_count} "
              f"无站点绝对路径={no_abs}")

        frag_code, frag = get(f"{base}/panel?fragment=1")
        print(f"  /panel?fragment=1  {frag_code}  {len(frag):,} 字节  "
              f"无 HTML 外壳={'<!DOCTYPE' not in frag.decode('utf-8')}")

        # 面板里应当能读到服务端数据库（空库也要正常渲染）
        print(f"  面板提及数据库路径: {'server.db' in text}")

        # 顺便确认服务端确实是这个新 exe 起的，而不是别人
        print(f"  进程 PID {proc.pid} 存活 {proc.poll() is None}")
    finally:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=15)
        except Exception:
            pass
        log = tmp / "HoneyVault" / "client.log"
        if log.exists():
            tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            crash = [l for l in tail if "[crash]" in l]
            print(f"  client.log {len(tail)} 行，崩溃标记 {len(crash)} 个")
            for line in tail[:3]:
                print("   ", line[:120])
            if crash:
                print("\n".join(tail[-25:]))
        else:
            print("  ⚠ 没有 client.log")
        time.sleep(0.8)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"  清理临时目录 {tmp}")

    print("\n结果：", "通过" if ok_panel else "失败")
    return 0 if ok_panel else 4


if __name__ == "__main__":
    sys.exit(main())
