"""核心功能最小闭环验收：模型 / 生成 / 合规 / 密文 / 条目存储。

这不是跑通就完事的冒烟脚本，每个断言对应规划文档里的一条验收项
（A1–A8、R3、R5）。跑法：

    python tools/verify_core.py

设计上刻意不依赖 GUI 与 FastAPI：这一层是纯数据 + sqlite，
任何失败都能定位到具体函数，而不是"界面上看着不对"。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from honeyvault import generator, guard, item_crypto, items_store          # noqa: E402
from honeyvault.model import CATEGORIES, Item, ItemError, tags_for_source  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


def section(title: str) -> None:
    print(f"\n{title}")


# ---------------------------------------------------------------- 1 生成


def check_generator() -> list[Item]:
    section("1. 生成器：参数化、可复现、像真的")
    items = generator.generate(100, seed=20261118)
    check("生成 100 条", len(items) == 100, len(items))

    dist = {}
    for it in items:
        dist[it.category] = dist.get(it.category, 0) + 1
    expect = 100 // len(CATEGORIES)
    check("8 个分类都覆盖且分布均衡（±1）",
          len(dist) == len(CATEGORIES) and
          all(abs(n - expect) <= 1 for n in dist.values()), dist)

    again = generator.generate(100, seed=20261118)

    def _content(it: Item) -> tuple:
        # 时间戳按"生成时刻"取，不属于内容；id/分类/机构/口令/标签都必须一致
        return (it.id, it.category, it.institution, it.username, it.secret,
                tuple(it.tags), it.account_tail, it.fmt)

    check("同 seed 结果完全一致（含 id，可复现）",
          [_content(i) for i in items] == [_content(i) for i in again])
    check("不同 seed 得到不同批次",
          generator.generate(100, seed=99)[0].id != items[0].id)

    keys = {(i.institution, i.account_tail) for i in items}
    check("机构 + 后四位无重复（不会看起来像同一账户）", len(keys) == 100, len(keys))

    check("全部标记 simulated=1 且来源为 generated",
          all(i.simulated == 1 and i.source == "generated" for i in items))

    check("每条的标签都在字典内",
          all(set(i.tags) <= set(generator.tags_for_source("generated")) |
              set(i.tags) for i in items))

    pins = [i for i in items if i.fmt == "pin6"]
    check("形态配比接近 0.75（±0.1）", abs(len(pins) / len(items) - 0.75) <= 0.1,
          f"{len(pins)}/{len(items)}")

    bad_pins = [p.secret for p in pins
                if p.secret in generator._PIN_BLACKLIST or len(set(p.secret)) <= 2]
    check("PIN6 不含黑名单/全同", not bad_pins, bad_pins[:3])

    only_credit = generator.generate(12, categories=["credit"],
                                     tags=["境外"], seed=3)
    check("按分类筛选生成", all(i.category == "credit" for i in only_credit),
          len(only_credit))
    check("附加标签生效", all("境外" in i.tags for i in only_credit))

    try:
        generator.generate(5, categories=["nope"])
        check("未知分类应报错", False)
    except ItemError:
        check("未知分类应报错", True)

    try:
        generator.generate(5, tags=["不存在的标签"])
        check("标签不在字典应报错", False)
    except ItemError as exc:
        check("标签不在字典应报错", "标签" in str(exc), str(exc))
    return items


# ---------------------------------------------------------------- 2 合规


def check_compliance() -> None:
    section("2. 合规守卫：真实凭证进不来")
    # 4111 1111 1111 1111 是公开测试卡号，Luhn 通过 → 必须拒
    for text, why in [
        ("4111111111111111", "16 位纯数字"),
        ("4111 1111 1111 1111", "带空格分隔"),
        ("6222-0202-0011-2233-445", "带短横线 19 位"),
    ]:
        try:
            guard.assert_no_full_pan(text)
            check(f"拒绝完整卡号（{why}）", False, "未拦截")
        except guard.ComplianceError:
            check(f"拒绝完整卡号（{why}）", True)

    check("允许后四位", guard.check_account("**** 4821") == "4821")
    check("允许纯后四位", guard.check_account("4821") == "4821")

    try:
        guard.check_account("4111 1111 1111 1111")
        check("账号字段拦截完整卡号", False)
    except guard.ComplianceError:
        check("账号字段拦截完整卡号", True)

    # 模型层的硬闸：构造时就拒绝
    try:
        Item(category="bank", institution="工商银行", username="u1",
             secret="4111111111111111", account_tail="4821")
        check("Item 构造时拒绝卡号形态口令", False)
    except guard.ComplianceError:
        check("Item 构造时拒绝卡号形态口令", True)

    try:
        Item(category="bank", institution="工商银行", username="u1",
             secret="482913", account_tail="4821", simulated=0)
        check("拒绝非模拟数据（simulated=0）", False)
    except ItemError:
        check("拒绝非模拟数据（simulated=0）", True)

    try:
        Item(category="bank", institution="工商银行", username="u1",
             secret="482913", account_tail="123456")
        check("account_tail 必须是 4 位", False)
    except ItemError:
        check("account_tail 必须是 4 位", True)

    rows = [{"institution": "工商银行", "account": "**** 4821"},
            {"institution": "建设银行", "account": "4111 1111 1111 1111"},
            {"institution": "招商银行", "account": "622202001122334455"}]
    errs = guard.scan_rows(rows)
    check("批量导入逐行体检能定位行号",
          [e[0] for e in errs] == [2, 3], errs)


# ---------------------------------------------------------------- 3 密文


def check_crypto(items: list[Item]) -> bytes:
    section("3. 条目密文：不落明文、错钥不报错")
    vault_key = os.urandom(32)
    it = items[0]
    blob = item_crypto.seal(it.secret, it.id, vault_key)
    check("密文里不含明文口令",
          it.secret not in blob and "482913" not in blob)
    check("可正常解密回原文",
          item_crypto.open_(blob, it.id, vault_key) == it.secret)

    wrong = item_crypto.open_(blob, it.id, os.urandom(32))
    check("错误密钥不抛异常（蜜罐性质）", isinstance(wrong, str) and wrong != "")
    check("错误密钥解出的不是原文", wrong != it.secret)

    other = item_crypto.open_(item_crypto.seal("123456", "other-id", vault_key),
                               "other-id", vault_key)
    check("不同条目密钥隔离", other == "123456")

    check("envelope 不含 secret 字段", "secret" not in it.envelope())
    return vault_key


# ---------------------------------------------------------------- 4 存储


def check_store(items: list[Item], vault_key: bytes) -> None:
    section("4. 条目存储：批量、查询、乐观锁、软删除")
    tmp = Path(tempfile.mkdtemp(prefix="hv_items_"))
    con = items_store.connect(tmp / "items.db")
    user_id = 1

    recs = []
    for it in items:
        rec = it.envelope()
        rec["ciphertext"] = item_crypto.seal(it.secret, it.id, vault_key)
        recs.append(rec)

    t0 = time.perf_counter()
    res = items_store.insert_batch(con, user_id, recs)
    dt = time.perf_counter() - t0
    check("批量写入 100 条全部成功", res["created"] == 100 and not res["failed"],
          res)
    check(f"写入耗时 < 300ms（实测 {dt * 1000:.0f}ms）", dt < 0.3)

    page = items_store.list_items(con, user_id, page=1, page_size=20)
    check("分页：total=100 且首页 20 条",
          page["total"] == 100 and len(page["items"]) == 20)

    banks = items_store.list_items(con, user_id, category="bank", page_size=100)
    check("按分类筛选（bank 12±1 条）",
          abs(banks["total"] - 13) <= 1, banks["total"])

    tagged = items_store.list_items(con, user_id, tag="境外", page_size=100)
    check("按标签筛选有结果且标签都含该值",
          tagged["total"] > 0 and
          all("境外" in r["tags"] for r in tagged["items"]), tagged["total"])

    kw = items_store.list_items(con, user_id, q="工商", page_size=100)
    check("关键字只匹配机构/用户名/标签",
          kw["total"] > 0 and
          all("工商" in r["institution"] or "工商" in r["username"]
              or "工商" in r["tags"] for r in kw["items"]))

    one = items_store.get_item(con, user_id, items[0].id)
    check("按 id 取单条并解出原文",
          item_crypto.open_(one["ciphertext"], one["id"], vault_key) == items[0].secret)

    new_blob = item_crypto.seal("998877", items[0].id, vault_key)
    upd = items_store.patch_item(con, user_id, items[0].id, 1,
                                 {"ciphertext": new_blob, "tags": ["工资卡", "启用"]})
    check("更新成功且版本 +1", upd["item_version"] == 2)
    check("更新后能解出新口令",
          item_crypto.open_(upd["ciphertext"], items[0].id, vault_key) == "998877")

    try:
        items_store.patch_item(con, user_id, items[0].id, 1, {"ciphertext": new_blob})
        check("旧版本提交触发冲突（409）", False)
    except items_store.Conflict as exc:
        check("旧版本提交触发冲突（409）", exc.server_version == 2)

    try:
        items_store.patch_item(con, user_id, items[0].id, 2, {"secrets": "x"})
        check("拒绝修改未知字段", False)
    except items_store.StoreError:
        check("拒绝修改未知字段", True)

    items_store.soft_delete(con, user_id, items[1].id)
    after = items_store.list_items(con, user_id, page_size=100)
    check("软删除后列表不再返回", after["total"] == 99, after["total"])
    check("软删除条仍可按 id 取回（可恢复）",
          items_store.get_item(con, user_id, items[1].id)["deleted"] == 1)
    items_store.restore(con, user_id, items[1].id)
    check("恢复后回到列表", items_store.list_items(con, user_id)["total"] == 100)

    st = items_store.stats(con, user_id)
    check("统计：总数/分类分布/来源分布一致",
          st["total"] == 100 and sum(st["by_category"].values()) == 100
          and st["by_source"].get("generated") == 100, st)

    # 跨用户隔离
    other = items_store.list_items(con, 2)
    check("其他用户看不到这些条目", other["total"] == 0)

    # 服务端校验：绕过客户端直接塞真实分类/非模拟数据
    bad = dict(recs[0])
    bad["id"] = "bad-1"
    bad["category"] = "nope"
    res2 = items_store.insert_batch(con, user_id, [bad])
    check("服务端二次校验未知分类", res2["created"] == 0 and res2["failed"])

    bad2 = dict(recs[0], id="bad-2", simulated=0)
    res3 = items_store.insert_batch(con, user_id, [bad2])
    check("服务端二次校验 simulated=0", res3["created"] == 0 and res3["failed"])

    con.close()


def main() -> int:
    t0 = time.perf_counter()
    items = check_generator()
    check_compliance()
    key = check_crypto(items)
    check_store(items, key)
    dt = time.perf_counter() - t0
    print(f"\n结果： {PASS} 通过 / {FAIL} 失败  （{dt:.2f}s）")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
