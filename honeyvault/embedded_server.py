"""内嵌服务端：让单文件 exe 自带后端。

课程设计要演示的是"客户端 + 服务端"两段式架构，但发给老师一个 exe 时，
总不能要求对方先开命令行敲 `python run_server.py`。所以这里在客户端进程内
起一个后台线程跑同一份 FastAPI 应用：

    127.0.0.1:8765  ← 客户端默认连接这个地址

设计上仍然保持"零知识仓库"的边界：内嵌服务端照样拿不到任何密钥，
它只是省掉了单独部署的麻烦。如果外部已经跑了一个服务端（端口被占用），
这里会直接复用，不会抢端口——所以本机调试时两种方式可以共存。
"""
from __future__ import annotations

import os
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Optional

from . import runtime

_HOST = "127.0.0.1"
_started = False
_error: Optional[str] = None


def _secret_file() -> Path:
    return runtime.STATE_ROOT / "server.secret"


def _load_secret() -> str:
    """服务端 token 签名密钥固定下来，否则每次重启都会让旧 token 全部失效。"""
    path = _secret_file()
    try:
        if path.exists():
            s = path.read_text(encoding="utf-8").strip()
            if s:
                return s
        s = secrets.token_hex(32)
        path.write_text(s, encoding="utf-8")
        return s
    except OSError:
        return secrets.token_hex(32)


def port_open(host: str, port: int, timeout: float = 0.2) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def start(port: int, wait: float = 6.0) -> bool:
    """启动内嵌服务端；返回 True 表示本次真的启动了新进程内实例。"""
    global _started, _error
    runtime.patch_std_streams()  # 双击 exe 时没有控制台，先把 stdout/stderr 补上
    if _started:
        return True
    if port_open(_HOST, port):
        # 已经有服务端在跑（可能是 run_server.py），直接复用
        return False

    os.environ.setdefault("HV_DB", str(runtime.SERVER_DB))
    os.environ.setdefault("HV_SECRET", _load_secret())

    try:
        import uvicorn

        from .server.app import app
    except Exception as exc:  # 依赖缺失时不影响客户端本地功能
        _error = f"{type(exc).__name__}: {exc}"
        return False

    config = uvicorn.Config(
        app,
        host=_HOST,
        port=port,
        log_config=None,  # 不接管全局 logging：GUI 程序里没有 stderr，且日志走 client.log
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="hv-embedded-server", daemon=True)
    thread.start()

    deadline = time.time() + wait
    while time.time() < deadline:
        if port_open(_HOST, port):
            _started = True
            return True
        if not thread.is_alive():
            _error = "服务线程已退出（端口占用或依赖异常）"
            return False
        time.sleep(0.05)
    _error = "启动超时"
    return False


def status() -> dict:
    return {
        "started": _started,
        "error": _error,
        "port": int(os.environ.get("HV_PORT", "8765")),
        "db": str(runtime.SERVER_DB),
    }
