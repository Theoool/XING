# 桌面端 UI / 交互重构 · v3.1 Signal Print

> 依据：`docs/archive/design-v3.1-paper-edition.md`（信息架构、交互模型、迁移路线）
> 视觉与交互对照：`design-preview.html`（v5 · Signal Print 是预览稿的最终层）

## 落地内容

### 设计系统
- `src/styles/signal.css`：从 `design-preview.html` 抽取的完整规范表（四层纸 → 信号印刷：留白 / 墨黑 / 信号橙 #FF3D00、零圆角、发丝线、无阴影、硬边偏移影只给浮纸）。
- `src/styles/tokens.css`：旧变量名 → 新令牌的别名层（`--accent → --cinnabar`、`--surface → --sheet`、`--ok/--warn/--bad → --moss/--ochre/--claret` …），尚未重写的页面样式自动跟随。
- `src/styles/app.css`：通用布局工具、旧类名到新视觉的映射（`.chip` 文本 chip、`.card` 扁平纸页、`.table` 账本观感、`.meter` 2px 墨线、`.empty` 稿纸空态）。
- 字体随应用打包：`@fontsource-variable/archivo`（含 wdth 轴）、`@fontsource-variable/noto-sans-sc`、`@fontsource-variable/jetbrains-mono`，`main.ts` 引入；断网一致。

### 外壳
- `SideRail.vue`：232px 深墨平面、字标「星 XING」、三组纯文字导航（工作 / 交付 / 治理，运营仅 ADMIN/EDITOR）、底部 `问资产 ⌘/` `助手 ⌘J` `排字` `用户行` `目录 ⌘B`；工作区切换与用户菜单（主题 / 密度 / 颗粒 / 设置 / 退出）。
- `TitleBar.vue`：46px 书眉顶条（面包屑 / `⌘K` 搜索或执行 / 排字状态 / 窗口控制），演示模式 24px 细条改为反白墨条。
- `App.vue`：`rail-collapsed` / `rail-open` / `focus-mode`、路由与抽屉深链同步、全局键盘语法。

### 全局浮层
| 组件 | 说明 |
|---|---|
| `CommandPalette.vue` | 640px 双栏（动作 / 前往 / 资产 / 选题），动词优先、右侧预览与键位、无结果兜底「问资产」 |
| `ConversationDrawer.vue` | 问资产 / 助手 合并为右侧 480px 抽屉，文档流（用户提问 = 墨块）、引用 `[n]` 浮纸预览、流式、保存为资产、助手里「记忆」标签（今天 / 摘要 / 长期事实） |
| `InspectorDrawer.vue` | 右 420px 旁批检查器，`useInspector()` 通用载荷（kicker / 标题 / 状态词 / 段落 / 引用 / 日志 / 动作） |
| `TaskSlip.vue` | 排字房：运行 / 失败 / 完成，2px 墨线进度、停止、打开 |
| `AnnotationSlip.vue` | 批注条：底部居中、单条、悬停暂停、带动作 6s；`app.toast()` 全部改走它（取代右下角 toast） |
| `HelpSheet.vue` | `?` 快捷键速查 |
| `ConfirmDialog.vue` + `app.confirm()` | 480 浮弹；7 处 `window.confirm` 全部替换为全局确认（危险按钮 claret 实心） |

### 键盘语法（App.vue）
`⌘K` 命令 · `⌘/` 问资产 · `⌘J` 助手 · `⌥T` 排字 · `⌘B` 目录 · `⌘.` 专注 · `G` + `T/D/S/W/L/P/I/O` · `/` 查询 · `J/K` 选择 · `Enter` 打开 · `X` 勾选 · `1/2` 推进 / 否决 · `⌘Z` 撤销批注条 · `⌘Enter` 提交 · `Esc` 逐层退出 · `?` 速查。

### 已重写的页面
今天 / 发现（推荐·热榜·追爆款·作者）/ 选题（Ledger + 检查器 + 原位判断）/ 创作（Ledger）/ 资产（Ledger + 阅读详情）/ 发布 / 洞察 / 运营 / 设置 / 登录 / 修订 / 阅览全部。

### 路由迁移
`/hotlist → /discover?tab=rank`、`/viral → /discover?tab=viral`、`/authors → /discover?tab=authors`、`/memory → /agent?tab=memory`、`/library/knowledge → /library?tab=knowledge`；`/ask`、`/agent` 保留深链，渲染为抽屉（底层用今天占位）。

### 兼容层
`components/ui/naive-shim.ts`：把最后 6 个仍 `import ... from 'naive-ui'` 的文件改指向最小替身（按钮 / 输入 / 标签 / 空态 / 骨架 / 进度 / 弹窗），业务视图不再依赖 Naive UI。

## 验证
- `npm run lint`、`npm run typecheck`、`npm run test:unit`（31 passed）、`npm run build` 通过。
- `scripts/archive/shot-v3.cjs` / `scripts/archive/shot-v3-states.cjs`：1440 宽演示模式截图（`.shots/v3/`），含命令面板 / 抽屉 / 检查器 / 排字 / 速查 / 墨夜主题。

## 第二轮补齐
- **检查器深链**：`/topics?item=<id>` 可刷新 / 可分享；`Esc` 关闭时清掉 query；`/topics/:id` 仍可直达。
- **批量条**：`X` 勾选 → 底部浮出 `BatchBar`（选题：否决 / 删除；资产：移入回收站），带浮弹确认与结果批注条；选中（墨块）与勾选（朱砂）可同时存在。
- **行内编辑**：资产列表双击标题进入底线输入，`Enter` 保存 / `Esc` 取消 / 失焦保存，保存后批注条给「撤销」；错误贴着输入。
- **筛选 Popover**：发现的「筛选 (n)」展开复选分组（状态 / 是否与我有关），应用后条件以 `filter-tag` 文本显示、可单个移除或一键清除。
- **工作流页**改为 C 型工作台：左 208px 步骤栏（当前步骤朱砂竖线）、中栏 720px 步骤详情原位显示（不再弹抽屉），进入即打开当前步骤。
- **旁批抽屉**拆成两份：`InspectorDrawer.vue`（插槽版，工作流 / 创意简报 / 派生会话）与 `MarginInspector.vue`（`useInspector` 驱动的全局检查器）。

## 第三轮补齐
- **划词工具条**（`SelectionToolbar.vue`）：在阅读正文 / 工作流正文选中一段文字即浮出 `引用 / 问资产 / 摘录 / 复制`；引用与问资产会打开抽屉并预填，摘录调用 `importAsset` 存成 NOTE 并在批注条给「查看」，滚动时跟随选区；弹层打开时不出现。
- **知识条目标签**：`/library?tab=knowledge` 不再是空壳 —— 资产库新增「知识条目」下划线标签（`listKnowledgeItems` 列表 + 搜索 + 点行在检查器看正文、跳来源资产）。
- **主按钮配额**：运营的决策 / 战略 / 审核面板把列表头部的「记录 / 新建 / 保存版本」降为次按钮，每层只留一个主操作。
- **行内排字骨架**：标题候选生成中改「排字中 · 标题候选 · 5 个 · 通常十几秒」+ 发丝线占位行（呼吸 2.4s），替换纯文字提示。

## 第四轮补齐
- **发布队列逐项重排**（`PublishingQueue.vue`）：下划线标签（全部 / 进行中 / 待人工 / 已发布 / 异常 + 计数），账本行（资产｜平台·账号｜状态墨点｜时间｜行尾推进动作 + 次操作），状态词映射 `sm--todo/wait/ok/bad/neutral`，空态改稿纸。
- **平台与设备面板重排**（`PublishingSetupPanel.vue`）：本机 Worker / 已配对设备 / 平台账号合成一张账本；配对与绑定拆成两个小节（`生成配对码` 降为次按钮，全页只留一个主操作），错误信息用 `state-fail` 贴脸显示。
- **资产库分栏修复**：详情打开时列表只有 560px，`lg-library` 自动隐去「标签」「更新时间」两列（`:has(.lib-detail)`），标题不再被挤成竖排；标签列从内联样式改为 `.lib-tags`，避免覆盖隐藏规则。

## 第五轮补齐
- **洞察 · 画像**改 A 型阅读纸页：左 96px 旁批（§01 / 版本 / 更新 / 证据 / 样本），正文 680px；字段级证据计数与「证据不足」用状态墨点，原文证据用 `insp-quote` 引用；「可信度与风格」「下一步」下沉为正文分区；四个操作（版本历史 / 内容支柱 / 作者声音 / 编辑画像）收进工具栏，只留一个主按钮。
- **洞察 · 观点**改左右分栏：左 300px 时间线（按年倒序、点选即切、选中墨块 + 朱砂竖线），右 680px 详情（24px 论断 + 引文 + 来源 + 打开原文），观点主题与「检测到的变化」作为详情下方分区。
- **摘录回写来源**：`importAsset` 透传 `source_ref` / `summary`；划词工具条从最近的 `[data-asset-id]` 取来源（资产详情、阅读器、工作流步骤详情都已标注），摘录以 `asset:<id>` 记录出处。

## 第六轮补齐
- **服务端状态统一到 Vue Query**：新增 `desktop/src/api/queryKeys.ts`，今天 / 发布 / 洞察 / 设置以及模型连接、声音治理子面板的读取改为 `useQuery`；写入经 `useMutation` 后按 query key 精确失效。页面不再自己持有服务端数据数组，发布队列轮询改由 query `refetchInterval` 管理，IPC/Worker 事件只负责失效缓存。
- **今天页聚合接口**：后端新增 `GET /api/v1/workspaces/{workspace_id}/today`，一次返回 `works`（轻量作品摘要）、`topics`、`leads`；前端今天页从 4 个并行请求降为 1 个。线索列表缓存与序列化下沉到 `lead_service.list_leads_out`，`/leads` 与 `/today` 共用同一份口径。

## 已知差距（下一轮）
- 运营面板 / 作者详情 / 阅读器等仍保留少量手写加载（本轮已覆盖今天、发布、设置、洞察及共享子面板）。
- 运营「战略 / 审核 / 决策」面板的内部排版仍是新令牌 + 局部覆盖。

## 第七轮补齐
- **批量管理组件化**：抽出 `BatchActionBar.vue`（已选计数 / 全选当前 / 文字动作 / 取消选择）、`BatchCheckBox.vue`（15px 方框，支持半选混态）与 `useBatchSelection`（只对当前可见行生效，筛选 / 切页签自动剔除不可见项），配套 `runBatchItems` 调度逐项接口并统计成功 / 失败。
- **多列表批量适配**：RSS 订阅源改为复用共用组件（暂停 / 恢复启用 / 刷新选中 / 删除），并适配资产库（归档 / 移入回收站）、选题（否决 / 删除）、创作（中断 / 重新开始）；资产、选题、创作列表均可通过行首勾选或 `J/K` + `X` 进入批量，`Esc` 清空勾选。
- **批注与确认**：危险动作统一走确认浮弹（归档等可逆批量不弹确认），部分失败在批注条按成功 / 失败数量如实回报。
