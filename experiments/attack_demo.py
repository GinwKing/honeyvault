"""攻击演示：把"攻击者拿到你的口令库之后会怎么做"完整演一遍。

和 attack_sim.py 的区别：
  attack_sim.py  是给论文用的，跑参数扫描、输出 JSON；
  本脚本        是给演示用的，分四幕、有旁白、每步打印攻击者看到的东西。

四幕：
  第 0 幕  拖库 —— 攻击者手上到底有什么
  第 1 幕  离线字典攻击传统口令库（对照组，看着它被秒破）
  第 2 幕  同样的字典攻击蜜罐口令库（看着它失效）
  第 3 幕  线上撞库 —— 撞上银行的锁卡风控
  第 4 幕  它不防什么（攻击者的剩余手段）

运行：
    python experiments/attack_demo.py            # 完整四幕，约 40 秒
    python experiments/attack_demo.py --quick    # 只跑第 1、2 幕
"""
from __future__ import annotations

import os
import random
import re
import sys
import tempfile
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 第 3 幕要打真实服务端，必须在导入 app 之前指定独立的库文件
_TMP = Path(tempfile.mkdtemp(prefix="hv_attack_"))
os.environ.setdefault("HV_DB", str(_TMP / "demo.db"))

warnings.filterwarnings("ignore")   # 屏蔽 starlette testclient 的弃用提示

from honeyvault.config import MODEL_DIR, Params  # noqa: E402
from honeyvault.corpus import get_models, load_corpus, split_corpus  # noqa: E402
from honeyvault.crypto import make_provider  # noqa: E402
from honeyvault.vault import (  # noqa: E402
    Credential,
    _unb64,
    build_vault,
    slot_of,
)

# 用户人设：姓氏拼音 + 四位好记数字，自己觉得"加了数字就够复杂了"。
# 主密码不硬编码，而是运行时从攻击者字典里按这个形态挑一个排名靠前的 ——
# 这样换语料也不会失效，且能保证它确实"在攻击者字典里"。
TRUE_MPW = ""                # 由 pick_user_mpw() 在 main 里赋值
models_global = {}           # DTE 模型，main 里装载（--from-file 模式也要用）
TRUE_PIN = "246810"
N_CREDS = 24
DICT_SIZE = 4000
BANK_MAX_FAIL = 3            # 银行侧：连续 3 次错误即锁卡
N_PEEK = 4                   # 每一幕展示前几条解密结果
COL_W = 48                   # "解出的内容"列宽（4 条口令 + 间隙）
# 诱饵主密码池的规模取 Params 默认值（2000）。
# 这个值的取向是反直觉的：池越大越不安全。
# 因为"存活候选"= 攻击者字典能打开多少份副本，池一大，他字典覆盖不到
# 的那部分诱饵永远不会被试到，存活数就掉到 1（等于没做防御）。
# 所以池应 ≈ 攻击者字典规模，下面的字典也按 2000 条 PIN 构造，正好覆盖。
DECOY_POOL = Params().decoy_pool_size


# ---------------------------------------------------------------- 输出工具

def hr(title: str = "") -> None:
    print("\n" + "=" * 78)
    if title:
        print(title)
        print("=" * 78)


def scene(no: int, title: str, subtitle: str) -> None:
    print("\n" + "─" * 78)
    print(f"  第 {no} 幕 · {title}")
    print(f"  {subtitle}")
    print("─" * 78)


def pad(s: str, width: int) -> str:
    """按显示宽度补空格（中文算两格），避免表格错行。"""
    w = sum(2 if ord(c) > 0x2E80 else 1 for c in s)
    return s + " " * max(0, width - w + 2)


# ---------------------------------------------------------------- 数据准备

_MPW_SHAPE = re.compile(
    r"^(zhang|wang|li|liu|chen|yang|huang|zhao|wu|zhou|xu|sun|ma|zhu|hu|guo|lin|he)\d{4}$"
)


def pick_user_mpw(dictionary: list[str]) -> str:
    """从字典里挑一个"像真人会设的"主密码（拼音姓 + 四位数字）。

    必须扫全表：新字典是先 PIN 后密码，拼音类全在后面。
    """
    for w in dictionary:
        if _MPW_SHAPE.match(w):
            return w
    return dictionary[0]


def build_dictionary(size: int) -> list[str]:
    """攻击者字典：按频率从高到低，且按口令形态分开取。

    为什么要分开取：6 位 PIN 只有 10^6 空间，攻击者会单独备一份"高频 PIN 表"，
    不会和常见密码混在一起按次数排序（混合会让人拼音密码挤掉 PIN）。
    这里两种形态各取一半，且各自都取到「不少于诱饵池规模」——
    这样攻击者的字典能覆盖诱饵池，是**对攻击者最有利**的假设，
    得到的存活候选数就是本方案的上界，报出去不会被人挑刺。
    """
    buckets = split_corpus(load_corpus())
    n_pin = size // 2

    def top(profile, k):
        items = sorted(buckets[profile].items(), key=lambda kv: -kv[1])
        return [w for w, _ in items if len(w) >= 6][:k]

    return top("pin6", n_pin) + top("alnum", size - n_pin)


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


def decrypt_row(vault, provider, secret: str, limit: int = N_PEEK) -> list[tuple[str, str]]:
    """用猜测 secret 解出某一行的前 limit 格，返回 [(形态, 明文)]。"""
    row = vault.cells[slot_of(secret, vault.params.T)]
    out = []
    for j, cell in enumerate(row[:limit]):
        fmt = vault.meta[j].get("fmt") or "pin6"
        pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), secret, vault.salt, j, fmt)
        out.append((fmt, pw))
    return out


def looks_legit(fmt: str, pw: str) -> bool:
    """攻击者的判定规则：这条看起来像不像一个真口令。"""
    if fmt == "pin6":
        return len(pw) == 6 and pw.isdigit()
    return len(pw) >= 6 and pw.isalnum()


def offline_attack(vault, provider, leaked_pw: str, dictionary: list[str]) -> dict:
    """攻击者：对每个猜测，看解出来的库里有没有那条已知泄露的口令。"""
    survivors, true_rank, legit, total = 0, None, 0, 0
    for pi in dictionary:
        row = vault.cells[slot_of(pi, vault.params.T)]
        hit = False
        for j, cell in enumerate(row):
            fmt = vault.meta[j].get("fmt") or "pin6"
            pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), pi, vault.salt, j, fmt)
            total += 1
            if looks_legit(fmt, pw):
                legit += 1
            if pw == leaked_pw:
                hit = True
                break
        if hit:
            survivors += 1
            true_rank = true_rank or survivors
    return {"survivors": survivors, "true_rank": true_rank,
            "legit_rows": legit, "total_rows": total}


# ---------------------------------------------------------------- 各幕

def act0() -> None:
    scene(0, "拖库 —— 攻击者手上有什么",
          "场景：用户笔记本丢失 / 网盘同步被拖走 / 服务端被完全攻破")
    print("""
  攻击者拿到两样东西：
    ①  口令库文件  vault.hv      （本地磁盘 or 服务端备份，是同一个格式）
    ②  一条已泄露的明文凭证     （暗网买到，或从别处撞出来的一对"卡号+口令"）

  他手里没有的：
    ✗  主密码 MPW        —— 设计上从不落盘、不进日志、不发服务端
    ✗  交易 PIN          —— 同上；连它的哈希都不发
    ✗  任何能解密数据的密钥

  于是他的全部希望就剩一件事：「猜主密码」。
  下面三幕，就是他把"猜"执行到底的过程。""")


def act1(models, creds, leaked: tuple[str, str], dictionary: list[str]) -> dict:
    scene(1, "离线字典攻击 · 传统口令库（对照组）",
          "攻击对象 = 市面上的密码管理器：AES 加密 + 单份存储（T=1）")

    params = Params(T=1, decoy_pool_size=DECOY_POOL)
    provider = make_provider("plain", params, models)
    vault = build_vault(creds, TRUE_MPW, TRUE_PIN, provider, models, params)

    rank = dictionary.index(TRUE_MPW) + 1
    print(f"\n  字典 {len(dictionary)} 条（按真实使用频率排）。")
    print(f"  用户的主密码 {TRUE_MPW!r} 排在第 {rank} 位 / 字典共 {len(dictionary)} 条。")
    print(f"  攻击者从第一条往下跑，跑到第 {rank} 条就命中了 —— 一条没漏。")
    print(f"  攻击者逐条试：每条都解出全库 {vault.count} 个格子，看里面有没有 {leaked[1]!r}。\n")

    print("  攻击者看到的结果（解出来的前 4 条口令）：")
    print("  " + pad("猜测", 14) + pad("解出的内容", COL_W) + "判定")
    print("  " + "-" * 76)
    rnd = random.Random(3)
    for pi in rnd.sample(dictionary[:400], 4):
        if pi == TRUE_MPW:
            continue
        got = decrypt_row(vault, provider, pi)
        shown = "  ".join(p if looks_legit(fmt, p) else "<乱码>" for fmt, p in got)
        print("  " + pad(pi, 14) + pad(shown, COL_W) + "全是垃圾 → 猜错了")

    hit = decrypt_row(vault, provider, TRUE_MPW)
    shown = "  ".join(p for _, p in hit)
    print("  " + pad(TRUE_MPW, 14) + pad(shown, COL_W) + "★ 全是合法口令 → 命中")

    t0 = time.time()
    res = offline_attack(vault, provider, leaked[1], dictionary)
    dt = time.time() - t0

    print(f"""
  结果：{dt:.1f} 秒跑完 {len(dictionary)} 条字典。
        存活候选 = {res['survivors']} 个 —— 「只有一个答案」，
        而且一眼就能认（其他猜测解出来的全是字节垃圾，连格式都不对）。

  攻击成本：一次离线运算，零风险、零痕迹、不触发任何风控。
  唯一的门槛只是"字典够不够大"。注意这位用户的主密码是"姓氏拼音 + 四位数字"，
  自己觉得加了数字就算复杂了 —— 但它在攻击者字典里就是第 {rank} 条。""")

    return {"survivors": res["survivors"], "true_rank": res["true_rank"],
            "secs": dt, "size_mb": vault.size_bytes() / 1048576,
            "legit_ratio": res["legit_rows"] / max(res["total_rows"], 1)}


def act2(models, creds, leaked: tuple[str, str], dictionary: list[str],
         T: int = 20) -> dict:
    scene(2, f"离线字典攻击 · 蜜罐口令库（T={T}）",
          "攻击对象 = 本项目：蜜罐加密 + 物理膨胀 T 份 + 逻辑膨胀打乱")

    params = Params(T=T, decoy_pool_size=DECOY_POOL)
    provider = make_provider("honey", params, models)
    t_build = time.time()
    vault = build_vault(creds, TRUE_MPW, TRUE_PIN, provider, models, params)
    build_s = time.time() - t_build

    print(f"""
  同一个文件，现在是 {vault.size_bytes()/1048576:.2f} MB（T={T} 份密文），
  打开就是一堆 base64 —— 攻击者看不出哪一份是"真的"。

  副本编号规则是公开的：攻击者知道"猜的 π 该去解第 hash(π) % T 行"，
  所以他只解一行，不必把 T 份全解一遍。这一层不提供安全性，只是让他有路可走。""")

    print("\n  同样的字典、同样的判定规则，他这次看到：")
    print("  " + pad("猜测", 14) + pad("解出的内容", COL_W) + "判定")
    print("  " + "-" * 76)
    rnd = random.Random(3)
    for pi in rnd.sample(dictionary[:400], 4):
        if pi == TRUE_MPW:
            continue
        got = decrypt_row(vault, provider, pi)
        shown = "  ".join(p for _, p in got)
        ok = all(looks_legit(fmt, p) for fmt, p in got)
        print("  " + pad(pi, 14) + pad(shown, COL_W) + ("「 像真的 」" if ok else "有可疑"))

    hit = decrypt_row(vault, provider, TRUE_MPW)
    shown = "  ".join(p for _, p in hit)
    print("  " + pad(TRUE_MPW, 14) + pad(shown, COL_W) + "「 也像真的 」")
    print("\n  ↑ 关键在这里：真假两条，攻击者从内容上分辨不出来。")

    t0 = time.time()
    res = offline_attack(vault, provider, leaked[1], dictionary)
    dt = time.time() - t0
    ratio = res["legit_rows"] / max(res["total_rows"], 1)

    print(f"""
  结果：{dt:.1f} 秒跑完字典。
        存活候选 = {res['survivors']} 个（其中一个是真主密码）。
        "解出来格式合法"的比例 = {ratio*100:.1f}% —— 意味着 {ratio*100:.0f}% 的猜测
        都会给出一个「看起来完全正常的口令库」，攻击者没法用"是不是垃圾"来排除。

  对比第 1 幕：传统方案筛完剩 1 个答案；这里剩下 {res['survivors']} 个，
  而且「他不知道哪一个是」。""")

    return {"survivors": res["survivors"], "true_rank": res["true_rank"],
            "secs": dt, "build_s": build_s, "size_mb": vault.size_bytes() / 1048576,
            "legit_ratio": ratio}


def act3(baseline: dict, honey: dict) -> dict:
    scene(3, "线上撞库 —— 撞上银行的锁卡风控",
          "攻击者筛完了候选，现在只能一个一个拿到线上去试")

    print(f"""
  攻击者手上剩 {honey['survivors']} 个候选主密码（真主密码是其中之一）。
  他没有别的办法区分，只能：拿候选 → 去银行登录 → 看能不能进去。

  而银行：连续 {BANK_MAX_FAIL} 次错误 → 锁卡 / 冻结 / 短信核身。
  换 IP、换设备也没用，同一张卡第 4 次尝试照样被拦。\n""")

    k = BANK_MAX_FAIL
    surv = honey["survivors"]
    avg_try = (surv + 1) / 2                       # 随机顺序下的期望尝试次数
    p_single = min(k, surv) / surv                 # 锁卡前"刚好撞上"的概率

    print("  " + pad("方案", 24) + pad("存活候选", 12) + pad("锁卡前允许", 14)
          + pad("平均需验证", 14) + "单次撞库成功率")
    print("  " + "-" * 88)
    print("  " + pad("传统口令库 T=1", 24) + pad("1", 12) + pad(str(k), 14)
          + pad("1", 14) + "100%（一枪命中）")
    print("  " + pad("蜜罐 + 膨胀 T=20", 24) + pad(str(surv), 12) + pad(str(k), 14)
          + pad(f"{avg_try:.1f}", 14) + f"{p_single*100:.1f}%")

    print(f"""
  怎么读这两个数：
    平均需验证 {avg_try:.1f} 次  ← 真主密码在 {surv} 个候选里，随机顺序下平均要试到一半
    成功率 {p_single*100:.1f}%          ← 锁卡前只允许 {k} 次，即 {k}/{surv} 的机会刚好抽中它

  再叠一层：失败会进服务端审计（本项目 5 次即锁 5 分钟），
  真实批量撞库还会撞上设备指纹、IP 信誉、交易行为模型。""")

    online = _probe_server()
    if online:
        seq = " → ".join(str(s) for s in online["codes"])
        print(f"""
  实测（脚本真打了一遍本项目的服务端接口，不模拟）：
    注册后连续用错误凭据登录，服务端依次返回 HTTP：
      {seq}
    第 {online['locked_at']} 次起被锁 {online['lock_seconds']} 秒（423 Locked），
    审计日志最后一条：{online['last_audit']}
  攻击者的每一次在线尝试都是「留痕且递减机会」的，
  和离线那 3000 次静默运算完全是两种处境。""")

    return {"p_single": p_single, "avg_try": avg_try, "survivors": surv}


def _probe_server() -> dict | None:
    """真打服务端：验证错误凭据会被计数、锁定、写审计。

    401 = 这次错了（计数 +1）；423 = 已锁定（后续尝试直接被拒）。
    两者必须分开看：只看"返回码 >= 400"会把第一次 401 误当成锁定。
    """
    try:
        from fastapi.testclient import TestClient
        from honeyvault.server.app import LOCK_SECONDS, MAX_FAIL, app, init_db

        init_db()
        c = TestClient(app)
        lid = "attack-demo@test"
        if c.post("/api/register", json={"login_id": lid, "auth": "A" * 44,
                                         "model_fp": "x"}).status_code >= 400:
            return None

        codes, locked_at, detail = [], 0, ""
        for i in range(1, MAX_FAIL + 3):
            resp = c.post("/api/login",
                          json={"login_id": lid, "auth": f"wrong-{i}".ljust(44, "x")})
            codes.append(resp.status_code)
            if resp.status_code == 423:
                locked_at = i
                detail = str(resp.json().get("detail", ""))[:40]
                break

        import sqlite3
        conn = sqlite3.connect(os.environ["HV_DB"])
        row = conn.execute(
            "SELECT action, detail, ok FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        return {
            "codes": codes, "locked_at": locked_at, "detail": detail,
            "lock_seconds": LOCK_SECONDS,
            "last_audit": f"{row[0]} / {row[1]} / ok={row[2]}" if row else "无",
        }
    except Exception as e:      # 演示脚本不能因为这一幕整个挂掉
        print(f"  （在线探测跳过：{e}）")
        return None


def act4() -> None:
    scene(4, "它不防什么 —— 攻击者的剩余手段",
          "主动交代边界，比被追问出来更可信")

    rows = [
        ("多版本泄露", "90 天强制改密会留 v1、v2… 对比两版能筛掉大量候选",
         "不防", "第二阶段：多版本联合筛选"),
        ("口令内部相关性", "6 位 PIN 常与生日、卡号后四位、手机号相关，可交叉验证",
         "部分防", "第二阶段：结构感知 DTE"),
        ("篡改密文", "改动密文看是否报错，能反推格式是否合法（选择密文）",
         "已防", "文件级 HMAC，篡改即拒载"),
        ("侧信道", "内存转储、键盘记录、进程注入拿到主密码",
         "不防", "超出范围（端点安全）"),
        ("服务端作恶", "返回旧版本 / 错误密文，诱导客户端",
         "部分防", "版本链 + 客户端校验 checksum"),
        ("弱主密码本身", "主密码本身在字典里，膨胀只是把 1 个变成 T 个",
         "不防", "需配合口令强度策略"),
    ]
    print()
    print("  " + pad("攻击手段", 20) + pad("说明", 56) + pad("本方案", 10) + "对策")
    print("  " + "-" * 96)
    for name, desc, status, fix in rows:
        print("  " + pad(name, 20) + pad(desc, 56) + pad(status, 10) + fix)

    print("""
  最要紧的是第一行：「多版本泄露」。
  单看一个文件，攻击者只能筛到 T 个候选；但如果他手上还有上一次改密的文件，
  就能用"两份文件里都自洽"当筛选条件，候选会明显下降 —— 这正是孙斌那篇论文
  要解决的问题，也是你第二阶段最自然的方向。""")


def find_local_vault() -> Path | None:
    """找默认数据目录下最近修改过的 .hv（exe 和源码运行位置不同，都试一遍）。"""
    from honeyvault import runtime
    cands = []
    for d in {runtime.LOCAL_DIR, Path(os.path.expandvars(r"%APPDATA%\HoneyVault\local"))}:
        if d and Path(d).exists():
            cands += list(Path(d).glob("*.hv"))
    if not cands:
        return None
    return max(cands, key=lambda p: p.stat().st_mtime)


def attack_file(path: Path, dictionary: list[str], known: str | None) -> None:
    """攻击磁盘上那个真实的口令库文件 —— 不是内存里造的，是程序真存下来的。"""
    from honeyvault.vault import VaultFile

    scene(0, "攻击磁盘上的真实口令库文件", str(path))
    vault = VaultFile.load(path)
    kb = vault.size_bytes() / 1024
    print(f"""
  文件信息（攻击者全都看得到，这些不保密）：
    版本 v{vault.version}    T={vault.params.T}    N={vault.count}    """
          f"provider={vault.provider}    {kb:.1f} KB"
          f"""
    model_fp = {vault.model_fp or '（未记录）'}

  这个文件就是程序实际写到磁盘上的那一份。攻击者不需要你的程序，
  也不需要主密码 —— 他只要这个文件 + 一套公开的算法实现。""")

    provider = make_provider(vault.provider, vault.params, models_global)
    if vault.provider == "honey" and vault.model_fp:
        # model_fp 形如 "alnum:xxxx,pin6:yyyy"，只比 pin6 那一段
        fp_map = dict(
            part.split(":", 1) for part in vault.model_fp.split(",") if ":" in part
        )
        local_fp = models_global.get("pin6").fingerprint() if models_global.get("pin6") else ""
        if fp_map.get("pin6") and local_fp != fp_map["pin6"]:
            print(f"""
  ！警告：本地模型的指纹（{local_fp}）与文件记录的不一致。
    说明这个库是用另一份语料/参数建的，DTE 解码结果会不对，
    下面的"解出来像不像真的"统计会失真。换用建库时那台机器的
    %APPDATA%\\HoneyVault\\models 再跑。""")

    rnd = random.Random(7)
    samples = [w for w in rnd.sample(dictionary, 400)][:3]
    print("\n  场景 A：攻击者手上「只有这个文件」，没有任何已知明文")
    print("  " + pad("猜测", 14) + pad("解出来的前 4 条", COL_W) + "能判断真假吗")
    print("  " + "-" * 80)
    for pi in samples:
        got = decrypt_row(vault, provider, pi)
        shown = "  ".join(p for _, p in got)
        print("  " + pad(pi, 14) + pad(shown, COL_W) + "不能")

    # 统计"随便猜一个，解出来有多像真的"
    legit = total = 0
    for pi in rnd.sample(dictionary, 200):
        row = vault.cells[slot_of(pi, vault.params.T)]
        for j, cell in enumerate(row):
            fmt = vault.meta[j].get("fmt") or "pin6"
            pw = provider.decrypt(_unb64(cell["c"]), _unb64(cell["n"]), pi, vault.salt, j, fmt)
            total += 1
            legit += looks_legit(fmt, pw)
    print(f"""
  随机 200 个猜测 → 解出 {total} 条口令，其中「格式合法」占 {legit/max(total,1)*100:.1f}%。
  也就是说：随便报一个密码，都能得到一个"看起来完全正常"的口令库。

  结论：没有锚点，攻击者一个候选都筛不出来。
        他知道"这 200 个猜测里可能有一个是真的"，但没有任何办法知道是哪个。
        —— 这就是为什么它叫「撞库」而不是「穷举」：攻击必须先有一条已泄露凭证。""")

    print("\n  场景 B：攻击者手上还有一条已泄露的明文凭证（撞库的真实前提）")
    if known:
        print(f"    用你指定的锚点 {known!r} 跑 {len(dictionary)} 条字典……")
        t0 = time.time()
        res = offline_attack(vault, provider, known, dictionary)
        dt = time.time() - t0
        k = BANK_MAX_FAIL
        surv = res["survivors"]
        print(f"""
    耗时 {dt:.1f} 秒 → 存活候选 {surv} 个
    平均需要在线验证 {(surv+1)/2:.1f} 次，而银行只给 {k} 次
    单次撞库成功率 {min(k,surv)/max(surv,1)*100:.1f}%""")
        pool = vault.params.decoy_pool_size
        if surv <= 2 and pool > len(dictionary):
            print(f"""
    ！诊断：这个库的诱饵池有 {pool} 条，比攻击者字典（{len(dictionary)} 条）还大。
      于是绝大多数诱饵他这辈子都不会试到，存活候选掉到 {surv} —— 防御退化了。
      诱饵池不是越大越好，它应该 ≈ 攻击者字典规模。
      用当前版本（decoy_pool_size={Params().decoy_pool_size}）重建库再跑，数字才对。""")
    else:
        print("""    需要一条已知明文作锚点才能筛。从客户端界面上随便抄一条口令
    （就当它在别处泄露了），加上 --known 重跑：
      python experiments/attack_demo.py --from-file --known <那条口令>""")

    print("""
  （想自己造一个"泄露现场"：把 %APPDATA%\\HoneyVault 整个拷到别的机器上，
    再把 local 里的 .hv 拖进来跑这个模式 —— 那就是一次完整的拖库。）""")


def summary(base: dict, honey: dict, online: dict) -> None:
    hr("总结：一次完整攻击的账")
    print(f"\n  同样一本 {DICT_SIZE} 条字典，攻击者的成本对比：\n")

    def row(label, a, b):
        print("  " + pad(label, 26) + pad(str(a), 24) + str(b))

    row("", "传统口令库", "蜜罐口令库 T=20")
    print("  " + "-" * 76)
    row("离线计算耗时", f"{base['secs']:.1f} 秒", f"{honey['secs']:.1f} 秒")
    row("筛完剩几个候选", f"{base['survivors']} 个", f"{online['survivors']} 个")
    row("能否看出猜对没", "能，一眼看出", "不能，全像真的")
    row("需要在线验证几次", "1 次", f"{online['avg_try']:.1f} 次")
    row("银行锁卡前允许几次", f"{BANK_MAX_FAIL} 次", f"{BANK_MAX_FAIL} 次")
    row("单次撞库成功率", "100%", f"{online['p_single']*100:.1f}%")
    row("存储代价", f"{base['size_mb']*1024:.0f} KB", f"{honey['size_mb']*1024:.0f} KB")

    print("""
  一句话：这个方案不是让攻击者「算不出来」，而是让他「算出来了也没法确认」，
  只能拿命去线上试 —— 而金融场景最不缺的，就是试错的成本。""")


def main() -> None:
    quick = "--quick" in sys.argv
    hr("蜜罐口令库 · 攻击演示")

    global models_global
    models_global = get_models(Params(), MODEL_DIR)
    dictionary = build_dictionary(DICT_SIZE)

    # 模式二：攻击磁盘上真实存在的口令库文件
    if "--from-file" in sys.argv:
        i = sys.argv.index("--from-file")
        arg = sys.argv[i + 1] if len(sys.argv) > i + 1 and not sys.argv[i + 1].startswith("--") else ""
        path = Path(arg) if arg else find_local_vault()
        if not path or not path.exists():
            print("\n  没找到 .hv 文件。先运行一次客户端并「载入演示数据」，"
                  "或用 --from-file <路径> 指定。")
            return
        known = None
        if "--known" in sys.argv:
            j = sys.argv.index("--known")
            if len(sys.argv) > j + 1:
                known = sys.argv[j + 1]
        attack_file(path, dictionary, known)
        return

    creds = make_creds(N_CREDS)
    leaked = (creds[3].bank, creds[3].password)

    global TRUE_MPW
    TRUE_MPW = pick_user_mpw(dictionary)
    print(f"  用户主密码 {TRUE_MPW!r}（字典第 {dictionary.index(TRUE_MPW)+1} 位）"
          f"   交易 PIN {TRUE_PIN}   凭证 {N_CREDS} 条   攻击者字典 {DICT_SIZE} 条")

    act0()
    base = act1(models_global, creds, leaked, dictionary)
    if quick:
        print("\n（--quick：跳过后两幕）")
        return
    honey = act2(models_global, creds, leaked, dictionary, T=20)
    online = act3(base, honey)
    act4()
    summary(base, honey, online)
    print(f"\n（临时数据目录：{_TMP}，可删）")
    print("  想攻击自己库里那个真实文件：python experiments/attack_demo.py --from-file")


if __name__ == "__main__":
    main()
