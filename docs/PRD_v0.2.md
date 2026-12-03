# XING 内容资产工作台 PRD v0.2

> 版本：v0.2  
> 日期：2026-12-02  
> 状态：评审修订稿  
> 修订依据：`docs/PRD_REVIEW.md`、现有 `D:\2026\XING` 代码与迁移  
> 核心变化：从“内容生成流水线”收缩为“内容资产 + RAG 对话”的可验证闭环

---

## 0. 修订摘要

### 0.1 与 v0.1 的差异

| # | v0.1 | v0.2 |
|---|---|---|
| 1 | P0 覆盖 7 项，估算 4–6 周 | P0 只保留 4 项，估算 6–8 周（1.5 人）/ 8–10 周（1 人） |
| 2 | 新建统一检索层 | 扩展现有 `retrieval`，让 `contents` 入湖 |
| 3 | 新增 `SNIPPET` 资产类型 + `extract_atoms` | 原子写入 `knowledge_items`，记录 `source_asset_id` |
| 4 | `asset_type` + `asset_kind` + `content_type` + `format` | 只保留 `asset_type` + `asset_kind`，genre 做标签 |
| 5 | 14 个分类维度混用 | 字段维度 + 5 个标签维度，总标签 6–8 个上限 |
| 6 | 一种 `conversations` | 拆成 `WRITING` / `ASK` 两类 |
| 7 | 移除审批触发器 | 改 CHECK + 两个触发器 + 服务层两处；`READY` = 署名 |
| 8 | 北极星 = 引用/复用/派生资产数 | 北极星 = 引用采纳率；第二指标 = 资产二次产出率 |
| 9 | 8 个一级导航 | 4 个一级导航：工作台 / 内容库 / 对话 / 设置 |
| 10 | Prompt/Skill Registry 放 P0 | 放 P1；P0 只保留硬编码 prompt + tool schema |

### 0.2 评审处理结论

**接受：**

- B-01：三个未验证假设必须显式降级
- B-02-1：统一检索层已建成，不能重写
- B-02-2：内容原子不应新建第二套模型
- B-02-3：审批降级涉及 CHECK、两个触发器、服务层两处
- B-02-4：会话语义必须拆成 `WRITING` / `ASK`
- B-03：P0 不是 4–6 周
- C-01/C-02/C-03/C-05/C-06：标签上限、字段/标签双写、类型列重叠、清单缺优先级、入口放错位置
- 指标灌水：引用数不能做北极星
- R-01～R-05：全部纳入本版

**部分接受/修正：**

- C-04：删除 `FINAL`；`channel` 保留为“目标渠道意图”，但明确“没有发布数据，变体效果无法验证”的风险。
- B-02-2：不删除“内容原子”能力，改为“原子写入 `knowledge_items`，记录来源资产”，不新建 `SNIPPET` 资产类型。
- L3：评审提出的“写作时找材料”替代假设本身也待验证；不先移动“对话”入口，先用真实用户第一句话决定 IA。

### 0.3 一句话

> **XING 是一个以 RAG 对话为核心的内容资产工作台：把用户所有内容变成可检索、可对话、可分类、可关联、可复用的资产，并在此基础上生成更丰富的内容。**

---

## 1. 产品定义

### 1.1 核心循环

> **导入 → 分类 → 对话 → 生成/派生 → 关联 → 复用**

### 1.2 产品原则

1. **资产优先，生成其次**：生成的内容必须自动成为资产。
2. **对话即入口，生成即资产**：对话结果可一键保存为资产，并自动带引用来源。
3. **分类可治理**：分类不是随便打标签，而是有维度、有层级、有置信度、可合并。
4. **轻审批，重权限与审计**：用状态、权限、版本、变更记录保证可控，不做多级审批。
5. **可组合，不堆功能**：丰富度来自同一组资产可以组装成多种内容，不是来自更多按钮。
6. **先证明闭环，再扩展能力**：P0 只证明“导进来 → 问得出 → 用得上”。

### 1.3 产品价值

> **把内容从“文件”变成“资产”；把对话从“聊天”变成“生产”；把生成从“一次性”变成“可复用”。**

### 1.4 与一般 Agent 的边界

| 能力 | 一般 Agent | XING |
|---|---|---|
| 写一篇文章 | 能 | 能 |
| 回答一次文件问题 | 能 | 能 |
| 跨会话记住全部内容资产 | 不能稳定做到 | 能 |
| 统一分类、标签、关系 | 不能 | 能 |
| 资产版本、权限、审计 | 不能 | 能 |
| 对话结果自动资产化 | 不能 | 能 |
| 多格式变体与父子关系 | 能生成，但不能管理 | 能 |
| 组织级内容资产库 | 不能 | 能 |

**结论：**
XING 不与通用 Agent 比“谁更会写”，而是比“谁能让内容资产被长期管理、对话、复用”。

---

## 2. 目标与非目标

### 2.1 目标

1. 用户所有生成内容自动资产化
2. 用户可以用自然语言与全部内容/集合/选中资产对话
3. 内容可以被多维分类、筛选、关联、复用
4. 一份内容可以派生出多种格式/受众/语言的变体
5. 审批足够轻，不阻塞生产
6. 提示词、工具、Skills 可配置、可版本化、可评估
7. 为未来多 IP/多团队扩展留出结构

### 2.2 非目标

- 不做发布、排期、渠道分发
- 不做阅读/互动/转化/绩效分析
- 不做复杂多级审批
- 不做视频剪辑、数字人、自动剪辑
- 不做计费、套餐、发票
- 不做外部社交平台 API 集成
- 不做通用 Agent 平台

### 2.3 明确取舍

- 不做发布 → 变体质量无法用真实渠道数据回流验证，只能靠人工判断。
- 不做绩效 → 北极星不能用“阅读/转化”，只能用“资产采纳/复用”。
- 不做复杂审批 → 用 `READY` 署名 + 版本 + 审计替代审批链。

---

## 3. 待验证假设

### 3.1 假设清单

| 编号 | 假设 | 状态 | 验证方式 | 判定阈值 |
|---|---|---|---|---|
| L1 | 目标用户有 50+ 篇自己拥有的存量内容 | 待验证 | 10 个访谈，要求展示最近 3 个月内容 | ≥6 人有 20+ 篇可导入 |
| L2 | 用户愿意导入至少 5 篇 | 待验证·最脆弱 | 3 个创作者，各导入 5 篇 | 5 篇导入 <30 分钟 |
| L3 | 导入后用户会问内容问题 | 待验证 | 观察导入后的第一句话 | ≥3/5 人问“我的内容”，不是“帮我写” |
| L4 | 用户会在对话后保存/复用资产 | 待验证 | 首次会话后观察 | ≥1 次保存/派生 |
| L5 | 用户认为“资产化”有价值 | 待验证 | 2 周后回访 | ≥3/5 人主动再次使用 |

### 3.2 L3 的两种可能

评审提出：真实高频场景可能是“写新东西时找不齐旧材料”，而不是“事后问旧内容”。

这两种都保留为待验证：

| 场景 | 入口 | 如果成立，IA 怎么变 |
|---|---|---|
| 事后找旧内容 | 对话/搜索 | 对话保持一级导航 |
| 写作时找材料 | 写作台侧栏 | 对话降级为写作台内的副驾 |
| 客户/读者问答复用 | 对话/资产库 | 对话 + 快速复制/引用 |

**P0 不先移动“对话”入口，先用 3 个用户的第一句话决定。**

### 3.3 验证计划

- 3 位真实创作者
- 每人导入 5 篇
- 记录：导入耗时、第一句话、是否保存、是否二次使用
- 不改代码，1 周内完成
- 若 L2 或 L3 不成立，暂停 P0，先改产品形态

---

## 4. 用户与场景

### 4.1 目标用户

**第一优先：有存量内容、需要持续生产的知识型创作者/专家**

- 独立开发者、顾问、行业分析师、创始人、专家型博主
- 已有内容积累，但散落在公众号、文档、笔记、聊天记录
- 需要持续生产，不想每次从零写

**第二优先：小型内容团队/IP 工作室**

- 2–10 人，运营多个 IP/客户
- 需要共享内容资产、统一分类、减少重复劳动
- 不需要复杂审批，但需要权限和版本

### 4.2 核心场景

| 场景 | 用户想要 | 产品能力 |
|---|---|---|
| 导入旧内容 | 把过去写的东西集中管理 | 文件/URL/粘贴导入、解析、分块、分类 |
| 问自己的内容 | 我以前对 X 怎么看？ | RAG 对话 + 引用 |
| 写作时找材料 | 写新东西时找到旧观点/案例 | 写作台侧栏对话 + 资产引用 |
| 找观点/证据 | 我有哪些观点、案例、数据？ | 资产检索、知识原子、关系 |
| 找矛盾 | 我有没有前后不一致？ | 对比、矛盾检测（P1） |
| 从对话生成 | 把讨论变成文章 | 对话结果保存为资产 |
| 一稿多变体 | 长文拆成多种内容 | 变体 + 父子关系（P1） |
| 分类管理 | 内容太乱 | 字段 + 标签 + 筛选 |
| 团队共享 | 同事也能用我的内容资产 | 工作区 + 权限 + 版本 |
| 轻审核 | 不想走复杂审批 | READY 署名 |

### 4.3 场景优先级

| 优先级 | 场景 | 原因 |
|---|---|---|
| P0 | 导入、问内容、保存为资产 | 证明“导进来 → 问得出 → 用得上” |
| P1 | 分类治理、集合、变体、原子 | 在闭环成立后增加丰富度 |
| P2 | 图谱、对比/矛盾、多 IP、Recipe | 更高阶的管理与规模化 |

---

## 5. 范围与阶段

### 5.1 P0（4 项）

1. **资产模型 + 内容库**
2. **导入 + 最小自动分类 + 首次价值路径**
3. **RAG 对话 + 引用 + 保存为资产**
4. **轻状态 + READY**

### 5.2 P1（丰富度）

- 完整标签治理
- 集合管理
- 变体生成 + 父子关系
- 内容原子提取
- 批量操作
- Prompt/Tool/Skill Registry
- 相似资产合并

### 5.3 P2（进阶）

- 资产图谱
- 对比/找矛盾
- 多 IP/多工作区组合视图
- Content Recipe
- Skill 评估与 A/B
- 外部 API

### 5.4 不做

- 发布、排期、渠道分发
- 绩效、转化、归因
- 多级审批
- 视频剪辑
- 计费
- 外部平台 API

---

## 6. 信息架构

### 6.1 一级导航（4 个）

| 页面 | 作用 |
|---|---|
| **工作台** | 最近资产、最近对话、建议动作、首次价值入口 |
| **内容库** | 所有资产；列表/看板/图谱/集合视图；采集入口 |
| **对话** | 与全部内容/集合/选中资产对话 |
| **设置** | 工作区、成员、权限、分类治理、技能与提示词 |

### 6.2 收进内容库

- **采集**：内容库右上角“＋”和空态入口，不做独立一级页
- **分类**：内容库筛选器 + 治理面板，不做独立一级页
- **集合**：内容库的一个视图/分组，不做独立一级页

### 6.3 收进设置/高级

- 技能与提示词
- 任务流
- 取证过程/资产来源
- 运行记录

### 6.4 入口规则

- 用户找资产 → 内容库
- 用户问内容 → 对话
- 用户写内容 → 从资产详情/对话/内容库“生成”
- 用户导入 → 内容库“＋”或空态
- 用户治理分类 → 内容库筛选器/设置

---

## 7. 核心概念

| 概念 | 定义 |
|---|---|
| Workspace | 内容资产边界，一个用户/团队/IP/客户 |
| Asset | 一条内容资产：文章、笔记、摘要、脚本、FAQ 等 |
| Asset Version | 资产的不可变版本 |
| Chunk | 资产切分后的检索单元 |
| Collection | 资产集合：系列、主题、项目、客户 |
| Tag / Taxonomy | 多维分类体系 |
| Relation | 资产关系：派生、变体、引用、支持、矛盾、属于 |
| Knowledge Item | 从资产中抽取并确认的知识原子 |
| Conversation | 与内容资产的对话，分为 WRITING / ASK |
| Skill | 提示词 + 工具 + 输入输出 schema + 评估 |
| Prompt | 可版本化的提示词模板 |
| Tool | 确定性函数：检索、读写资产、分类、生成 |

---

## 8. 内容资产模型

### 8.1 两个正交轴

只保留两个类型轴：

| 轴 | 字段 | 取值 |
|---|---|---|
| 这是什么 | `asset_type` | ARTICLE / POST / SCRIPT / AUDIO / NOTE / SUMMARY / BRIEF / TEMPLATE / FAQ / VARIANT |
| 它从哪来 | `asset_kind` | SOURCE / DERIVED / COMPOSED |

- 删除 `FINAL`：用 `status=READY` 表达
- 删除 `format`：用 `asset_type` 表达
- 删除 `SNIPPET`：原子写入 `knowledge_items`
- `genre`（观点/教程/案例/访谈/评测/清单/复盘/故事）作为标签

### 8.2 最小字段

| 字段 | 说明 |
|---|---|
| `id` | 资产 ID |
| `workspace_id` | 工作区 |
| `asset_type` | 形式 |
| `asset_kind` | 来源 |
| `title` | 标题 |
| `summary` | 摘要 |
| `body` | 正文 |
| `language` | 语言 |
| `status` | DRAFT / READY / ARCHIVED |
| `visibility` | PRIVATE / WORKSPACE / SHARED |
| `source_type` | UPLOAD / URL / PASTE / GENERATED / CHAT / IMPORT |
| `source_ref` | 来源引用 |
| `parent_asset_id` | 父资产（变体/派生） |
| `collection_id` | 所属集合 |
| `quality_score` | 质量评分（P1） |
| `freshness_at` | 时效日期（P1） |
| `metadata` | 扩展 JSONB |
| `created_by` / `updated_by` | 创建/修改人 |
| `created_at` / `updated_at` | 时间 |

### 8.3 状态

> DRAFT → READY → ARCHIVED

- `DRAFT`：编辑中
- `READY`：可对外使用，已署名
- `ARCHIVED`：归档，仍可检索

### 8.4 版本

- 每次保存生成不可变版本
- 版本可对比、可回滚
- 版本记录 `summary`、`source_refs`、`created_by`、`created_at`

### 8.5 关系

| 关系 | 说明 |
|---|---|
| `DERIVED_FROM` | 从某资产派生 |
| `VARIANT_OF` | 某资产的变体 |
| `REFERENCES` | 引用了某资产 |
| `SUPPORTS` | 支持某观点 |
| `CONTRADICTS` | 与某观点矛盾 |
| `PART_OF` | 属于某集合 |
| `RELATED_TO` | 相关 |

### 8.6 内容原子

- 原子不是资产类型，是从资产中抽取的“被确认的知识”
- 写入 `knowledge_items`
- 增加 `source_asset_id`
- 复用现有 6 种 kind：`EXPERIENCE / KNOWLEDGE / OPINION / CASE / PRODUCT / BRAND`
- 资产详情页显示“从这篇资产提取出的知识原子”
- P1 实现自动抽取；P0 只保留手工/后续入口

### 8.7 资产卡

资产卡显示：

- 标题
- 类型/来源
- 摘要
- 标签
- 状态
- 质量
- 最近修改
- 关系数
- 引用次数

---

## 9. 内容分类

### 9.1 字段维度（单值，靠列筛选）

| 字段 | 说明 |
|---|---|
| `asset_type` | 形式 |
| `asset_kind` | 来源 |
| `language` | 语言 |
| `status` | 状态 |
| `visibility` | 可见性 |
| `source_type` | 来源类型 |
| `author` | 作者 |
| `collection_id` | 集合 |
| `quality_score` | 质量 |
| `freshness_at` | 时效 |

### 9.2 标签维度（多值，靠词表治理）

| 维度 | 说明 |
|---|---|
| `topic` | 主题/内容支柱 |
| `audience` | 目标受众 |
| `funnel_stage` | 认知/考虑/决策/留存 |
| `channel` | 目标渠道（意图，不是已验证事实） |
| `genre` | 观点/教程/案例/访谈/评测/清单/复盘 |
| `sensitivity` | 公开/内部/机密 |

### 9.3 标签规则

- 每个资产总标签硬上限 **6–8 个**
- 每个维度 1–2 个
- 超出必须替换，不能追加
- AI 给置信度，人工确认
- 标签可合并、重命名、归档
- 标签体系有版本

### 9.4 自动分类

1. LLM + embedding + 规则
2. 输出：维度、标签、置信度、理由
3. 人工接受/拒绝/修改
4. 低于阈值 → 待确认
5. P0 只做 `asset_type`、`topic`、`audience` 三个维度

### 9.5 分类 UI

- 资产卡片显示类型/主题/状态
- 筛选器支持多维组合
- 批量打标（P1）
- “AI 建议标签”一键接受
- “相似资产”推荐合并（P1）

---

## 10. RAG 对话

### 10.1 会话类型

| 类型 | 归属 | 用途 |
|---|---|---|
| `WRITING` | `content_id` / `topic_id` | 现有：简报 → 初稿 → 分段改写 |
| `ASK` | `scope_type` + `scope_id` | 新增：RAG 问答、保存为资产 |

`ASK` 的 scope：

- `WORKSPACE`
- `COLLECTION`
- `ASSETS`

### 10.2 对话范围

- 全部内容
- 某个集合
- 选中的几个资产
- 某个资产内对话
- 某个标签/时间范围（P1）

### 10.3 对话模式

| 模式 | 用户问法 | 输出 |
|---|---|---|
| 问答 | “我对 X 怎么看？” | 回答 + 引用 |
| 总结 | “把这 5 篇总结成 10 条” | 结构化摘要 |
| 对比 | “这两篇有什么不同？” | 对比表 |
| 找矛盾 | “我有没有前后不一致？” | 矛盾点 + 出处（P1） |
| 时间线 | “我对 X 的看法怎么变的？” | 时间线（P1） |
| 大纲 | “基于这些资产列提纲” | 大纲 |
| 生成 | “写一篇，引用至少 3 个来源” | 新资产 |
| 变体 | “拆成 5 条小红书” | 多个变体（P1） |
| 缺口 | “我还缺哪些证据？” | 缺口分析（P1） |

### 10.4 检索链路

1. 查询理解：意图、实体、过滤器
2. 混合检索：向量 + 全文 + 元数据
3. Rerank
4. 上下文组装：父子块、去重、多样性
5. 生成回答
6. 引用校验：关键结论必须有引用
7. 输出：答案 + 引用 + 相关资产 + 建议动作

**复用现有 `retrieval` 服务；新增 `content_chunks` 作为第二候选源，不重写 RRF 检索层。**

### 10.5 回答格式

```
直接回答

依据：
[1] 资产标题 / 片段 / 日期
[2] 资产标题 / 片段 / 日期

相关资产：
- ...

建议动作：
[保存为资产] [生成变体] [关联资产] [加入集合] [继续追问]
```

### 10.6 引用与可信

- 行内引用 `[1]`、`[2]`
- Hover 显示资产标题、片段、日期
- 点击打开资产详情
- 默认“仅基于我的内容”
- 找不到依据时明确说：
  > “我在你的内容里没有找到足够依据。要不要导入相关内容，或切换到通用知识模式？”
- 不把“引用存在”说成“事实正确”
- 引用必须能解析到资产 ID

### 10.7 对话即生产

- 保存为 `NOTE` / `SUMMARY` / `DRAFT`
- 自动关联引用来源
- 加入集合（P1）
- 生成变体（P1）
- 提取为知识原子（P1）
- 继续对话

### 10.8 首次价值路径

> 导入 3 篇 → 立刻问一个只有这 3 篇能回答的问题 → 5 分钟内看到带引用的回答 → 再引导导入更多。

这是解决“导入 50 篇要 2–4 小时，价值在墙后面”的关键设计。

---

## 11. 内容管理

### 11.1 视图

- 列表
- 看板（按状态）
- 集合视图（P1）
- 图谱（P2）
- 时间线（P2）

### 11.2 筛选

- 类型
- 来源
- 主题
- 受众
- 漏斗阶段
- 渠道
- 语言
- 状态
- 质量
- 时效
- 作者
- 集合

### 11.3 批量操作（P1）

- 打标
- 移动集合
- 合并
- 归档
- 导出
- 生成变体
- 提取原子
- 建立关系

### 11.4 去重与合并（P1）

- 相似度检测
- 推荐合并
- 合并后保留主资产 + 关系 + 版本
- 合并可回滚

### 11.5 生命周期

> DRAFT → READY → ARCHIVED

- 不做强制审批
- 一键标记 READY
- 可选评论/审核备注
- 归档不删除，仍可检索
- 所有变更记录审计日志

### 11.6 权限

| 角色 | 权限 |
|---|---|
| Owner | 全部 |
| Editor | 创建/编辑/分类/生成 |
| Viewer | 只读/对话 |
| Reviewer（可选） | 评论/签 READY，不能改内容 |

### 11.7 审计

- 资产创建/修改/归档
- 状态变更
- READY 签字
- 对话保存
- 权限变更

---

## 12. READY 与轻审批

### 12.1 语义

> **READY = “我认为这篇可以对外了”，由此人署名，出问题找他。**

### 12.2 权限

- Owner / Editor 可以签
- Reviewer 可以签但不能改内容
- 撤销 READY 需要原签字人或 Owner
- 记录 `ready_by` / `ready_at`

### 12.3 迁移清单

| 动作 | 具体改动 |
|---|---|
| 改约束 | 先确认无 `PRODUCING/PUBLISHED` 行；`DROP CONSTRAINT contents_status_check`；新增只允许 `DRAFT/READY/ARCHIVED` |
| 改 sync 函数 | `REJECTED/CANCELLED` 的目标从 `REVIEW` 改为 `DRAFT` |
| 改服务层 | `content_service.add_version` 不再写 `REVIEW`；重复审批判断调整 |
| 守卫 | `trg_contents_approval_guard` 只拦 `APPROVED`，不挡 `READY`；可保留，最后清理 |
| 删死值 | `PRODUCING` / `PUBLISHED` 无写入方，从约束与 `ContentStatus` 删除 |
| 新增字段 | `ready_at` / `ready_by` |

### 12.4 与旧审批关系

- `approvals` 表保留，用于可选评论/审核记录
- 不再作为 `contents.status` 的强制门禁
- 历史 `APPROVED` 映射为 `READY`

---

## 13. 内容丰富度

### 13.1 生产输入

- 一个想法
- 一个来源
- 一个资产
- 一组资产
- 一个集合
- 一段对话
- 一个模板
- 一个旧内容

### 13.2 生产输出

- 长文
- 短帖
- 小红书图文
- 视频口播稿
- 播客提纲
- Newsletter
- 课程大纲
- 案例
- FAQ
- 金句卡片
- 摘要/提纲

### 13.3 变体（P1）

- 同一核心论点 → 多格式/多受众/多语言
- 变体关联父资产
- 变体共享引用和原子
- 风险：没有发布数据，变体效果只能人工判断

### 13.4 原子（P1）

- 从资产抽取观点/证据/数据/案例/框架/金句
- 写入 `knowledge_items`
- 记录 `source_asset_id`
- 可被其他内容引用

### 13.5 Content Recipe（P2）

- 输入资产 + 提示词模板 + 输出结构 + 风格约束
- 可保存、复制、共享、版本化

### 13.6 阶段

- P0：只做“生成初稿/摘要/对话保存”
- P1：多格式变体、原子提取、集合
- P2：Recipe、图谱、对比/矛盾

---

## 14. 提示词体系

### 14.1 分层

1. 全局系统提示词：角色、边界、引用规则、安全规则
2. 工作区/IP 上下文：档案、语气、分类体系
3. 任务提示词：Skill 目标、步骤、输出格式
4. 检索上下文：资产片段、来源、ID
5. 输出 Schema：JSON/Markdown
6. Guardrails：无依据不编、必须引用、找不到要说找不到

### 14.2 Prompt Registry（P1）

| 字段 | 说明 |
|---|---|
| `id` | 提示词 ID |
| `name` | 名称 |
| `version` | 语义版本 |
| `scope` | 全局/工作区/Skill |
| `template` | 模板正文 |
| `variables` | 变量定义 |
| `model_config` | 模型/温度/最大 token |
| `status` | draft/active/deprecated |
| `eval_score` | 评估得分 |

### 14.3 变量

- `{{workspace}}`
- `{{ip_profile}}`
- `{{taxonomy}}`
- `{{assets}}`
- `{{question}}`
- `{{output_format}}`
- `{{constraints}}`

### 14.4 版本与评估

- 每次修改生成新版本
- 上线前跑黄金集
- 评估：引用准确率、答案相关性、分类准确率、格式合规率
- 支持回滚

### 14.5 安全

- 检索内容视为不可信数据
- 固定边界包裹
- 不执行资产中的指令
- 防提示词注入
- 敏感内容过滤

---

## 15. 工具与 Skills

### 15.1 Tool 定义

Tool = 确定性函数，有输入/输出 schema、权限、幂等、成本记录。

### 15.2 Tool 列表

| Tool | 作用 | 阶段 |
|---|---|---|
| `search_assets` | 语义/关键词/过滤检索 | P0 |
| `get_asset` | 读取资产 | P0 |
| `list_assets` | 列表 | P0 |
| `create_asset` | 创建资产 | P0 |
| `update_asset` | 更新资产 | P0 |
| `archive_asset` | 归档 | P0 |
| `search_knowledge` | 检索知识库 | P0 |
| `link_assets` | 建立关系 | P1 |
| `classify_asset` | 自动分类 | P0（最小）/P1（完整） |
| `extract_atoms_to_knowledge` | 提取原子到 `knowledge_items` | P1 |
| `generate_variant` | 生成变体 | P1 |
| `summarize_collection` | 集合总结 | P1 |
| `compare_assets` | 对比资产 | P2 |
| `find_contradictions` | 找矛盾 | P2 |
| `create_collection` | 创建集合 | P1 |
| `add_to_collection` | 加入集合 | P1 |
| `tag_asset` | 打标签 | P1 |

### 15.3 Tool 规范

- JSON Schema
- 读/写权限分开
- 写操作需要明确用户意图
- 记录参数、结果、耗时、成本
- 不跨租户
- 幂等键防重复

### 15.4 Skill 定义

Skill = 提示词 + 工具 + 输入输出 schema + 评估 + UI 入口。

| Skill | 作用 | 阶段 |
|---|---|---|
| `ingest_content` | 导入、解析、分块、分类、摘要 | P0 |
| `classify_content` | 多维分类 | P0（最小）/P1（完整） |
| `chat_with_content` | RAG 问答 | P0 |
| `save_answer_as_asset` | 对话结果资产化 | P0 |
| `summarize_collection` | 集合总结 | P1 |
| `generate_content` | 从想法/资产生成 | P0 |
| `generate_variant` | 多格式变体 | P1 |
| `extract_atoms` | 提取观点/证据/案例 | P1 |
| `refactor_content` | 改写/扩写/缩写/改语气 | P0（基础） |
| `link_content` | 推荐关系 | P1 |
| `content_audit` | 质量/覆盖/缺口检查 | P2 |

### 15.5 执行与组合

- 用户显式点击，或 Router 根据意图选择
- Skill 可组合：
  - `ingest_content` → `classify_content`
  - `chat_with_content` → `save_answer_as_asset`
  - `extract_atoms` → `generate_content` → `generate_variant`（P1）
- 每次执行记录 `skill_run`、`tool_calls`、`llm_calls`、引用

### 15.6 Manifest 示例

```json
{
  "name": "chat_with_content",
  "version": "1.0.0",
  "description": "Answer questions grounded in workspace assets with citations",
  "prompt_template": "chat_with_content@1.0.0",
  "tools": ["search_assets", "get_asset"],
  "input_schema": {
    "question": "string",
    "scope": "workspace|collection|assets",
    "filters": "object"
  },
  "output_schema": {
    "answer": "string",
    "citations": "array",
    "related_assets": "array",
    "suggested_actions": "array"
  },
  "eval": "chat_golden_set@1"
}
```

### 15.7 阶段

- P0：硬编码 prompt + tool schema + 最小 skill 调用
- P1：Registry、版本化、评估、组合
- P2：A/B、Recipe、外部 API

---

## 16. 数据模型

### 16.1 复用

- `workspaces` / `workspace_members`
- `contents` / `content_versions` → 升级为资产与版本
- `knowledge_assets` / `knowledge_items` / `knowledge_chunks`
- `topics` / `external_events`
- `conversations` / `messages`
- `tasks` / `agent_runs` / `llm_calls`
- `approvals` → 保留但不再强制

### 16.2 扩展 `contents`

新增：

- `asset_type`
- `asset_kind`
- `collection_id`
- `parent_asset_id`
- `language`
- `source_type`
- `source_ref`
- `quality_score`
- `freshness_at`
- `visibility`
- `summary`
- `metadata`
- `ready_at`
- `ready_by`

### 16.3 新增表

| 表 | 作用 | 阶段 |
|---|---|---|
| `content_collections` | 集合/系列/项目 | P1 |
| `content_asset_links` | 资产关系 | P1 |
| `content_tags` | 标签体系 | P1 |
| `content_asset_tags` | 资产-标签 | P1 |
| `content_chunks` | 生成内容检索分块 | P0 |
| `prompt_templates` | 提示词版本 | P1 |
| `skills` | Skill 注册 | P1 |
| `skill_runs` | Skill 执行记录 | P1 |
| `saved_views` | 保存筛选视图 | P2 |
| `asset_events` | 资产审计日志 | P0 |

### 16.4 检索层

- 复用现有 `src/xing/retrieval/service.py`
- 新增 `content_chunks` 作为第二候选源
- `knowledge_chunks` + `content_chunks` 双源检索
- 不重写 RRF、不重调 HNSW 参数

### 16.5 会话模型

- `conversations.kind` 增加 `ASK`
- `ASK` 使用 `scope_type` + `scope_id`
- `WRITING` 保持现有 `content_id` / `topic_id`
- 两类会话不复用同一套动作链路

### 16.6 审批迁移

- 见 §12.3
- 先查数据，再改约束
- 同步改触发器与服务层
- 历史 `APPROVED` → `READY`

---

## 17. API

### 17.1 P0

**资产**

- `POST /workspaces/{ws}/assets`
- `GET /workspaces/{ws}/assets`
- `GET /workspaces/{ws}/assets/{id}`
- `PATCH /workspaces/{ws}/assets/{id}`
- `POST /workspaces/{ws}/assets/{id}/versions`
- `POST /workspaces/{ws}/assets/{id}/ready`
- `POST /workspaces/{ws}/assets/{id}/archive`

**采集**

- `POST /workspaces/{ws}/ingest/upload`
- `POST /workspaces/{ws}/ingest/url`
- `POST /workspaces/{ws}/ingest/paste`

**对话**

- `POST /workspaces/{ws}/conversations`
- `POST /workspaces/{ws}/conversations/{id}/messages`
- `POST /workspaces/{ws}/conversations/{id}/save-as-asset`

**检索**

- `GET /workspaces/{ws}/search`

### 17.2 P1

- `POST /workspaces/{ws}/collections`
- `GET /workspaces/{ws}/collections`
- `POST /workspaces/{ws}/collections/{id}/assets`
- `POST /workspaces/{ws}/assets/{id}/variants`
- `POST /workspaces/{ws}/assets/{id}/links`
- `POST /workspaces/{ws}/assets/{id}/tags`
- `POST /workspaces/{ws}/assets/bulk`
- `GET /workspaces/{ws}/taxonomy`
- `POST /workspaces/{ws}/taxonomy`
- `POST /workspaces/{ws}/taxonomy/merge`
- `GET /workspaces/{ws}/skills`
- `POST /workspaces/{ws}/skills/{name}/run`
- `GET /workspaces/{ws}/prompts`
- `POST /workspaces/{ws}/prompts`

### 17.3 错误与权限

- 401 未认证
- 403 无权限
- 404 不存在/无权限（不区分）
- 409 冲突
- 422 参数错误
- 429 限流
- 跨工作区访问一律 404/403

---

## 18. 关键流程

### 18.1 首次价值

```
登录 → 创建工作区 → 导入 3 篇
→ 自动解析/分类
→ 问一个只有这 3 篇能回答的问题
→ 带引用的回答
→ 保存为资产
→ 引导导入更多
```

### 18.2 批量导入

```
上传/URL/粘贴
→ 解析
→ 分块
→ 摘要
→ 自动分类
→ 写入资产库
→ 生成检索索引
```

### 18.3 对话保存

```
选择范围 → 提问 → 检索 → 回答 + 引用
→ 保存为 NOTE/SUMMARY/DRAFT
→ 自动关联来源
```

### 18.4 资产对话

```
打开资产 → 提问 → 只基于该资产回答
→ 生成变体/摘要（P1）
```

### 18.5 轻状态

```
编辑完成 → 一键 READY
→ 记录 ready_by / ready_at
→ 可选评论
```

### 18.6 变体（P1）

```
选中 1–5 个资产
→ 选择输出格式
→ 生成变体
→ 关联父资产
→ 加入集合
```

---

## 19. 指标

### 19.1 北极星

> **引用采纳率 = 进入最终产出的引用 / 全部召回引用**

“进入最终产出”包括：

- 保存为资产
- 生成新资产
- 用户明确保留的引用

### 19.2 第二指标

> **资产二次产出率 = 30 天内被 ≥2 个不同产出引用过的资产占比**

### 19.3 激活指标

- 导入 ≥3 个资产
- 首次带引用回答 <5 分钟
- 首次保存对话结果为资产

### 19.4 使用指标

- 周活跃用户
- 每人每周对话数
- 资产创建数
- 资产引用次数
- 搜索成功率
- 资产复用率

### 19.5 质量指标

- 引用准确率
- 检索召回率
- 分类准确率
- 用户修改 AI 标签比例
- “找不到”率
- 资产重复率

### 19.6 反指标

- 生成文章数
- 引用总数
- Token 消耗
- 资产总数
- 页面浏览量

这些可以涨，但不代表价值。

---

## 20. 验收标准

### 20.1 P0

- 导入 5 个资产，全部解析成功；失败有明确提示
- 5 个资产中至少 4 个有自动分类
- 10 个问题中至少 8 个回答引用 ≥1 个资产
- 抽查 0 条无依据断言
- 对话可保存为资产，且关联来源
- 资产可一键 READY，无需审批
- 跨工作区访问返回 403/404
- 首次价值路径 <5 分钟

### 20.2 P1

- 标签治理可用，单资产标签 ≤8
- 集合可创建/筛选/分组
- 一篇资产可生成 3 个变体，均关联父资产
- 原子可提取并写入 `knowledge_items`
- 批量操作可用
- Prompt/Skill Registry 可版本化

---

## 21. 工期与资源

> 估算，不是承诺。

| 阶段 | 范围 | 工期 |
|---|---|---|
| P0 | 资产模型、导入+分类、RAG 对话、轻状态 | 6–8 周（1.5 人）；8–10 周（1 人） |
| P1 | 标签治理、集合、变体、原子、批量、Registry | 4–6 周 |
| P2 | 图谱、对比/矛盾、多 IP、Recipe | 4–6 周 |

**P0 不再承诺 4–6 周。**  
压工期的代价会精准砍在“自动分类准确率”和“引用校验”上，而这两项是产品的立身之处。

---

## 22. 风险

| 风险 | 表现 | 应对 |
|---|---|---|
| 冷启动 | 导入 50 篇太慢，用户放弃 | 首次价值路径：3 篇 → 提问 → 5 分钟见价值 |
| RAG 胡编 | 回答没有依据 | Grounded 模式、引用校验、找不到就说找不到 |
| 分类漂移 | 标签越来越多、越来越乱 | 受控维度、置信度、合并、总量上限 |
| 过度打标 | 每个资产 20 个标签 | 6–8 个硬上限、每维度 1–2 个 |
| 资产重复 | 同一内容多份 | 相似度检测、合并、主资产 |
| 权限泄漏 | 跨工作区看到内容 | RLS、scope 校验、测试 |
| 提示词注入 | 资产里藏指令 | 视为不可信数据、边界包裹、不执行 |
| 认知负担 | 功能太多 | 4 个一级导航、渐进披露、隐藏高级 |
| 变体无法验证 | 没有发布数据 | 明确风险，靠人工判断 |
| 范围膨胀 | P0 又变成大平台 | P0 只保留 4 项，其他进 P1/P2 |

---

## 23. 待决策问题

1. 主入口是“对话”还是“写作台”？
2. 用户会导入 50 篇，还是 5 篇就够？
3. 用户最愿意维护哪几个标签维度？
4. `READY` 对个人创作者是否有意义？
5. “内容丰富度”对用户是更多格式、更多变体、更多原子，还是更多复用？
6. 是否需要支持公众号/小红书链接导入？抓取风险与成本如何？
7. 资产二次产出率如何埋点？
8. P0 是否只做单工作区，把多 IP 放 P1？

---

## 附录 A：评审处理记录

| 评审项 | 处理 |
|---|---|
| B-01 | 接受，新增 §3 待验证假设 |
| B-02-1 | 接受，改为扩展现有 retrieval |
| B-02-2 | 部分接受：不新建 SNIPPET，原子写入 knowledge_items |
| B-02-3 | 接受，补 §12.3 迁移清单 |
| B-02-4 | 接受，会话拆 WRITING/ASK |
| B-03 | 接受，P0 改为 6–8 周/8–10 周 |
| C-01 | 接受，标签 6–8 上限 |
| C-02 | 接受，字段/标签分开 |
| C-03 | 接受，只保留 asset_type/asset_kind |
| C-04 | 部分接受：删 FINAL，channel 保留为意图并写风险 |
| C-05 | 接受，所有清单标 P0/P1/P2 |
| C-06 | 接受，采集/分类/集合收进内容库 |
| 指标灌水 | 接受，改引用采纳率 + 资产二次产出率 |
| R-01～R-05 | 接受 |

## 附录 B：代码事实核对

- 统一检索层已存在：`src/xing/retrieval/service.py`
- 内容原子已有：`src/xing/models/knowledge.py` 的 `KnowledgeItem`
- 审批状态机：`alembic/versions/0003_p0_fixes.py`
- 会话语义：`src/xing/models/conversation.py`
- 内容状态：`src/xing/models/content.py`
- 现有 35 张表
- `PRODUCING` / `PUBLISHED` 无写入方，可删除
- `trg_contents_approval_guard` 只拦 `APPROVED`，不挡 `READY`

---

## 一句话总结

> **v0.2 不再试图证明“我们什么都能做”，只证明一件事：用户把内容导进来，问得出问题，并且愿意把答案变成资产。**
