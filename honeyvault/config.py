"""全局参数与路径。

所有安全参数集中在 Params 中，并随口令库文件一起序列化，
保证同一个库在不同设备、不同版本下都能被一致地解析。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, asdict, fields
from pathlib import Path

from . import runtime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 路径统一由 runtime 决定：源码运行时是 项目/data，打包后是 %APPDATA%/HoneyVault
DATA_DIR = runtime.STATE_ROOT
CORPUS_PATH = runtime.CORPUS_PATH
MODEL_DIR = runtime.MODEL_DIR
LOCAL_DIR = runtime.LOCAL_DIR


@dataclass
class Params:
    # --- 膨胀相关（对应论文 3.3 节）---
    T: int = 20               # 物理膨胀系数：口令库副本份数
    shuffle_interval: int = 5  # 逻辑膨胀的分区间大小 N_itv（Bubble+ 的固定区间打乱）

    # --- DTE 相关（对应论文 3.2 节）---
    order: int = 4            # 马尔可夫阶数
    seed_width: int = 8       # 每个字符编码占用的十进制位数 w
    min_ctx_count: int = 5    # 上下文最小样本数，低于此值回退到低阶分布

    # --- 密钥派生 ---
    scrypt_n: int = 2 ** 14
    scrypt_r: int = 8
    scrypt_p: int = 1
    cell_kdf_iters: int = 200  # 单元格密钥派生迭代次数（故意取小，见文档说明）
    # 诱饵主密码候选池大小。注意这个参数的方向是反的：
    # 诱饵必须是"攻击者真的会猜的口令"，池子若远大于攻击者字典，
    # 大部分诱饵他永远不会试到，存活候选数会掉到 1，防御直接失效。
    # 所以取值应 ≈ 攻击者字典规模，而不是越大越好。详见设计文档 7.4。
    decoy_pool_size: int = 2000

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


FILE_FORMAT = "honeyvault/1"

# 打包成 exe 后客户端会自带一个内嵌服务端（127.0.0.1:8765），
# 这样单文件双击就能演示"双设备同步"，不必再单独开一个进程。
EMBEDDED_SERVER_PORT = int(os.environ.get("HV_PORT", "8765"))
DEFAULT_SERVER = os.environ.get(
    "HV_SERVER",
    f"http://127.0.0.1:{EMBEDDED_SERVER_PORT}" if runtime.is_frozen() else "http://127.0.0.1:8000",
)


def ensure_dirs() -> None:
    runtime.bootstrap()
    for p in (DATA_DIR, MODEL_DIR, LOCAL_DIR):
        p.mkdir(parents=True, exist_ok=True)
