"""独立跑一个中文服务端控制台（不启动客户端也能看服务端数据）。

页面渲染逻辑在 honeypot 包里的 honeyvault/panel.py，服务端自己也挂了一份
（GET /panel）。这个脚本只是把同一份页面单独起在一个端口上，方便：

    · 客户端没开、只想看看历史数据
    · 想同时开多个窗口对着看

用法：
    python tools/server_panel.py                       # http://127.0.0.1:8770
    python tools/server_panel.py --port 8771
    python tools/server_panel.py --snapshot 服务端面板.html   # 只导出静态页

只读：以只读方式打开 server.db，不改动任何数据。
"""
from __future__ import annotations

import argparse
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from honeyvault import runtime  # noqa: E402
from honeyvault.panel import render_html  # noqa: E402


def pick_db() -> Path:
    """桌面 exe 的数据在 %APPDATA%\\HoneyVault，源码运行在 项目/data。

    两个都可能存在，优先挑"真的有库"的那个，避免对着空数据库讲半天。
    """
    env = os.environ.get("HV_STATE")
    if env:
        return Path(env) / "server.db"
    appdata = os.environ.get("APPDATA")
    if appdata:
        p = Path(appdata) / "HoneyVault" / "server.db"
        if p.exists():
            return p
    return runtime.SERVER_DB


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        fragment = qs.get("fragment", ["0"])[0] not in ("0", "")
        # 筛选参数与 /panel 保持一致，独立面板也能按动作/结果/日期过滤。
        # view / q 是视图状态（当前页、搜索词），只传给渲染层，不进 SQL。
        filters = {k: qs.get(k, [""])[0]
                   for k in ("action", "ok", "since", "view", "q")}
        if url.path in ("/", "/index.html", "/panel"):
            body = render_html(pick_db(), port=self.server.server_port,
                               fragment=fragment,
                               filters=filters).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/docs":
            # 独立面板只起了一个 HTTPServer，没有挂 Swagger UI。给一个中文
            # 说明而不是 404 空页，避免点「接口文档」像程序坏掉。
            tip = ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
                   "<title>接口文档</title><body style='font:14px/1.7 system-ui;"
                   "padding:40px;max-width:640px;color:#1a1a1a'>"
                   "<h1>接口文档</h1><p>独立面板只负责展示服务端数据，不提供 Swagger UI。</p>"
                   "<p>请用桌面客户端 <code>HoneyVault.exe</code> 启动内嵌服务端，"
                   "然后访问 <code>http://127.0.0.1:8765/docs</code>；"
                   "或查看交付包里的 <code>接口文档.md</code>。</p></body></html>")
            raw = tip.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        else:
            self.send_error(404)

    def log_message(self, *args) -> None:  # 不刷屏
        return


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--snapshot", help="不启动服务，只导出一份静态 HTML")
    ap.add_argument("--dark", action="store_true",
                    help="配合 --snapshot：强制暗色（用于截图，不改正式页面）")
    args = ap.parse_args()

    if args.snapshot:
        out = Path(args.snapshot)
        # 静态快照以 file:// 打开：没有后端，必须启用就地筛选、关闭 fetch
        # 局部刷新、把 /docs 这类服务端专属链接降级成禁用态，否则点时间
        # 范围按钮会跳到 file:///D:/panel 而白屏。
        markup = render_html(pick_db(), static=True)
        if args.dark:
            # 把暗色 media query 摊平成无条件生效，只影响导出的这一份文件
            markup = markup.replace("@media (prefers-color-scheme: dark){", "@media all{")
        out.write_bytes(markup.encode("utf-8"))
        print(f"已导出：{out.resolve()}")
        return 0

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"服务端控制台 -> http://127.0.0.1:{args.port}")
    print(f"数据目录 {pick_db().parent}")
    print("Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
