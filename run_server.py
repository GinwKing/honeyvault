"""服务端入口： python run_server.py  （默认 127.0.0.1:8000）"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402


if __name__ == "__main__":
    host = os.environ.get("HV_HOST", "127.0.0.1")
    port = int(os.environ.get("HV_PORT", "8000"))
    print(f"HoneyVault server -> http://{host}:{port}  (docs: /docs)")
    uvicorn.run("honeyvault.server.app:app", host=host, port=port, reload=False)
