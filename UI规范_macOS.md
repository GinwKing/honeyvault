# 界面规范 · macOS 设计语言在 PySide6 上的落地

本项目桌面端的视觉与交互规范。所有取值都在 `honeyvault/gui/style.py` 里，组件只引用语义名，
不写色值；窗口只组合组件，不写样式。改皮肤改一个文件，改逻辑不动样式。

> 上一版是 shadcn/ui（纯灰阶网页体系）。这一版换成 macOS HIG：
> 中性灰底 + 系统色点缀，控件更紧凑，分组面板替代卡片描边。
> 结构与职责没变，变的只是 token 取值和几处交互细节。

---

## 1. 三条不能破的规则

1. **颜色只走语义 token**。组件里不出现 hex，只引用 `style.FG` / `style.ACCENT` / `style.MUTED_FG`。
2. **尺寸只有一个源**。控件高、行高、圆角、间距、字号都在 `style.py` 顶部，QSS 里不写裸数字。
3. **亮暗双主题同时定义**。dark 不是把颜色反过来，而是按 macOS 深色模式独立给值。

---

## 2. 颜色

### 2.1 基础 token

| 语义 | 亮色 | 深色 | 对应 macOS |
|---|---|---|---|
| `bg` 窗口底 | `#ECECEC` | `#1E1E1E` | windowBackgroundColor |
| `card` 面板 | `#FFFFFF` | `#2C2C2E` | controlBackgroundColor |
| `fg` 正文 | `#1D1D1F` | `#F5F5F7` | labelColor |
| `muted_fg` 次要 | `#6E6E73` | `#A1A1A6` | secondaryLabelColor |
| `tertiary_fg` 三级 | `#8E8E93` | `#8E8E93` | tertiaryLabelColor |
| `accent` 强调 | `#0A7AFF` | `#0A84FF` | systemBlue |
| `destructive` 危险 | `#D70015` | `#FF6961` | systemRed（亮色压深一档保证 4.5:1） |
| `success` 成功 | `#248A3D` | `#30D158` | systemGreen（同上） |
| `warning` 警告 | `#C93400` | `#FF9F0A` | systemOrange |
| `border` 分隔 | `#DCDCDE` | `#3D3D40` | separatorColor |
| `hairline` 发丝线 | `#ECECEE` | `#38383A` | 表格行分隔 |
| `input` 输入框描边 | `#D5D5D8` | `#4A4A4D` | — |

### 2.2 派生色（QSS 不能写 alpha，生成时预算成实色）

| 用途 | 公式 | 亮色结果 |
|---|---|---|
| 选中行 | accent 14% on card | `#DDEBFF` |
| 按钮 hover | label 5% on card | `#F3F3F3` |
| 按钮 pressed | label 9% on card | `#EAEAEA` |
| 主按钮 hover / pressed | 黑 10% / 20% on accent | `#096EE5` / `#0862CC` |
| 危险浅底 | destructive 10% on card | `#FCE6E8` |
| 成功浅底 | success 14% on card | `#E7F4EA` |

**只用系统色，不引入第二套品牌色。** 品牌标识是中性深灰（`#1D1D1F`），
这样标题栏图标、窗口内标识、exe 图标三处一致。

---

## 3. 尺寸与排版

| 项 | 值 | 说明 |
|---|---|---|
| 控件高 | 26 / 30 / 34 | `H_SM / H_MD / H_LG`，对应 small / regular / large |
| 图标按钮 | 28 | `ICON_BTN` |
| 表格行高 | 32 | 表头 28，比行矮一档形成层级 |
| 圆角 | 5 / 6 / 10 / 12 | 徽章 / 按钮与输入框 / 分组面板 / 弹层 |
| 间距 | 4 / 8 / 12 / 16 / 24 / 32 | `S1…S6` |
| 字号 | 11 / 12 / 13 / 15 / 21 | caption / footnote / body / title3 / largeTitle |
| 字体 | SF Pro Text → PingFang SC → 雅黑 / Segoe UI | Windows 上自动回退，字重档位不变 |
| 等宽 | SF Mono → Cascadia Mono → Consolas | 账号、口令、时间列 |

字重只有三档：正文 400、按钮与表头 500、标题 600。没有 700+ 的粗黑标题。

---

## 4. 组件

| 组件 | 变体 / 尺寸 | 状态 |
|---|---|---|
| Button | 6 变体（default 系统蓝 / secondary / outline / ghost / destructive 红字 / link 蓝字）× 4 尺寸 | hover、pressed、focus、disabled、loading |
| IconButton | ghost / destructive | 同上，必须带 tooltip 作可访问名 |
| Field | 标签在上、提示在下 | 默认、错误、禁用、只读；`reserve` 控制是否占位 |
| Input | — | 默认、hover、focus（2px 蓝框）、只读（浅灰底）、禁用、错误（红框 + 红字） |
| Checkbox | 对勾形态 | 未选、选中（蓝底白勾）、禁用 |
| Badge | default / secondary / outline / success / warning / destructive | 浅底 + 同色字 |
| Alert | default / success / destructive | 图标 + 标题 + 正文 |
| Card | 分组面板 | 白底 + 1px 发丝边 + 极轻投影 |
| Table | 列表 | 行 hover、行选中、空态 |
| Skeleton / EmptyState / Divider | — | — |

**复选框的对勾不是字符画的**：QSS 没有字形绘制能力，`::indicator:checked` 引用
`assets/check_32.png`（蓝底白勾，圆角烘在图里，2 倍图）。缺图时退化为实心蓝方块，
功能不受影响。生成脚本 `tools/make_check.py`。

---

## 5. 状态规范

| 状态 | 表现 | 落点 |
|---|---|---|
| hover | 底色 label 4–5% | 所有可点元素 |
| pressed / 激活 | 底色 label 9%，主按钮压深 20% | 按钮、工具按钮 |
| focus-visible | 2px 系统蓝描边，**只在键盘导航时出现**（输入框例外：光标在哪亮到哪） | 按钮、工具按钮、链接 |
| disabled | `muted` 底 + `tertiary` 字 + 无描边，且**显式列出所有变体** | 按钮、输入框、复选框 |
| loading | 保持主色、屏蔽点击、文案追加循环点 | 主按钮 |
| error | 输入框红框 + 字段下方 11px 红字，就地提示 | 表单 |
| success | 系统绿文字或绿色浅底胶囊 | 状态栏提示、徽章、Alert |

### 5.1 焦点环只在键盘导航时出现

Qt 没有 `:focus` 与 `:focus-visible` 的区别：鼠标点一下按钮，按钮就带着 2px 蓝框
一直亮到焦点转移，看起来像"这个按钮被选中了"——与实际流程不符。

解法在 `components._FocusRingFilter`：挂一个 app 级事件过滤器，看 `QFocusEvent.reason()`，
Tab / Shift+Tab / 快捷键才把 `focusRing` 置为 true，QSS 只认这个属性
（`QPushButton[focusRing="true"]`，不再写 `:focus`）。输入框保持 `:focus`：
文本光标在哪，边框亮到哪，那是用户要的信息。

### 5.2 失败提示不自动消失

成功/中性提示 4 秒后清空；**失败提示常驻**，直到下一次操作把它替换掉。
它代表"本地与服务端不一致"，自动消失会让人以为已经同步好了。
文字颜色必须是系统红——`tone="error"` 与 `tone="destructive"` 两个选择器都要认，
否则会出现"红字其实是灰的"。

两个易错点（都踩过）：

1. **禁用态必须列全变体**。`QPushButton[variant="default"]` 的优先级高于 `:disabled`，
   不显式写就会"禁用后仍是蓝底"，看起来还能点。
2. **勾选态的图片会盖掉禁用底色**，所以 `:checked:disabled` 要显式 `image: none`。

---

## 6. 交互流程

### 6.1 解锁窗口
单列表单，三个字段标签在上；主按钮通栏、系统蓝；「新建口令库 / 载入演示数据」是文字按钮，
和主操作拉开层级；「显示输入」勾选后把两个密码框从圆点切到明文（原有行为不变）。

### 6.2 主窗口
```
页头（窗口灰）     标识 + 「口令库」+ 规模副标题        右侧：账号菜单 · 状态胶囊 · 机制说明 · 新增凭证
工具栏（同材质）   搜索 260px  |  编辑 / 删除  |  复制口令 / 显示口令  |  同步上传 / 服务端拉取
内容区（窗口灰）   白色分组面板 + 极轻投影，表格行高 32
状态栏             左：版本 · 条数 · 文件大小   中：瞬时提示   右：加密方式 · 服务端状态
```

- 账号名只在**账号菜单**里出现一次（头像 + 账号名 + 箭头），副标题让位给规模信息，
  避免同一个账号名在页头和窗口标题里重复三遍；
- 账号菜单只有两项：切换账号（清空账号名）、退出登录（保留账号名），
  两者都先 `service.lock()` 抹掉内存里的主密码与 PIN，再回到解锁页；
- 一屏只有**一个**系统蓝按钮（新增凭证），其余都是无底或描边的次级操作；
- 删除在工具栏里只是红字，不加白框——它不该比主操作更重；
- 瞬时提示落在状态栏中间，成功用系统绿、失败用系统红（不弹 toast 打断操作）；
成功 4 秒自动消失，失败常驻到下一次操作。

### 6.3 弹窗
- 白底 `Sheet`，标题 15/600 + 11px 描述；右上角关闭键 32×32 热区、18px / 1.7 描边图标，
  静息无底、hover 浮浅灰、pressed 再深一档、键盘聚焦才有蓝环（含「关闭（Esc）」提示）；
- 底部操作条白底 + 发丝线，按钮**靠右**，取消在左、主操作在右；
- 主操作 `setDefault(True)`，回车即提交；破坏性操作不设默认，避免误触；
- 表单里任一字段回车都提交；Esc 关闭；
- 弹窗居中到父窗口（macOS sheet 贴父窗口，不贴屏幕）。

---

## 7. Qt 的能力边界（如实近似）

| 目标 | Qt 现状 | 本项目的做法 |
|---|---|---|
| 焦点光环（3px 半透明） | QSS 无 box-shadow | 2px 实心系统蓝描边 |
| 面板投影 | QSS 无 box-shadow | `QGraphicsDropShadowEffect`，18–20px 模糊 / 2px 下移 / 8–10% 黑 |
| 半透明叠加 | QSS 无 color-mix | 生成样式表时预算成实色 |
| 毛玻璃材质 | QSS 无 backdrop-filter | 用同色实底，不做假的半透明 |
| 复选框对勾 | QSS 不能画字形 | `image: url(...)` 引用烘好的 PNG |

这三条都写在 `style.py` 的模块注释里，避免后来者以为是漏做。

---

## 8. 品牌标识

图形：蜂窝的一格 + 锁孔（一真 T 假的诱饵库 + 口令库本体）。
底板 `#1D1D1F` 圆角矩形，白色正六边形，锁孔用底板色镂空。

| 位置 | 用法 |
|---|---|
| exe 文件图标 | `assets/icon.ico`（16–256 七档） |
| 窗口标题栏 / 任务栏 | `icons.app_icon()` → `QApplication.setWindowIcon()` |
| 窗口内 | `icons.make_logo(26)` |
| 网页控制台 | `panel.LOGO_MARK` 内联 SVG + favicon |

16px 单独画（只留锁孔），24/32 加粗锁孔，48px 起用完整几何——缩小版本会糊。

---

## 9. 网页控制台

`/panel` 与桌面端**同一套 macOS 令牌**（第 2 节的取值直接写进 CSS 变量），亮暗双主题。
版式是一块**铺满视口**的窗口：毛玻璃标题栏 + 侧栏 + 主内容（独立滚动），
主内容是灰底白卡的仪表盘。不留桌面灰边、不做圆角与投影——它是应用本身，不是浮在桌面上的卡片。

| 层级 | 做法 |
|---|---|
| 窗口壳 | 铺满 100vw×100vh；52px 标题栏（交通灯 + 面包屑 + 状态胶囊 + 工具），224px 侧栏，主内容独立滚动 |
| 侧栏 | 分组导航（概览 / 数据 / 文档），每项带图标与计数徽标；点击切换独立页面，当前项系统蓝底 |
| 页头 | 每页 h1 26/700 + 12px 副标题；面包屑随页面更新 |
| 概览 | 总览页 4 张指标卡：密文总量 / 账号数 / 版本记录 / 审计事件，数字 30px + 等宽数字 |
| 工具条 | 每个数据页左上角搜索框（放大镜线性图标 + 清除按钮），右侧放时间范围分段控件（审计页） |
| 分组卡片 | 每个数据页一张常驻卡片：30px 图标块 + 标题 15/600 + 说明 + 右侧计数，表格在卡片内 |
| 表格 | 固定布局 + 列宽 `<colgroup>` + 单元格省略号；h 9/18 表头、行高 36、发丝线 |
| 分页 | 卡片底部右下角分页控件，每页 10 条；左下角「显示 x–y / 共 N 条」 |
| 状态 | 成功/正常绿、失败/锁定红、观察橙、版本号中性灰（版本不是状态） |

几处必须守住的约定：

- **五个独立页面**，同一时刻只显示一页；侧栏绝不能隐藏（窄屏收成 64px 图标条），
  否则就没有页面切换入口了。视图容器用 `hidden` 属性，切页不改 DOM 结构。
- **搜索只作用于当前页**：每行带 `data-search`（该行所有字段的小写拼接，中英文都进索引），
  输入时按关键词过滤并重置到第 1 页；切换页面时清空所有搜索框，避免别的页面残留旧关键词。
- **每页 10 条**，分页只把非当前页的行设为 `hidden`，数据一条不删；
  库本身为空与搜索无命中要显示不同文案（「暂无记录」vs「没有符合条件的记录」）。
- 5 秒局部刷新会整段替换 `#console`，所以脚本先快照「当前页面 + 页码 + 搜索词 +
  审计筛选 + 主内容滚动位置」，替换后原样恢复——否则用户正翻到第 3 页就被弹回顶部。
- 所有交互事件**委托到 `document`**，替换 DOM 后不需要重新绑定任何监听器。
- 视图链接、时间档位、表单 action 一律用**相对当前文档的查询串**，不得写死 `/panel`；
  静态快照（`file://`）下由此保证点击不跳到盘根路径而白屏。
- 页面结构与交互是 `tools/verify_console_views.py` / `tools/verify_panel.py` 的验收项。

## 10. 验收

```bash
python experiments/gui_shot.py                # 亮色三窗：ui_unlock / ui_main / ui_dialog
HV_THEME=dark python experiments/gui_shot.py  # 暗色三窗
python experiments/ui_kit.py                  # 组件总览（含全部状态）
python tools/verify_exe.py                    # 打包后启动链路
python tools/verify_panel.py                  # 打包后内嵌控制台（五个页面 / 搜索 / 分页）
python tools/verify_console_views.py          # 四视图、搜索、分页、字段保留（真实浏览器点击）
python tools/verify_time_range.py              # 审计时间档位与静态快照
python tools/verify_ui_state.py               # 交互状态：焦点环 / 同步提示颜色 / 选中不漂移
```

截图资产在 `experiments/results/`。改样式后应同时看亮暗两套，尤其检查：
深色底上的次级文字、选中行、禁用按钮、勾选态。
