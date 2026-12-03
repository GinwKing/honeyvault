"""服务端管理界面（macOS 四视图版）回归验收。

覆盖用户这次要求的每一条：

  · 账号表 / 密文版本链 / 审计日志 / 登录设备拆成独立页面，左侧侧栏点击切换
  · 所有数据字段与内容保留（表头列、KPI、说明区、筛选条、时间档位、titlebar）
  · 各页面按 10 条/页分页，右下角有可点击的分页切换控件
  · 左上角搜索栏按关键词筛选当前页（中文、英文都能命中）
  · 静态快照（file://）下以上交互全部就地可用

用 Chrome headless 真实点击验证，不是只看 HTML 字符串。

    python tools/verify_console_views.py
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from honeyvault import panel  # noqa: E402
from honeyvault.server import app as server_app  # noqa: E402

TODAY = date.today()
D3 = (TODAY - timedelta(days=2)).isoformat()
D7 = (TODAY - timedelta(days=6)).isoformat()
D30 = (TODAY - timedelta(days=29)).isoformat()

# 12 个账号 / 12 个版本 / 12 台设备 → 每页 10 条，恰好 2 页
N_ACCOUNTS = N_VAULTS = N_DEVICES = 12
# 25 条审计，日期分 5 组（今天 / 2 / 6 / 29 / 40 天前），每组 5 条
# 动作按 login,login,register,vault_push,login 循环 → login 15 / register 5 / vault_push 5
OFFSETS = [0] * 5 + [2] * 5 + [6] * 5 + [29] * 5 + [40] * 5
ACTIONS = ["login", "login", "register", "vault_push", "login"] * 5
AUDIT_TOTAL = 25
LOGIN_TOTAL = 15
REGISTER_TOTAL = 5

_pass = 0
_fail = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}" + (f"  -> {detail}" if detail else ""))


def make_db(path: Path) -> None:
    """字段与 app.py::init_db 对齐的最小库，数据量刻意做成多页。"""
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE users(
                id INTEGER PRIMARY KEY, login_id TEXT, auth_hash TEXT,
                fail_count INTEGER DEFAULT 0, locked_until REAL DEFAULT 0,
                created_at TEXT);
            CREATE TABLE vaults(
                user_id INTEGER, version INTEGER, blob TEXT, updated_at TEXT);
            CREATE TABLE audit(
                id INTEGER PRIMARY KEY, action TEXT, login_id TEXT,
                detail TEXT, ok INTEGER, ts TEXT);
            CREATE TABLE devices(
                user_id INTEGER, name TEXT, last_seen TEXT);
        """)
        for i in range(1, N_ACCOUNTS + 1):
            conn.execute("INSERT INTO users VALUES(?,?,?,?,?,?)",
                         (i, f"user{i:02d}@test.local", f"{i:040x}",
                          i % 3, 1 if i == 7 else 0, "2026-01-01 09:00:00"))
        for i in range(1, N_VAULTS + 1):
            conn.execute("INSERT INTO vaults VALUES(?,?,?,?)",
                         (i, 1, "x" * (1000 + i), "2026-01-02 09:00:00"))
        for i in range(1, N_DEVICES + 1):
            conn.execute("INSERT INTO devices VALUES(?,?,?)",
                         (i, f"DEV-{i:02d}", "2026-01-03 09:00:00"))
        for i, (off, action) in enumerate(zip(OFFSETS, ACTIONS), 1):
            ts = f"{(TODAY - timedelta(days=off)).isoformat()} 10:{i:02d}:00"
            conn.execute("INSERT INTO audit VALUES(?,?,?,?,?,?)",
                         (i, action, "user01@test.local",
                          "ok" if i % 2 == 0 else "bad auth #%d" % i,
                          1 if i % 2 == 0 else 0, ts))
        conn.commit()


# ------------------------------------------------------------------ A 结构

def section_a(db: Path) -> None:
    print("\n[A] 结构：五个独立页面 / 全部字段与内容保留")
    html = panel.render_html(db=db, port=1)

    views = re.findall(r'<section class="view" id="view-(\w+)"', html)
    check("五个独立页面齐全（总览 + 四个数据页）",
          views == ["overview", "accounts", "vaults", "audit", "devices"],
          str(views))
    check("默认只显示总览（其余四页 hidden）",
          html.count('data-view="overview"') == 1
          and 'id="view-overview" data-view="overview">' in html
          and all(f'id="view-{v}" data-view="{v}" hidden' in html
                  for v in ("accounts", "vaults", "audit", "devices")))
    check("侧栏五个切换入口", html.count("data-nav-view=") == 5,
          str(html.count("data-nav-view=")))
    check("四个数据页各有搜索栏", html.count("data-search-input=") == 4,
          str(html.count("data-search-input=")))
    check("四个数据页各有右下角分页控件", html.count('class="pager" data-pager=') == 4,
          str(html.count('class="pager" data-pager=')))
    check("搜索栏带清除按钮与无障碍标签",
          html.count("data-clear=") == 4 and "aria-label=" in html)
    check("每行带可搜索索引", html.count('data-row="1"') >= 12 + 12 + 25 + 12,
          str(html.count('data-row="1"')))

    # 全部表头字段一个不少
    heads = {
        "accounts": ["#", "账号", "凭据指纹", "连续失败", "状态", "创建时间"],
        "vaults": ["账号", "版本", "密文大小", "上传时间"],
        "audit": ["时间", "动作", "账号", "结果", "详情"],
        "devices": ["账号", "设备名", "最后在线"],
    }
    for v, cols in heads.items():
        m = re.search(r'<section class="view" id="view-' + v + r'".*?<thead>(.*?)</thead>',
                      html, re.S)
        ths = re.findall(r'<th[^>]*>(.*?)</th>', m.group(1)) if m else []
        check(f"{v} 表头 {len(cols)} 列全部保留", ths == cols, str(ths))

    # 原有内容：KPI / 说明区 / 筛选条 / 时间档位 / titlebar / db-line
    for text in ("密文总量", "账号数", "版本记录", "审计事件",
                 "这一页想说明什么", "服务端被拖库"):
        check(f"保留原有内容「{text}」", text in html)
    check("四个 KPI 卡片", html.count('class="kpi"') == 4)
    check("审计筛选条保留（动作/结果/起始日期/筛选/重置）",
          all(t in html for t in ('id="f-action"', 'id="f-ok"', 'id="f-since"',
                                  ">筛选<", ">重置<")))
    check("筛选表单带 hidden view=audit", 'name="view" value="audit"' in html)
    segs = re.findall(r'<a href="([^"]*)" data-since="([^"]*)" '
                      r'aria-pressed="([^"]*)">([^<]*)</a>', html)
    check("四个时间档位保留", [x[3] for x in segs] ==
          ["全部", "近 3 天", "近 7 天", "近 30 天"], str([x[3] for x in segs]))
    check("时间档位链接是相对查询串", all(x[0].startswith("?") and "/panel" not in x[0]
                                         for x in segs))
    for t in ('class="traffic"', 'id="crumb-current"', 'class="stamp"',
              '接口文档', 'data-refresh', 'class="db-line"'):
        check(f"titlebar/页脚保留「{t}」", t in html)
    check("在线状态徽章保留（离线或在线二者之一）",
          "服务端在线" in html or "服务端离线" in html)
    check("审计日志读到全量 25 条（不再 LIMIT 25 截断）",
          html.count("<tr data-ts=") == AUDIT_TOTAL,
          str(html.count("<tr data-ts=")))
    check("5 秒局部刷新用相对路径", "fetch('?fragment=1'" in html)


# ------------------------------------------------------------------ B 服务端

def section_b(db: Path) -> None:
    print("\n[B] 真实服务端：/panel 视图参数与 SQL 白名单过滤")
    server_app.DB_PATH = db
    client = TestClient(server_app.app)

    r = client.get("/panel", params={"view": "accounts"})
    check("/panel?view=accounts 返回 200", r.status_code == 200)
    check("服务端渲染时账号表页即为当前页",
          'id="view-accounts" data-view="accounts">' in r.text
          and 'id="view-overview" data-view="overview" hidden' in r.text)
    check("视图参数不污染 SQL（账号表仍有 12 行）",
          r.text.count('data-row="1"') >= 12 + 12 + 25 + 12)

    r = client.get("/panel", params={"view": "audit", "since": D3})
    check("/panel?view=audit&since=近3天 返回 200", r.status_code == 200)
    check("SQL 过滤后审计 10 行", r.text.count("<tr data-ts=") == 10,
          str(r.text.count("<tr data-ts=")))
    check("审计页为当前页且时间档位选中态正确",
          'id="view-audit" data-view="audit">' in r.text
          and 'aria-pressed="true">近 3 天</a>' in r.text)
    r = client.get("/panel", params={"view": "audit", "action": "login", "ok": "0"})
    check("action+ok 组合筛选生效", r.text.count("<tr data-ts=") > 0)
    r = client.get("/panel", params={"view": "audit", "since": "not-a-date"})
    check("非法 since 被白名单忽略", r.text.count("<tr data-ts=") == AUDIT_TOTAL)
    r = client.get("/panel", params={"q": "login", "view": "audit"})
    check("搜索词 q 只填搜索框、不参与 SQL",
          'value="login"' in r.text and r.text.count("<tr data-ts=") == AUDIT_TOTAL)

    r = client.get("/panel", params={"fragment": 1, "view": "audit"})
    check("fragment=1 无 HTML 外壳", "<!DOCTYPE" not in r.text)
    check("fragment=1 仍含五个视图", r.text.count('<section class="view"') == 5)


# ------------------------------------------------------------------ C 浏览器

PROBE_JS = r"""
<script>
window.addEventListener('load', function(){
  setTimeout(function(){
    var out = [];
    function view(v){ return document.querySelector('.view[data-view="'+v+'"]'); }
    function visible(){
      return ['overview','accounts','vaults','audit','devices'].filter(function(v){
        var s = view(v); return s && !s.hidden;
      }).join(',');
    }
    function nvis(v){
      var s = view(v);
      return s ? s.querySelectorAll('tbody tr[data-row="1"]:not([hidden])').length : -1;
    }
    function info(v){
      var s = view(v), e = s && s.querySelector('.foot-info');
      return e ? e.textContent : '?';
    }
    function nav(v){
      var e = document.querySelector('[data-nav-view="'+v+'"]');
      if(e) e.click();
      return !!e;
    }
    function type(v, s){
      var i = view(v).querySelector('.search input');
      i.value = s; i.dispatchEvent(new Event('input', {bubbles:true}));
    }
    function page(v, d){
      var e = view(v).querySelector('.pager button[data-page="'+d+'"]');
      if(e) e.click(); return !!e;
    }
    function push(k, val){ out.push(k + '=' + val); }

    push('init', visible());

    nav('accounts');
    push('nav_accounts', visible() + ';vis' + nvis('accounts') + ';' + info('accounts'));
    page('accounts','next');
    push('accounts_next', info('accounts') + ';vis' + nvis('accounts'));
    page('accounts','prev');
    push('accounts_prev', info('accounts'));

    nav('vaults');
    push('nav_vaults', visible() + ';vis' + nvis('vaults') + ';' + info('vaults'));
    nav('devices');
    push('nav_devices', visible() + ';vis' + nvis('devices') + ';' + info('devices'));

    nav('audit');
    push('nav_audit', visible() + ';vis' + nvis('audit') + ';' + info('audit'));
    page('audit','3');
    push('audit_page3', info('audit') + ';vis' + nvis('audit'));
    page('audit','1');
    push('audit_page1', info('audit'));

    type('audit','login');
    push('search_login', info('audit') + ';vis' + nvis('audit'));
    type('audit','登录');
    push('search_cn', info('audit') + ';vis' + nvis('audit'));
    type('audit','注册账号');
    push('search_register', info('audit') + ';vis' + nvis('audit'));
    type('audit','完全不存在的关键词xyz');
    push('search_none', info('audit') + ';vis' + nvis('audit')
         + ';nohit' + (view('audit').querySelector('[data-no-hit]').hidden ? 0 : 1));
    view('audit').querySelector('[data-clear]').click();
    push('search_clear', info('audit') + ';vis' + nvis('audit'));

    var segs = view('audit').querySelectorAll('.seg a[data-since]');
    for(var i = 0; i < segs.length; i++){
      segs[i].click();
      push('seg' + i, info('audit') + ';vis' + nvis('audit'));
    }
    push('title', document.title.indexOf('服务端控制台') >= 0 ? 'ok' : 'bad');
    push('pager_buttons', view('audit').querySelectorAll('.pager button').length);
    push('crumb', document.getElementById('crumb-current').textContent);

    var d = document.createElement('div');
    d.id = 'probe-result';
    d.textContent = out.join('|');
    document.body.appendChild(d);
  }, 250);
});
</script>
"""


def section_c(db: Path, tmp: Path) -> None:
    print("\n[C] 静态快照：Chrome headless 真实点击（侧栏 / 分页 / 搜索 / 时间档位）")
    snap = panel.render_html(db=db, port=1, static=True)
    check("静态快照带 data-static", 'data-static="1"' in snap)
    check("静态快照无 /panel 绝对链接", 'href="/panel"' not in snap)
    check("静态快照无 /docs 绝对链接", 'href="/docs"' not in snap)
    check("接口文档降级为禁用态", "仅在服务端运行时可用" in snap)
    # 快照里的「服务端在线/离线」是导出那一刻的探测结果，之后不再变化，
    # 拿它当实时状态会误导（程序在跑、快照却写「离线」）。静态页只声明自己是快照。
    check("静态快照不冒充实时状态（无 服务端在线/离线）",
          "服务端在线" not in snap and "服务端离线" not in snap)
    check("静态快照标出「静态快照 · 只读」", "静态快照 · 只读" in snap)
    check("静态快照时间戳写「导出于」", "导出于 " in snap and "更新于 " not in snap)

    p = tmp / "console_probe.html"
    p.write_text(snap.replace("</body>", PROBE_JS + "</body>"), encoding="utf-8")

    chrome = None
    for cand in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(cand).exists():
            chrome = cand
            break
    if not chrome:
        print("  SKIP  未找到 Chrome/Edge，跳过浏览器实测")
        return
    cmd = [chrome, "--headless", "--disable-gpu", "--no-sandbox",
           "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", f"--user-data-dir={tmp / 'chrome-profile'}",
           "--virtual-time-budget=6000", "--dump-dom", p.as_uri()]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                             encoding="utf-8", errors="replace")
        dom = res.stdout
    except subprocess.TimeoutExpired:
        check("Chrome 在 120 秒内返回", False, "超时")
        return
    m = re.search(r'id="probe-result">([^<]*)<', dom)
    if not m:
        check("页面完整渲染、脚本无致命错误", False,
              "没有 probe-result；DOM 前 200 字：" + dom[:200])
        return
    raw = m.group(1)
    vals = {}
    for kv in raw.split("|"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            vals[k] = v
    print(f"  INFO  {raw[:420]}")

    check("标题仍是中文控制台（没跳到错误页）", vals.get("title") == "ok", raw[:200])
    check("默认落在总览页", vals.get("init") == "overview", str(vals.get("init")))
    check("侧栏切到账号表，只显示这一页", vals.get("nav_accounts", "").startswith("accounts;"))
    check("账号表第 1 页 10 条 / 共 12 条",
          "vis10;显示 1–10 / 共 12 条" in vals.get("nav_accounts", ""),
          str(vals.get("nav_accounts")))
    check("账号表下一页：显示 11–12 / 共 12 条",
          "显示 11–12 / 共 12 条" in vals.get("accounts_next", ""),
          str(vals.get("accounts_next")))
    check("账号表上一页回到第 1 页",
          "显示 1–10 / 共 12 条" in vals.get("accounts_prev", ""),
          str(vals.get("accounts_prev")))
    check("密文版本链独立成页且分页",
          vals.get("nav_vaults", "").startswith("vaults;vis10;显示 1–10 / 共 12 条"),
          str(vals.get("nav_vaults")))
    check("登录设备独立成页且分页",
          vals.get("nav_devices", "").startswith("devices;vis10;显示 1–10 / 共 12 条"),
          str(vals.get("nav_devices")))
    check("审计日志独立成页，25 条分 3 页",
          vals.get("nav_audit", "").startswith("audit;vis10;显示 1–10 / 共 25 条"),
          str(vals.get("nav_audit")))
    check("点击页码 3：显示 21–25 / 共 25 条",
          "显示 21–25 / 共 25 条" in vals.get("audit_page3", ""),
          str(vals.get("audit_page3")))
    check("搜索英文 login 命中 15 条",
          "共 15 条" in vals.get("search_login", ""), str(vals.get("search_login")))
    check("搜索中文「登录」命中 15 条",
          "共 15 条" in vals.get("search_cn", ""), str(vals.get("search_cn")))
    check("搜索「注册账号」命中 5 条",
          "共 5 条" in vals.get("search_register", ""), str(vals.get("search_register")))
    check("无匹配时显示 0 条并给出提示",
          vals.get("search_none", "").startswith("0 条;vis0;nohit1"),
          str(vals.get("search_none")))
    check("清除搜索恢复全部 25 条",
          "共 25 条" in vals.get("search_clear", ""), str(vals.get("search_clear")))
    expect_seg = [("seg0", "共 25 条"), ("seg1", "共 10 条"),
                  ("seg2", "共 15 条"), ("seg3", "共 20 条")]
    for key, token in expect_seg:
        check(f"时间档位 {key} 筛选条数正确（{token}）",
              token in vals.get(key, ""), str(vals.get(key)))
    check("右下角分页控件有可点击按钮", int(vals.get("pager_buttons", "0")) >= 3,
          str(vals.get("pager_buttons")))
    check("面包屑随页面更新", vals.get("crumb") == "审计日志", str(vals.get("crumb")))


def section_d(tmp: Path) -> None:
    """交付包里那份真实静态快照，也要真点一遍（条数不可预测，宽松断言）。"""
    print("\n[D] 交付包静态快照：Chrome headless 冒烟")
    src = ROOT / "交付包_HoneyVault" / "服务端面板示例.html"
    if not src.exists():
        print("  SKIP  交付包快照不存在")
        return
    snap = src.read_text(encoding="utf-8")
    check("交付包快照是四视图静态版",
          'data-static="1"' in snap and snap.count('<section class="view"') == 5)
    check("交付包快照四个数据页都有搜索与分页",
          snap.count("data-search-input=") == 4
          and snap.count('class="pager" data-pager=') == 4)
    check("交付包快照标出「静态快照 · 只读」（不再写死服务端离线）",
          "静态快照 · 只读" in snap and "服务端离线" not in snap)
    js = r"""
<script>
window.addEventListener('load', function(){ setTimeout(function(){
  var out = [];
  ['accounts','vaults','audit','devices'].forEach(function(v){
    var e = document.querySelector('[data-nav-view="'+v+'"]');
    if(e) e.click();
    var s = document.querySelector('.view[data-view="'+v+'"]');
    var vis = s ? s.querySelectorAll('tbody tr[data-row="1"]:not([hidden])').length : -1;
    var info = s && s.querySelector('.foot-info');
    var btns = s ? s.querySelectorAll('.pager button').length : -1;
    out.push(v + ':' + vis + ':' + (info?info.textContent:'?') + ':' + btns);
  });
  var d = document.createElement('div'); d.id = 'probe-result';
  d.textContent = 'TITLE=' + (document.title.indexOf('服务端控制台')>=0) + '|' + out.join('|');
  document.body.appendChild(d);
}, 250); });
</script>
"""
    p = tmp / "deliverable_probe.html"
    p.write_text(snap.replace("</body>", js + "</body>"), encoding="utf-8")
    chrome = None
    for cand in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if Path(cand).exists():
            chrome = cand
            break
    if not chrome:
        print("  SKIP  未找到 Chrome/Edge")
        return
    cmd = [chrome, "--headless", "--disable-gpu", "--no-sandbox",
           "--no-first-run", "--no-default-browser-check", "--disable-extensions",
           f"--user-data-dir={tmp / 'chrome-profile-2'}",
           "--virtual-time-budget=6000", "--dump-dom", p.as_uri()]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                             encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        check("Chrome 在 120 秒内返回", False, "超时")
        return
    m = re.search(r'id="probe-result">([^<]*)<', res.stdout)
    if not m:
        check("交付包快照页面完整", False, "没有 probe-result")
        return
    raw = m.group(1)
    print(f"  INFO  {raw[:300]}")
    check("交付包快照未跳到错误页", raw.startswith("TITLE=true"), raw[:120])
    for v in ("accounts", "vaults", "audit", "devices"):
        check(f"交付包快照「{v}」可切换且分页控件存在",
              re.search(v + r":\d+:[^|]*:\d+", raw) is not None, raw[:200])


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="hv-views-"))
    db = tmp / "server.db"
    make_db(db)
    try:
        section_a(db)
        section_b(db)
        section_c(db, tmp)
        section_d(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n结果：{_pass} 通过 / {_fail} 失败")
    return 1 if _fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
