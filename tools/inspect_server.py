"""服务端巡检工具：不进 GUI，直接把服务端"打开看"。

两种用法：

    1) 只看本地库（不需要服务端在线）
       python tools/inspect_server.py

    2) 走 HTTP 看审计与版本链（需要服务端在线，且知道账号的主密码+PIN）
       python tools/inspect_server.py --login demo@honeyvault.local --mpw Master#2026 --pin 246810

只读：不写数据库、不改版本、不上传任何东西。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from honeyvault import runtime  # noqa: E402
from honeyvault.api_client import ApiClient, ApiError  # noqa: E402
from honeyvault.config import Params  # noqa: E402
from honeyvault.kdf import derive_auth  # noqa: E402
from honeyvault.service import auth_salt_for  # noqa: E402

LINE = "─" * 68


def head(text: str) -> None:
    print(f"\n{LINE}\n{text}\n{LINE}")


def default_state() -> Path:
    """默认看哪个数据目录？

    桌面 exe 的数据在 %APPDATA%\\HoneyVault；源码运行时在 项目/data。
    两个都可能存在，优先看"真的有库"的那个，避免对着一个空数据库讲半天。
    """
    env = os.environ.get("HV_STATE")
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if appdata:
        p = Path(appdata) / "HoneyVault"
        if (p / "server.db").exists():
            return p
    return runtime.STATE_ROOT


def show_db(path: Path) -> None:
    head(f"服务端数据库  {path}")
    if not path.exists():
        print("  还不存在——服务端从没启动过，或数据目录被清过。")
        return
    print(f"  文件大小 {path.stat().st_size:,} 字节")

    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )]
        for t in tables:
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            print(f"  · {t:<10} {n} 行")

        head("users —— 账号（注意：没有主密码，只有加盐哈希）")
        for r in conn.execute(
            "SELECT id, login_id, substr(auth_hash,1,16) h, fail_count, "
            "CAST(locked_until AS INT) lu, created_at FROM users ORDER BY id"
        ):
            state = "已锁定" if r["lu"] > 0 else "正常"
            print(f"  #{r['id']}  {r['login_id']:<26} hash={r['h']}…  "
                  f"失败={r['fail_count']}  {state}  {r['created_at']}")

        head("vaults —— 密文版本链（旧版本不删，可回滚）")
        for r in conn.execute(
            "SELECT user_id, version, length(blob) size, updated_at FROM vaults "
            "ORDER BY user_id, version"
        ):
            print(f"  user#{r['user_id']}  v{r['version']:<3} {r['size']:>7,} 字节   {r['updated_at']}")

        head("audit —— 审计日志（最近 12 条）")
        for r in conn.execute(
            "SELECT action, login_id, detail, ok, ts FROM audit ORDER BY id DESC LIMIT 12"
        ):
            flag = "ok " if r["ok"] else "FAIL"
            who = r["login_id"] or "-"
            print(f"  {r['ts']}  {flag}  {r['action']:<11} {who:<24} {r['detail']}")

        head("devices —— 已登记设备")
        for r in conn.execute("SELECT user_id, name, last_seen FROM devices ORDER BY user_id"):
            print(f"  user#{r['user_id']}  {r['name']:<24} {r['last_seen']}")


def show_http(base: str, login: str, mpw: str, pin: str) -> None:
    api = ApiClient(base)
    head(f"HTTP 巡检  {base}")
    try:
        h = api.health()
        print(f"  /api/health  -> {h}")
    except ApiError as exc:
        print(f"  服务端不可达：{exc}")
        return

    auth = derive_auth(mpw, pin, auth_salt_for(login), Params())
    try:
        data = api.login(login, auth)
    except ApiError as exc:
        code = exc.status
        hint = "（连错 5 次会锁 5 分钟）" if code == 423 else ""
        print(f"  /api/login   -> {code} {exc}{hint}")
        return
    print(f"  /api/login   -> 200，服务端当前最新版本 v{data.get('version')}")
    print(f"  token        {api.token[:28]}…（12 小时有效）")

    head("GET /api/vault/versions —— 版本链")
    for v in api.versions()["versions"]:
        print(f"  v{v['version']:<3} {v['size']:>7,} 字节   {v['updated_at']}")

    head("GET /api/audit —— 审计（最近 12 条，含登录失败）")
    for a in api.audit(12)["audit"]:
        flag = "ok " if a["ok"] else "FAIL"
        print(f"  {a['ts']}  {flag}  {a['action']:<11} {a['detail']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=os.environ.get(
        "HV_SERVER", f"http://127.0.0.1:{os.environ.get('HV_PORT', '8765')}"))
    ap.add_argument("--login", help="走 HTTP 时必填：账号名")
    ap.add_argument("--mpw", help="主密码")
    ap.add_argument("--pin", help="6 位交易 PIN")
    args = ap.parse_args()

    print("HoneyVault 服务端巡检（只读，不会改动任何数据）")
    state = default_state()
    print(f"  数据目录 {state}")
    show_db(state / "server.db")

    if args.login:
        if not (args.mpw and args.pin):
            print("\n带上 --mpw 和 --pin 才能走 HTTP 登录。")
            return 2
        show_http(args.server, args.login, args.mpw, args.pin)
    else:
        print("\n想走 HTTP 看审计与版本链，加上：")
        print("  --login <账号> --mpw <主密码> --pin <PIN>")

    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
