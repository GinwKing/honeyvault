"""性能基准：不同安全参数下的建库 / 解锁 / 存储开销。

运行： python experiments/bench.py
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from honeyvault.config import MODEL_DIR, Params  # noqa: E402
from honeyvault.corpus import get_models  # noqa: E402
from honeyvault.crypto import make_provider  # noqa: E402
from honeyvault.vault import Credential, build_vault, unlock_vault, update_vault  # noqa: E402

OUT = ROOT / "experiments" / "results"


def creds(n: int, seed: int = 21) -> list[Credential]:
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        if i % 5 == 4:
            pw = f"{rnd.choice(['zhang', 'wang', 'chen'])}{rnd.randint(1980, 2005)}"
        else:
            pw = "%06d" % rnd.randint(0, 999999)
        out.append(Credential(f"机构{i:02d}", "**** %04d" % rnd.randint(0, 9999), "u", pw))
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    models = get_models(Params(), MODEL_DIR)
    rows = []
    print(f"{'N':>4} {'T':>5} {'建库s':>7} {'解锁s':>7} {'单条更新s':>9} {'体积MB':>8} {'单元格数':>9}")
    print("-" * 60)
    for n in (24, 100):
        for T in (20, 60, 200):
            params = Params(T=T)
            provider = make_provider("honey", params, models)
            data = creds(n)
            t0 = time.time()
            vault = build_vault(data, "Master#2026", "246810", provider, models, params)
            build_s = time.time() - t0

            t0 = time.time()
            back = unlock_vault(vault, "Master#2026", "246810", provider)
            unlock_s = time.time() - t0
            assert [c.password for c in back] == [c.password for c in data]

            one = list(back)
            one[0] = Credential(one[0].bank, one[0].account, one[0].username, "654321")
            t0 = time.time()
            update_vault(vault, one, "Master#2026", "246810", provider, models)
            update_s = time.time() - t0

            row = {
                "N": n, "T": T,
                "build_s": round(build_s, 2),
                "unlock_s": round(unlock_s, 3),
                "update_s": round(update_s, 2),
                "size_mb": round(vault.size_bytes() / 1048576, 2),
                "cells": T * n,
            }
            rows.append(row)
            print(
                f"{n:>4} {T:>5} {row['build_s']:>7} {row['unlock_s']:>7} "
                f"{row['update_s']:>9} {row['size_mb']:>8} {row['cells']:>9}"
            )

    (OUT / "bench.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写入 {OUT / 'bench.json'}")


if __name__ == "__main__":
    main()
