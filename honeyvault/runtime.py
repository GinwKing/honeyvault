"""运行环境适配：把「只读资源」和「用户可写数据」分开。

为 PyInstaller 打包做准备时踩到的第一个坑：
    源码运行时 PROJECT_ROOT = Path(__file__).parent.parent 是项目目录，往里写
    模型文件和 .hv 口令库都没问题；但打包成单文件 exe 之后，__file__ 指向
    sys._MEIPASS 下的临时解压目录，**每次启动路径都不同且只读**。
    如果继续沿用原写法，用户第二次打开程序就会发现口令库"不见了"、
    模型每次都要重新训练，启动要好几秒。

所以这里统一成两个根：

    RESOURCE_ROOT   只读资源：语料、预训练模型。打包后在 sys._MEIPASS 里。
    STATE_ROOT      用户数据：口令库 .hv 文件、服务端数据库。打包后在
                    %APPDATA%/HoneyVault，源码运行时仍是 项目/data。

首次启动时把资源里的模型拷到 STATE_ROOT，之后就完全读本地，不再依赖安装包。
"""
from __future__ import annotations

import io
import os
import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包出的可执行文件里。"""
    return bool(getattr(sys, "frozen", False))


def _resource_root() -> Path:
    if is_frozen():
        # onefile 模式下 PyInstaller 把 --add-data 的内容解压到 _MEIPASS
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def _state_root() -> Path:
    if is_frozen():
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "HoneyVault"
    return Path(__file__).resolve().parent.parent / "data"


RESOURCE_ROOT = _resource_root()
STATE_ROOT = _state_root()

# 只读资源（打进包里的那一份）
RES_CORPUS = RESOURCE_ROOT / "data" / "corpus.txt"
RES_MODELS = RESOURCE_ROOT / "data" / "models"
# 可写位置（运行时真正使用的路径）
CORPUS_PATH = STATE_ROOT / "corpus.txt"
MODEL_DIR = STATE_ROOT / "models"
LOCAL_DIR = STATE_ROOT / "local"
SERVER_DB = STATE_ROOT / "server.db"
LOG_PATH = STATE_ROOT / "client.log"

_SEEDED = False


def bootstrap() -> None:
    """建目录 + 首次运行把只读资源播种到可写目录。幂等。"""
    global _SEEDED
    if _SEEDED:
        return
    for p in (STATE_ROOT, MODEL_DIR, LOCAL_DIR):
        p.mkdir(parents=True, exist_ok=True)

    if not CORPUS_PATH.exists() and RES_CORPUS.exists():
        try:
            shutil.copyfile(RES_CORPUS, CORPUS_PATH)
        except OSError:
            pass

    if RES_MODELS.is_dir():
        for src in RES_MODELS.glob("model_*.json"):
            dst = MODEL_DIR / src.name
            if not dst.exists():
                try:
                    shutil.copyfile(src, dst)
                except OSError:
                    pass
    _SEEDED = True


# 导入本模块即确保目录就绪——上层代码不必关心自己跑在哪种形态下
bootstrap()


# ---------------------------------------------------------------- 标准流兜底

class _NullStream(io.TextIOBase):
    """windowed 程序里顶替 sys.stdout / sys.stderr 的空流。

    打包成 console=False 之后，**双击启动时进程没有控制台**，Python 会把
    sys.stdout / sys.stderr 设成 None。很多库（uvicorn 的日志格式化器最典型）
    会直接调用 stream.isatty()，于是：

        AttributeError: 'NoneType' object has no attribute 'isatty'

    这个坑很隐蔽：从命令行启动 exe 时 stdout 是管道、不是 None，一切正常；
    只有真正双击时才崩——典型的"我这儿能跑"。
    所以只要检测到 None 就换成这个空流，把 print / 日志静默掉而不是让程序死。
    """

    encoding = "utf-8"
    errors = "replace"

    def write(self, s: str) -> int:  # type: ignore[override]
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def readable(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def fileno(self) -> int:
        raise io.UnsupportedOperation("fileno")


def patch_std_streams() -> None:
    """把缺失的标准流补上。必须在创建任何 handler / uvicorn.Config 之前调用。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, _NullStream())
    if getattr(sys, "stdin", None) is None:
        sys.stdin = io.StringIO("")
