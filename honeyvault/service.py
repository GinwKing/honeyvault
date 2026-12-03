"""业务层：把加密核心、本地文件、服务端串成一个可用的口令库。

会话状态（self.mpw / self.pin / self._creds）只存在于内存，lock() 会清空。
任何情况下都不会把主密码或 PIN 写进磁盘或发给服务端。
"""
from __future__ import annotations

import hashlib
import random
import socket
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .api_client import ApiClient, ApiError
from .config import DEFAULT_SERVER, LOCAL_DIR, MODEL_DIR, Params, ensure_dirs
from .corpus import get_models
from .crypto import CryptoProvider, make_provider
from .dte import MarkovModel
from .kdf import derive_auth
from .vault import Credential, VaultFile, build_vault, search_creds, unlock_vault, update_vault


def auth_salt_for(login_id: str) -> bytes:
    """登录标识的盐值只取决于账号名，保证多设备派生出一致的登录标识。"""
    return hashlib.sha256(("hv-login:" + login_id.strip().lower()).encode()).digest()[:16]


class VaultService:
    def __init__(
        self,
        login_id: str,
        server_url: str = DEFAULT_SERVER,
        params: Optional[Params] = None,
        data_dir: Path | str = LOCAL_DIR,
        provider_kind: str = "honey",
    ):
        ensure_dirs()
        self.login_id = login_id.strip()
        self.params = params or Params()
        self.data_dir = Path(data_dir)
        self.provider_kind = provider_kind
        self.server_url = server_url
        self.api = ApiClient(server_url)

        self._models: Optional[Dict[str, MarkovModel]] = None
        self._provider: Optional[CryptoProvider] = None

        self.mpw: Optional[str] = None
        self.pin: Optional[str] = None
        self.vault: Optional[VaultFile] = None
        self.creds: List[Credential] = []
        self.last_sync_message: str = ""
        # 上一次同步的结论。界面靠它上色，而不是靠"刚才点了按钮"猜。
        # None 表示本次会话还没和服务端打过交道。
        self.last_sync_ok: Optional[bool] = None
        self.last_sync_tone: str = "info"       # success / error / info

    # ------------------------------------------------------------ 基础

    @property
    def models(self) -> Dict[str, MarkovModel]:
        if self._models is None:
            self._models = get_models(self.params, MODEL_DIR)
        return self._models

    @property
    def provider(self) -> CryptoProvider:
        if self._provider is None:
            self._provider = make_provider(self.provider_kind, self.params, self.models)
        return self._provider

    @property
    def model_fp(self) -> str:
        return ",".join(f"{k}:{self.models[k].fingerprint()}" for k in sorted(self.models))

    @property
    def vault_path(self) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in self.login_id)
        return self.data_dir / f"vault_{safe}.hv"

    def auth(self, mpw: str, pin: str) -> str:
        return derive_auth(mpw, pin, auth_salt_for(self.login_id), self.params)

    def exists_local(self) -> bool:
        return self.vault_path.exists()

    def online(self, timeout: float = 1.5) -> bool:
        """服务端是否可达。用短超时的独立客户端：

        同步接口的 15 秒超时是给 PUT 大密文用的；拿它去探活，一旦对方 IP
        只丢包不回 RST，界面每刷新一次状态就冻 15 秒。
        """
        try:
            ApiClient(self.server_url, timeout=timeout).health()
            return True
        except ApiError:
            return False

    # ------------------------------------------------------------ 账号

    def register(self, mpw: str, pin: str) -> str:
        data = self.api.register(self.login_id, self.auth(mpw, pin), self.model_fp)
        self._register_device()
        return data.get("token", "")

    def login(self, mpw: str, pin: str) -> int:
        data = self.api.login(self.login_id, self.auth(mpw, pin))
        self._register_device()
        return int(data.get("version") or 0)

    def _register_device(self) -> None:
        try:
            self.api.register_device(socket.gethostname(), 1)
        except ApiError:
            pass

    # ------------------------------------------------------------ 口令库

    def create(self, mpw: str, pin: str, creds: Sequence[Credential], push: bool = True) -> VaultFile:
        vault = build_vault(creds, mpw, pin, self.provider, self.models, self.params)
        vault.save(self.vault_path)
        self.mpw, self.pin = mpw, pin
        self.vault = vault
        self.creds = list(creds)
        if push:
            self.push()
        return vault

    def load_local(self) -> bool:
        if not self.exists_local():
            return False
        self.vault = VaultFile.load(self.vault_path)
        return True

    def unlock(self, mpw: str, pin: str) -> List[Credential]:
        if self.vault is None and not self.load_local():
            raise FileNotFoundError("本地没有找到口令库文件")
        assert self.vault is not None
        self.mpw, self.pin = mpw, pin
        self.creds = unlock_vault(self.vault, mpw, pin, self.provider)
        return self.creds

    def commit(self, creds: Sequence[Credential], push: bool = True) -> VaultFile:
        """把新的明文列表重新加密成新版本。"""
        assert self.vault is not None and self.mpw is not None and self.pin is not None
        vault = update_vault(self.vault, creds, self.mpw, self.pin, self.provider, self.models)
        vault.save(self.vault_path)
        self.vault = vault
        self.creds = list(creds)
        if push:
            self.push()
        return vault

    def add(self, cred: Credential, push: bool = True) -> VaultFile:
        return self.commit(list(self.creds) + [cred], push)

    def update(self, index: int, cred: Credential, push: bool = True) -> VaultFile:
        creds = list(self.creds)
        creds[index] = cred
        return self.commit(creds, push)

    def delete(self, index: int, push: bool = True) -> VaultFile:
        creds = list(self.creds)
        if len(creds) <= 1:
            raise ValueError("口令库至少要保留一条凭证")
        creds.pop(index)
        return self.commit(creds, push)

    def search(self, query: str) -> List[Credential]:
        return search_creds(self.creds, query)

    # ------------------------------------------------------------ 同步

    def _sync(self, message: str, *, ok: bool, tone: str) -> str:
        """记录一次同步结论，返回给调用方直接当提示文案。

        三个出口（离线 / 失败 / 成功）都必须经这里：界面拿的是
        `last_sync_ok` 与 `last_sync_tone`，漏写一个出口就会把上一次的结果
        当成这一次的，那正是"状态残留"的来源。
        """
        self.last_sync_message = message
        self.last_sync_ok = ok
        self.last_sync_tone = tone
        return message

    def push(self) -> str:
        if self.vault is None:
            raise RuntimeError("尚未解锁")
        if not self.online():
            return self._sync("服务端离线，已仅保存到本地", ok=False, tone="error")
        try:
            self.api.put_vault(self.vault.version, self.vault.to_json(), self.model_fp)
        except ApiError as exc:
            if exc.status == 409:
                return self._sync("服务端版本更新，请先拉取", ok=False, tone="error")
            if exc.status in (401, 403):
                return self._sync("登录已失效，请重新登录", ok=False, tone="error")
            return self._sync(f"上传失败：{exc}", ok=False, tone="error")
        return self._sync(f"已上传 v{self.vault.version}", ok=True, tone="success")

    def pull(self) -> str:
        """从服务端拉取最新版本并覆盖本地。

        先解密再落盘：解不开就不写文件、不动内存里的 vault，
        否则会出现"文件已是新版本、界面还是旧数据"的半截状态。
        """
        if not self.online():
            return self._sync("服务端离线，无法拉取", ok=False, tone="error")
        try:
            data = self.api.get_vault()
        except ApiError as exc:
            return self._sync(f"拉取失败：{exc}", ok=False, tone="error")
        blob = data.get("blob") or ""
        if not blob:
            return self._sync("服务端还没有备份", ok=True, tone="info")
        try:
            vault = VaultFile.from_json(blob)
        except Exception as exc:
            return self._sync(f"密文无法解析：{exc}", ok=False, tone="error")
        local_version = self.vault.version if self.vault else 0
        if vault.version <= local_version:
            return self._sync(f"本地已是最新（v{local_version}）", ok=True, tone="info")
        creds: Optional[List[Credential]] = None
        if self.mpw and self.pin:
            try:
                creds = unlock_vault(vault, self.mpw, self.pin, self.provider)
            except Exception as exc:
                return self._sync(
                    f"v{vault.version} 无法用当前主密码与 PIN 解开：{exc}",
                    ok=False, tone="error",
                )
        vault.save(self.vault_path)
        self.vault = vault
        if creds is not None:
            self.creds = creds
        return self._sync(f"已拉取 v{vault.version}", ok=True, tone="success")

    def lock(self) -> None:
        self.mpw = None
        self.pin = None
        self.creds = []
        # 保留 vault 对象（它只含密文）

    # ------------------------------------------------------------ 统计

    def stats(self) -> dict:
        if self.vault is None:
            return {}
        return {
            "version": self.vault.version,
            "count": self.vault.count,
            "copies": self.vault.params.T,
            "interval": self.vault.params.shuffle_interval,
            "size_mb": round(self.vault.size_bytes() / 1048576, 2),
            "provider": self.vault.provider,
            "model_fp": self.vault.model_fp,
        }


# ---------------------------------------------------------------- 演示数据

BANKS = ["工商银行", "建设银行", "农业银行", "中国银行", "招商银行",
         "交通银行", "邮储银行", "支付宝", "微信支付", "云闪付"]
NOTES = ["工资卡", "日常消费", "理财专用", "信用卡还款", "备用金", "境外支付"]


def demo_credentials(n: int = 24, seed: int = 7) -> List[Credential]:
    """生成一份演示用凭证（口令形态与真实金融场景一致）。"""
    rnd = random.Random(seed)
    out: List[Credential] = []
    for i in range(n):
        bank = BANKS[i % len(BANKS)]
        if i % 4 == 3:
            pw = f"{rnd.choice(['zhang', 'wang', 'liu', 'chen'])}{rnd.randint(1980, 2005)}"
            fmt = "alnum"
        else:
            pw = "%06d" % rnd.choice([rnd.randint(0, 999999), rnd.randint(1, 12) * 10101, 123456])
            fmt = "pin6"
        out.append(
            Credential(
                bank=bank,
                account="**** %04d" % rnd.randint(0, 9999),
                username=rnd.choice(["alice", "alice_w", "zhangwei", "user01"]),
                password=pw,
                note=rnd.choice(NOTES),
                fmt=fmt,
            )
        )
    return out
