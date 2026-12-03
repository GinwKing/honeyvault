"""规模基准：5000 条条目的生成 / 入库 / 查询 / 统计。

对应规划文档 9.2 非功能验收（规模与响应时间）。跑法：

    python tools/bench_items.py            # 默认 5000 条
    python tools/bench_items.py 20000      # 更大规模

入库按 `items_store.BATCH_MAX`（500）分批，与真实导入接口一致——
不绕过批量上限，测的才是线上路径。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from honeyvault import generator, item_crypto, items_store  # noqa: E402


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
    t0 = time.perf_counter()
    items = generator.generate(n, seed=1)
    t_gen = time.perf_counter() - t0

    key = os.urandom(32)
    t0 = time.perf_counter()
    recs = []
    for it in items:
        rec = it.envelope()
        rec["ciphertext"] = item_crypto.seal(it.secret, it.id, key)
        recs.append(rec)
    t_seal = time.perf_counter() - t0

    tmp = Path(tempfile.mkdtemp(prefix="hv_bench_"))
    con = items_store.connect(tmp / "bench.db")
    t0 = time.perf_counter()
    created = failed = 0
    for i in range(0, len(recs), items_store.BATCH_MAX):
        res = items_store.insert_batch(con, 1, recs[i:i + items_store.BATCH_MAX])
        created += res["created"]
        failed += len(res["failed"])
    t_ins = time.perf_counter() - t0

    t0 = time.perf_counter()
    page = items_store.list_items(con, 1, page=1, page_size=20)
    t_page = time.perf_counter() - t0

    t0 = time.perf_counter()
    cat = items_store.list_items(con, 1, category="bank", page_size=100)
    t_cat = time.perf_counter() - t0

    t0 = time.perf_counter()
    tagged = items_store.list_items(con, 1, tag="境外", page_size=100)
    t_tag = time.perf_counter() - t0

    t0 = time.perf_counter()
    st = items_store.stats(con, 1)
    t_st = time.perf_counter() - t0

    size = (tmp / "bench.db").stat().st_size
    print(f"条目数            {n}")
    print(f"生成              {t_gen * 1000:8.0f} ms")
    print(f"逐条加密          {t_seal * 1000:8.0f} ms   ({t_seal / n * 1e6:.0f} µs/条)")
    print(f"分批入库          {t_ins * 1000:8.0f} ms   (成功 {created} / 失败 {failed})")
    print(f"分页首页 20 条     {t_page * 1000:8.1f} ms   (total={page['total']})")
    print(f"分类筛选          {t_cat * 1000:8.1f} ms   (bank={cat['total']})")
    print(f"标签筛选          {t_tag * 1000:8.1f} ms   (境外={tagged['total']})")
    print(f"统计              {t_st * 1000:8.1f} ms   ({len(st['by_category'])} 个分类)")
    print(f"库文件            {size / 1024 / 1024:8.2f} MB")

    ok = (failed == 0 and page["total"] == n and t_page < 0.5 and t_cat < 0.5)
    print(f"\n判定：{'达标' if ok else '未达标'}"
          f"（要求：全部入库、分页/筛选 < 500ms）")
    con.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
