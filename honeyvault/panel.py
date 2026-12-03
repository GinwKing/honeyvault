"""服务端控制台页面（中文，macOS 桌面应用风格）。

为什么要有它：FastAPI 自带的 /docs 是 Swagger UI，按钮和栏目（Try it out /
Execute / Parameters）是它自己写死的英文，没有中文语言包。答辩要投屏，必须全中文。

样式与桌面客户端同源：macOS 的语义令牌（windowBackground / controlBackground /
label / secondaryLabel / separator / systemBlue），亮暗双主题，靠"灰底 + 白卡片
+ 发丝线"分层，只有分组面板带一道极轻投影。两端口径一致，讲解时不需要切换语言。

界面结构（本版）：左侧侧边栏切换 5 个独立页面 —— 总览、账号表、密文版本链、
审计日志、登录设备。每个数据页自带左上角搜索栏（按关键词筛当前页）与右下角
分页控件。所有字段、KPI、说明、筛选条件、时间档位都保留，一行不删。

同一份渲染逻辑被两处使用：
    1. 服务端自带：GET /panel  （honeyvault/server/app.py 注册，exe 里也能用）
    2. 命令行工具：tools/server_panel.py（独立小服务，方便不启客户端时看）

只读：以只读方式打开 sqlite，不做任何写入。
"""
from __future__ import annotations

import base64
import html
import re
import socket
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from . import runtime

# 与 server/app.py 的 AUDIT_ACTIONS 保持一致。面板的下拉框只列这三个，
# 但 URL 可以手改，所以取参数时仍要按白名单过滤一遍。
AUDIT_ACTIONS = ("register", "login", "vault_push")

ACTION_CN = {
    "register": "注册账号",
    "login": "登录",
    "vault_push": "上传密文",
    "vault_pull": "拉取密文",
    "lock": "锁定账号",
    "device": "登记设备",
}

# 每个数据页一页显示多少行。真实后台常见档位，太小翻页太碎、太大又失去分页意义。
PER_PAGE = 10

# ------------------------------------------------------------------ 样式
# token 与 gui/style.py 的 THEMES 一一对应（同一套 oklch 换算来的 sRGB 值）。
# 暗色只覆盖变量，组件规则一行不改 —— 这是 shadcn 的核心约定。
CSS = """
*,*::before,*::after{box-sizing:border-box}
/* macOS 语义令牌：窗口灰底 + 白色分组卡片 + 发丝线 + 系统色。
   与桌面端 gui/style.py 的 THEMES 同一套取值，web 与 app 是同一个产品。 */
:root{
  --bg-desktop:#d9d9de;
  --bg-window:#f2f2f7;
  --bg-sidebar:rgba(236,236,241,.85);
  --card:#ffffff;
  --inset:#f7f7f9;
  --fg:#1d1d1f; --fg-2:#6e6e73; --fg-3:#a1a1a6;
  --sep:rgba(60,60,67,.10);
  --sep-strong:rgba(60,60,67,.18);
  --accent:#0a7aff; --accent-fg:#fff; --accent-press:#0a6fe6;
  --accent-soft:rgba(10,122,255,.10);
  --success:#248a3d; --success-bg:rgba(52,199,89,.14);
  --warning:#c93400; --warning-bg:rgba(255,159,10,.16);
  --danger:#d70015;  --danger-bg:rgba(255,59,48,.12);
  --gray-bg:rgba(118,118,128,.12);
  --row-hover:rgba(10,122,255,.045);
  --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 24px rgba(0,0,0,.06);
  --radius:12px; --radius-sm:7px;
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","SF Pro Display",
         "PingFang SC","Microsoft YaHei UI","Microsoft YaHei","Segoe UI",sans-serif;
  --mono:"SF Mono",ui-monospace,"Cascadia Mono",Consolas,monospace;
  --arrow:url("data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23a1a1a6' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4.5 6.5L8 10l3.5-3.5'/%3E%3C/svg%3E");
}
@media (prefers-color-scheme: dark){
  :root{
    --bg-desktop:#0f0f10;
    --bg-window:#1c1c1e;
    --bg-sidebar:rgba(40,40,43,.85);
    --card:#2c2c2e;
    --inset:#262628;
    --fg:#f5f5f7; --fg-2:#a1a1a6; --fg-3:#8e8e93;
    --sep:rgba(255,255,255,.10);
    --sep-strong:rgba(255,255,255,.16);
    --accent:#0a84ff; --accent-press:#0a76e0;
    --accent-soft:rgba(10,132,255,.16);
    --success:#30d158; --success-bg:rgba(48,209,88,.16);
    --warning:#ff9f0a; --warning-bg:rgba(255,159,10,.16);
    --danger:#ff6961;  --danger-bg:rgba(255,69,58,.16);
    --gray-bg:rgba(118,118,128,.24);
    --row-hover:rgba(10,132,255,.10);
    --shadow:0 1px 2px rgba(0,0,0,.30),0 8px 24px rgba(0,0,0,.28);
    --arrow:url("data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%238e8e93' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4.5 6.5L8 10l3.5-3.5'/%3E%3C/svg%3E");
  }
}
html,body{height:100%;overflow:hidden}
body{
  /* 铺满视口：不再留桌面灰边，窗口壳直接贴合浏览器四边 */
  margin:0;padding:0;background:var(--bg-desktop);color:var(--fg);
  font:13px/1.55 var(--font);-webkit-font-smoothing:antialiased;
  display:flex;justify-content:center;align-items:flex-start;
}
a{color:inherit}
h1,h2,p,ul{margin:0}
ul{padding-left:1.1em}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
.sr-only{
  position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;
  clip:rect(0,0,0,0);white-space:nowrap;border:0;
}

/* ===== 窗口壳：一台 Mac 窗口 ===== */
.wrap{width:100%;display:flex;justify-content:center}
.window{
  width:100%;max-width:none;height:100vh;min-height:0;
  background:var(--bg-window);border-radius:0;box-shadow:none;
  display:grid;grid-template-columns:224px minmax(0,1fr);
  grid-template-rows:52px minmax(0,1fr);overflow:hidden;
}

/* ===== 标题栏 ===== */
.titlebar{
  grid-column:1/-1;height:52px;
  display:flex;align-items:center;gap:16px;padding:0 18px;
  background:var(--bg-sidebar);
  backdrop-filter:saturate(180%) blur(20px);
  -webkit-backdrop-filter:saturate(180%) blur(20px);
  border-bottom:.5px solid var(--sep-strong);
}
.traffic{display:flex;gap:8px;flex:none}
.traffic i{width:12px;height:12px;border-radius:50%;display:block}
.t-red{background:#ff5f57}.t-yel{background:#febc2e}.t-grn{background:#28c840}
.crumb{font-size:13px;font-weight:500;color:var(--fg-2);letter-spacing:-.01em;white-space:nowrap}
.crumb b{color:var(--fg);font-weight:600}
.titlebar .spacer,.card-head .spacer{flex:1}
.stamp{font-size:11px;color:var(--fg-3);font-variant-numeric:tabular-nums;white-space:nowrap}

/* ===== 侧栏：点击切换独立页面 ===== */
.sidebar{
  background:var(--bg-sidebar);
  backdrop-filter:saturate(180%) blur(20px);
  -webkit-backdrop-filter:saturate(180%) blur(20px);
  border-right:.5px solid var(--sep-strong);
  padding:14px 12px;overflow:auto;
}
.brand{display:flex;align-items:center;gap:9px;padding:4px 8px 18px}
.brand .logo{
  width:28px;height:28px;border-radius:8px;background:var(--fg);
  display:grid;place-items:center;flex:none;
}
.brand .logo svg{width:18px;height:18px;display:block}
.brand .logo .lg-plate{fill:var(--card)}
.brand .logo .lg-hole{fill:var(--fg)}
.brand span{font-size:14px;font-weight:600;letter-spacing:-.02em;color:var(--fg)}
.nav-group{margin-bottom:18px}
.nav-label{font-size:11px;font-weight:600;color:var(--fg-3);padding:0 10px 6px}
.nav-item{
  display:flex;align-items:center;gap:9px;height:30px;padding:0 10px;
  margin-bottom:2px;border-radius:var(--radius-sm);
  font-size:13px;color:var(--fg);text-decoration:none;
  transition:background .15s ease;
}
.nav-item svg{width:16px;height:16px;color:var(--fg-2);flex:none}
.nav-item:hover{background:rgba(118,118,128,.14)}
.nav-item.active{background:var(--accent);color:var(--accent-fg)}
.nav-item.active svg{color:var(--accent-fg)}
.nav-item.active:hover{background:var(--accent)}
/* 侧栏计数徽标：真实管理后台里每个导航项都能看到有多少条 */
.nav-count{
  margin-left:auto;font-size:10.5px;color:var(--fg-3);
  font-variant-numeric:tabular-nums;background:var(--gray-bg);
  border-radius:9px;padding:1px 7px;min-width:22px;text-align:center;
}
.nav-item.active .nav-count{background:rgba(255,255,255,.24);color:var(--accent-fg)}
/* 内联 SVG 只写路径，描边与颜色统一在这里注入 */
.nav-item svg,.btn svg,.c-icon svg,.search svg{fill:none;stroke:currentColor;
  stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}

/* ===== 主内容 ===== */
.main{overflow:auto;overscroll-behavior:contain;padding:26px 30px 40px;scroll-behavior:smooth}
.main::-webkit-scrollbar,.sidebar::-webkit-scrollbar{width:10px}
.main::-webkit-scrollbar-thumb,.sidebar::-webkit-scrollbar-thumb{
  background:rgba(0,0,0,.16);border-radius:10px;
  border:3px solid transparent;background-clip:padding-box;
}
@media (prefers-color-scheme: dark){
  .main::-webkit-scrollbar-thumb,.sidebar::-webkit-scrollbar-thumb{
    background:rgba(255,255,255,.20);background-clip:padding-box;
  }
}
.page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:16px}
.page-head h1{font-size:26px;font-weight:700;letter-spacing:-.03em;line-height:1.1}
.page-head p{font-size:12px;color:var(--fg-2);margin-top:5px}

/* ===== 视图容器：同一时刻只显示一页 ===== */
.view[hidden]{display:none}
.view{animation:fade .18s ease}
@keyframes fade{from{opacity:.55}to{opacity:1}}
@media (prefers-reduced-motion:reduce){.view{animation:none}}

/* ===== 工具条：左上角搜索框 ===== */
.toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px}
.search{position:relative;flex:none;width:min(340px,100%)}
.search svg{
  position:absolute;left:10px;top:50%;transform:translateY(-50%);
  width:15px;height:15px;color:var(--fg-3);pointer-events:none;
}
.search input{
  width:100%;height:32px;padding:0 30px 0 32px;
  font-family:inherit;font-size:12.5px;color:var(--fg);
  background:var(--card);border:.5px solid var(--sep-strong);
  border-radius:var(--radius-sm);outline:none;
  transition:border-color .15s ease,box-shadow .15s ease;
}
.search input::-webkit-search-cancel-button{display:none}
.search input::placeholder{color:var(--fg-3)}
.search input:hover{border-color:var(--fg-3)}
.search input:focus-visible{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.search .clear{
  position:absolute;right:6px;top:50%;transform:translateY(-50%);
  width:20px;height:20px;border:0;background:transparent;color:var(--fg-3);
  cursor:pointer;border-radius:50%;font-size:15px;line-height:1;display:none;
  padding:0;
}
.search .clear:hover{background:var(--gray-bg);color:var(--fg)}
.search.has-value .clear{display:block}
.toolbar-note{font-size:11.5px;color:var(--fg-3);font-variant-numeric:tabular-nums}
.toolbar .seg{margin-left:auto}

/* 时间范围：四段链接，服务端按 since 过滤；静态快照下由脚本就地筛选 */
.seg{display:inline-flex;background:rgba(118,118,128,.12);border-radius:var(--radius-sm);padding:2px;flex:none}
.seg a{
  padding:5px 12px;border-radius:6px;font-size:12px;text-decoration:none;
  color:var(--fg);white-space:nowrap;transition:background .15s ease;
}
.seg a:hover{background:rgba(255,255,255,.55)}
.seg a[aria-pressed="true"]{background:var(--card);box-shadow:0 1px 3px rgba(0,0,0,.12);font-weight:500}
@media (prefers-color-scheme: dark){
  .seg a:hover{background:rgba(255,255,255,.10)}
  .seg a[aria-pressed="true"]{background:rgba(255,255,255,.16);box-shadow:none}
}

/* ===== KPI（总览页） ===== */
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.kpi{background:var(--card);border-radius:var(--radius);padding:16px 18px;box-shadow:var(--shadow)}
.kpi .k-label{display:flex;align-items:center;gap:6px;font-size:11px;font-weight:600;color:var(--fg-2)}
.kpi .k-label i{width:7px;height:7px;border-radius:50%;flex:none}
.kpi .k-num{
  margin-top:8px;font-size:30px;font-weight:700;line-height:1;
  letter-spacing:-.04em;font-variant-numeric:tabular-nums;color:var(--fg);
}
.kpi .k-num small{margin-left:3px;font-size:14px;font-weight:500;color:var(--fg-3);letter-spacing:0}
.kpi-note{margin:10px 2px 22px;font-size:11px;color:var(--fg-3);line-height:1.6}

/* ===== 分组卡片：每个数据页一张常驻卡片 ===== */
.card{
  background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);
  margin-bottom:18px;overflow:hidden;
}
.card-head{
  display:flex;align-items:center;gap:11px;padding:16px 18px 14px;
  border-bottom:.5px solid var(--sep);
}
.c-icon{
  width:30px;height:30px;border-radius:8px;flex:none;display:grid;place-items:center;
  background:var(--accent-soft);color:var(--accent);
}
.c-icon svg{width:17px;height:17px}
.c-icon.g{background:var(--success-bg);color:var(--success)}
.c-icon.o{background:var(--warning-bg);color:var(--warning)}
.c-icon.n{background:var(--gray-bg);color:var(--fg-2)}
.c-title{font-size:15px;font-weight:600;letter-spacing:-.01em;color:var(--fg)}
.c-desc{font-size:11.5px;color:var(--fg-2);margin-top:2px}
.card-meta{font-size:11px;color:var(--fg-3);white-space:nowrap;font-variant-numeric:tabular-nums}
.card-body{position:relative}

/* ===== 表格：固定布局 + 省略号，列永远裁不到 ===== */
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:12.5px}
#view-accounts table{min-width:740px}
#view-vaults table{min-width:560px}
#view-audit table{min-width:760px}
#view-devices table{min-width:560px}
thead th{
  padding:9px 18px;text-align:left;white-space:nowrap;
  font-size:11px;font-weight:600;color:var(--fg-2);
  background:var(--inset);border-top:.5px solid var(--sep);
  border-bottom:.5px solid var(--sep);
  overflow:hidden;text-overflow:ellipsis;
}
tbody td{
  padding:11px 18px;color:var(--fg);border-bottom:.5px solid var(--sep);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}
tbody tr:last-child td{border-bottom:0}
tbody tr{transition:background .15s ease}
tbody tr:hover{background:var(--row-hover)}
tr[hidden]{display:none}
th.r,td.r{text-align:right}
.mono{font-family:var(--mono);font-size:11.5px;color:var(--fg-2);letter-spacing:-.01em}
.num{font-variant-numeric:tabular-nums}
.dim{color:var(--fg-3)}
.empty{padding:26px 12px;text-align:center;color:var(--fg-3);font-size:12px}
.no-hit{padding:26px 12px;text-align:center;color:var(--fg-3);font-size:12px}
.no-hit[hidden]{display:none}

/* ===== 状态标签：只表达语义 ===== */
.tag{
  display:inline-flex;align-items:center;gap:5px;padding:3px 9px;
  border-radius:20px;font-size:11px;font-weight:500;white-space:nowrap;
}
.tag i{width:6px;height:6px;border-radius:50%;flex:none}
.tag.green{background:var(--success-bg);color:var(--success)}
.tag.green i{background:var(--success)}
.tag.orange{background:var(--warning-bg);color:var(--warning)}
.tag.orange i{background:var(--warning)}
.tag.red{background:var(--danger-bg);color:var(--danger)}
.tag.red i{background:var(--danger)}
.tag.gray{background:var(--gray-bg);color:var(--fg-2)}
.tag.gray i{display:none}

/* ===== 筛选栏：原生表单，30px 统一高度 ===== */
.filterbar{
  display:flex;align-items:center;gap:9px;flex-wrap:wrap;
  padding:12px 18px;background:var(--inset);border-bottom:.5px solid var(--sep);
}
.filterbar label{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}
.filterbar select,.filterbar input[type="date"]{
  height:30px;min-width:128px;padding:0 28px 0 10px;
  font-family:inherit;font-size:12px;color:var(--fg);
  background:var(--card) var(--arrow) no-repeat right 8px center/13px 13px;
  border:.5px solid var(--sep-strong);border-radius:var(--radius-sm);
  appearance:none;-webkit-appearance:none;outline:none;
  transition:border-color .15s ease,box-shadow .15s ease;
}
.filterbar input[type="date"]{min-width:148px;padding-right:8px;background-image:none}
.filterbar select:hover,.filterbar input[type="date"]:hover{border-color:var(--fg-3)}
.filterbar select:focus-visible,.filterbar input[type="date"]:focus-visible{
  border-color:var(--accent);box-shadow:0 0 0 3px rgba(10,122,255,.20);
}
.btn{
  height:30px;padding:0 16px;border-radius:var(--radius-sm);
  white-space:nowrap;flex:none;
  font-family:inherit;font-size:12px;font-weight:500;
  border:.5px solid var(--sep-strong);background:var(--card);color:var(--fg);
  text-decoration:none;display:inline-flex;align-items:center;gap:5px;
  cursor:pointer;transition:background .15s ease,border-color .15s ease;
}
.btn:hover{background:var(--inset)}
.btn:active{background:rgba(118,118,128,.16)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-fg)}
.btn.primary:hover{background:var(--accent-press);border-color:var(--accent-press)}
.filterbar .note{margin-left:auto;font-size:11px;color:var(--fg-3);font-variant-numeric:tabular-nums}

/* ===== 页脚：左侧计数，右下角分页切换 ===== */
.foot{
  display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:10px 18px;border-top:.5px solid var(--sep);
  font-size:11px;color:var(--fg-3);font-variant-numeric:tabular-nums;
}
.pager{display:inline-flex;align-items:center;gap:4px}
.pager button{
  min-width:28px;height:26px;padding:0 8px;
  font-family:inherit;font-size:11.5px;color:var(--fg);
  background:var(--card);border:.5px solid var(--sep-strong);
  border-radius:6px;cursor:pointer;
  display:inline-flex;align-items:center;justify-content:center;
  transition:background .15s ease,border-color .15s ease;
}
.pager button:hover:not(:disabled){background:var(--inset);border-color:var(--fg-3)}
.pager button:disabled{opacity:.38;cursor:default}
.pager button[aria-current="page"]{
  background:var(--accent);border-color:var(--accent);color:var(--accent-fg);font-weight:600;
}
.pager .ellipsis{padding:0 2px;color:var(--fg-3)}

/* ===== 提示卡片 / 页脚 ===== */
.notice{
  background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);
  padding:16px 18px;margin-bottom:18px;
}
.notice-head{display:flex;align-items:center;gap:11px;margin-bottom:6px}
.notice h2{font-size:15px;font-weight:600;letter-spacing:-.01em}
.notice li{margin-top:5px;font-size:12px;color:var(--fg-2);line-height:1.7}
.notice b{color:var(--fg);font-weight:600}
.db-line{margin-top:4px;font-size:11px;color:var(--fg-3);word-break:break-all}
.db-line code{font-family:var(--mono);font-size:11px}

/* ===== 响应式 ===== */
@media (max-width:1100px){
  .window{grid-template-columns:200px minmax(0,1fr)}
  .main{padding:22px 24px 32px}
}
@media (max-width:900px){
  /* 侧栏收窄成图标条，但绝不能隐藏 —— 隐藏就等于没有页面切换了 */
  .window{grid-template-columns:64px minmax(0,1fr)}
  .sidebar{padding:14px 8px}
  .brand{justify-content:center;padding:4px 0 18px}
  .brand span,.nav-label,.nav-item .nav-text,.nav-count{display:none}
  .nav-item{justify-content:center;padding:0}
  .nav-item svg{width:18px;height:18px}
  .kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
  .main{padding:22px 20px 32px}
}
@media (max-width:620px){
  .kpis{grid-template-columns:minmax(0,1fr)}
  .page-head{flex-direction:column;align-items:flex-start}
  .filterbar .note{margin-left:0;width:100%}
  .card-meta{display:none}
  .toolbar .seg{margin-left:0}
}
@media (prefers-reduced-motion:reduce){
  *{transition:none!important;scroll-behavior:auto!important}
}
"""

# 页面脚本：侧栏切换 / 关键词搜索 / 分页 / 审计筛选，全部事件委托到 document，
# 这样 5 秒局部刷新替换 #console 之后不需要重新绑定任何监听器。
JS = """
(function(){
  var box = document.getElementById('console');
  if(!box) return;

  // 静态快照（file:// 或导出的 data-static 页）没有后端：所有交互就地完成，
  // 不能 fetch /panel?fragment=1（file:// 下会被解析成盘根路径）。
  var STATIC = (document.body && document.body.getAttribute('data-static') === '1')
            || location.protocol === 'file:';
  var PER = 10;
  var VIEWS = ['overview','accounts','vaults','audit','devices'];
  var LABEL = {overview:'服务端数据', accounts:'账号表', vaults:'密文版本链',
               audit:'审计日志', devices:'登录设备'};
  var state = {view:'overview', page:1, q:''};
  var auditState = {since:'', action:'', ok:''};

  function nodes(sel, root){
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function P(){
    try { return new URLSearchParams(location.search); }
    catch(e){ return new URLSearchParams(); }
  }
  function readUrl(){
    var p = P();
    var v = p.get('view')
         || ((p.get('since') || p.get('action') || p.get('ok')) ? 'audit' : 'overview');
    if(VIEWS.indexOf(v) < 0) v = 'overview';
    state.view = v;
    state.q = p.get('q') || '';
    state.page = 1;
    auditState.since = p.get('since') || '';
    auditState.action = p.get('action') || '';
    auditState.ok = p.get('ok') || '';
  }

  function setActiveNav(){
    nodes('[data-nav-view]', box).forEach(function(a){
      var on = a.getAttribute('data-nav-view') === state.view;
      a.classList.toggle('active', on);
      if(on) a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    });
  }

  function syncSearchBoxes(){
    nodes('.search', box).forEach(function(s){
      var i = s.querySelector('input');
      s.classList.toggle('has-value', !!(i && i.value));
    });
  }

  function showView(v, keep){
    if(VIEWS.indexOf(v) < 0) return;
    state.view = v;
    if(!keep){ state.page = 1; state.q = ''; }
    nodes('.view', box).forEach(function(s){
      s.hidden = s.getAttribute('data-view') !== v;
    });
    setActiveNav();
    var crumb = box.querySelector('#crumb-current');
    if(crumb) crumb.textContent = LABEL[v];
    // 切页时清空所有搜索框：只清目标页会留下"别的页面还显示着旧关键词、
    // 但 state.q 已清空"的不一致状态。
    if(!keep){
      nodes('.search input', box).forEach(function(i){ i.value = ''; });
    }
    syncSearchBoxes();
    if(!keep){
      var main = box.querySelector('.main');
      if(main) main.scrollTop = 0;
    }
    applyFilters();
  }

  // 当前页命中「关键词 + 审计筛选」的行。真实 /panel 下 SQL 已按 since/action/ok
  // 过滤过一遍，这里再按同一状态过一遍结果一致，不会重复丢数据。
  function rowHits(v){
    var view = box.querySelector('.view[data-view="' + v + '"]');
    if(!view) return [];
    var q = state.q.toLowerCase();
    return nodes('tbody tr[data-row="1"]', view).filter(function(r){
      if(q && (r.getAttribute('data-search') || '').indexOf(q) < 0) return false;
      if(v === 'audit'){
        var ts = r.getAttribute('data-ts') || '',
            ac = r.getAttribute('data-action') || '',
            ok = r.getAttribute('data-ok') || '';
        if(auditState.since && ts.slice(0,10) < auditState.since) return false;
        if(auditState.action && ac !== auditState.action) return false;
        if(auditState.ok && ok !== auditState.ok) return false;
      }
      return true;
    });
  }

  function renderPager(v, pages){
    var p = box.querySelector('.pager[data-pager="' + v + '"]');
    if(!p) return;
    var cur = state.page, list = [];
    function add(n){ if(list.indexOf(n) < 0 && n >= 1 && n <= pages) list.push(n); }
    add(1);
    add(cur - 1); add(cur); add(cur + 1);
    add(pages);
    list.sort(function(a,b){ return a - b; });
    var html = '<button type="button" data-page="prev" aria-label="上一页"'
             + (cur <= 1 ? ' disabled' : '') + '>‹</button>';
    var last = 0;
    list.forEach(function(n){
      if(n - last > 1) html += '<span class="ellipsis">…</span>';
      html += '<button type="button" data-page="' + n + '"'
            + (n === cur ? ' aria-current="page"' : '') + '>' + n + '</button>';
      last = n;
    });
    html += '<button type="button" data-page="next" aria-label="下一页"'
          + (cur >= pages ? ' disabled' : '') + '>›</button>';
    p.innerHTML = html;
  }

  function applyFilters(){
    var v = state.view;
    var view = box.querySelector('.view[data-view="' + v + '"]');
    if(!view || v === 'overview') return;
    var all = nodes('tbody tr[data-row="1"]', view);
    var hits = rowHits(v);
    var total = hits.length;
    var pages = Math.max(1, Math.ceil(total / PER));
    if(state.page > pages) state.page = pages;
    var start = (state.page - 1) * PER, end = Math.min(start + PER, total);
    all.forEach(function(r){
      var i = hits.indexOf(r);
      r.hidden = !(i >= start && i < end);
    });
    // 库本身为空 vs 搜索/筛选后没有命中，文案要区分
    var emptyRow = view.querySelector('tr[data-row="empty"]');
    if(emptyRow) emptyRow.hidden = total > 0 || all.length > 0;
    var noHit = view.querySelector('[data-no-hit]');
    if(noHit) noHit.hidden = total > 0;
    var info = view.querySelector('.foot-info');
    if(info) info.textContent = total
      ? ('显示 ' + (start + 1) + '–' + end + ' / 共 ' + total + ' 条') : '0 条';
    var note = view.querySelector('.toolbar-note');
    if(note) note.textContent = total ? ('共 ' + total + ' 条记录') : '无匹配记录';
    renderPager(v, pages);
    nodes('.seg a[data-since]', view).forEach(function(a){
      a.setAttribute('aria-pressed',
        (a.getAttribute('data-since') || '') === auditState.since ? 'true' : 'false');
    });
    var form = view.querySelector('form.filterbar');
    if(form){
      ['action','ok','since'].forEach(function(k){
        var el = form.querySelector('[name="' + k + '"]');
        if(el) el.value = (k === 'since') ? auditState.since
                        : (k === 'ok' ? auditState.ok : auditState.action);
      });
    }
    syncSearchBoxes();
  }

  // ---------------------------------------------------------------- 交互
  // 全部委托到 document：5 秒局部刷新换掉 #console 之后依然有效。
  document.addEventListener('click', function(e){
    if(e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    var t = e.target;
    if(!t.closest) return;

    // 「刷新」按钮：重载当前文档，保留 query 里的筛选条件。
    var rf = t.closest('a[data-refresh]');
    if(rf){ e.preventDefault(); location.reload(); return; }

    // 清除搜索
    var cl = t.closest('[data-clear]');
    if(cl){
      e.preventDefault();
      var s = cl.closest('.search'), inp = s && s.querySelector('input');
      if(inp){
        inp.value = ''; state.q = ''; state.page = 1;
        syncSearchBoxes(); applyFilters(); inp.focus();
      }
      return;
    }

    // 分页
    var pb = t.closest('.pager button[data-page]');
    if(pb){
      if(pb.disabled) return;
      var pager = pb.closest('.pager'), v = pager.getAttribute('data-pager');
      if(v !== state.view) return;
      var d = pb.getAttribute('data-page');
      var pages = Math.max(1, Math.ceil(rowHits(v).length / PER));
      if(d === 'prev') state.page = Math.max(1, state.page - 1);
      else if(d === 'next') state.page = Math.min(pages, state.page + 1);
      else state.page = parseInt(d, 10) || 1;
      applyFilters();
      var m = box.querySelector('.main');
      if(m) m.scrollTop = 0;
      return;
    }

    // 侧栏导航：静态快照就地切页；真实 /panel 让 href="?view=..." 正常导航
    var nav = t.closest('[data-nav-view]');
    if(nav){
      if(STATIC){ e.preventDefault(); showView(nav.getAttribute('data-nav-view')); }
      return;
    }

    // 时间档位：静态快照就地筛；真实 /panel 导航到服务端走 SQL 白名单过滤
    var seg = t.closest('.seg a[data-since]');
    if(seg){
      if(!STATIC) return;
      e.preventDefault();
      auditState.since = seg.getAttribute('data-since') || '';
      state.page = 1;
      applyFilters();
      return;
    }

    // 侧栏之外的页内锚点（保留原有跳转能力）
    var a = t.closest('a[href^="#"]');
    if(a){
      var id = a.getAttribute('href').slice(1);
      if(!id) return;
      e.preventDefault();
      var target = document.getElementById(id);
      var main = box.querySelector('.main');
      if(target && main){
        var top = target.getBoundingClientRect().top - main.getBoundingClientRect().top
                + main.scrollTop - 12;
        main.scrollTo({top: Math.max(top, 0), behavior: 'auto'});
      }
      if(history.replaceState) history.replaceState(null, '', '#' + id);
    }
  });

  // 关键词搜索：按当前页的 data-search 过滤，不影响其他页面
  document.addEventListener('input', function(e){
    var inp = e.target.closest && e.target.closest('.search input');
    if(!inp) return;
    state.q = inp.value.trim();
    state.page = 1;
    syncSearchBoxes();
    applyFilters();
  });

  // 审计筛选表单：静态快照就地筛；真实 /panel 走 GET 导航（服务端 SQL 过滤）
  document.addEventListener('submit', function(e){
    var form = e.target.closest && e.target.closest('form.filterbar');
    if(!form || !STATIC) return;
    e.preventDefault();
    ['action','ok','since'].forEach(function(k){
      var el = form.querySelector('[name="' + k + '"]');
      var val = el ? el.value : '';
      if(k === 'action') auditState.action = val;
      else if(k === 'ok') auditState.ok = val;
      else auditState.since = val;
    });
    state.page = 1;
    applyFilters();
  });

  readUrl();
  showView(state.view, true);   // keep：保留 URL 里带来的搜索词

  // ---------------------------------------------------------------- 局部刷新
  // 只有真实服务端才有后端可轮询。替换 DOM 前后把 view / 页码 / 关键词 /
  // 滚动位置全部存下来再恢复，用户正翻到第 3 页时不会被弹回第 1 页。
  if(!STATIC && window.fetch){
    var hidden = false;
    document.addEventListener('visibilitychange', function(){ hidden = document.hidden; });
    setInterval(function(){
      if(hidden) return;
      var saved = {v:state.view, p:state.page, q:state.q,
                   as:auditState.since, aa:auditState.action, ao:auditState.ok};
      var m0 = box.querySelector('.main'), sc = m0 ? m0.scrollTop : 0;
      var qs = location.search ? '&' + location.search.slice(1) : '';
      // 相对当前文档：页面可能挂在 /panel，也可能挂在子路径下
      fetch('?fragment=1' + qs, {cache:'no-store'})
        .then(function(r){ return r.ok ? r.text() : Promise.reject(r.status); })
        .then(function(markup){
          box.outerHTML = markup;
          box = document.getElementById('console');
          state.view = saved.v; state.page = saved.p; state.q = saved.q;
          auditState.since = saved.as; auditState.action = saved.aa;
          auditState.ok = saved.ao;
          nodes('.view', box).forEach(function(s){
            s.hidden = s.getAttribute('data-view') !== saved.v;
          });
          setActiveNav();
          var crumb = box.querySelector('#crumb-current');
          if(crumb) crumb.textContent = LABEL[saved.v] || '服务端数据';
          var inp = box.querySelector('.view[data-view="' + saved.v + '"] .search input');
          if(inp) inp.value = saved.q;
          syncSearchBoxes();
          applyFilters();
          var m1 = box.querySelector('.main');
          if(m1) m1.scrollTop = sc;
        })
        .catch(function(){ /* 服务端重启瞬间会失败，下一个周期自动恢复 */ });
    }, 5000);
  }
})();
""".strip()

# 品牌标识：蜂窝一格 + 锁孔。与 assets/logo.svg、exe 图标、桌面端同一个图形。
LOGO_MARK = (
    '<svg viewBox="0 0 256 256" role="img" aria-label="HoneyVault">'
    '<rect width="256" height="256" rx="56" fill="#171717"/>'
    '<polygon points="128,44 200.7,86 200.7,170 128,212 55.3,170 55.3,86" fill="#fafafa"/>'
    '<circle cx="128" cy="112" r="27" fill="#171717"/>'
    '<path d="M115 130h26l8 42h-42z" fill="#171717"/></svg>'
)
FAVICON = ("data:image/svg+xml;base64,"
           + base64.b64encode(LOGO_MARK.encode("utf-8")).decode("ascii"))

ICON_REFRESH = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
                '<path d="M13 8a5 5 0 01-8.5 3.6M3 8a5 5 0 018.5-3.6"/>'
                '<path d="M11.5 2.6v2.2h-2.2M4.5 13.4v-2.2h2.2"/></svg>')
ICON_DOC = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
            '<path d="M4 2.5h5l3 3v8H4z"/><path d="M9 2.5v3h3"/>'
            '<path d="M6 8.5h4M6 11h4"/></svg>')
ICON_SEARCH = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
               '<circle cx="7.2" cy="7.2" r="4.2"/>'
               '<path d="M10.4 10.4L13.5 13.5"/></svg>')

# 分组卡片抬头的小图标：与桌面端 icons.py 同一套 16 视框 / 1.5 描边线性风格
ICON_USER = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
             '<circle cx="8" cy="5.6" r="2.6"/>'
             '<path d="M2.9 13.4c0-2.5 2.3-3.9 5.1-3.9s5.1 1.4 5.1 3.9"/></svg>')
ICON_LAYERS = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
               '<path d="M8 2.8l5.2 2.6L8 8 2.8 5.4 8 2.8z"/>'
               '<path d="M2.8 8.4L8 11l5.2-2.6"/></svg>')
ICON_CLOCK = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
              '<circle cx="8" cy="8" r="5.3"/><path d="M8 4.9V8l2.3 1.5"/></svg>')
ICON_MONITOR = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
                '<rect x="2.4" y="3.4" width="11.2" height="7.2" rx="1.1"/>'
                '<path d="M6.2 13h3.6M8 10.6V13"/></svg>')
ICON_INFO = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
             '<circle cx="8" cy="8" r="5.5"/><path d="M8 7.2v4"/>'
             '<path d="M8 5.2v.1"/></svg>')
ICON_ALERT = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
              '<path d="M8 2.8l5.4 9.4H2.6L8 2.8z"/><path d="M8 6.6v2.6"/>'
              '<path d="M8 11v.1"/></svg>')
ICON_SERVER = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
               '<rect x="2.5" y="2.5" width="11" height="4" rx="1"/>'
               '<rect x="2.5" y="9.5" width="11" height="4" rx="1"/>'
               '<circle cx="5" cy="4.5" r=".7" fill="currentColor" stroke="none"/>'
               '<circle cx="5" cy="11.5" r=".7" fill="currentColor" stroke="none"/></svg>')
ICON_SHIELD = ('<svg viewBox="0 0 16 16" aria-hidden="true">'
               '<path d="M8 1.8l5 2v3.4c0 3.2-2.1 5.6-5 7-2.9-1.4-5-3.8-5-7V3.8z"/>'
               '<path d="M5.8 8l1.5 1.5 3-3"/></svg>')

# 品牌标识：蜂窝一格 + 锁孔。fill 交给 CSS（浅色主题下是深底浅纹，暗色反过来）
LOGO_GLYPH = ('<svg viewBox="0 0 256 256" aria-hidden="true">'
              '<polygon class="lg-plate" '
              'points="128,44 200.7,86 200.7,170 128,212 55.3,170 55.3,86"/>'
              '<circle class="lg-hole" cx="128" cy="112" r="27"/>'
              '<path class="lg-hole" d="M115 130h26l8 42h-42z"/></svg>')


def probe(port: int = 8765) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        return s.connect_ex(("127.0.0.1", port)) == 0


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def _cap(caption: str) -> str:
    return f"<caption class=\"sr-only\">{esc(caption)}</caption>" if caption else ""


def _head(head) -> str:
    cells = []
    for h in head:
        label, cls = h if isinstance(h, tuple) else (h, "")
        attr = f' class="{cls}"' if cls else ""
        cells.append(f'<th scope="col"{attr}>{esc(label)}</th>')
    return "<tr>" + "".join(cells) + "</tr>"


def table(head, body, empty: str, *, caption: str = "",
          cols: Optional[list[str]] = None) -> str:
    """表格。head 里的元素可以是字符串，也可以是 (文案, 附加 class)。

    cols 是每列的宽度（px 或 % 字符串，None 表示吃剩余空间）。固定列宽 +
    单元格省略号，才能保证窄屏也不会把某一列裁掉。
    空态行带 data-row="empty"，由脚本决定是显示"库为空"还是"无匹配"。
    """
    colgroup = ""
    if cols:
        colgroup = "<colgroup>" + "".join(
            f'<col style="width:{c}">' if c else "<col>" for c in cols) + "</colgroup>"
    rows = "".join(body) if body else (
        f'<tr data-row="empty"><td class="empty" colspan="{len(head)}">'
        f'{esc(empty)}</td></tr>')
    return (f'<div class="table-wrap"><table>{_cap(caption)}{colgroup}'
            f"<thead>{_head(head)}</thead><tbody>{rows}</tbody></table></div>"
            f'<div class="no-hit" data-no-hit hidden>没有符合条件的记录</div>')


def _audit_where(action: str = "", ok: str = "", since: str = "") -> tuple[str, list]:
    """把面板的筛选条件拼成 WHERE。

    和接口一样走白名单：`select` 的选项拦不住手工构造的 URL，
    所以服务端必须自己再校验一次，参数一律走占位符。
    """
    clauses: list[str] = []
    args: list = []
    if action in AUDIT_ACTIONS:
        clauses.append("action=?")
        args.append(action)
    if ok in ("0", "1"):
        clauses.append("ok=?")
        args.append(int(ok))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", since or ""):
        clauses.append("ts>=?")
        args.append(since + " 00:00:00")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, args


def read_db(db: Path, filters: Optional[dict] = None) -> dict:
    """只读打开 server.db。审计日志不再 LIMIT 25 —— 拆成独立页面后由前端
    分页覆盖全部数据，"所有字段与内容不得删减"要求拿到全量而不是前 25 条。
    """
    out: dict = {"users": [], "vaults": [], "audit": [], "devices": [],
                 "audit_total": 0, "size": 0, "err": ""}
    if not db.exists():
        out["err"] = f"数据库还不存在：{db}"
        return out
    out["size"] = db.stat().st_size
    f = filters or {}
    try:
        with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            out["users"] = [dict(r) for r in conn.execute(
                "SELECT id, login_id, substr(auth_hash,1,20) AS h, fail_count, "
                "CAST(locked_until AS INT) AS lu, created_at FROM users ORDER BY id")]
            out["vaults"] = [dict(r) for r in conn.execute(
                "SELECT user_id, version, length(blob) AS size, updated_at "
                "FROM vaults ORDER BY user_id, version")]
            where, args = _audit_where(
                action=f.get("action", ""), ok=f.get("ok", ""),
                since=f.get("since", ""))
            out["audit"] = [dict(r) for r in conn.execute(
                "SELECT action, login_id, detail, ok, ts FROM audit" + where +
                " ORDER BY id DESC", args)]
            out["devices"] = [dict(r) for r in conn.execute(
                "SELECT user_id, name, last_seen FROM devices ORDER BY user_id")]
            out["audit_total"] = conn.execute(
                "SELECT COUNT(*) FROM audit" + where, args).fetchone()[0]
    except sqlite3.Error as exc:
        out["err"] = f"读取失败：{exc}"
    return out


# ------------------------------------------------------------------ 渲染

def _filters_form(action: str = "", ok: str = "", since: str = "") -> str:
    """审计日志的筛选条。原生 form + GET，不依赖 JS，键盘可达。

    hidden view=audit 是必须的：GET 提交会丢弃原有 query，
    不带它的话点「筛选」会跳回默认的总览页。
    """
    def opt(value: str, label: str, current: str) -> str:
        sel = " selected" if value == current else ""
        return f'<option value="{esc(value)}"{sel}>{esc(label)}</option>'

    actions = [opt("", "全部动作", action)]
    actions += [opt(k, ACTION_CN.get(k, k), action) for k in AUDIT_ACTIONS]
    oks = [opt("", "全部结果", ok), opt("1", "成功", ok), opt("0", "失败", ok)]
    hint = "筛选生效中" if (action or ok or since) else "全部记录"
    return (
        # action / href 都用相对形式：静态快照（file://）里 "/panel" 会被
        # 解析成盘根下的路径，点击「筛选 / 重置」同样会白屏。
        '<form class="filterbar" method="get" action="" role="search">'
        '<input type="hidden" name="view" value="audit">'
        '<label for="f-action">动作</label>'
        f'<select id="f-action" name="action">{"".join(actions)}</select>'
        '<label for="f-ok">结果</label>'
        f'<select id="f-ok" name="ok">{"".join(oks)}</select>'
        '<label for="f-since">起始日期</label>'
        f'<input type="date" id="f-since" name="since" value="{esc(since)}">'
        # 提交是这一步的主操作，用实底蓝；重置是次要动作，保持描边
        '<button class="btn primary" type="submit">筛选</button>'
        '<a class="btn" href="?view=audit">重置</a>'
        f'<span class="note">{hint}</span>'
        "</form>"
    )


def _search(view: str, label: str, placeholder: str, q: str = "",
            extra: str = "") -> str:
    """每个数据页左上角的关键词搜索框。"""
    return (
        f'<div class="toolbar">'
        f'<div class="search{(" has-value" if q else "")}">{ICON_SEARCH}'
        f'<input type="search" data-search-input="{view}" value="{esc(q)}" '
        f'placeholder="{esc(placeholder)}" aria-label="搜索{esc(label)}">'
        f'<button class="clear" type="button" data-clear="{view}" '
        f'aria-label="清除搜索">×</button></div>'
        f'<span class="toolbar-note" data-note="{view}">—</span>'
        f'{extra}</div>'
    )


def _foot(view: str) -> str:
    """卡片底部：左侧计数，右下角分页切换控件（脚本填充）。"""
    return (f'<div class="foot">'
            f'<span class="foot-info" data-info="{view}">—</span>'
            f'<div class="pager" data-pager="{view}" role="group" '
            f'aria-label="分页切换"></div></div>')


def _card(key: str, title: str, desc: str, content: str, *,
          meta: str = "", icon: str = "", tone: str = "") -> str:
    """一张常驻分组卡片（不再是折叠 details：每个页面独立存在）。"""
    meta_html = f'<span class="card-meta">{esc(meta)}</span>' if meta else ""
    tile = f'<span class="c-icon {tone}" aria-hidden="true">{icon}</span>' if icon else ""
    return (
        f'<div class="card" data-card="{key}">'
        f'<div class="card-head">{tile}'
        f'<div><span class="c-title">{esc(title)}</span>'
        f'<div class="c-desc">{esc(desc)}</div></div>'
        f'<div class="spacer"></div>{meta_html}</div>'
        f'<div class="card-body">{content}</div></div>'
    )


def _view(key: str, title: str, desc: str, content: str, *,
          hidden: bool = True, extra_head: str = "") -> str:
    return (f'<section class="view" id="view-{key}" data-view="{key}"'
            f'{" hidden" if hidden else ""}>'
            f'<div class="page-head"><div><h1>{esc(title)}</h1>'
            f'<p>{esc(desc)}</p></div>{extra_head}</div>'
            f'{content}</section>')


def _nav(key: str, label: str, icon: str, count: str,
         active: bool, *, disabled: bool = False) -> str:
    """侧栏项。静态快照里由脚本拦截点击就地切页，真实 /panel 直接导航。"""
    cls = "nav-item active" if active else "nav-item"
    cur = ' aria-current="page"' if active else ""
    disabled_attr = ' style="opacity:.45;cursor:not-allowed" aria-disabled="true"' if disabled else ""
    badge = f'<span class="nav-count">{esc(count)}</span>' if count else ""
    if disabled:
        return (f'<span class="{cls}"{cur}{disabled_attr} '
                f'title="接口文档仅在服务端运行时可用">{icon}'
                f'<span class="nav-text">{esc(label)}</span></span>')
    return (f'<a class="{cls}"{cur} href="?view={key}" data-nav-view="{key}">'
            f'{icon}<span class="nav-text">{esc(label)}</span>{badge}</a>')


def render_body(db: Optional[Path] = None, port: int = 8765,
                now: Optional[str] = None,
                filters: Optional[dict] = None,
                static: bool = False) -> str:
    """返回 `<div class="wrap" id="console">…</div>`，局部刷新就是换这一段。

    static=True 用于导出静态快照：页面会以 file:// 打开，没有后端，
    因此「接口文档」这类服务端专属链接必须降级成禁用态，否则点击必白屏。
    """
    db = Path(db) if db else runtime.SERVER_DB
    filters = filters or {}
    act = (filters.get("action") or "").strip()
    okf = (filters.get("ok") or "").strip()
    since = (filters.get("since") or "").strip()
    q = (filters.get("q") or "").strip()
    cur_view = (filters.get("view") or "").strip()
    if cur_view not in ("overview", "accounts", "vaults", "audit", "devices"):
        # 旧折叠版「有筛选时默认展开审计卡片」在新架构里的等价行为：
        # URL 带审计筛选参数却没指定页面时，直接落在审计日志页。
        cur_view = "audit" if (act or okf or since) else "overview"

    d = read_db(db, filters)
    # 静态快照不探活：探了也只能写死一次，反而误导。省掉这 0.25 秒超时。
    online = (not static) and probe(port)
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    name_of = {u["id"]: u["login_id"] for u in d["users"]}

    # ---------------------------------------------------------------- 行
    users = []
    for u in d["users"]:
        locked = u["lu"] > 0
        state_cn = "已锁定" if locked else "正常"
        state = ('<span class="tag red"><i></i>已锁定</span>' if locked
                 else '<span class="tag green"><i></i>正常</span>')
        hay = " ".join((str(u["id"]), u["login_id"], u["h"],
                        str(u["fail_count"]), state_cn,
                        "locked" if locked else "normal",
                        u["created_at"])).lower()
        users.append(
            f'<tr data-row="1" data-search="{esc(hay)}">'
            f'<td class="num dim">{u["id"]}</td>'
            f'<td title="{esc(u["login_id"])}">{esc(u["login_id"])}</td>'
            f'<td class="mono" title="{esc(u["h"])}">{esc(u["h"])}…</td>'
            f'<td class="num r">{u["fail_count"]}</td>'
            f"<td>{state}</td>"
            f'<td class="mono">{esc(u["created_at"])}</td></tr>')

    vaults = []
    for v in d["vaults"]:
        who = name_of.get(v["user_id"], "#" + str(v["user_id"]))
        hay = " ".join((who, "v" + str(v["version"]), str(v["size"]),
                        v["updated_at"])).lower()
        vaults.append(
            f'<tr data-row="1" data-search="{esc(hay)}">'
            f'<td title="{esc(who)}">{esc(who)}</td>'
            # 版本号不是状态，用中性胶囊；绿色留给"正常/成功"
            f'<td><span class="tag gray">v{v["version"]}</span></td>'
            f'<td class="num r">{v["size"]:,} B</td>'
            f'<td class="mono">{esc(v["updated_at"])}</td></tr>')

    audit = []
    for a in d["audit"]:
        res = ('<span class="tag green"><i></i>成功</span>' if a["ok"]
               else '<span class="tag red"><i></i>失败</span>')
        res_cn = "成功" if a["ok"] else "失败"
        who = (f'<td title="{esc(a["login_id"])}">{esc(a["login_id"])}</td>'
               if a["login_id"] else '<td class="dim">—</td>')
        detail = a["detail"] or "—"
        action_cn = ACTION_CN.get(a["action"], a["action"])
        # 中英文都放进索引：搜「登录」和搜「login」都要命中
        hay = " ".join((a["ts"], action_cn, a["action"], a["login_id"] or "",
                        res_cn, "success" if a["ok"] else "failed",
                        str(detail))).lower()
        # data-ts 必须紧跟 <tr：验收脚本按这个前缀数审计行；
        # 其余 data-* 供静态快照就地筛选，行一条不删。
        audit.append(
            f'<tr data-ts="{esc(a["ts"])}" data-action="{esc(a["action"])}" '
            f'data-ok="{1 if a["ok"] else 0}" data-row="1" '
            f'data-search="{esc(hay)}">'
            f'<td class="mono">{esc(a["ts"])}</td>'
            f'<td>{esc(action_cn)}</td>'
            f"{who}<td>{res}</td>"
            f'<td class="mono" title="{esc(detail)}">{esc(detail)}</td></tr>')

    devices = []
    for x in d["devices"]:
        who = name_of.get(x["user_id"], "#" + str(x["user_id"]))
        hay = " ".join((who, x["name"], x["last_seen"])).lower()
        devices.append(
            f'<tr data-row="1" data-search="{esc(hay)}">'
            f'<td title="{esc(who)}">{esc(who)}</td>'
            f'<td>{esc(x["name"])}</td>'
            f'<td class="mono">{esc(x["last_seen"])}</td></tr>')

    # ---------------------------------------------------------------- 页头
    if static:
        # 静态快照里的「在线/离线」只是**导出那一刻**的一次端口探测结果，之后
        # 永远不会再变。用户双击快照时程序正开着，快照却写着「服务端离线」，
        # 会被误读成服务挂了。静态文件本来就没法知道实时状态，就别假装知道。
        online_badge = ('<span class="tag gray" title="这是导出时的离线快照，'
                        '不含实时状态；要看实时数据请运行程序后访问 '
                        '127.0.0.1:8765/panel"><i></i>静态快照 · 只读</span>')
        stamp_label = "导出于"
    else:
        online_badge = (
            f'<span class="tag {"green" if online else "gray"}" '
            f'title="服务端在该端口是否可达（本次请求时探测）">'
            f'<i></i>{"服务端在线" if online else "服务端离线"}</span>')
        stamp_label = "更新于"

    def url(**over) -> str:
        """在当前筛选条件上改几个参数，生成**相对当前文档**的查询串。

        不能写死 "/panel"：页面既可能由 FastAPI 挂在 /panel，也可能是导出的
        静态快照（file:// 或预览面板）。站点根绝对路径在后者会解析成
        file:///D:/panel 这种根本不存在的地址，点击时间范围就白屏「崩溃」。
        """
        params = {"view": "audit", "action": act, "ok": okf, "since": since}
        params.update(over)
        qs = urlencode({k: v for k, v in params.items() if v})
        return "?" + qs if qs else "?"

    today = date.today()
    d3 = (today - timedelta(days=2)).isoformat()
    d7 = (today - timedelta(days=6)).isoformat()
    d30 = (today - timedelta(days=29)).isoformat()
    ranges = [("全部", url(since=""), "", not since),
              ("近 3 天", url(since=d3), d3, since == d3),
              ("近 7 天", url(since=d7), d7, since == d7),
              ("近 30 天", url(since=d30), d30, since == d30)]
    seg = "".join(
        f'<a href="{esc(href)}" data-since="{esc(val)}" '
        f'aria-pressed="{"true" if on else "false"}">{esc(label)}</a>'
        for label, href, val, on in ranges)
    seg_html = f'<div class="seg" role="group" aria-label="时间范围">{seg}</div>'

    total = sum(v["size"] for v in d["vaults"])
    filtered = bool(act or okf or since)

    err = ""
    if d["err"]:
        err = (f'<div class="notice" style="border-left:3px solid var(--danger)">'
               f'<div class="notice-head">'
               f'<span class="c-icon" aria-hidden="true" '
               f'style="background:var(--danger-bg);color:var(--danger)">{ICON_ALERT}</span>'
               f'<h2 style="color:var(--danger)">读取出错</h2></div>'
               f'<p class="mono">{esc(d["err"])}</p></div>')

    note = (f'数据库文件 {d["size"]:,} 字节；密文总量为各版本 blob 之和'
            f'（{len(d["vaults"])} 条记录）。')
    if filtered:
        note += " 当前为筛选后的审计视图。"

    kpis = f"""<div class="kpis">
        <div class="kpi"><div class="k-label"><i style="background:var(--accent)"></i>密文总量</div><div class="k-num">{total:,}<small>字节</small></div></div>
        <div class="kpi"><div class="k-label"><i style="background:var(--success)"></i>账号数</div><div class="k-num">{len(d['users'])}<small>个</small></div></div>
        <div class="kpi"><div class="k-label"><i style="background:var(--warning)"></i>版本记录</div><div class="k-num">{len(d['vaults'])}<small>条</small></div></div>
        <div class="kpi"><div class="k-label"><i style="background:var(--fg-3)"></i>审计事件</div><div class="k-num">{d['audit_total']:,}<small>条</small></div></div>
      </div>
      <p class="kpi-note">{esc(note)}</p>"""

    notice = f"""<div class="notice">
        <div class="notice-head">
          <span class="c-icon n" aria-hidden="true">{ICON_INFO}</span>
          <h2>这一页想说明什么</h2>
        </div>
        <ul>
          <li>服务端能看到的只有：账号名、登录凭据的哈希、密文块、版本号、失败次数。</li>
          <li>它<b>看不到</b>主密码、交易 PIN、任何一条明文口令——把上面这个数据库整个拷走也一样。</li>
          <li>所以「服务端被拖库」与「本地文件被偷走」，攻击者拿到的是同一份密文，损失一样多。</li>
          <li>唯一的例外是元数据：机构名、卡号后四位、用户名、备注是明文存储的。这是蜜罐方案的
            前提——否则诱饵库无法「包含泄露的凭证」，攻击者靠元数据对不上就能离线筛掉猜测。</li>
        </ul>
      </div>"""

    page_mode = ("只读页面 · 每 5 秒自动更新" if not static else
                 "静态快照 · 只读 · 筛选在本页内完成")
    db_line = (f'<p class="db-line">数据库：<code>{esc(db)}</code> · {page_mode}</p>')

    # ---------------------------------------------------------------- 四个数据页
    accounts_view = _view(
        "accounts", "账号表", "仅存储加盐哈希，无主密码、无 PIN",
        _search("accounts", "账号表",
                "搜索账号、凭据指纹、状态、创建时间…", q)
        + _card("accounts", "账号表", "仅存储加盐哈希，无主密码、无 PIN",
                table([("#", "r"), "账号", "凭据指纹", ("连续失败", "r"),
                       "状态", "创建时间"], users, "还没有账号",
                      caption="服务端账号表",
                      cols=["52px", "200px", None, "96px", "96px", "168px"])
                + _foot("accounts"),
                icon=ICON_USER, meta=f"{len(d['users'])} 个"),
        hidden=(cur_view != "accounts"))

    vaults_view = _view(
        "vaults", "密文版本链", "旧版本保留，可随时回滚",
        _search("vaults", "密文版本链",
                "搜索账号、版本、上传时间…", q)
        + _card("vaults", "密文版本链", "旧版本保留，可随时回滚",
                table(["账号", "版本", ("密文大小", "r"), "上传时间"],
                      vaults, "服务端还没有备份", caption="密文版本链",
                      cols=[None, "88px", "120px", "168px"])
                + _foot("vaults"),
                icon=ICON_LAYERS, tone="g", meta=f"{len(d['vaults'])} 个版本"),
        hidden=(cur_view != "vaults"))

    audit_meta = (f"筛选后 {d['audit_total']} 条" if filtered
                  else f"共 {d['audit_total']} 条")
    audit_view = _view(
        "audit", "审计日志", "按动作 / 结果 / 起始日期筛选，按关键词搜索",
        _search("audit", "审计日志",
                "搜索时间、动作、账号、结果、详情…", q, extra=seg_html)
        + _card("audit", "审计日志",
                "按动作 / 结果 / 起始日期筛选，每页 10 条"
                if filtered else "含每一次登录失败，每页 10 条",
                _filters_form(act, okf, since)
                + table(["时间", "动作", "账号", "结果", "详情"], audit,
                        "暂无记录", caption="审计日志",
                        cols=["176px", "88px", "200px", "96px", None])
                + _foot("audit"),
                icon=ICON_CLOCK, tone="o", meta=audit_meta),
        hidden=(cur_view != "audit"))

    devices_view = _view(
        "devices", "登录设备", "每台登录过的客户端，用于识别异常设备",
        _search("devices", "登录设备",
                "搜索账号、设备名、最后在线…", q)
        + _card("devices", "登录设备", "每台登录过的客户端，用于识别异常设备",
                table(["账号", "设备名", "最后在线"], devices, "暂无设备",
                      caption="登记设备", cols=["200px", None, "180px"])
                + _foot("devices"),
                icon=ICON_MONITOR, tone="n", meta=f"{len(d['devices'])} 台"),
        hidden=(cur_view != "devices"))

    overview_view = _view(
        "overview", "服务端数据", "账户凭据、密文版本与审计记录的一站式总览",
        err + kpis + notice + db_line,
        hidden=(cur_view != "overview"))

    # ---------------------------------------------------------------- 侧栏
    disabled = ('style="opacity:.45;cursor:not-allowed" aria-disabled="true" '
                'title="接口文档仅在服务端运行时可用"')
    if static:
        docs_top = f'<span class="btn" {disabled}>{ICON_DOC}接口文档</span>'
        docs_side = (f'<span class="nav-item" {disabled}>{ICON_DOC}'
                     f'<span class="nav-text">接口文档</span></span>')
    else:
        docs_top = f'<a class="btn" href="/docs">{ICON_DOC}接口文档</a>'
        docs_side = (f'<a class="nav-item" href="/docs">{ICON_DOC}'
                     f'<span class="nav-text">接口文档</span></a>')
    refresh_top = f'<a class="btn" href="?" data-refresh>{ICON_REFRESH}刷新</a>'

    def on(k: str) -> bool:
        return cur_view == k

    sidebar = f"""<aside class="sidebar">
      <div class="brand">
        <span class="logo" aria-hidden="true">{LOGO_GLYPH}</span>
        <span>HoneyVault</span>
      </div>
      <nav class="nav-group" aria-label="概览">
        <div class="nav-label">概览</div>
        {_nav("overview", "服务端数据", ICON_SERVER, "", on("overview"))}
      </nav>
      <nav class="nav-group" aria-label="数据">
        <div class="nav-label">数据</div>
        {_nav("accounts", "账号表", ICON_USER, str(len(d['users'])), on("accounts"))}
        {_nav("vaults", "密文版本链", ICON_LAYERS, str(len(d['vaults'])), on("vaults"))}
        {_nav("audit", "审计日志", ICON_SHIELD, str(d['audit_total']), on("audit"))}
        {_nav("devices", "登录设备", ICON_MONITOR, str(len(d['devices'])), on("devices"))}
      </nav>
      <nav class="nav-group" aria-label="文档">
        <div class="nav-label">文档</div>
        {docs_side}
      </nav>
    </aside>"""

    view_label = {"overview": "服务端数据", "accounts": "账号表",
                  "vaults": "密文版本链", "audit": "审计日志",
                  "devices": "登录设备"}[cur_view]

    return f"""<div class="wrap" id="console">
  <div class="window">
    <header class="titlebar">
      <span class="traffic" aria-hidden="true"><i class="t-red"></i><i class="t-yel"></i><i class="t-grn"></i></span>
      <nav class="crumb" aria-label="面包屑">HoneyVault <span aria-hidden="true">›</span> <b id="crumb-current">{esc(view_label)}</b></nav>
      <div class="spacer"></div>
      <span class="stamp">{stamp_label} {esc(now)}</span>
      {online_badge}
      {docs_top}
      {refresh_top}
    </header>

    {sidebar}

    <main class="main" id="top">
      {overview_view}
      {accounts_view}
      {vaults_view}
      {audit_view}
      {devices_view}
    </main>
  </div>
</div>"""


def render_html(db: Optional[Path] = None, port: int = 8765,
                fragment: bool = False,
                filters: Optional[dict] = None,
                static: bool = False) -> str:
    """渲染整页或局部片段。

    static=True 导出离线快照：body 上打 data-static="1"，脚本据此关闭
    fetch 局部刷新、把侧栏/筛选改为就地交互，并降级服务端专属链接。
    """
    body = render_body(db, port, filters=filters, static=static)
    if fragment:
        return body
    static_attr = ' data-static="1"' if static else ''
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>服务端控制台 · 金融蜜罐口令库</title>
<link rel="icon" type="image/svg+xml" href="{FAVICON}">
<style>{CSS}</style>
</head>
<body{static_attr}>
<a class="sr-only" href="#console">跳到主要内容</a>
{body}
<script>{JS}</script>
</body></html>"""
