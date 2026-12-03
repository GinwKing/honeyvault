"""时间范围筛选按钮回归验收。

一次覆盖三条路径，专门盯住「点击近 3 天 / 近 7 天白屏」这个 bug：

  A. 渲染层 —— 四个档位齐全、href 是相对查询串、没有站点根绝对路径
  B. 真实服务端 —— TestClient 打 /panel 各档位：200、筛选条数正确、
     fragment 正常、非法 since / 注入串被白名单挡住、
     面板读的是接口写入的 DB_PATH（审查报告 P0 A1）
  C. 静态快照 —— data-static、就地筛选脚本、无 /panel 与 /docs 绝对链接；
     再用 Chrome headless 真实点击四个档位，确认不跳页、不白屏、条数正确

    python tools/verify_time_range.py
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

# 五条审计，日期分别落在：今天 / 2 天前 / 6 天前 / 29 天前 / 40 天前。
# ts >= since 00:00:00，所以四档预期条数是 5 / 2 / 3 / 4。
AUDIT_ROWS = [
    (0, "login", "demo@honeyvault.local", "ok", 1),
    (2, "login", "demo@honeyvault.local", "bad auth #1", 0),
    (6, "register", "demo@honeyvault.local", "ok", 1),
    (29, "vault_push", "demo@honeyvault.local", "v1", 1),
    (40, "login", "demo@honeyvault.local", "bad auth #2", 0),
]

RANGES = [("全部", "", 5), ("近 3 天", D3, 2),
          ("近 7 天", D7, 3), ("近 30 天", D30, 4)]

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
    """造一份字段与 app.py::init_db 对齐的最小库，供渲染与 TestClient 共用。"""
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
        conn.execute("INSERT INTO users VALUES(1,?,?,0,0,?)",
                     ("demo@honeyvault.local", "0" * 40, "2026-01-01 00:00:00"))
        conn.execute("INSERT INTO vaults VALUES(1,1,?,?)",
                     ("x" * 100, "2026-01-02 00:00:00"))
        conn.execute("INSERT INTO devices VALUES(1,?,?)",
                     ("Ginws", "2026-01-02 00:00:00"))
        for i, (off, action, who, detail, ok) in enumerate(AUDIT_ROWS, 1):
            ts = f"{(TODAY - timedelta(days=off)).isoformat()} 10:00:00"
            conn.execute("INSERT INTO audit VALUES(?,?,?,?,?,?)",
                         (i, action, who, detail, ok, ts))
        conn.commit()


SEG_RE = re.compile(
    r'<a href="([^"]*)" data-since="([^"]*)" aria-pressed="([^"]*)">([^<]*)</a>')


def seg_links(html: str):
    return SEG_RE.findall(html)


def section_a(db: Path) -> None:
    print("\n[A] 渲染层：档位与相对查询串")
    html = panel.render_html(db=db, port=1)
    links = seg_links(html)
    check("四个时间档位齐全", len(links) == 4, f"实际 {len(links)} 个: {links}")
    check("档位文案顺序正确",
          [x[3] for x in links] == ["全部", "近 3 天", "近 7 天", "近 30 天"],
          str([x[3] for x in links]))
    check("全部 href 都是相对查询串（? 开头，无 /panel）",
          all(h.startswith("?") and "/panel" not in h for h, *_ in links),
          str([h for h, *_ in links]))
    check("近 3 天 since 值正确", len(links) > 1 and links[1][1] == D3,
          str(links[1][1]) if len(links) > 1 else "")
    check("近 7 天 since 值正确", len(links) > 2 and links[2][1] == D7)
    check("近 30 天 since 值正确", len(links) > 3 and links[3][1] == D30)
    check("全部档位不带 since", len(links) > 0 and links[0][1] == "")
    check("渲染结果没有 href=\"/panel\" 绝对链接", 'href="/panel"' not in html)
    check("渲染结果没有 action=\"/panel\"", 'action="/panel"' not in html)
    check("5 秒局部刷新也是相对路径", "fetch('?fragment=1'" in html)
    check("审计行带 data-action / data-ok",
          html.count("data-action=") == 5 and html.count("data-ok=") == 5,
          f"action={html.count('data-action=')} ok={html.count('data-ok=')}")

    # 筛选态：只有命中档位 aria-pressed=true
    for label, since, _ in RANGES:
        h = panel.render_html(db=db, port=1, filters={"since": since})
        pressed = [x[3] for x in seg_links(h) if x[2] == "true"]
        check(f"{label} 选中态唯一", pressed == [label], str(pressed))


def section_b(db: Path) -> None:
    print("\n[B] 真实服务端：TestClient /panel")
    # 接口和面板必须读同一个库。改模块级 DB_PATH 后，panel() 会把
    # db=DB_PATH 显式传给 render_html（审查报告 P0 A1）。
    server_app.DB_PATH = db
    client = TestClient(server_app.app)
    for label, since, expect in RANGES:
        params = {"since": since} if since else {}
        r = client.get("/panel", params=params)
        rows = r.text.count("<tr data-ts=")
        check(f"/panel {label} 返回 200", r.status_code == 200, str(r.status_code))
        check(f"/panel {label} 审计条数 = {expect}", rows == expect,
              f"实际 {rows}")
        pressed = [x[3] for x in seg_links(r.text) if x[2] == "true"]
        check(f"/panel {label} 选中态 = {label}", pressed == [label], str(pressed))
    check("面板显示的是 DB_PATH（不是 runtime.SERVER_DB）",
          str(db) in client.get("/panel").text, str(db))

    # fragment：局部刷新只返回内容段，不带 HTML 外壳
    r = client.get("/panel", params={"fragment": 1, "since": D3})
    check("fragment=1 返回 200", r.status_code == 200)
    check("fragment=1 无 DOCTYPE 外壳", "<!DOCTYPE" not in r.text)
    check("fragment=1 仍按 since 过滤", r.text.count("<tr data-ts=") == 2,
          str(r.text.count("<tr data-ts=")))

    # 白名单：非法日期与注入串都不该变成 WHERE，也不该破坏表
    r = client.get("/panel", params={"since": "not-a-date"})
    check("非法 since 被白名单忽略（回到全部 5 条）",
          r.text.count("<tr data-ts=") == 5, str(r.text.count("<tr data-ts=")))
    r = client.get("/panel", params={"action": "login; DROP TABLE audit--"})
    check("注入 action 被白名单忽略（回到全部 5 条）",
          r.text.count("<tr data-ts=") == 5, str(r.text.count("<tr data-ts=")))
    with sqlite3.connect(db) as conn:
        n = conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    check("注入串没有破坏 audit 表", n == 5, str(n))

    # action / ok 组合筛选仍然生效
    r = client.get("/panel", params={"action": "login", "ok": "0"})
    check("action+ok 组合筛选生效（2 条失败登录）",
          r.text.count("<tr data-ts=") == 2, str(r.text.count("<tr data-ts=")))


def section_c_static(db: Path, tmp: Path) -> Path:
    print("\n[C] 静态快照：结构与就地筛选")
    snap = panel.render_html(db=db, port=1, static=True)
    check("body 带 data-static=\"1\"", 'data-static="1"' in snap)
    check("注入了就地筛选脚本 applyFilters", "applyFilters" in snap)
    check("静态快照无 href=\"/panel\"", 'href="/panel"' not in snap)
    check("静态快照无 href=\"/docs\"", 'href="/docs"' not in snap)
    check("接口文档链接降级为禁用态", "仅在服务端运行时可用" in snap)
    check("静态快照保留全部 5 行数据", snap.count("data-ts=") == 5,
          str(snap.count("data-ts=")))
    check("脚注改为静态快照说明", "筛选在本页内完成" in snap)

    probe_js = """
<script>
window.addEventListener('load', function(){
  setTimeout(function(){
    // 四视图版：先切到审计日志页，时间档位才作用于当前页
    var nav = document.querySelector('[data-nav-view="audit"]');
    if(nav) nav.click();
    var seg = document.querySelectorAll('.view[data-view="audit"] .seg a[data-since]');
    var out = [];
    for (var i = 0; i < seg.length; i++){
      seg[i].click();
      var vis = 0;
      document.querySelectorAll('.view[data-view="audit"] tbody tr[data-ts]').forEach(function(r){
        if(!r.hidden) vis++;
      });
      var pressed = [];
      document.querySelectorAll('.view[data-view="audit"] .seg a[data-since]').forEach(function(a){
        if(a.getAttribute('aria-pressed') === 'true') pressed.push(a.textContent.trim());
      });
      out.push(seg[i].textContent.trim() + '=' + vis + '/' + pressed.join(','));
    }
    var d = document.createElement('div');
    d.id = 'probe-result';
    d.textContent = 'TITLE_OK=' + (document.title.indexOf('服务端控制台') >= 0)
                  + '|' + out.join('|');
    document.body.appendChild(d);
  }, 120);
});
</script>
"""
    probe = snap.replace("</body>", probe_js + "</body>")
    p = tmp / "static_probe.html"
    p.write_text(probe, encoding="utf-8")
    return p


def section_c_browser(probe: Path, tmp: Path) -> None:
    print("\n[C] 静态快照：Chrome headless 真实点击")
    chrome = None
    for cand in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(cand).exists():
            chrome = cand
            break
    if not chrome:
        print("  SKIP  未找到 Chrome/Edge，跳过浏览器点击实测")
        return
    profile = tmp / "chrome-profile"
    cmd = [chrome, "--headless", "--disable-gpu", "--no-sandbox",
           "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", f"--user-data-dir={profile}",
           "--virtual-time-budget=4000", "--dump-dom", probe.as_uri()]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=90, encoding="utf-8", errors="replace")
        dom = res.stdout
    except subprocess.TimeoutExpired:
        check("Chrome 在 90 秒内返回", False, "超时")
        return
    m = re.search(r'id="probe-result">([^<]*)<', dom)
    if not m:
        check("页面仍完整渲染（未跳到错误页）", False,
              "没有 probe-result 节点；DOM 前 200 字：" + dom[:200])
        return
    result = m.group(1)
    print(f"  INFO  浏览器回传: {result}")
    check("页面标题仍是中文控制台（没有跳到 file:///D:/panel 错误页）",
          "TITLE_OK=true" in result, result)
    for label, _, expect in RANGES:
        check(f"点击「{label}」后可见 {expect} 行且选中态正确",
              f"{label}={expect}/{label}" in result, result)


def section_d_deliverable(tmp: Path) -> None:
    """交付包里那份真实静态快照，也要用浏览器真点一遍。

    与 C 用临时库不同：这里的审计数据是用户真实库导出的，条数不可预测，
    所以只断言「没跳走、没白屏、四档位都能切换且选中态唯一」。
    """
    print("\n[D] 交付包静态快照：Chrome headless 真实点击")
    src = ROOT / "交付包_HoneyVault" / "服务端面板示例.html"
    if not src.exists():
        print("  SKIP  交付包快照不存在")
        return
    snap = src.read_text(encoding="utf-8")
    check("交付包快照是离线静态版（data-static）", 'data-static="1"' in snap)
    check("交付包快照无 /panel 绝对链接", 'href="/panel"' not in snap)
    check("交付包快照无 /docs 绝对链接", 'href="/docs"' not in snap)
    check("交付包快照含近 3 天档位", "近 3 天" in snap)

    probe_js = """
<script>
window.addEventListener('load', function(){
  setTimeout(function(){
    // 四视图版：先切到审计日志页，时间档位才作用于当前页
    var nav = document.querySelector('[data-nav-view="audit"]');
    if(nav) nav.click();
    var seg = document.querySelectorAll('.view[data-view="audit"] .seg a[data-since]');
    var out = [];
    for (var i = 0; i < seg.length; i++){
      seg[i].click();
      var vis = 0;
      document.querySelectorAll('.view[data-view="audit"] tbody tr[data-ts]').forEach(function(r){
        if(!r.hidden) vis++;
      });
      var pressed = [];
      document.querySelectorAll('.view[data-view="audit"] .seg a[data-since]').forEach(function(a){
        if(a.getAttribute('aria-pressed') === 'true') pressed.push(a.textContent.trim());
      });
      out.push(seg[i].textContent.trim() + '=' + pressed.join(',') + ':vis' + vis);
    }
    var d = document.createElement('div');
    d.id = 'probe-result';
    d.textContent = 'TITLE_OK=' + (document.title.indexOf('服务端控制台') >= 0)
                  + '|SEG=' + seg.length + '|' + out.join('|');
    document.body.appendChild(d);
  }, 120);
});
</script>
"""
    p = tmp / "deliverable_probe.html"
    p.write_text(snap.replace("</body>", probe_js + "</body>"), encoding="utf-8")
    chrome = None
    for cand in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(cand).exists():
            chrome = cand
            break
    if not chrome:
        print("  SKIP  未找到 Chrome/Edge，跳过浏览器点击实测")
        return
    cmd = [chrome, "--headless", "--disable-gpu", "--no-sandbox",
           "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", f"--user-data-dir={tmp / 'chrome-profile-2'}",
           "--virtual-time-budget=4000", "--dump-dom", p.as_uri()]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=90, encoding="utf-8", errors="replace")
        dom = res.stdout
    except subprocess.TimeoutExpired:
        check("Chrome 在 90 秒内返回", False, "超时")
        return
    m = re.search(r'id="probe-result">([^<]*)<', dom)
    if not m:
        check("交付包快照页面仍完整（未跳到错误页）", False,
              "没有 probe-result 节点；DOM 前 200 字：" + dom[:200])
        return
    result = m.group(1)
    print(f"  INFO  浏览器回传: {result}")
    check("交付包快照标题仍是中文控制台（没有白屏/跳走）",
          "TITLE_OK=true" in result, result)
    check("交付包快照有 4 个档位可点击", "|SEG=4|" in result, result)
    for label, _, _ in RANGES:
        check(f"交付包快照「{label}」点击后选中态唯一",
              f"{label}={label}:" in result, result)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="hv-timerange-"))
    db = tmp / "server.db"
    make_db(db)
    try:
        section_a(db)
        section_b(db)
        probe = section_c_static(db, tmp)
        section_c_browser(probe, tmp)
        section_d_deliverable(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n结果：{_pass} 通过 / {_fail} 失败")
    return 1 if _fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
