"""条目级密文信封。

为什么是 CTR 而不是 GCM/ChaCha20-Poly1305：
    与 `crypto.py` 同一条理由——这套系统的前提是"错误密钥也要解出看起来真的结果"。
    带认证标签的 AEAD 会在错误密钥下直接报错，等于给攻击者一个免费的离线筛选器，
    整个蜜罐方案就失效了。完整性由外层 HMAC（整库 checksum）承担。

密钥派生：
    vault_key 由主密码 + PIN 经 KDF 得到（见 kdf.py），每条再用 BLAKE2b
    以 item_id 为盐派生一把独立子钥——这样"改一条"不会让其他条的密钥联动，
    也避免同密钥复用 CTR 流。
"""
from __future__ import annotations

import base64
import hashlib
import os
from typing import Tuple

from .crypto import aes_ctr

NONCE_LEN = 8
KEY_LEN = 32


def item_key(vault_key: bytes, item_id: str) -> bytes:
    """每条一把子钥：BLAKE2b(keyed) 比 HKDF 少一层依赖，语义足够。"""
    if len(vault_key) < 16:
        raise ValueError("vault_key 至少 16 字节")
    return hashlib.blake2b(item_id.encode("utf-8"), key=vault_key[:64],
                           digest_size=KEY_LEN).digest()


def seal(secret_text: str, item_id: str, vault_key: bytes) -> str:
    """加密一条口令，返回 base64(nonce || ct)。"""
    nonce = os.urandom(NONCE_LEN)
    ct = aes_ctr(item_key(vault_key, item_id), nonce, secret_text.encode("utf-8"))
    return base64.b64encode(nonce + ct).decode("ascii")


def open_(blob: str, item_id: str, vault_key: bytes) -> str:
    """解密；错误密钥下**不报错**，返回按字节取模得到的"合法形态"字符串。

    这里不做 DTE，只保证"不抛异常、长度合理、可展示"——真正的诱饵生成在
    整库解锁链路（vault.unlock_vault）里完成，条目级只负责单条存取。
    """
    raw = base64.b64decode(blob.encode("ascii"))
    nonce, ct = raw[:NONCE_LEN], raw[NONCE_LEN:]
    plain = aes_ctr(item_key(vault_key, item_id), nonce, ct)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        return "".join(str(b % 10) for b in plain[:6])
