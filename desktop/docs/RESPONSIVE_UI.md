# 桌面端响应式 UI · 方案调研与适配设计

> 调研日期：2026-12-23 · 实施日期：2026-12-24 · 状态：已落地（P0/P1 完成，P2 部分完成）
> 范围：`desktop/`（Electron 33 = Chromium 130 · Vue 3 · Vite · Naive UI）
> 约束：不改 `design.md` v5「Signal Print」的视觉语言，只改「版面随可用宽度变化的方式」
> 姊妹篇：Agent 输出里的结构化块（工具结果 / 引用 / 审批卡）走**自己的 `drawer` 容器刻度**，不受本文的 viewport 刻度约束 → [docs/architecture/AGENT_GENERATIVE_UI.md](../../docs/architecture/AGENT_GENERATIVE_UI.md) §5

## 0. 结论

1. 现在不是「没有响应式」，而是**响应式靠 12 个零散断点 + 32 条 `@media (max-width)` 手工补丁**：1100 出现 10 次，其余 620/640/760/880/900/980/1023/1080/1180/1280/1320 各 1–4 次，没有刻度也没有 token。
2. 选型：**容器查询为主（页面按「内容列宽度」响应），媒体查询只管壳层（rail 模式、矮窗口、系统偏好）**；内在布局（`auto-fit` / `minmax()` / `flex-wrap`）优先于查询；流体 token（`clamp()`）只用于留白，不缩正文字号。
3. 目标刻度（内容列 = `.viewport` 宽度 = 窗口宽 − rail）：**compact <720 · medium 720–959 · wide 960–1199 · full ≥1200**；窗口级只保留 2 个：**narrow <1024**（rail 覆盖抽屉）、**short <720 高**。
4. 必须优先处理的 5 个结构性问题：
   - Electron `minWidth: 1080` 与 CSS `max-width: 1023px` 的 rail 抽屉断点冲突 → 默认窗口下窄屏模式**永远进不去**；
   - 但 Electron 菜单缩放（`zoomIn/zoomOut/resetZoom`）会缩小 CSS 视口：1080 宽 @150% ≈ **720 CSS px**、@200% ≈ **540** → **缩放才是窄屏的真实入口**，验收必须覆盖 540；
   - `.viewport { overflow-x: hidden }` + 固定 px 轨的 `.lg-*` 账本表 = 窄时列被**直接裁掉**，没有横向滚动兜底；
   - `.app { height: 100vh }`、`ReviseView` 的 `calc(100vh - 210px)` 是硬编码视口高度；
   - `<1024` 的 rail 覆盖模式没有遮罩、没有 Esc 关闭、没有焦点管理、路由切换不收起。
5. 工作量估计：P0 壳层与底座 0.5–1 人日；P1 页面迁移 1–2 人日；P2 打磨 0.5 人日；截图矩阵脚本 0.5 人日。

## 1. 现状审计（以代码为准）

### 1.1 壳层与窗口

| 项 | 现状 | 位置 |
|---|---|---|
| 窗口 | 默认 1440×920；`minWidth 1080` / `minHeight 680`；记忆 normal bounds 并有「是否落在某个显示器 workArea 内」校验 | `electron/main.cjs:174, 173-190, 198-199` |
| 标题栏 | 自绘（`frame:false`；macOS `hiddenInset` + 红绿灯 `x:14`）；macOS 下 topbar 额外 `padding-left:86px`；Windows 自绘 3 个 32×28 按钮 | `main.cjs:205-206`、`TitleBar.vue:43`、`signal.css:181-187` |
| 壳层 | `.app` 横向 flex = `.rail`（232px 固定，折叠用 `margin-left:-232px`）+ `.work`（topbar 40px + `.viewport` 滚动容器） | `signal.css:97-106, 196-201` |
| 窄屏 | `matchMedia('(max-width: 1023px)')` 切 rail 为覆盖式；`rail-open` 仅把 `margin-left` 归零 | `App.vue:128-142, 426`、`signal.css:895-900, 1598-1600` |
| 缩放 | 菜单 `role: zoomIn / zoomOut / resetZoom`（Ctrl ± / Ctrl 0） | `main.cjs:307-309` |
| 高度 | `.app{height:100vh}`；`ReviseView` 用 `calc(100vh - 210px)` + `min-height:600px` | `signal.css:97`、`ReviseView.vue:218,231` |
| token 一致性 | `tokens.css` 定义了 `--rail-w:232px` / `--titlebar-h:46px`，但 `signal.css` 写死 `232px`、topbar 实际 40px —— token 未被引用 | `tokens.css:70-73`、`signal.css:102,169` |

**关键推论**：窗口最小 1080 → 内容列（`.viewport`）= 1080 − 232 = **848px**，在「<1024 才切抽屉」的规则下抽屉模式在 100% 缩放下不可达；但把缩放调到 150% 后 CSS 视口 ≈ 720×453，既进窄屏又进矮窗口 —— 所以**响应式要按「CSS 视口 / 容器宽度」设计，而不是按「窗口物理宽度」**。

### 1.2 断点清单（实测：32 条 width media query，12 个值）

| 值 | 次数 | 主要位置 |
|---|---|---|
| 1320 | 2 | `signal.css:882`（`.lg-topics` 收列、`.reading-info`）、`signal.css:1588`（focus 侧栏） |
| 1280 | 2 | `LibraryView.vue:555,568`（列表+详情双栏退出） |
| 1180 | 3 | `signal.css:887`（canvas padding、`.lg-library` 收列、隐藏 aux/reading-notes/keys-hint）、`signal.css:1592`、`PublishingView.vue:575` |
| 1100 | 10 | `PublicationPanel:327`、`DashboardPanel:98`、`DecisionPanel:157`、`ReviewPanel:263`、`StrategyPanel:206`、`InsightView:904,946`、`ReviseView:231`、`SettingsView:1314`、`WorkflowView:1286` |
| 1080 | 1 | `SocialStudioModal.vue:1012` |
| 1023 | 2 | `signal.css:895,1598`（rail 覆盖） |
| 980 | 1 | `IllustrationPanel.vue:786` |
| 900 | 4 | `CreativeSessionPanel:177`、`WechatExportModal:708`、`LoginView:264`、`WorkflowView:1240` |
| 880 | 1 | `CreatePublishJobModal.vue:225` |
| 760 | 3 | `BrowserPublishPanel:322`、`IllustrationPanel:806`、`SocialStudioModal:1032` |
| 640 | 2 | `CollectionJobManager:383`、`TaskRowActions:165` |
| 620 | 1 | `WechatExportModal:718` |

其它实测数据：
- 容器查询 `@container`：**0 处**；`clamp()`：**0 处**；`dvh/svh`：**0 处**；
- `grid-template-columns` 共 116 处，其中 `repeat(auto-fit|auto-fill, minmax(...))` 仅 4 处（`DashboardPanel` 指标条、`AuthorDetailView:423`、`InsightView:876,916`）；
- 账本表 `.lg-*` 模板 **18 个**（topics/home-pending/works/library/pub/discover/hot/author/rss/review/dec/collection/trash/plain/insight/models/members/tasks），全部固定 px 轨；只有 `lg-topics`（1320）、`lg-library`（1180 与 1280 两处）有收窄规则；
- 右栏固定宽度：inspector 420、drawer 500、`.lib-detail` 560、inspector 初版 400 —— 只有 `max-width:100vw`，没有内部重排；
- 页面双栏 grid 参数：opinion 300 / ops 280 / review 300 / publishing 360 / revise 380 / settings 200 / workflow 208+170 / library 560 / login 1:1；
- 表单/统计 grid 固定列：`repeat(3,1fr)`（`DecisionPanel:152`、`StrategyPanel:201`）、`repeat(4,1fr)`（`RssPanel:411`、`InsightView:913`）、`1fr 1fr`（`SettingsView:1313`）；
- 可访问性偏好已覆盖：`prefers-reduced-motion` 5 处、`prefers-contrast: more` 1 处；
- 密度：`data-density="compact|comfortable"` 只改 4 个 token（`--page-pad/--row-h/--sect-gap/--canvas-top`，`signal.css:25,43`），与宽度无关；
- 弹出层：`BaseModal` / `BaseSelect` / `InspectorDrawer` 已 `Teleport to="body"`，容器化时不受影响。

### 1.3 最先坏的地方（按发生概率）

1. **缩放 150% / 200%**（1080 最小窗 → CSS 视口 720 / 540；125% 时为 864）：`.lg-*` 表格固定轨合计 400–540px + 间距，容纳不下时被 `.viewport{overflow-x:hidden}` 裁掉，**没有滚动条也不报错**。
2. **1100 断点下单栏化后的高度**：`ReviseView` 用 `calc(100vh - 210px)`，下方还有 420px 的 `.revise-chat`，矮窗口（680）叠上「单列」后整页高度失控；`ops-layout` 280px 侧栏在单列后跑到主内容上面，首屏全是筛选器。
3. **右侧栏**：420/500/560 在 720 以下整屏覆盖且 `top:0` 压住标题栏；没有返回/关闭的显式降级。
4. **rail 抽屉**：无遮罩、点空白不关、Esc 不关、路由跳转后仍开着、焦点留在背后内容里（`aria-modal` 缺失）。
5. **1100 断点本身没扣 rail**：窗口 1100 时内容列只有 868（rail 展开），按 1100 的旧布局算「宽」，实际已经很挤；展开/折叠侧栏不会触发任何重排。

### 1.4 已有的好底子（应保留）

- 间距 / 字号 / 密度全部 token 化（`tokens.css`、`signal.css:20-45`）；
- `prefers-reduced-motion` / `prefers-contrast` 已接；
- 折叠 rail 用 `margin-left` 过渡、`matchMedia` 只在一处（`App.vue`）—— JS 不参与布局判断；
- 窗口 bounds 持久化 + 多屏可见性校验已做（`main.cjs:173-190`）；
- macOS 红绿灯留白、深色主题 `color-scheme` 都已处理。

## 2. 方案选型（2026 年的可用手段与取舍）

### 2.1 五种手段的边界

| 手段 | 用在哪 | 不用在哪 |
|---|---|---|
| 内在布局：`flex-wrap`、`grid auto-fit/auto-fill` + `minmax(min(100%, X), 1fr)`、`minmax(0,1fr)`、`min-width:0` | 指标条、表单行、筛选按钮组、卡片墙 | 需要列对齐的账本表（保留模板） |
| 流体 token：`clamp()` | 页面留白 `--page-pad`、`h1.h-display` 这类展示字 | 正文/控件字号（可读性优先，且与用户缩放叠加） |
| 容器查询：`@container` | 页面内多栏→单栏、右栏宽度、表格列降级、面板组件 | 壳层（rail / topbar，由窗口决定） |
| 媒体查询：`@media (width < …)` / `(height < …)` | 壳层 rail 模式（<1024）、矮窗口（<720 高）、`prefers-*`、打印 | 页面内部栅格 |
| JS `matchMedia` | 只给必须改 DOM/状态的行为（rail 抽屉开合） | 任何纯样式判断 |

### 2.2 为什么容器查询是主手段

- 当前页面断点按「窗口宽」写（1100），但真正决定版面的是「内容列宽」= 窗口 − rail（展开 232 / 覆盖 0）——侧栏折叠、专注模式、rail 覆盖都会让同一窗口的可用宽度变化 232px，`@media` 永远慢半拍。
- 把 `.viewport` 声明为具名容器后，页面规则写 `@container viewport (width < 960px)`，侧栏展开/折叠/专注模式**自动触发**更紧凑的版面，不需要再补条件。
- Chromium 130 原生支持：容器查询（105+）、样式查询（111+）、`:has()`（105+）、range 语法（104+）、`text-wrap: balance/pretty`、`dvh`、`@starting-style`、popover —— Electron 内置版本没有兼容负担，不需要 polyfill。
- **坑 1**：`container-type: inline-size` 产生 layout containment，会成为 `position: fixed` 后代的包含块。壳层浮层（drawer / inspector / palette / slip / batch-bar / g-hint）都挂在 App 根节点、不在 `.viewport` 里，安全；唯一例外是 `LibraryView` 的 `.lib-detail{position:fixed}`（`LibraryView.vue:557`），迁移后要复测。`BaseModal` / `BaseSelect` / `InspectorDrawer` 已 Teleport 到 body，不受影响。
- **坑 2**：容器本身不能靠内容撑宽（inline-size containment）。`.viewport` 是 `flex:1` 的定宽列，符合条件。
- **坑 3**：`container-name` 用 `viewport`，避免和未来的卡片级容器（如 `card`）重名。

### 2.3 断点刻度（替换现有 12 个值）

内容列宽 = `.viewport` 的 inline-size（窗口宽 − rail 232 或 0）。

| 档位 | 内容列宽 | 对应窗口（rail 展开 232） | 版面 |
|---|---|---|---|
| `full` | ≥ 1200 | ≥ 1432（设计稿 1440） | 现状设计稿，不改 |
| `wide` | 960–1199 | 1192–1431（含 1366 笔记本 → 1134） | 双栏保留；右栏 360；表格收一档 |
| `medium` | 720–959 | 952–1191（含最小窗 1080 → 848） | 双栏 → 单列（右栏下移）；表格丢低优先列 |
| `compact` | < 720 | < 952，或缩放 ≥150%（720 / 540 CSS px），或 rail 覆盖态 | 单列；表格行卡化或横向滚动；抽屉全屏 |

窗口级刻度（`@media`，只管壳层）：

| 刻度 | 条件 | 行为 |
|---|---|---|
| narrow | `width < 1024px` | rail 变覆盖抽屉（现有行为 + 补齐遮罩 / Esc / 路由收起 / 焦点） |
| short | `height < 720px` | 压 `--canvas-top` `--sect-gap`、masthead 间距；隐藏非必要行 |
| tiny | `height < 560px` | 弹窗改 `max-height: calc(100dvh - 24px)`，decks 隐藏（可选） |

选择 960 / 720 的理由：现有 1100 断点换算成内容列是 868（1100 − 232），对应新刻度的 `medium`，迁移后版面与现状**基本一致**，只是 1101–1191 这段窗口会比现在更早收成单列（现状这一段本来就挤）。

### 2.4 各类组件的适配处方

| 对象 | 现状 | 目标 |
|---|---|---|
| rail（壳层） | 232 固定；<1024 覆盖，无遮罩 | 保留 232（改引用 `--rail-w`）；<1024 覆盖抽屉补 scrim + Esc + 路由收起 + 焦点归还；**可选**：1024–1279 用 56px 图标轨（需要图标与设计先行，不建议本轮做） |
| topbar | 40px，crumb 省略号 | 不动；compact 下「搜索或执行」只留 `kbd` |
| inspector / drawer / lib-detail | 420 / 500 / 560 固定，`max-width:100vw` | `width: min(420px, 100%)` 等；compact 档 100% 全屏，标题栏关闭按钮常驻 |
| 页面双栏（opinion / ops / review / publishing / revise / settings / workflow / library / login） | 各自 `@media 1100/1180/1280` | `@container viewport (width < 960px)` → `grid-template-columns: minmax(0,1fr)`；右栏 `clamp(300px, 34cqw, 380px)` |
| 账本表 `.lg-*`（18 模板） | 固定 px 轨；3 处特例收窄；被 overflow 裁切 | 三态：full 原样；wide 统一 `column-gap:14px` 并按模板隐藏低优先列（把 1320/1180 特例搬进来）；compact 行卡化（标题主行 + 元信息次行）或 `.ledger-scroll{overflow-x:auto}` 兜底 |
| 表单 / 统计 grid（3–4 列、1fr 1fr） | 固定列 + 1100 整体单列 | `repeat(auto-fit, minmax(min(100%, 180px), 1fr))` 一行替换 |
| 弹窗 | `width` prop（如 780） | `max-width: calc(100vw - 32px)`、`max-height: calc(100dvh - 32px)`（`BaseModal` 复核） |
| 高度 | `100vh`、`calc(100vh - 210px)` | `100dvh` / `height:100%`；`ReviseView` 用 flex/grid `min-height:0` 取代减数 |
| 密度 | `data-density` 只改 4 个 token | 保持手动；compact 档可提示「建议紧凑」但不自动改 |

### 2.5 明确不做

- **不引入响应式栅格库**（Naive UI 的 `n-grid` / `useBreakpoint` 等）：Signal Print 是印刷式版面，不是 12 栏栅格；当前也没有用 `n-grid`，新增依赖无收益。
- **不用 JS 监听 resize 算布局**：除已有的壳层 `matchMedia`。
- **不做独立移动版 DOM / UA 分叉**：桌面产品，窄态是「缩放 + 小窗」而非手机。
- **不随 `vw` 缩正文字号**：正文 14px 固定，密度归 density token。
- **不用 `vh` 做全屏高度**：用 `100dvh` / `100%` / grid 行。
- **不为窄屏新增「移动端底部导航」**：rail 抽屉已覆盖。

## 3. 关键实现草图

```css
/* —— 壳层：只留 2 个窗口级刻度 + 容器声明 —— */
.app { height: 100dvh; }
.viewport { container: viewport / inline-size; }          /* 页面断点改看它 */
@media (width < 1024px) { /* 现 1023 规则，改 range 写法 */ }
@media (height < 720px) {
  :root { --canvas-top: 18px; --sect-gap: 30px; }
  .masthead { margin-bottom: 28px; }
}

/* —— 页面：按内容列宽响应（替换 1100/1180/1280 的页面级规则） —— */
@container viewport (width < 960px) {
  .ops-layout, .publishing-layout, .revise-layout, .settings, .opinion-grid { grid-template-columns: minmax(0, 1fr); }
  .reading-info, .focus-side, .aux-margin, .reading-notes { display: none; }
}
@container viewport (width < 720px) {
  /* 表格行卡化 / 表单自动折行 / 隐藏次级 meta */
}

/* —— 留白流体化（只动留白，不动字号） —— */
:root { --page-pad: clamp(20px, 2.4vw, 40px); }

/* —— 右栏 —— */
.drawer { width: min(500px, 100%); }
.inspector { width: min(420px, 100%); }
```

```vue
<!-- App.vue：rail 抽屉补全 -->
<SideRail v-if="app.authed" />
<button v-if="narrow && railOpen" class="rail-scrim" aria-label="关闭目录" @click="railOpen = false" />
<!-- watch(route.fullPath) → railOpen = false；Esc 分支加在弹层判断里；打开时聚焦 rail 第一项、关闭时把焦点还给 .top-dir -->
```

```ts
// 验收脚本：Electron 侧用 webContents.setZoomFactor(1.5) 模拟缩放；
// Playwright 侧用 viewport = 物理尺寸 / 缩放（CSS px）等价模拟。
```

## 4. 落地计划

### P0 · 壳层与底座（已完成）

- [x] `.app{height:100dvh}`；容器查询声明在 `.work`（`container: viewport / inline-size`，与 `.viewport` 等宽，且不改变 `LibraryView .lib-detail` 的 fixed 包含块）
- [x] rail 抽屉补全：`.rail-scrim` 遮罩、Esc 关闭、路由变更收起、焦点进入目录并归还触发按钮、`aria-modal` / `inert`、`transform` 过渡
- [x] `media` 写法统一为 range 语法；壳层只留 `width < 1024px`、`width < 720px`、`height < 720px`、`height < 560px`
- [x] `signal.css` 的 `232px` 改引用 `--rail-w`；`--titlebar-h` 校正为 40px 并被 `.topbar` / `.inspector` 引用
- [x] 账本表：compact 档 `.ledger{overflow-x:auto}` + 各 `.lg-*` 最小宽度兜底（横向滚动，不静默裁切）
- [x] 修 `ReviseView` 的 `calc(100vh - 210px)` → `100dvh`，单列时取消硬高度
- [x] Electron `minWidth` 1080 → 720、`minHeight` 680 → 560，窄窗与抽屉模式可直接触达

### P1 · 页面迁移（已完成）

- [x] 页面/组件级断点迁到 `@container viewport`（`signal.css` 页面总表置于文件末尾覆盖 v5 同名规则；视图/面板 scoped 样式各自迁移）
- [x] 双栏 grid（opinion / ops / review / publishing / revise / settings / library / workflow / login）`<960` 单列（library 详情 `<1040` 转覆盖层）
- [x] 账本模板 compact 档横向滚动兜底；`lg-topics` / `lg-library` 收列规则迁为容器查询
- [x] 固定列统计/表单 grid 改 `auto-fit` + `minmax(min(100%, …), 1fr)`（运营指标、决策元信息、战略配置、RSS 统计、发布指标、设置表单）
- [x] `drawer / inspector / side-drawer / lib-detail` 宽度收敛（`min(…,100vw)`，`<720` 全屏）
- [x] 复测 `.lib-detail`：容器改挂 `.work` 后 fixed 相对工作区定位，覆盖层不随列表滚动
- [x] 弹窗（`BaseModal` / Help / Palette）修正居中方式为 flex，`max-width:100%` 在窄屏真正生效

### P2 · 打磨（部分完成）

- [x] 展示字 `text-wrap: balance`、正文段 `text-wrap: pretty`
- [x] `--page-pad` 流体化 `clamp(20px, 2.4vw, 40px)`；short 刻度压 `--canvas-top/--sect-gap`
- [x] 弹窗/抽屉 `max-height: calc(100dvh - …)`；`BaseModal` 宽度上限复核（540 宽下 516px 居中）
- [ ] compact 档提示「建议紧凑密度」（不自动改）—— 暂不做
- [x] 缩放路径复核：以 720×453 / 540×340 CSS 视口等价验收 150% / 200% 缩放，无横向裁切；触控板捏合策略暂不动

### 实施备注（与调研稿的差异）

1. 容器挂载点：`.work` 而非 `.viewport`。`.viewport` 是滚动容器且含 `overflow`，同时 `container-type` 会成为 fixed 后代的包含块，会让 `LibraryView .lib-detail` 跟随列表滚动；`.work` 与 `.viewport` 等宽，效果等价且规避该风险。
2. 账本止损未新增 `.ledger-scroll` 包裹层（18 处模板逐一改 DOM 侵入大），改为 compact 档 `.ledger` 自身横向滚动 + 模板 `min-width`。
3. 验收脚本：`desktop/scripts/responsive-matrix.cjs`（`npm run qa:responsive`），覆盖 6 视口 × 9 路由 + rail 抽屉行为，截图写入 `.shots/responsive/`。

## 5. 验收：截图矩阵 + 自动断言

| 场景 | 窗口（物理） | 缩放 | CSS 视口 | 内容列 / 档位 | 期望 |
|---|---|---|---|---|---|
| 设计稿 | 1440×920 | 100% | 1440×920 | 1208 / full | 现状不改 |
| 常见笔记本 | 1366×768（可用高约 728） | 100% | 1366×728 | 1134 / wide + short | 双栏保留，矮窗口收紧 |
| Electron 最小 | 1080×680 | 100% | 1080×680 | 848 / medium + short | 单列、表格丢列 |
| 最小 + 125% | 1080×680 | 125% | 864×544 | 864 / medium + short（rail 已覆盖） | rail 抽屉、单列、无裁切 |
| 最小 + 150% | 1080×680 | 150% | 720×453 | 720 / compact 边界 + short | 抽屉、表格降级、无裁切 |
| 200% 压力 | 1080×680 | 200% | 540×340 | 540 / compact + tiny | 无横向裁切、可滚动、可关闭所有浮层 |
| 浏览器窄（Vite :5174） | 768×1024 | 100% | 768×1024 | 768 / medium（rail 覆盖） | rail 抽屉 + 遮罩可用 |
| 超宽 | 1920×1080 | 100% | 1920×1080 | 1688 / full | 版心 `--page-max:1200` 居中不拉伸 |

自动断言（建议放 `desktop/scripts/responsive-matrix.cjs`，沿用现有 `playwright-core` 与 `.shots/` 忽略目录）：

1. 对每个路由 × 上表视口：`viewport.scrollWidth <= viewport.clientWidth + 1`；
2. 所有可见 `.ledger-row` 的子元素 `getBoundingClientRect().right <= viewport.right`；
3. 任何可见按钮/表头 `scrollWidth <= clientWidth`（无静默截断）；
4. 浮层（drawer / inspector / palette / modal）`rect` 不超出视口，且关闭按钮可点；
5. rail 抽屉打开时 `document.activeElement` 在 rail 内，Esc 后回到触发器；
6. 截图存 `.shots/responsive/<route>@<w>x<h>.png`，人工抽检。

## 6. 风险与待确认

| 风险 | 说明 | 处置 |
|---|---|---|
| 容器查询 + fixed 后代 | `container-type` 让 `.viewport` 成为 fixed 的包含块 | 唯一在视口内的是 `LibraryView .lib-detail`，迁移时复测；其余浮层均在 App 根 / body |
| 1024 边界不连续 | 窗口 1024 → rail 展开，内容 792 → medium；1023 → rail 覆盖，内容 1023 → wide | 可接受（壳层模式切换）；介意可把覆盖阈值调到 1100，或做 56px 图标轨 |
| 旧 1100 断点语义 | 1101–1191 窗口会比现在更早单列 | 预期行为，属修正 |
| token 漂移 | `--rail-w` / `--titlebar-h` 已定义未引用 | P0 顺手核销 |
| Electron 版本 | 33（Chromium 130）偏旧但满足全部特性 | 升级不影响本方案 |
| 缩放实现 | 菜单 `zoomIn/zoomOut` 改 CSS 视口；触控板捏合是否生效需实测 | P2 复核 `setVisualZoomLevelLimits` |
| 测试环境 | jsdom 无 `matchMedia` / 容器查询 | 现有 `App` 相关单测确认 mock；响应式以截图矩阵为准 |


