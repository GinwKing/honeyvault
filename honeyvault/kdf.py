"""密钥派生原语。

设计要点（与论文对应关系）：
1. derive_master      —— 论文 3.3.2 节 keyGen：K = KDF(MPW, salt)，盐值中混入 PIN 的散列，
                         使主密码与 PIN 共同决定主密钥。
2. cell_key           —— 每个单元格（第 i 个副本的第 j 条口令）独立的加密密钥。
                         刻意采用**快速**的 PBKDF2（200 轮）：本方案的安全边界不建立在
                         "离线算不动"上，而建立在"离线猜出来也无法筛选"上（见文档）。
3. shuffle_perm       —— 论文逻辑膨胀中的 PRP：由 (MPW, PIN) 派生的确定性伪随机置换。
4. derive_auth        —— 登录标识 t = KDF(MPW, salt=H(PIN))，服务端只见其散列。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import List

from .config import Params


# ---------------------------------------------------------------- 基础原语

def hmac_sha256(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def mac_int(key: bytes, msg: bytes, mod: int) -> int:
    """把 HMAC 输出映射到 [0, mod) 的整数，用于确定性伪随机选择。"""
    if mod <= 0:
        raise ValueError("mod must be positive")
    return int.from_bytes(hmac_sha256(key, msg)[:8], "big") % mod


def pin_salt(pin: str) -> bytes:
    """PIN 不直接参与密钥派生，而是先散列成盐值的一部分，避免弱 PIN 直接决定密钥。"""
    return hashlib.sha256(("hv-pin:" + pin).encode("utf-8")).digest()


def derive_master(mpw: str, salt: bytes, params: Params) -> bytes:
    """K = scrypt(MPW, salt)，输出 32 字节主密钥，仅存在于内存。

    注意这里**只**依赖主密码：物理膨胀（选择哪个副本是真的）由主密码决定，
    逻辑膨胀（凭证怎么配对）由 PIN 决定，两者职责分离，与论文 Bubble 一致。
    """
    return hashlib.scrypt(
        mpw.encode("utf-8"),
        salt=salt,
        n=params.scrypt_n,
        r=params.scrypt_r,
        p=params.scrypt_p,
        dklen=32,
        maxmem=256 * 1024 * 1024,
    )


def shuffle_key(master: bytes, pin: str) -> bytes:
    """逻辑膨胀的打乱密钥：Ks = HMAC(K_master, "shuffle" || PIN)。

    故意让 PIN 参与：攻击者即使还原出正确的主密码，也必须再猜中 PIN 才能把
    口令和机构正确配对，否则拿到的只是"一堆真口令 + 错配对"。
    """
    return hmac_sha256(master, b"hv-shuffle-v1:" + pin.encode("utf-8"))


def slot_of(secret: str, t: int) -> int:
    """物理膨胀：真实副本编号 TrueNum = hash(MPW) % T。

    这个规则必须**公开且固定**：用户自己要用它找到真实副本，攻击者也要用它
    决定"用猜测 π 该去解哪一份"。两侧规则不一致的话，真主密码反而会被筛掉。
    """
    import hashlib as _h
    return int.from_bytes(_h.sha256(secret.encode()).digest()[:8], "big") % t


def cell_key(secret: str, salt: bytes, index: int, iters: int) -> bytes:
    """单格加密密钥：K_{i,j} = PBKDF2(派生素材, salt || j)。

    注意这里的 secret 既可能是用户真实主密码，也可能是构建期随机生成的诱饵主密码——
    两者走完全相同的派生路径，攻击者无法从密钥形态上区分。
    """
    if index < 0:
        raise ValueError("index must be non-negative")
    return hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt + index.to_bytes(8, "big"),
        iters,
        dklen=32,
    )


def derive_auth(secret: str, pin: str, salt: bytes, params: Params) -> str:
    """生成提交给服务端的登录标识 t（base64 文本）。

    t 必须同时依赖 MPW 与 PIN：
      - 只依赖 MPW：服务端会被攻击者当成"在线验证终端"，逻辑膨胀失效；
      - 只依赖 PIN：PIN 空间仅 10^6，可被散列碰撞还原。
    """
    master = derive_master(secret, salt + pin_salt(pin), params)
    tag = hmac_sha256(master, b"hv-auth-v1")
    return base64.b64encode(tag).decode("ascii")


def file_salt() -> bytes:
    return os.urandom(16)


# ---------------------------------------------------------------- 置换（逻辑膨胀）

def shuffle_perm(key: bytes, n: int, interval: int) -> List[int]:
    """由密钥派生的确定性伪随机置换，按固定区间切分后逐段独立打乱。

    perm[j] = 打乱后第 j 个位置来自原始序列的哪个下标；即 stored[j] = original[perm[j]]。

    采用分区间打乱（而非全库打乱）是为了让"凭证数量不变的区间"在不同版本间
    生成完全一致的置换，从而抵御论文（孙斌，2025）第 4 章的多版本攻击。
    """
    if n < 0:
        raise ValueError("n must be non-negative")
    if interval <= 0:
        raise ValueError("interval must be positive")

    perm = list(range(n))
    for start in range(0, n, interval):
        seg = perm[start:start + interval]
        m = len(seg)
        # HMAC 驱动的 Fisher-Yates：确定性、可逆、无需存储置换表
        for i in range(m - 1, 0, -1):
            j = mac_int(key, f"perm:{start}:{i}".encode(), i + 1)
            seg[i], seg[j] = seg[j], seg[i]
        perm[start:start + interval] = seg
    return perm


def invert_perm(perm: List[int]) -> List[int]:
    inv = [0] * len(perm)
    for j, p in enumerate(perm):
        inv[p] = j
    return inv
