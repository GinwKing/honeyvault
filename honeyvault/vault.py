"""口令库文件：结构、构建、解锁、更新。

文件结构（JSON）：

    {
      "format": "honeyvault/1",
      "version": 3,
      "params": {T, order, ...},
      "salt": "<b64>",
      "model_fp": "pin6:…,alnum:…",    模型指纹，防止双端模型不一致
      "provider": "honey",
      "meta": [ {bank, account, username, note, fmt}, ... ]   已按 PIN 打乱，明文存储
      "cells": [ [ {"n": "<b64>", "c": "<b64>"}, ...N ], ...T ]   T 份副本
      "checksum": "…"
    }

三个关键设计：

1. meta 明文、cells 密文。元数据必须明文，否则诱饵库无法"包含泄露的凭证"，
   撞库攻击就可以靠"元数据对不上"离线筛掉猜测。因此金融场景下卡号只存后四位。

2. 每份副本的每一格用**不同的密钥**。真实副本用主密码，其余副本用构建期随机
   生成的诱饵主密码，且这些诱饵主密码满足 hash(π) % T == 该副本编号，
   这样攻击者字典里任何一条 π 都可能恰好解开某一格。

3. 不存置换表。打乱映射由 (MPW, PIN) 确定性派生，攻击者拿到文件也得不到配对关系。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .config import FILE_FORMAT, Params
from .corpus import decoy_pool, profile_of
from .crypto import CryptoProvider
from .dte import MarkovModel
from .kdf import derive_master, shuffle_key, shuffle_perm


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Credential:
    """一条金融凭证。"""

    bank: str = ""
    account: str = ""
    username: str = ""
    password: str = ""
    note: str = ""
    updated_at: str = ""
    fmt: str = ""          # 口令形态：pin6 / alnum，空则自动推断

    def __post_init__(self) -> None:
        if not self.updated_at:
            self.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    @property
    def profile(self) -> str:
        return self.fmt or profile_of(self.password)

    # ---- 元数据（明文入库的部分）----
    def meta(self) -> Dict[str, str]:
        return {
            "bank": self.bank,
            "account": self.account,
            "username": self.username,
            "note": self.note,
            "fmt": self.profile,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_meta(cls, meta: Dict[str, str], password: str) -> "Credential":
        return cls(
            bank=meta.get("bank", ""),
            account=meta.get("account", ""),
            username=meta.get("username", ""),
            password=password,
            note=meta.get("note", ""),
            updated_at=meta.get("updated_at", ""),
            fmt=meta.get("fmt", ""),
        )

    def searchable(self) -> str:
        return " ".join([self.bank, self.account, self.username, self.note]).lower()


def mask_account(account: str) -> str:
    """脱敏：只保留后 4 位。元数据是明文存储的，务必执行这一步。"""
    digits = "".join(ch for ch in account if ch.isalnum())
    if len(digits) <= 4:
        return account
    return "**** " + digits[-4:]


@dataclass
class VaultFile:
    params: Params
    salt: bytes
    version: int
    meta: List[Dict[str, str]]           # 打乱后的元数据
    cells: List[List[Dict[str, str]]]    # T × N，每格 {"n": nonce_b64, "c": ct_b64}
    model_fp: str = ""
    provider: str = "honey"
    checksum: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    # ---------------------------------------------------------- 序列化

    @property
    def count(self) -> int:
        return len(self.meta)

    def _payload(self) -> dict:
        return {
            "format": FILE_FORMAT,
            "version": self.version,
            "params": self.params.to_dict(),
            "salt": _b64(self.salt),
            "model_fp": self.model_fp,
            "provider": self.provider,
            "meta": self.meta,
            "cells": self.cells,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def compute_checksum(self) -> str:
        blob = json.dumps(self._payload(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def to_json(self) -> str:
        payload = self._payload()
        payload["checksum"] = self.compute_checksum()
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> "VaultFile":
        d = json.loads(text)
        if d.get("format") != FILE_FORMAT:
            raise ValueError(f"不支持的文件格式: {d.get('format')!r}")
        vault = cls(
            params=Params.from_dict(d["params"]),
            salt=_unb64(d["salt"]),
            version=d["version"],
            meta=d["meta"],
            cells=d["cells"],
            model_fp=d.get("model_fp", ""),
            provider=d.get("provider", "honey"),
            created_at=d.get("created_at", ""),
            updated_at=d.get("updated_at", ""),
        )
        # checksum 只用于发现意外损坏/截断，**不是**安全控制：
        # 攻击者可以随意重算它。蜜罐方案本身就不应提供密文完整性校验，
        # 否则"解密是否成功"会泄露密钥正确性。
        vault.checksum = d.get("checksum", "")
        return vault

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(self.to_json(), encoding="utf-8")
        os.replace(tmp, path)
        return path

    @classmethod
    def load(cls, path: Path | str) -> "VaultFile":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    def size_bytes(self) -> int:
        return len(self.to_json().encode("utf-8"))


# -------------------------------------------------------------- 诱饵主密码

def slot_of(secret: str, t: int) -> int:
    """攻击者的访问规则：用 π 解密第 hash(π) % T 份副本。"""
    return int.from_bytes(hashlib.sha256(secret.encode()).digest()[:8], "big") % t


def _pick_secret(model: MarkovModel, pool: Optional[Sequence[str]]) -> str:
    """从诱饵池里随机取一个候选口令；池为空时退化为模型采样。"""
    import random as _random
    if pool:
        return _random.choice(pool)
    return model.sample()


def _decoy_pools(
    t: int,
    profiles: Sequence[str],
    models: Dict[str, MarkovModel],
    true_slot: int,
    secret_pools: Dict[str, Sequence[str]],
) -> List[List[str]]:
    """为每个诱饵副本的每一格生成一个独立的诱饵主密码。

    pools[i][j] 满足 slot_of(pools[i][j]) == i，即“攻击者字典里的这条口令
    恰好能打开第 i 份副本的第 j 格”。一格里放一个不同的口令，是为了避免
    “猜中一个口令就把整份副本全解开”。

    这里用桶填充而不是逐格拒绝采样：逐格采样的期望次数是 O(N·T²)，桶填充
    是 O(N·T·ln(N·T))，T 取 200 时才不至于卡住构建流程。

    候选口令来自 secret_pools（语料高频段），而不是模型的随机采样——原因见
    corpus.decoy_pool 的注释：诱饵必须是"攻击者字典里真的有的口令"。
    """
    n = len(profiles)
    pools: List[List[Optional[str]]] = [[None] * n for _ in range(t)]
    target = (t - 1) * n
    filled = 0

    rng_cells = [(i, j) for i in range(t) if i != true_slot for j in range(n)]
    guard = 0
    limit = target * 40 + 20_000
    idx = 0
    while filled < target and guard < limit:
        i, j = rng_cells[idx % target]
        idx += 1
        guard += 1
        cand = _pick_secret(models[profiles[j]], secret_pools.get(profiles[j]))
        s = slot_of(cand, t)
        if s == true_slot or pools[s][j] is not None:
            continue
        pools[s][j] = cand
        filled += 1

    # 兜底：极少数格可能一直没被填上，做一次针对性补齐
    for i in range(t):
        if i == true_slot:
            continue
        for j in range(n):
            if pools[i][j] is None:
                for _ in range(max(400, t * 40)):
                    cand = _pick_secret(models[profiles[j]], secret_pools.get(profiles[j]))
                    if slot_of(cand, t) == i:
                        pools[i][j] = cand
                        break
                if pools[i][j] is None:
                    pools[i][j] = _pick_secret(models[profiles[j]], None)

    return [[p if p is not None else "" for p in row] for row in pools]


# -------------------------------------------------------------- 构建 / 解锁

def build_vault(
    creds: Sequence[Credential],
    mpw: str,
    pin: str,
    provider: CryptoProvider,
    models: Dict[str, MarkovModel],
    params: Params,
    version: int = 1,
    salt: Optional[bytes] = None,
    created_at: str = "",
) -> VaultFile:
    """把明文凭证列表加密成口令库文件（论文 3.3 节的完整流程）。"""
    if not creds:
        raise ValueError("口令库不能为空")
    for c in creds:
        if not c.password:
            raise ValueError(f"凭证 {c.bank or c.account} 缺少口令")

    salt = salt or os.urandom(16)
    master = derive_master(mpw, salt, params)
    slot = slot_of(mpw, params.T)   # 真实副本编号 = hash(MPW) % T（用户与攻击者用同一规则）
    perm = shuffle_perm(shuffle_key(master, pin), len(creds), params.shuffle_interval)

    # 1) 逻辑膨胀：按 perm 打乱凭证顺序（元数据与密文按同一置换存放）
    shuffled = [creds[perm[j]] for j in range(len(creds))]
    meta = [c.meta() for c in shuffled]
    profiles = [c.profile for c in shuffled]

    # 2) 物理膨胀：T 份副本，每格独立密钥
    secret_pools = {p: decoy_pool(p, params.decoy_pool_size) for p in set(profiles)}
    pools = _decoy_pools(params.T, profiles, models, slot, secret_pools)
    cells: List[List[Dict[str, str]]] = []
    for i in range(params.T):
        row: List[Dict[str, str]] = []
        for j, cred in enumerate(shuffled):
            secret = mpw if i == slot else pools[i][j]
            nonce, ct = provider.encrypt(cred.password, secret, salt, j, cred.profile)
            row.append({"n": _b64(nonce), "c": _b64(ct)})
        cells.append(row)

    fp = ",".join(f"{k}:{models[k].fingerprint()}" for k in sorted(models))
    vault = VaultFile(
        params=params,
        salt=salt,
        version=version,
        meta=meta,
        cells=cells,
        model_fp=fp,
        provider=provider.name,
        created_at=created_at or _now(),
    )
    vault.checksum = vault.compute_checksum()
    return vault


def unlock_vault(
    vault: VaultFile,
    mpw: str,
    pin: str,
    provider: CryptoProvider,
) -> List[Credential]:
    """解密口令库。

    刻意不做任何"密码错误"判断：错误的 MPW / PIN 同样返回一份结构完整的凭证
    列表（诱饵库），这与论文的设计一致，也是本方案能抵抗穷举的前提。
    """
    params = vault.params
    if not vault.meta:
        return []

    master = derive_master(mpw, vault.salt, params)
    slot = slot_of(mpw, params.T)   # 真实副本编号 = hash(MPW) % T（用户与攻击者用同一规则）
    perm = shuffle_perm(shuffle_key(master, pin), len(vault.meta), params.shuffle_interval)

    row = vault.cells[slot]
    creds: List[Optional[Credential]] = [None] * len(vault.meta)
    for j, cell in enumerate(row):
        fmt = vault.meta[j].get("fmt") or "pin6"
        pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), mpw, vault.salt, j, fmt)
        creds[perm[j]] = Credential.from_meta(vault.meta[j], pw)
    return [c for c in creds if c is not None]


def update_vault(
    vault: VaultFile,
    creds: Sequence[Credential],
    mpw: str,
    pin: str,
    provider: CryptoProvider,
    models: Dict[str, MarkovModel],
) -> VaultFile:
    """整库重建（版本号 +1）。

    课程设计里选择"整库重建"而不是增量更新：实现简单、不会留下版本间的
    结构差异，代价是单次更新耗时随 N*T 增长（默认参数下 < 1s）。
    """
    return build_vault(
        creds,
        mpw,
        pin,
        provider,
        models,
        vault.params,
        version=vault.version + 1,
        salt=vault.salt,
        created_at=vault.created_at,
    )


def search_creds(creds: Iterable[Credential], query: str) -> List[Credential]:
    q = (query or "").strip().lower()
    items = list(creds)
    if not q:
        return items
    return [c for c in items if q in c.searchable()]
