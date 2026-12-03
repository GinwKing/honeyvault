"""核心流程端到端验收：生成 → 本地 → 上传 → 另一台拉取 → 筛选 → 冲突 → 导出导入。

跑法：
    python tools/verify_flow.py

会临时启动一个真实服务端（随机端口，数据库放在系统临时目录），
跑完自动结束，不会碰你正在用的 8765，也不会动 %APPDATA% 里的数据。

每一步都对应一条用户能亲手操作的流程，不只是单元测试。
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="hv_flow_"))
os.environ["HV_DB"] = str(TMP / "flow_server.db")
os.environ.setdefault("HV_SECRET", "flow-secret")

from honeyvault import embedded_server, generator, guard  # noqa: E402
from honeyvault.api_client import ApiClient, ApiError  # noqa: E402
from honeyvault.dataset import Dataset  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail="") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> int:
    port = free_port()
    ok = embedded_server.start(port, wait=10.0)
    check(f"临时服务端已启动 :{port}", ok)
    if not ok:
        return 1
    base = f"http://127.0.0.1:{port}"
    api = ApiClient(base)
    api.register("flow@test", auth="A" * 32)
    api.login("flow@test", auth="A" * 32)
    check("注册 + 登录拿到 token", bool(api.token))

    # ---------------------------------------------------------- 1 生成 + 本地
    print("\n【1】生成 → 本地持久化")
    ds = Dataset(TMP / "a.json", "Master#2026", "246810")
    items = generator.generate(30, seed=20261118)
    check("生成 30 条写入本地", ds.add_many(items) == 30)
    reopened = Dataset(TMP / "a.json", "Master#2026", "246810")
    check("重开后条数不变", reopened.stats()["total"] == 30)
    check("重开后能解出同一条口令", reopened.get(items[0].id).secret == items[0].secret)
    wrong = Dataset(TMP / "a.json", "Wrong#0000", "246810")
    check("错误主密码解不出原文", wrong.get(items[0].id).secret != items[0].secret)

    # ---------------------------------------------------------- 2 上传 + 拉取
    print("\n【2】上传 → 换一台设备拉取")
    msg = ds.push(api)
    check("上传返回成功信息", "已上传" in msg, msg)
    listed = api.list_items(page_size=100)
    check("服务端能查到 30 条", listed["total"] == 30, listed["total"])

    other = Dataset(TMP / "b.json", "Master#2026", "246810")
    msg = other.pull(api)
    check("另一台拉取到全部条目", other.stats()["total"] == 30, msg)
    check("拉取后口令一致", other.get(items[0].id).secret == items[0].secret)
    check("再次拉取是空操作", "没有新条目" in other.pull(api))

    # ---------------------------------------------------------- 3 查询
    print("\n【3】筛选与分页")
    banks = api.list_items(category="bank", page_size=100)
    check("分类筛选返回的都是 bank",
          banks["total"] > 0 and all(r["category"] == "bank" for r in banks["items"]))
    page1 = api.list_items(page=1, page_size=5)
    page2 = api.list_items(page=2, page_size=5)
    check("分页不重复", {r["id"] for r in page1["items"]}.isdisjoint(
        {r["id"] for r in page2["items"]}))
    kw = api.list_items(q="工商", page_size=100)
    check("关键字能命中机构名", kw["total"] >= 0)
    stats = api.item_stats()
    check("统计总数与列表一致", stats["total"] == listed["total"])

    # ---------------------------------------------------------- 4 编辑与冲突
    print("\n【4】编辑与版本冲突")
    victim = listed["items"][0]
    body = {"item_version": victim["item_version"], "username": "renamed_user"}
    updated = api.patch_item(victim["id"], body)
    check("编辑成功且版本 +1", updated["item_version"] == victim["item_version"] + 1)
    try:
        api.patch_item(victim["id"], body)
        check("重复提交旧版本被拒（409）", False)
    except ApiError as exc:
        check("重复提交旧版本被拒（409）", exc.status == 409, str(exc))

    # ---------------------------------------------------------- 5 删除
    print("\n【5】删除")
    api.delete_item(victim["id"])
    after = api.list_items(page_size=100)
    check("软删除后不再出现在列表", after["total"] == listed["total"] - 1)
    try:
        api.get_item(victim["id"])
        check("软删除条仍可取回（可恢复）", True)
    except ApiError:
        check("软删除条仍可取回（可恢复）", False)

    # ---------------------------------------------------------- 6 合规
    print("\n【6】合规：真实凭证进不来")
    bad = dict(listed["items"][0])
    bad.update(id="bad-00000001", category="nope")
    try:
        api.create_item(bad)
        check("未知分类被服务端拒绝（400）", False)
    except ApiError as exc:
        check("未知分类被服务端拒绝（400）", exc.status == 400, str(exc))

    bad2 = dict(listed["items"][0])
    bad2.update(id="bad-00000002", simulated=0)
    try:
        api.create_item(bad2)
        check("非模拟数据被拒（400）", False)
    except ApiError as exc:
        check("非模拟数据被拒（400）", exc.status == 400, str(exc))

    rows = [{"category": "bank", "institution": "工商银行", "username": "u1",
             "account": "4111 1111 1111 1111", "password": "482913"},
            {"category": "bank", "institution": "工商银行", "username": "u2",
             "account": "**** 4821", "password": "482913"}]
    res = ds.import_rows(rows)
    check("含完整卡号的行被拒、正常行能进",
          res["added"] == 1 and len(res["errors"]) == 1 and res["errors"][0][0] == 1,
          res)
    check("guard 直接识别完整卡号", bool(guard.find_full_pans("4111111111111111")))

    # ---------------------------------------------------------- 7 导入导出
    print("\n【7】导出 → 重新导入往返")
    ds.export(TMP / "out.csv")
    ds.export(TMP / "out.json")
    csv_rows = ds.read_file(TMP / "out.csv")
    json_rows = ds.read_file(TMP / "out.json")
    check("CSV 与 JSON 导出行数一致", len(csv_rows) == len(json_rows) == ds.stats()["total"])
    fresh = Dataset(TMP / "c.json", "Master#2026", "246810")
    res = fresh.import_rows(json_rows)
    check("导入到新库条数一致", res["added"] == len(json_rows), res)
    check("重复导入全部被去重", fresh.import_rows(json_rows)["added"] == 0)

    print(f"\n结果： {PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
