# Agent 输出 UI（生成式 UI）· 方案调研与适配设计

> 调研日期：2026-12-23 · 状态：**P0 已落地**（2026-12-24，见 §11）；P1 未做
> 范围：`desktop/`（Electron 33 = Chromium 130 · Vue 3 · Signal Print）+ 后端对话链路（`graphs/orchestrator.py` · SSE · `Message.metadata`）
> 相关：[RESPONSIVE_UI.md](../../desktop/docs/RESPONSIVE_UI.md)（版面响应式）、[LANGGRAPH_AGENT_SPEC.md](LANGGRAPH_AGENT_SPEC.md)、[design.md](../../design.md)（v5 Signal Print）
> 核实说明：§2 的 npm 数据（版本 / 许可 / 发布时间 / 周下载）于 2026-12-23 用 registry.npmjs.org 与 api.npmjs.org 实查（GitHub star 数因 API 限流未取）；其余为公开知识整理，标「待核实」处未逐条回抓原文。

## 0. 结论

1. **走「声明式 UI 块 + 宿主组件目录」**：agent 不写 HTML/JS，也不自由拼装组件；后端把工具的结构化结果**确定性**地翻成少量受控的 block（JSON），桌面端用现有 Signal Print 组件渲染；未知/非法块回退纯文本。`answer` 文本永远是第一公民（可复制、可评测、是回退）。
2. **渲染引擎用开源的 `@json-render/vue`** 承载（Apache-2.0 · 0.24.0 · 2026-12-09 发布 · 周下载 8.9 万 · peer `vue ^3.5` + `zod ^4`，desktop 是 Vue 3.5.13 ✓）：catalog（zod）就是我们的 block 目录，`defineRegistry` 里写 8 个 Signal Print 的 Vue 组件，后端把 block 包成 1 棵 spec 树交给 `<Renderer>`；所谓「自研」只剩 block 组件本体（任何方案都省不掉）。不选 A2UI：官方渲染器只有 React / Lit / Angular，**Vue 没有官方包**（`@a2ui/vue` 404），社区件 `a2ui-vue` 停在 0.9.5 / 协议 v0.9、周下载 1,242；不选 MCP Apps / Apps SDK：iframe 沙箱是「第三方应用塞进别人宿主」的形态，自家桌面端引入是净负债（2026-12-23 npm 实查，见 §2）。
3. **协议改动只有一处**：现有 SSE 增加 `ui` 事件（`{"type":"ui","block":{…}}`），并把块持久化进 `message.metadata.blocks`（`extra_metadata` JSONB 已存在）；历史会话直接重放。`answer` / `citations` / `done` 不动。
4. **目录 v0 做 8 个块，P0 只做 4 个**：`sources`、`asset_list`、`task_list`、`approval_card` —— 后者是唯一交互块，顺手补上桌面端现在完全没接的 `approval_request` → `/runs/{id}/resume` 闭环。P1：`metrics`、`timeline`、`gaps`、`actions`。
5. **响应式**：agent 输出住在 500px 抽屉里（内容列 ≈ **442px**，且抽屉挂在 App 根、**不是** `.viewport` 容器的后代）→ 以 `.drawer-body` 为**具名容器**写 `@container`，只用 3 档：`narrow <360` · `regular 360–519` · `wide ≥520`（wide 为将来的全屏/加宽面板预留）。布局先靠内在（`auto-fit / minmax / flex-wrap`），容器查询只做**结构变化**（丢 snippet、收列、按钮纵排）；不缩字号；密度 / 主题 / 流式 / 截断 / 无权限 / 错误都走现有 token 与机制。与 `RESPONSIVE_UI.md` 的 viewport 刻度（compact / medium / wide / full）**是两套刻度，互不引用**。
6. 工作量：P0 2–2.5 人日（采用 json-render 后省掉手写分发与校验）；P1 2 人日；P2（截图矩阵 / a11y / 导出）1 人日。

> **修订 2026-12-23**：初稿第 2 条写的是「不引任何一家协议、自研块渲染器」；联网实查 npm 后改为「用 @json-render/vue 承载」，详见 §4.0。

## 1. 概念边界：agent 输出 UI 的四种形态

| 形态 | 代表 | UI 谁定义 | 渲染在哪 | 适合谁 |
|---|---|---|---|---|
| **A 声明式 JSON UI** | A2UI、Open-JSON-UI、json-render、Adaptive Cards、Thesys C1 | agent/后端输出 JSON 描述，宿主用自家组件渲染 | 宿主原生 DOM | 宿主有自己的设计系统，想完全控制视觉与安全 |
| **B 沙箱富前端** | MCP Apps（SEP-1865）、OpenAI Apps SDK、MCP-UI | 第三方作者写 HTML/JS/CSS | 宿主 iframe（沙箱 + 消息桥） | 开放生态：别人写的应用跑在你的聊天里 |
| **C 前端组件流** | Vercel AI SDK（`tool-*` parts / RSC `streamUI`）、LangGraph generative UI、CopilotKit（AG-UI） | 前端工程里写组件，模型只选「调哪个」 | 前端框架组件树 | 前端就是自家代码库、栈一致（React 为主） |
| **D 结构化结果 + 固定渲染** | 现状（`tool_result` → 进度行）；传统 function calling UI | 宿主写死 | 宿主 | 只要一个结果视图 |

我们今天的落点是 **D 的延长线**（只渲染 `tool` / `tool_result` 的 name + ok 计数），目标是把 A 做到「够用」；B 是将来做生态时才需要；C 因为栈是 Vue + Python SSE、且 `stream_writer` 已经在用，等价于「自己发块事件」，不引 SDK。

## 2. 业界方案速览（截至 2026-12）

### 2.1 A2UI（Google 发起，Apache-2.0）

- 定位：让 agent 发「声明式、框架无关的 UI 规格」，宿主用**自己的**原生组件渲染，官方口号是「把 agent 互操作带到用户界面」。
- 版本：npm 上 `@a2ui/*` 已是 0.19.0 系列（2026-12-22 发布；`@a2ui/web_core` 0.19.0 周下载 2,168,944、`@a2ui/react` 0.17.2 周下载 720,571，均 Apache-2.0）；协议历史版本（v0.8 → v0.9 → v1.0 candidate）未逐条回抓原文，待核实。
- 消息（v1.0 candidate，待核实）：`createSurface` / `updateComponents` / `updateDataModel` / `deleteSurface`；组件是**扁平列表**（`id` + 组件类型 + 属性），数据经 **dataModel** 绑定（JSON Pointer / 表达式）；一块 UI 区域叫 surface。v0.9 组件词汇：Row、Column、List、Card、Tabs、Text、Image、Icon、Button、TextField、CheckBox、ChoicePicker、DateTimeInput、Slider、AudioPlayer。
- 传输：JSONL 消息放进 SSE（AG-UI 集成）或 A2A，与传输解耦。
- 渲染器（2026-12-23 npm 实查）：官方只有 `@a2ui/react` 0.17.2、`@a2ui/lit` 0.17.2、`@a2ui/angular` 0.19.0（另有一批第三方 React 渲染器：`@copilotkit/a2ui-renderer` 1.93.1、`@lobehub/a2ui` 1.11.1 等）；**npm 上没有官方 Vue 包（`@a2ui/vue` 404）**。Vue 只能靠社区件：`a2ui-vue` 0.9.5（MIT，2026-10-04，周下载 1,242，peer `@a2ui/web_core@^0.9.1`，协议 v0.9）、`@voidable/a2ui` 0.57.1、`@standard_ui/a2ui` 0.7.1（适配器）。
- 适配判断：**不选**。「surface + 扁平组件 + dataModel」的分层值得借鉴；但其组件词汇是聊天机器人的通用件（Card / Tabs / Slider…），与 Signal Print「结构平铺、零圆角、不要卡片」的硬规则直接冲突，且 **Vue 侧没有官方渲染器**（社区件停在协议 v0.9）。将来若要把 XING 助手暴露给别的宿主，再考虑「把我们的 block 映射成 A2UI」。

### 2.2 Open-JSON-UI（OpenAI，v0.1 draft）

- 定位：OpenAI 把内部生成式 UI schema 开放的跨平台标准（v0.1，draft）。
- 组件：`Card`、`TextContent`、`Table`、`Row`、`Column`、`ListView`、`Gallery`、`Image`、`Divider`、`ButtonGroup`、`Button`、`Form`、`FormControl`、`MarkDownEditor` 等；官方自己标注 draft、未就绪生产（安全与完成度受限）。
- 生态：AG-UI 文档把 A2UI / MCP-UI（MCP Apps）/ Open-JSON-UI 并列为三种 generative UI specification；CopilotKit 的 `generative-ui` 仓库有 AG-UI、A2UI/Open-JSON-UI、MCP Apps 三套示例。
- 适配判断：**只做命名对照**（`sources`≈ListView、`metrics`≈Row+TextContent…），不采用。

### 2.3 json-render（Vercel Labs，Apache-2.0）

- 定位：spec（JSON）+ catalog（用 zod 声明可用组件与 props）+ renderer；catalog 约束、props 校验、state / action / visibility、数据绑定、SpecStream 增量补丁、devtools；**它自己不调模型**（`catalog.prompt()` + `useUIStream` 是可选的「模型直出 spec」路径，我们不用）。
- 实测（2026-12-23，registry.npmjs.org + api.npmjs.org）：`@json-render/core` **0.24.0**（2026-12-09 发布，周下载 **5,010,111**）；`@json-render/vue` **0.24.0**（同日，周下载 **88,952**，peer `vue ^3.5.0` + `zod ^4.0.0`，只依赖 `@json-render/core@0.24.0`）；`@json-render/react` 周下载 2,770,038。渲染器覆盖 react / vue / svelte / solid / react-native / next / remotion / react-pdf / chat / ink / tui / image 等，另有 `@json-render/devtools-vue`。
- Vue API（`@json-render/vue` README）：`defineCatalog(schema, { components: { X: { props: z.object(...), slots?, description } } })` → `defineRegistry(catalog, { components: { X: ({props, slots, emit}) => h(...) } })` → `<StateProvider><ActionProvider :handlers><Renderer :spec :registry /></ActionProvider></StateProvider>`；spec 是**扁平 element map**（`root` + `elements{key: {type, props, children[], slots, visible}}`）；`useUIStream` / `useChatUI` 在 Vue 里返回 `Ref`；另有 `@json-render/vue/server`（SSR）。
- 适配判断：**P0 直接采用它做承载（§4.0）**。省掉的是「手写 `v-for kind` 分发 + 手写校验 + 状态/动作管道」；省不掉的仍是 8 个 block 的 Vue 组件本体与 Signal Print 样式。

### 2.4 MCP Apps（SEP-1865）/ OpenAI Apps SDK

- **MCP Apps** 是 MCP 官方第一个扩展（2026-01 公告（待核实具体日期），已可生产）：tool 在 `_meta.ui.resourceUri` 指向一个 `ui://` 的 HTML 资源；宿主把它放进**沙箱 iframe** 渲染，经 JSON-RPC over `postMessage` 与宿主双向通信（`ui/initialize`、`ui/notifications/tool-input`、`ui/notifications/tool-result`、`ui/open-link`、`ui/message`、`ui/update-model-context` 等）；SDK `@modelcontextprotocol/ext-apps`。公告时已支持：**Claude（web + desktop）、Goose、VS Code（Insiders）、ChatGPT**，其余客户端陆续接入。
- **OpenAI Apps SDK**（2025-10 DevDay 的 ChatGPT Apps；文档现挂在 `developers.openai.com/plugins/...` 下）是同一形态的另一套桥：MCP server + widget HTML + `window.openai`（`toolInput / toolOutput / toolResponseMetadata / widgetState`、`callTool`、`sendFollowUpMessage`、`openExternal`、`requestDisplayMode`、`setWidgetState` …）。
- 适配判断：**不做**。它解决「别人写的应用跑进你的聊天宿主」；我们是「自家 agent 在自家桌面端输出自家组件」。用 iframe 的代价：多一套设计系统，主题/密度/键盘可达性/文本选择/复制全部要重做，包体增大（跨源 iframe 的 CSP 要维护），JSON-RPC 消息桥再多一层状态同步。**将来**若 ① 要把 XING 能力以 MCP App 暴露给 Claude/ChatGPT 用户，② 要让第三方在 XING 里放 UI —— 再评估。

### 2.5 Vercel AI SDK / LangGraph / CopilotKit（前端组件流）

- **AI SDK 5+**：`UIMessage` 以 `parts` 表示（`text`、`reasoning`、`tool-<name>`、`data-*`），`useChat`（`@ai-sdk/vue` 可用）把 parts 交给前端；「生成式 UI」= 把 `tool-<name>` part 映射到组件。React 侧另有 RSC 的 `streamUI`，Vue 没有对应物 —— 也就是「自己写 part→组件映射」，本质与我们的块渲染器相同。
- **LangGraph**：节点里 `stream_writer(...)` 发自定义事件，前端 `useStream()` 收 `ui` 消息渲染组件（React 为主）。我们 orchestrator 的 `_emit(runtime, {"type": "delta"})` 已经是这条路 —— 再加一个 `ui` 事件即是。
- **AG-UI / CopilotKit**：agent↔前端的开放事件协议（`RUN_*`、`TEXT_MESSAGE_CONTENT`、`TOOL_CALL_*`、`STATE_SNAPSHOT / STATE_DELTA` 等），文档明确「AG-UI 本身不是 generative UI 规范」，它承载 A2UI / MCP Apps / Open-JSON-UI 或自定义规范。迁移到 AG-UI 收益低（我们已有自己的 SSE 事件），但 `STATE_DELTA` 的「按路径增量更新」思路可借鉴到块的 patch。
- **Thesys C1**：商业「生成式 UI API」，返回 UI DSL + React SDK，可 theme；闭源商业 + React，不适用。
- **Adaptive Cards（Microsoft）**：老牌声明式卡片（Teams / Bot Framework），`AdaptiveCard / TextBlock / Action.Execute` 等；证明「声明式 + 宿主渲染」可长期维护，但视觉是通用卡片风。

### 2.6 对比表

| 方案 | 形态 | UI 定义者 | 交互回传 | 安全边界 | Vue 3 成本 | 成熟度（2026-12） | 对 XING 的结论 |
|---|---|---|---|---|---|---|---|
| A2UI | A | 模型/后端写 JSON 规格 | 动作走宿主回调 | 宿主组件目录决定渲染，无任意代码 | React / Lit / Angular 官方；Vue 仅社区件 `a2ui-vue` 0.9.5 | 0.19.0 系列（2026-12-22）· web_core 周下载 217 万 | 不选：Vue 无官方渲染器、组件词表与 Signal Print 冲突 |
| Open-JSON-UI | A | 模型写 JSON | 表单/按钮回调 | 同上，draft | 有社区渲染器 | v0.1 draft | 只做命名对照 |
| json-render | A | 模型/后端写 spec（受 catalog 约束） | actions + state | catalog 白名单 + zod 校验 + guardrails | **官方 `@json-render/vue` 0.24.0** | 活跃（Vercel Labs · 2026-12-09 · core 周下载 5.0M / vue 8.9 万） | **P0 采用：做渲染与 catalog 承载**（§4.0） |
| MCP Apps / Apps SDK | B | 第三方作者写 HTML/JS | `ui/message`、`callTool` … | iframe 沙箱 + CSP，边界复杂 | 不适用（iframe） | 官方 MCP 扩展，宿主多 | 不做（生态场景再议） |
| AI SDK / LangGraph UI | C | 前端 TS 组件 | 组件内回调 | 自家代码 | Vue 需自写映射 | 活跃（React 为主） | 等价于自研块渲染 → 不引 |
| 自研 block 分发器（备选） | A | 后端确定性映射 | 白名单 action（3 种） | 白名单组件 + 无 HTML/JS | 原生 Vue（约 200 行） | — | 回退：json-render API 变动 / 不想加依赖时用 |
| 现状（结构化结果） | D | 宿主写死 | 无 | — | — | 已有 | 作为回退保留 |

## 3. 现状审计（以代码为准）

| 项 | 现状 | 位置 |
|---|---|---|
| 输出通道 | `POST …/agent/conversations/{id}/messages/stream`，`text/event-stream`，`data: {json}\n\n`（无 `event:` 名，前端按 `payload.type` 分发） | `api/v1/creation/agent.py:106-128`、`desktop/src/api/stream.ts:9-70` |
| 事件序列 | `intent` → `tool` ×n → `tool_result`（`ok`、`citations` 只发**条数**）→ `delta`（文本块）→ `answer`（text + citations）→ `done` / `error`；写工具前 `approval_request`（`run_id`、`calls[{tool,args}]`、`question`）走 `interrupt()` 挂起 | `graphs/orchestrator.py:174-255`、`services/agent_service.py:613` |
| 挂起后 | 恢复走 `POST …/agent/runs/{run_id}/resume {approved}` → `{run_id, approved, status: COMPLETED|PENDING, answer?, citations?}`；完成时落一条 assistant 消息（metadata 带 `resumed / approved`）；`PENDING`（又撞到下一个审批）时不落消息，**也不返回下一个审批载荷** | `services/agent_service.py:487-542` |
| 引用 | `{type: task|activity|approval, id, label}`，`_collect_citations` 截 12 条；只在 `answer` 事件与 metadata 里，**桌面端 agent 模式没有消费它**（`citations` 只有 ask 模式在用）；没有标题/摘要 | `graphs/orchestrator.py:_collect_citations`、`ConversationDrawer.vue:358-395` |
| 渲染 | `answerToHtml()` 受限 Markdown（标题/引用/列表/粗体/行内码/`[n]` 上标）→ `v-html`；工具过程是 `<details>` 的纯文本行「✓ content.search」 | `desktop/src/lib/answerHtml.ts`、`ConversationDrawer.vue:617-634` |
| 桌面端未接 | `approval_request` 事件不处理；`desktop/src/api/agent.ts` 没有 `resume` 绑定 → **act 模式一旦需要审批，抽屉里没有完成闭环的入口** | `desktop/src/api/agent.ts`（只有 list/get/create/stream） |
| 容器 | `.drawer` 500px 固定、`max-width:100vw`、`position:fixed` 挂在 App 根（**不在 `.viewport` 容器内**）；`.drawer-body` `padding:26px 28px` → 内容列 ≈ **442px** | `signal.css:721-730, 1443-1446` |
| 持久化 | `ConversationMessage.extra_metadata` JSONB 已存 `citations` 等；历史回放只读 `content` | `models/conversation.py`、`agent_service.py:182-186` |
| 视觉 | Signal Print：零圆角、无柔影、发丝线分账本行、等宽元信息、每屏一处橙、**不要卡片**（R11 结构平铺） | `design.md` |

**推论**：

1. 现在「有数据、没界面」：`tool_result.citations` 只给数字；`answer.citations` 有 id/label 但前端不用；`approval_request` 没 UI。这三处正是 block 的第一批用户。
2. 抽屉内容列 442px 是**唯一真实尺寸**；宽度只会在「视口 < 500 或未来加宽面板」时变化 → 响应式要做的是「442 的稳定版 + 更窄的兜底 + 更宽的可选」。

## 4. 推荐方案：声明式 UI block

### 4.0 开源承载：`@json-render/vue`（修订后的默认）

初稿让 `uiBlocks.ts` + `BlockList.vue` 自己写 `v-for kind` 分发与校验；实查 npm 后改为**用 json-render 的 Vue 3 渲染器承载**，我们只写 catalog 和 8 个组件（§2.3 已核实数据）。

- **catalog = block 目录**：`defineCatalog(schema, { components: { AssetList: { props: z.object({...}), description }, ... }, actions: { route, prompt, resume_approval } })`。zod schema 是前端校验层；后端 Pydantic 仍是真源，两侧字段名由同一张表（§4.3）对齐。
- **registry = 8 个 Signal Print 组件**：`defineRegistry(catalog, { components: { AssetList: ({ props }) => h(AssetListBlock, props), ... } })` —— 组件本体是普通 SFC（`blocks/AssetListBlock.vue` …），样式仍全在 Signal Print 的 CSS 里。
- **spec = 一条消息一棵树**（前端 `toSpec(blocks)` 纯函数生成，不做模型直出）：

```ts
const spec = {
  root: 'msg_8f1',
  elements: {
    'msg_8f1': { type: 'BlockStack', props: {}, children: ['b_1', 'b_2'] },      // 只渲染 slots.default()
    'b_1':     { type: 'AssetList', props: { title: '命中 3 篇', items: [...], total: 3, truncated: false } },
    'b_2':     { type: 'ApprovalCard', props: { runId: '…', question: '…', calls: [...] } },
  },
};
```

  然后 `<StateProvider><ActionProvider :handlers="..."><Renderer :spec="spec" :registry="registry" /></ActionProvider></StateProvider>`；`emit('press')` / actions 回调里只认 §4.4 的 3 种。`BlockStack` 是唯一的容器节点，块全部是叶子（block 是「整块组件 + props 列表」，不是任意 UI 树）。

- **不用 json-render 的部分**：`catalog.prompt()` / `useUIStream`（让模型直出 spec，与「后端确定性映射」相悖）；`state` / `$bindState`（块是只读派生，唯一可变状态是 approval 的提交态，放组件本地）。
- **依赖成本**：`@json-render/core@0.24.0`、`@json-render/vue@0.24.0`、`zod@^4`（desktop 现在没有 zod），可选 `@json-render/devtools-vue`；peer `vue ^3.5.0` 与 desktop 的 `vue 3.5.13` 相符；`package-lock.json` 必须同步（AGENTS 硬要求）。
- **回退护栏**：json-render 还是 0.x（无 1.0 承诺）→ 精确 pin 版本；`toSpec()` / `parseBlocks()` 留在 `desktop/src/lib/uiBlocks.ts` 做薄适配层，若 API 变动或决定去依赖，只改这一个文件换成手写 `v-for kind` 分发（约 200 行，即初稿方案）。块 ≤ 8 个、只 1 层树，用不到 json-render 的嵌套 / 表达式能力 —— 这是「买保险」，不是「买功能」。
- **什么时候不用它**：团队坚持「不为 8 个块加 3 个依赖」→ 初稿的纯手写分发器依然成立，差别只在 200 行分发代码与 devtools。

### 4.1 数据流

```
工具执行（ToolResult.data / citations）
   │  确定性映射，不改模型输出
   ▼
graphs/ui_blocks.py : build_blocks(tool, result) → list[Block]      （纯函数，不碰 DB）
   │
   ├─ 执行中：runtime.stream_writer({"type":"ui","block":{…}})      → SSE `ui` 事件（先到先渲染）
   └─ 收尾 write_answer：把本次 run 的 blocks 放回 state → 落库
                                          └→ assistant message.metadata.blocks = [...]
前端 ConversationDrawer
   ├─ 流式：收到 `ui` 事件 → push 进 UiMessage.blocks → 渲染
   └─ 历史：getAgentConversation().messages[i].metadata.blocks → 同一组件渲染
```

要点：

- **P0 不让模型产出 block**：映射规则写在后端（`tool → block`），可单测、可评测、不花 token、不会被提示词注入带偏。
- 模型最多影响「查什么」（工具参数），不决定「渲染成什么」；将来若要模型选块（例如这次用 `metrics` 还是 `task_list`），也走**枚举参数**而不是自由 JSON。
- 块是**只读派生**：同一 run 重放（重试 / 重开历史）得到同一组块；唯一可变状态是 `approval_card` 的裁决。

### 4.2 事件与持久化契约

SSE 新增一种事件（现有通道不变）：

```json
{"type": "ui", "block": {
  "id": "b_7f3a",
  "kind": "asset_list",
  "v": 1,
  "title": "命中 3 篇相关资产",
  "props": { "items": [{"id": "…", "title": "…", "snippet": "…", "kind": "CONTENT"}], "total": 3, "truncated": false }
}}
```

- `id`：消息内稳定 —— 同 `id` 重发 = 覆盖（patch）；`kind` + `v`：schema 版本；`props`：只放该 kind 的白名单字段（Pydantic `model_validate` 通过才发；不过就不发）。
- 上限：单消息 ≤ 6 块，单块序列化 ≤ 2000 字符，列表 ≤ 12 项（`citations` 已是 12）；超了 `truncated: true`，块内写「仅显示前 N 条」。
- 持久化：`assistant message.metadata = {"citations": [...], "blocks": [...], "ui_version": 1}`；`done` 事件里的 `message` 已带 metadata，前端以它为准合并（现有 `r.id = persisted.id` 那条路径）。历史接口原样返回 metadata。
- 回退：前端 `parseBlocks()` 遇未知 `kind` / `v` / 校验失败 → 整块丢弃，在文本下方留一行等宽小字「另一版本的一张卡片（asset_list）」；**不报错、不空白**。进 `<Renderer>` 之前由 `toSpec()` 过滤干净（json-render 对 catalog 外 `type` 的渲染行为未实测），`BlockList.vue` 外层再包一层 error boundary → 异常时退化为等宽文本行。

### 4.3 组件目录 v0

| kind | 数据来源（现有工具） | props（白名单） | 交互 | 优先级 |
|---|---|---|---|---|
| `sources` | `answer.citations`（需补 `title`）+ ask 的 `AskCitation` | `items[{n, type, id, title, snippet?, label?}]` | 点击 → 现有 `openCitation` / 路由 | **P0** |
| `asset_list` | `content.search` / `knowledge.search` 的 `data.hits` | `items[{id, title, snippet?, kind?, score?}], total, truncated` | 点击 → `/library/:id`；「查看全部」→ 搜索页 | **P0** |
| `task_list` | `task.list` / `task.create|retry|cancel` 的结果 | `items[{id, task_type, status, created_at?}]` | 点击 → 任务所在视图；状态点用 moss/ochre/claret | **P0** |
| `approval_card` | `approval_request` 事件（`run_id, calls, question`） | `run_id, question, calls[{tool, args}], state: pending|approved|rejected|expired` | **批准 / 拒绝** → `POST /runs/{run_id}/resume` | **P0** |
| `metrics` | `analytics.quality` / `analytics.cost` / `system.read_state` | `items[{label, value, unit?, delta?, tone?}]` | 无（只读） | P1 |
| `timeline` | `activity.read` | `items[{at, event_type, label, importance?}]` | 点击 → 活动 / 内容 | P1 |
| `gaps` | `ToolResult.coverage / gaps / truncated` | `coverage, gaps[], truncated` | 无 | P1 |
| `actions` | 收尾时按 intent / tool 生成建议 | `items[{label, action{…}}]` | 追问（复用 `sendAgent`）/ 站内路由 | P1 |

**为什么是这 8 个**：每个都对得上现有一个工具的真实返回形状，没有一个为了「演示」而造。P0 的 4 个覆盖三条「现在看不到」的主线：证据（`sources` / `asset_list`）、执行结果（`task_list`）、人机闸门（`approval_card`）。

**不做**：自由图表（ECharts 类）、任意表格、富文本编辑器、iframe —— 在 442px 抽屉里都没有落点。

### 4.4 交互回传（只有 3 种 action）

```ts
type BlockAction =
  | { kind: 'route'; to: string }                  // 仅站内路由，前缀白名单（/library /workflow /operations …）
  | { kind: 'prompt'; text: string }               // 作为下一条用户消息发给同一对话（复用 sendAgent）
  | { kind: 'resume_approval'; runId: string; approved: boolean }
```

- **绝不**允许 `url:` / `javascript:` / 直出 `href`；外链（若有）走 `window.open` + `rel=noopener`（Electron 主进程 `setWindowOpenHandler` 已在拦截）。
- `approval_card` 状态机：`pending → submitting`（按钮禁用 + 等宽小字「提交中」）`→ approved | rejected`；失败（网络 / 409 已裁决 / 404 run 没了）→ `error` 文案回卡片（`role="alert"`）并恢复按钮；`PENDING`（又撞下一个闸门）→ 卡片置 approved 并提示「还有下一项待确认」。
- 审批结果落地：`COMPLETED` → 把 `answer` 追加为后续段落（或直接渲染 `answer` + `sources` 块）；`PENDING` → **需要下一个 `approval_request` 载荷**，现在 `AgentResumeOut` 不带，建议补 `pending: {calls, question} | null`（或前端 `GET /runs/{id}` 拉）——记为后端小改。
- 幂等：`resume` 对已裁决 run 返回 409（现有）→ 卡片标 `expired`。

## 5. 响应式适配（核心）

### 5.1 容器与刻度

- **容器**：`.drawer-body { container: drawer / inline-size; }`（它已是 `position:relative`；`container-type: inline-size` 的 layout containment 对抽屉内 `position:absolute` 的 `.cite-pop` 无影响 —— 它本来就以 `.drawer-body` 为包含块）。抽屉挂在 App 根、不是 `.viewport` 的后代 → **不能**复用 `RESPONSIVE_UI.md` 的 `@container viewport` 刻度，单独起名 `drawer`。
- **宽度**：100% 时内容列 = 500 − 2(border) − 56(padding) = **442px**；视口 ≥ 500 时它不变（150% / 200% 缩放下的 720 / 540 CSS 视口仍是 442）。视口 < 500（≈ ≥ 260% 缩放）→ 抽屉 `max-width:100vw` 生效 → 内容列 = 视口 − 56（如 304）。未来若加「展开抽屉 / 全屏助手」，内容列会到 600–1200。
- **三档（按内容列宽，不按窗口）**：

| 档 | 内容列宽 | 何时出现 | 策略 |
|---|---|---|---|
| `narrow` | < 360 | 视口 < 416（≈ ≥ 260% 缩放）；未来窄面板 | 去次要信息（snippet、编号、时间）、按钮纵排、标题 2 行截断 |
| `regular` | 360–519 | **默认：442** | 完整行式账本：主行 + 1 行摘要 + 右侧元信息 |
| `wide` | ≥ 520 | 未来展开 / 全屏助手、或把助手搬进页面 | 才允许「元信息独立一列」「指标 3–4 列」这类加宽布局 |

- **内在布局优先**：能 `repeat(auto-fit, minmax(min(100%, 150px), 1fr))` 的绝不写断点（`metrics`、`actions`）；`grid/flex` 子项一律 `min-width: 0`，长词 `overflow-wrap: anywhere`。
- **不做**：`vw` 收缩字号（正文固定 14.5px，元信息 11–12px 等宽）；JS resize 计算（除既有 `matchMedia`）；嵌套滚动（抽屉体是唯一滚动容器 —— 列表用「前 5 + 查看全部」，不用 `max-height + overflow`）。

### 5.2 每个块的三档处方

| 块 | regular（默认 442） | narrow（< 360） | wide（≥ 520，可选） |
|---|---|---|---|
| `sources` | 行：`[n]`(等宽 20px) + 标题(1 行) / snippet(1 行，墨 3) | 隐藏 snippet；标题 2 行 | 右侧加 meta 列（类型/分数） |
| `asset_list` | 行：序号 + 标题(1 行) + snippet(1 行) + kind 等宽小标 | 去 kind、去 snippet；标题 2 行 | 加 `updated_at` 列 |
| `task_list` | 行：状态点 + `task_type` + 短 id(8) + 时间 + 「打开」 | 去 id、时间；「打开」变整行点击 | 加 `task_id` 全码列 |
| `approval_card` | 问题 + 调用清单（tool + args 摘要 `<details>`）+ 按钮横排（批准=主按钮 / 拒绝=次按钮） | 按钮纵排全宽，批准在上 | 同 regular |
| `metrics` | `auto-fit minmax(120px,1fr)` → 442 下 3 列 | 2 列（auto-fit 自然得到） | 3–4 列 |
| `timeline` | 左时间(等宽) + 右事件，一行一条 | 时间换到上方 | 同 regular |
| `gaps` | 项目符号列表 | 同 | 同 |
| `actions` | 换行按钮组（文本按钮，非橙色实心） | 纵排 | 一行 |

### 5.3 四个非宽度维度

| 维度 | 机制 | 规则 |
|---|---|---|
| 密度 | `data-density="compact|comfortable"`（现有 token） | 行高用 `min-height: var(--row-h)`、纵向留白用 token，不写死 px；compact 自动变紧，不另写规则 |
| 主题 | 只引 `--paper / --ink* / --rule / --cinnabar*` 等 token | 不写死颜色；深色「墨夜」自动跟随；状态色只用 moss / ochre / claret + wash |
| 状态 | 块自带 `state`：`loading`（等宽「读取中…」一行）/ `ready` / `empty`（不发块）/ `truncated` / `error` / `disabled`（无权限） | 文案短句 + 下一步（R12）；错误 `role="alert"`；无权限给原因而不是隐藏 |
| 动效 | 块出现不做入场动画；只在按钮提交与状态切换用 120–200ms 透明度 | 尊重 `prefers-reduced-motion`（已有） |

### 5.4 流式与滚动

- 块**只在完整时**发（P0 不流式 patch props，不做骨架屏）；块到达时若用户不在底部（`scrollBottom(force=false)` 的 160px 阈值），**不**强制滚。
- 文本与块交错：`delta` 期间只长文本；`ui` 事件可能早于 `answer`（`tool_result` 后、`answer` 前）→ 块按**到达顺序**排在文本之后（文本是主段、块是证据区）；`approval_card` 例外 —— 没有文本时它自己就是内容。
- 历史回放与流式同构：`metadata.blocks` → 同一个 `BlockList` 组件。

### 5.5 视觉版式（Signal Print 的「块」不是卡片）

- 不用圆角 / 阴影 / 底色卡片：块 = 一条 **1px 发丝线**（`--rule`）开头的平铺段落 + 等宽 kicker 行（`ASSET_LIST · 03`）+ 可选标题（Archivo 600，13–14px）；行与行发丝线，行高 ≥ 44px（舒适）/ `--row-h`（紧凑）。
- 每屏一处橙：一条 assistant 消息里**只有** `approval_card` 的「批准」是橙色实心按钮（主操作），其他块的动作是 `--cinnabar-text` 文字按钮（同现有 `.answer-actions`）；引用上标沿用 `.cite`。
- 编号 / 计数 / 时间 / 状态一律 `--font-mono` 小号；状态点 6px 方点（moss / ochre / claret），不用彩色 badge。
- 块与正文间距 `18px`；块标题不抢 `h` 层级（不做 `<h*>`）。

### 5.6 可访问性

- 语义：`sources` / `asset_list` / `task_list` 用 `<ul role="list">` + 每项一个可聚焦 `<button>`（整行可点，`aria-label` 带标题与类型）；`metrics` 用 `<dl>`；`timeline` 用 `<ol>`；`approval_card` 用 `<fieldset>` + `<legend>`（问题文本），按钮提交态 `aria-busy`。
- 流式：`answer` 容器 `aria-live="polite"` 只在 `streaming` 时开、`done` 后关（避免读屏器反复打断）；块到达不抢焦点。
- 键盘：`Tab` 顺序 = DOM 顺序；行内动作是独立 `<button>`，不做 `div onclick`；块不是浮层，`Esc` 不作用于块。
- 对比度：只用现有 token（已实测 ≥ 4.5:1）；a11y 断言进 `npm run test:unit`（见 §7）。

## 6. 落地蓝图（文件级）

**后端**

- `src/xing/schemas/agent_ui.py`（新）：`BlockEnvelope` + 每 kind 的 Pydantic 模型（`kind: Literal[...]`、`v: Literal[1]`、`props` 子模型）。
- `src/xing/graphs/ui_blocks.py`（新，纯函数，不 import DB / services）：`blocks_from_tool_result(tool, result) -> list[Block]`、`blocks_from_citations(citations) -> Block | None`、`merge_blocks(...)`；单测 `tests/graphs/test_ui_blocks.py`。
- `src/xing/graphs/orchestrator.py`：`_run_tool_calls` 在 `tool_result` 后按白名单发 `ui`（`stream_writer`）；`request_approval` 发 `approval_request` 时同时发 `approval_card`；`write_answer` 汇总 `state["ui_blocks"]`。
- `src/xing/services/agent_service.py`：`_stream_graph_message` 收集 `ui` 事件 → 落 `extra_metadata["blocks"]`；`resume_run` 落库的消息同样写 `blocks`；`AgentResumeOut` 补 `pending`（下一闸门载荷）—— **先做，否则 PENDING 没 UI**。
- `src/xing/schemas/agent.py`：`AgentResumeOut` 加 `pending: dict | None`（改契约 → `make apidoc` + `make contract-check`）。
- 引用补 `title`：由工具 handler 在 citations 里顺带给出（它有 session 与行数据），`_collect_citations` 去重时保留字段；不动表结构。

**桌面端**

- `desktop/src/api/agent.ts`：加 `resumeAgentRun(wsId, runId, approved)`；事件类型补 `ui`（`onEvent` 已有，只是 payload）。
- `desktop/package.json`：+ `@json-render/core@0.24.0`（精确 pin）、`@json-render/vue@0.24.0`、`zod@^4`；同步 `package-lock.json`（AGENTS 硬要求）。
- `desktop/src/lib/uiBlocks.ts`（新）：`AgentBlock` 联合类型 + `parseBlocks(raw: unknown): AgentBlock[]`（先按白名单过滤，不过就丢）+ `toSpec(blocks): Spec`（包成 json-render 的 `{root, elements}` 树，`BlockStack` 为根）+ `blockToText(block): string`（复制 / 导出）。
- `desktop/src/components/agent/blockCatalog.ts`（新）：`defineCatalog`（zod，8 个 kind 的 props schema + 3 个 action）+ `defineRegistry`（`AssetList: ({props}) => h(AssetListBlock, props)` …）。
- `desktop/src/components/agent/blocks/*.vue`：`SourcesBlock`、`AssetListBlock`、`TaskListBlock`、`ApprovalCardBlock`（P0）；`BlockStack.vue`（只渲染 `<slot/>`）、`BlockShell.vue`（kicker + 发丝线）。
- `desktop/src/components/agent/BlockList.vue`：`<StateProvider><ActionProvider :handlers><Renderer :spec="toSpec(blocks)" :registry="registry" /></ActionProvider></StateProvider>` + error boundary 回退成一行等宽文本。
- `desktop/src/components/ConversationDrawer.vue`：`UiMessage.blocks?: AgentBlock[]`；`ui` 事件按 `id` push / 覆盖；历史加载读 `metadata.blocks`；`approval_card` 调 `resumeAgentRun` 并处理 `PENDING / COMPLETED`。
- `desktop/src/styles/signal.css`（或新 `blocks.css`）：`.drawer-body{container:drawer/inline-size}`、`@container drawer (width < 360px)`、`@container drawer (width >= 520px)`、块 / 行基础样式。

## 7. 验收

- 单测（vitest）：`parseBlocks` 合法 / 缺字段 / 未知 kind / 超长 / 恶意字段（`<script>`、`javascript:`）→ 丢弃或转义；`toSpec` 形状快照；catalog 的 zod props 校验；`BlockList` 对未知 type / 渲染抛错 → error boundary 回退文本；`blockToText` 快照；每个块组件用 fixture 断言关键文案与可点元素。
- 截图矩阵（`desktop/.shots/` 口径，Playwright / Electron）：

| 场景 | 内容列 | 档位 | 断言 |
|---|---|---|---|
| 默认 1440×920 @100% | 442 | regular | 8 个块不溢出；无横向滚动条 |
| 1080×680 @150% | 442 | regular | 同上；文本不裁 |
| 1080×680 @200% | 442 | regular | 同上 |
| 1080×680 @260% | ≈ 304 | narrow | snippet / 编号消失；按钮纵排；无横向滚动 |
| 未来展开抽屉（600+） | ≥ 520 | wide | 元信息独立列；指标 3–4 列 |
| 深色 + compact 密度 | 442 | regular | token 生效、行高收紧 |

- 契约门禁：`make apidoc-check` / `make frontend-api-check`（`AgentResumeOut.pending` 是改契约的）、`make architecture-check`（`graphs/` 不 import services）。
- 回归：现有 `answerToHtml` 渲染、`copy`、`重试`、reduced-motion 路径不变。

## 8. 落地计划与工作量

**P0 · 协议 + 4 块（2–2.5 人日）**

- [ ] `agent_ui.py` + `ui_blocks.py` + 单测（0.5）
- [ ] orchestrator 发 `ui`；`agent_service` 落 `metadata.blocks`；`AgentResumeOut.pending`（0.5）
- [ ] 引 `@json-render/core` + `@json-render/vue` + `zod@^4`（pin 0.24.0，同步 lock）；`blockCatalog.ts`（defineCatalog / defineRegistry）+ `toSpec` + `BlockStack` / `BlockShell` + 4 个块 SFC（1）
- [ ] `ConversationDrawer` 接 `ui` 事件与历史回放；`approval_card` → `resumeAgentRun`（0.5–1）
- [ ] 引用补 `title`（工具 handler / `_collect_citations`）

**P1 · 交互与其余块（2 人日）**

- [ ] `metrics` / `timeline` / `gaps` / `actions` 四块（1）
- [ ] `actions` → 追问 / 路由；`sources` 与 ask 的 `AskCitation` 合并（0.5）
- [ ] `approval_card` 的 `PENDING` 串联（连续审批）（0.5）

**P2 · 打磨（1 人日）**

- [ ] 截图矩阵脚本 + 三档断言（0.5）
- [ ] `blockToText` → 「复制」包含块文本；a11y 名称 / 角色 / aria-live（0.25）
- [ ] 评测：把「带块回答」纳入现有对话评测样本（0.25）

## 9. 不做 / 以后再说

- 不做任意 HTML/JS 沙箱（MCP Apps）—— 生态场景再议（把 XING 能力暴露给外部宿主，或引入第三方 UI）。
- 不做模型直出 UI JSON（P0 是确定性映射）；将来若做，只给**枚举参数**的 `ui.emit` 工具 + 同一套校验。
- 不引入 A2UI / MCP Apps；json-render 只做**渲染承载**（§4.0），不用 `catalog.prompt()` / `useUIStream` 的模型直出路径。若最终决定零依赖，回退到手写 `v-for kind` 分发（约 200 行）。
- 不做流式 patch / 骨架屏；不做内嵌滚动；不做图表库。
- 不迁 AG-UI / AI SDK UI 协议；现有 SSE 事件协议继续用。

## 10. 参考

- A2UI — <https://a2ui.org/> ；规范 <https://a2ui.org/specification/> ；v1.0 candidate <https://a2ui.org/specification/v1.0-a2ui/> ；渲染器生态 <https://a2ui.org/ecosystem/renderers/>
- Open-JSON-UI（OpenAI，v0.1 draft）— 见 AG-UI「Generative UI Specs」<https://docs.ag-ui.com/concepts/generative-ui-specs> ；示例仓库 <https://github.com/CopilotKit/generative-ui>
- json-render（Vercel Labs）— <https://github.com/vercel-labs/json-render> ；文档 <https://json-render.dev/docs/quick-start> ；npm：<https://www.npmjs.com/package/@json-render/vue> · <https://www.npmjs.com/package/@json-render/core>
- A2UI npm 实查（2026-12-23）：<https://www.npmjs.com/package/@a2ui/web_core> · <https://www.npmjs.com/package/@a2ui/react> ；Vue 社区件 <https://www.npmjs.com/package/a2ui-vue>（官方 `@a2ui/vue` 不存在，registry 返回 404）
- MCP Apps（SEP-1865）— <https://github.com/modelcontextprotocol/modelcontextprotocol/tree/main/seps/1865-mcp-apps-interactive-user-interfaces-for-mcp> ；公告 <https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/>
- OpenAI Apps SDK / Plugins — <https://developers.openai.com/plugins/build/chatgpt-ui>
- AG-UI — <https://docs.ag-ui.com/concepts/generative-ui-specs> ；CopilotKit《The Developer's Guide to Generative UI in 2026》<https://www.copilotkit.ai/blog/the-developer-s-guide-to-generative-ui-in-2026>
- Vercel AI SDK — <https://ai-sdk.dev/docs/ai-sdk-ui/chatbot-tool-usage>
- 项目内：`desktop/docs/RESPONSIVE_UI.md`、`design.md`、`docs/architecture/LANGGRAPH_AGENT_SPEC.md`

## 11. 落地记录（P0，2026-12-24）

**后端**

- `src/xing/schemas/agent_ui.py`（新）：block 契约（4 个 kind，`extra="forbid"`，`validate_block()` 白名单校验；上限 6 块 / 2000 字符 / 12 项）。
- `src/xing/graphs/ui_blocks.py`（新，纯函数）：`blocks_from_tool_result`（`content.search` / `knowledge.search` → `asset_list`；`task.list` / `task.create|retry|cancel` → `task_list`）、`blocks_from_citations`（→ `sources`）、`approval_card_block`（→ `approval_card`，pending / approved / rejected 同 id）。
- `src/xing/graphs/orchestrator.py`：state 加 `ui_blocks`；`run_tools` 执行后发 `ui` 事件；`request_approval` 挂起前发 `approval_card`（pending），裁决后以同 id 返回 decided 块；`write_answer` 发 `sources` 块。
- `src/xing/graphs/events.py`：`EventType` 加 `ui` / `approval_request`；`RunEvent.for_ui` / `for_approval_request`。
- `src/xing/graphs/runtime.py`：`_to_event` 透传 `ui`；`stream_graph` 遇到 `__interrupt__` → 发 `approval_request`、**不** `finish_run`、**不**发 `done`（run 保持 RUNNING，与 `invoke_graph` 同口径）；新增 `interrupt_payload()`。
- `src/xing/services/agent_service.py`：`_sse_event` 映射 `ui` / `approval_request`；`_stream_graph_message` 收集 blocks（同 id 覆盖）→ `message.metadata.blocks`，挂起时不落空助手消息；`resume_run` 落 `blocks`、返回 `pending`。
- `src/xing/schemas/agent.py`：`AgentResumeOut.pending: dict | None`（`docs/API.md` 已重新生成）。

**桌面端**

- 依赖：`@json-render/core@0.24.0`、`@json-render/vue@0.24.0`、`zod@^4`（`package-lock.json` 同步）。
- `desktop/src/lib/uiBlocks.ts`：`parseBlock` / `parseBlocks` / `mergeBlocks` / `toSpec` / `blockToText`（前端再校验；未知 kind 整块丢弃）。
- `desktop/src/components/agent/blockCatalog.ts`：`defineCatalog(schema, { components: BlockStack / Sources / AssetList / TaskList / ApprovalCard })` + `defineRegistry` → registry（回调闭包 route / prompt / resume）。
- `desktop/src/components/agent/BlockList.vue` + `blocks/*.vue`（4 个块 + BlockStack）：`<JSONUIProvider><Renderer :spec :registry /></JSONUIProvider>`；`onErrorCaptured` → 等宽文本兜底。
- `desktop/src/styles/agent-blocks.css`：Signal Print 块样式 + `@container drawer (width < 360px)` 窄档。
- `desktop/src/components/ConversationDrawer.vue`：`UiMessage.blocks`；`ui` / `approval_request` 事件；历史 `metadata.blocks`；`.drawer-body { container-type: inline-size; container-name: drawer }`。
- `desktop/src/composables/useAgentBlocks.ts`：`pendingApprovalBlock` / `useAgentBlocks`（路由白名单、追问、`decideApproval`：PENDING 叠下一张卡，COMPLETED 重读会话）。
- `desktop/src/api/agent.ts`：`resumeAgentRun` + `AgentResumeResult` / `AgentApprovalPending` 类型。

**测试**

- `tests/test_ui_blocks.py`（9）：映射 / 去重 / 截断 / 2000 字符上限 / 同 id 稳定 / 白名单校验 / `_sse_event`。
- `tests/test_orchestrator_graph.py` 增 2：`stream_graph` 挂起 → 只发 `approval_request` 且 run 保持 RUNNING；`ui` 块流（task_list + sources）。
- `desktop/src/lib/uiBlocks.test.ts`（8）、`desktop/src/components/agent/BlockList.test.ts`（3，真挂载 `<Renderer>`）。

**未做 / 下一步（P1）**

- `metrics` / `timeline` / `gaps` / `actions` 四个块；`sources` 行点击跳转（P0 只读）；`prompt` 动作暂无块使用。
- 截图矩阵（1440×920 / 1080×680@150–260% / 深色 + compact）未跑（需起 dev + Electron）。
- 全量 `pytest -q`：1252 passed，1 failed = `test_file_sizes_ratchet_cannot_grow`（10 个文件超预算：`ConversationDrawer.vue` 改动前已 725 行 > 600 默认预算，其余 9 个是并行改动，本轮未动）。