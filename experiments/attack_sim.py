"""离线猜测-筛选实验：模拟撞库攻击者，量化本方案的防御效果。

两个实验，回答两个不同的问题：

实验一（抗撞库）
    攻击者拿到密文文件 + 一条泄露的明文凭证，用字典逐个猜主密码，
    检查"解出来的仓库里是否出现这条泄露凭证"。命中的猜测必须拿到线上去试，
    所以"存活候选数"就等于攻击者必须付出的在线验证次数。
    对照组：T=1 且普通加密（= 市面上的传统口令库）。

实验二（诱饵可辨识性）
    蜜罐加密的真正价值不在抗撞库，而在于"用错主密码解出来的东西看起来是真的"。
    这里统计 K 次错误猜测的解密结果中，格式合法的口令占比。

运行： python experiments/attack_sim.py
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
from honeyvault.corpus import get_models, load_corpus, split_corpus  # noqa: E402
from honeyvault.crypto import make_provider  # noqa: E402
from honeyvault.vault import Credential, _unb64, build_vault, slot_of  # noqa: E402

N_CREDS = 24
TRUE_MPW = "zhaowei1988"      # 假设用户用了这种"很弱但很常见"的主密码
TRUE_PIN = "246810"
DICT_SIZE = 3000
OUT = ROOT / "experiments" / "results"


def build_dictionary(size: int) -> list[str]:
    """构造攻击者字典：按出现频率从高到低排列的候选主密码。"""
    corpus = load_corpus()
    buckets = split_corpus(corpus)
    pool = list(buckets["alnum"].items()) + list(buckets["pin6"].items())
    pool.sort(key=lambda kv: -kv[1])
    seen, out = set(), []
    for w, _ in pool:
        if len(w) < 6 or w in seen:
            continue
        seen.add(w)
        out.append(w)
        if len(out) >= size:
            break
    if TRUE_MPW not in seen:
        out.insert(int(size * 0.6), TRUE_MPW)
    return out


def make_creds(n: int) -> list[Credential]:
    rnd = random.Random(11)
    out = []
    for i in range(n):
        if i % 4 == 3:
            pw = f"{rnd.choice(['zhang', 'wang', 'liu', 'chen'])}{rnd.randint(1980, 2005)}"
        else:
            pw = "%06d" % rnd.choice([rnd.randint(0, 999999), rnd.randint(1, 12) * 10101])
        out.append(Credential(f"机构{i:02d}", "**** %04d" % rnd.randint(0, 9999), "u", pw))
    return out


def attack(vault, provider, leaked_pw: str, dictionary: list[str]) -> dict:
    survivors, true_rank = 0, None
    for pi in dictionary:
        row = vault.cells[slot_of(pi, vault.params.T)]
        hit = False
        for j, cell in enumerate(row):
            fmt = vault.meta[j].get("fmt") or "pin6"
            pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), pi, vault.salt, j, fmt)
            if pw == leaked_pw:
                hit = True
                break
        if hit:
            survivors += 1
            if pi == TRUE_MPW and true_rank is None:
                true_rank = survivors
    return {"survivors": survivors, "true_rank": true_rank}


def distinguishability(vault, provider, guesses: int = 300) -> dict:
    """错误猜测解出的口令里，有多少条是"格式合法"的。"""
    rnd = random.Random(5)
    corpus = list(load_corpus())
    total = valid = 0
    for _ in range(guesses):
        pi = rnd.choice(corpus)
        if pi == TRUE_MPW:
            continue
        row = vault.cells[slot_of(pi, vault.params.T)]
        for j, cell in enumerate(row):
            fmt = vault.meta[j].get("fmt") or "pin6"
            pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), pi, vault.salt, j, fmt)
            total += 1
            if fmt == "pin6":
                valid += int(len(pw) == 6 and pw.isdigit())
            else:
                valid += int(len(pw) >= 6 and pw.isalnum())
    return {"samples": total, "valid": valid, "valid_ratio": round(valid / max(total, 1), 4)}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    models = get_models(Params(), MODEL_DIR)
    creds = make_creds(N_CREDS)
    dictionary = build_dictionary(DICT_SIZE)
    leaked_pw = creds[3].password

    print(f"字典 {len(dictionary)} 条；真实主密码排在第 {dictionary.index(TRUE_MPW)+1} 位")
    print(f"凭证 {len(creds)} 条；泄露的是 {creds[3].bank} 的 {leaked_pw!r}\n")

    cases = [
        ("传统口令库 plain T=1", "plain", 1),
        ("仅蜜罐加密 honey T=1", "honey", 1),
        ("蜜罐+膨胀 honey T=20", "honey", 20),
        ("蜜罐+膨胀 honey T=60", "honey", 60),
    ]

    rows = []
    print("实验一 · 抗撞库（存活候选 = 攻击者必须做的在线验证次数）")
    print("-" * 98)
    for name, kind, T in cases:
        params = Params(T=T)
        provider = make_provider(kind, params, models)
        t0 = time.time()
        vault = build_vault(creds, TRUE_MPW, TRUE_PIN, provider, models, params)
        build_s = time.time() - t0

        t0 = time.time()
        res = attack(vault, provider, leaked_pw, dictionary)
        sim_s = time.time() - t0

        r = {
            "case": name, "provider": kind, "T": T, "N": len(creds),
            "dict": len(dictionary),
            "survivors": res["survivors"],
            "true_rank": res["true_rank"],
            "avg_verify": round(res["survivors"] / 2, 1),
            "lockouts": (res["survivors"] * 2 + 1) // 3,
            "size_mb": round(vault.size_bytes() / 1048576, 3),
            "build_s": round(build_s, 2),
            "sim_s": round(sim_s, 1),
        }
        rows.append(r)
        print(
            f"{name:<24} 存活 {r['survivors']:>3} 个 | 真密码排第 {str(r['true_rank']):>3} | "
            f"平均在线验证 {r['avg_verify']:>5} 次 | 锁卡 {r['lockouts']:>3} 次 | "
            f"{r['size_mb']:>5}MB | 建库 {r['build_s']}s"
        )

    print("\n实验二 · 诱饵可辨识性（错误主密码解出的口令里，格式合法的比例）")
    print("-" * 98)
    for i, (name, kind, T) in enumerate(cases):
        params = Params(T=T)
        provider = make_provider(kind, params, models)
        vault = build_vault(creds, TRUE_MPW, TRUE_PIN, provider, models, params)
        d = distinguishability(vault, provider)
        rows[i]["valid_ratio"] = d["valid_ratio"]
        print(
            f"{name:<24} 合法格式 {d['valid']:>6} / {d['samples']:<6} "
            f"= {d['valid_ratio']*100:>6.2f}%"
        )

    (OUT / "attack_sim.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n结果已写入 {OUT / 'attack_sim.json'}")


if __name__ == "__main__":
    main()
