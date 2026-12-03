"""加解密层（可插拔）。

CryptoProvider 是"第二阶段换实现"的插槽：
    - PlainProvider  第一阶段的占位实现：直接 AES-CTR 加密 UTF-8 明文
    - HoneyProvider  蜜罐加密实现：明文 -> DTE 编码 -> 数字种子 -> AES-CTR
上层（膨胀、存取、同步、GUI）只依赖这个接口，换实现不需要改一行。

为什么用 CTR 而不是 GCM：
    蜜罐加密要求"错误的密钥也能解出看起来很真的结果"。GCM 的认证标签会立刻
    暴露"这个密钥是错的"，等于给攻击者一个免费的离线筛选器，整个方案就失效了。
    完整性由外层的 HMAC 承担（见 vault.py），而不是逐格的 AEAD。
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .config import Params
from .dte import MarkovModel
from .kdf import cell_key


def aes_ctr(key: bytes, nonce8: bytes, data: bytes) -> bytes:
    """AES-256-CTR，16 字节计数器块 = 8 字节随机数 || 8 字节零。"""
    if len(nonce8) != 8:
        raise ValueError("nonce must be 8 bytes")
    cipher = Cipher(algorithms.AES(key), modes.CTR(nonce8 + b"\x00" * 8))
    enc = cipher.encryptor()
    return enc.update(data) + enc.finalize()


class CryptoProvider(ABC):
    name = "abstract"

    def __init__(self, params: Params):
        self.params = params

    @abstractmethod
    def encrypt(self, plaintext: str, secret: str, salt: bytes, index: int,
                profile: str = "pin6") -> Tuple[bytes, bytes]:
        """返回 (nonce, ciphertext)。profile 决定使用哪一种口令形态的 DTE 模型。"""

    @abstractmethod
    def decrypt(self, ct: bytes, nonce: bytes, secret: str, salt: bytes, index: int,
                profile: str = "pin6") -> str:
        """返回明文；错误密钥下必须**照常返回**一个合法口令，而不是报错。"""


class PlainProvider(CryptoProvider):
    """第一阶段占位实现：只做普通加密，不具备抗穷举能力（用于对照组 / 降级演示）。"""

    name = "plain"

    def encrypt(self, plaintext, secret, salt, index, profile="pin6"):
        key = cell_key(secret, salt, index, self.params.cell_kdf_iters)
        nonce = os.urandom(8)
        return nonce, aes_ctr(key, nonce, plaintext.encode("utf-8"))

    def decrypt(self, ct, nonce, secret, salt, index, profile="pin6"):
        key = cell_key(secret, salt, index, self.params.cell_kdf_iters)
        raw = aes_ctr(key, nonce, ct)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            # 与蜜罐版本行为对齐：不报错，返回一个占位口令（说明此处已被破坏）
            return "\u2753" * 6


class HoneyProvider(CryptoProvider):
    """蜜罐加密实现（论文 3.2 节）。"""

    name = "honey"

    def __init__(self, params: Params, models: Dict[str, MarkovModel]):
        super().__init__(params)
        self.models = models

    def _model(self, profile: str) -> MarkovModel:
        if profile not in self.models:
            raise KeyError(f"缺少口令形态 {profile!r} 的 DTE 模型")
        return self.models[profile]

    def encrypt(self, plaintext, secret, salt, index, profile="pin6"):
        seed = self._model(profile).encode(plaintext)     # 十进制数字串
        seed_bytes = bytes(int(c) for c in seed)          # 每字节存 0..9
        key = cell_key(secret, salt, index, self.params.cell_kdf_iters)
        nonce = os.urandom(8)
        return nonce, aes_ctr(key, nonce, seed_bytes)

    def decrypt(self, ct, nonce, secret, salt, index, profile="pin6"):
        key = cell_key(secret, salt, index, self.params.cell_kdf_iters)
        raw = aes_ctr(key, nonce, ct)
        # 正确密钥：raw 每字节都是 0..9，取模后原样还原；
        # 错误密钥：raw 近似均匀随机，取模后得到一个均匀的数字串，
        #           再由 DTE 解码成"符合真实分布"的口令——这就是诱饵。
        digits = "".join(str(b % 10) for b in raw)
        return self._model(profile).decode(digits)


def make_provider(kind: str, params: Params, models: Dict[str, MarkovModel]) -> CryptoProvider:
    kind = (kind or "honey").lower()
    if kind == "plain":
        return PlainProvider(params)
    if kind == "honey":
        return HoneyProvider(params, models)
    raise ValueError(f"未知的加密实现: {kind}")
