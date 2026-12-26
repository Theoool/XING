# 知识库 Agent 化：可行性、工具面设计与重构计划（v2）

> **本文与 v1 的关系**：`knowledge-os-v1.md` 回答"知识库表怎么改"，本文回答
> "改完之后，谁在调用、怎么调用、什么时候算成功"。v1 仍是数据模型的细节参考，
> 本文是**程序级计划**，可以直接排期。
>
> **结构唯一真相源（2026-12-25 加注）**：分层结构以 [`layers-v3.md`](layers-v3.md) 为准；本文作为工具面与实施计划附录保留。
>
> **本文的核心判断**：工具化的瓶颈不是工具太少，是**工具粒度错了**——现在的
> 工具返回"存储单位"（chunk、行、事件），而 agent 需要的是"决策单位"（这个选题
> 能用的证据包）。加工具数量解决不了这个问题，因为步数是硬预算。

---

## 0. 可行性：可行，且已有四件基础设施

结论先说：**这件事不用从零建，只需要换接口形状。**

现有的 `src/xing/agents/` 不是一个玩具循环，它有四样东西，恰好是"工具化使用"
最难补的四样：

| 已有 | 位置 | 为什么关键 |
|---|---|---|
| **注册表** | `tools/registry.py:64` `agent_tool` 装饰器 | 工具是声明式的：`name` / `description` / `input_schema`(JSON Schema) / `side_effect`。**加一个工具就是加一个装饰器**，不用改循环 |
| **逐次审计** | `tools/registry.py:105` `execute_tool` | 每次调用先落 `ToolCall(status=RUNNING)`，成功/失败各自回填 input、output、latency_ms、error。**工具层的行为已经可度量了** |
| **写入纪律** | `tools/write_tools.py:1` 模块注释 | "agents request work; they never write business tables directly" + 17 项 `ALLOWED_TASK_TYPES` 白名单 + `dedup_key = agent:{run_id}:{task_type}:{sha1}` |
| **自治分级** | `models/runtime.py:274` `AutonomyMode` | `SUGGEST / SEMI_AUTO / AUTO`，且写明"对外动作**仍然**要批（硬规则，不随模式变）" |

这四条加起来说明一件事：**这套系统已经有 agent 的骨架，缺的是骨骼之外的关节。**

### 不可行的三件事（要提前说清）

1. **不能给外部 agent 触发整条流水线的权限。** 17 项白名单是刻意收着的，注释写明"publishing/external writes stay behind approvals and are intentionally not exposed"。这个决定是对的，不要为了"随时调用"放开。
2. **不能靠扩充工具清单解决"组织"问题。** 见 §2 的步数预算。
3. **不能让任何路径绕过工具层。** `ToolCall` 审计和 RLS 都依赖"每次调用有
   workspace + user"，从旁路直接改库就同时绕过了这两样。

---

## 1. 现状：工具层已经是什么形状

### 1.1 十个读工具，三个写工具

`tools/read_tools.py`（10 个）：

| 工具 | 返回 | 粒度 |
|---|---|---|
| `system.read_state` | 任务数、待审批、今日活动 | 工作区 |
| `activity.read` | 活动时间线 | 行列表 |
| `task.list` | 任务列表 | 行列表 |
| `approval.list` | 审批列表 | 行列表 |
| `memory.recall` | 记忆命中 | 行列表 |
| `knowledge.search` | **知识切片** | chunk |
| `content.search` | 内容切片 | chunk |
| `profile.get` | IP 画像 | 对象 |
| `analytics.quality` | 近 30 天质量指标 | 聚合 |
| `analytics.cost` | 近 30 天成本（需权限） | 聚合 |

`tools/write_tools.py`（3 个）：`task.create` / `task.retry` / `task.cancel`。
**没有第四个写工具**——`knowledge` 域一个写接口都没有。

### 1.2 生产环境跑的就是 ReAct，只是有界

**这一节在初稿里写错了，此处更正。** 初稿写"不是自由 ReAct"，依据是
`_deterministic_calls`（`orchestrator.py:72`）。但它的开关是：

```python
deterministic = settings.llm_provider == "stub"   # orchestrator.py:274
```

也就是说**确定性链路只是无模型（stub）时的降级路径**。配了真实 provider 时，
跑的是标准 ReAct 循环（`orchestrator.py:344` 起）：

```python
for _ in range(max_steps):                      # 默认 6 步
    bundle = context_service.compile(...)        # 每步重编上下文
    decision = runtime.call_structured(...)      # 输出 {action, calls, reason, answer}
    if decision.action == "tool": _execute_calls(...)   # calls[:2]，每步最多 2 个
    scratch[-6:]                                 # 最近 6 条 observation 回喂
```

四个界：

| 界 | 值 | 位置 |
|---|---|---|
| 步数 | `max_steps=6` | `orchestrator.py:270` |
| 每步调用数 | `calls[:MAX_READ_CALLS_PER_STEP]` = 2 | `orchestrator.py:228` |
| 检索轮次 | `MAX_RETRIEVAL_ROUNDS = 4`，到顶强制作答 | `orchestrator.py:398` |
| 成本 | `max_cost = Decimal("0.5")` | `orchestrator.py:283` |

而且它带一条防幻觉规则：intent 为 `STATUS` / `LOOKUP` 且模型想**无引用作答**时，
强制先跑一次检索再允许回答（`orchestrator.py:396-404`）。这是"harness 而不是
模型来判断能否无引用作答"的落地。

**所以问题是反过来的**：ReAct 早就在了，为什么它不像一个 agent？
因为 ReAct 的能力上限由**工具面**决定，不由循环决定。6 步 × 2 次 = 12 次调用，
每次回报是"8 段 chunk"——12 次也就 96 段文本，没有一段告诉它这段属于哪个栏目、
可信度几级、有没有反方。**循环是对的，工具在让它空转。**

这也是 §2"复合工具优先"的真正理由：不是"预算不够所以少调"，而是
**在固定轮次里提高每次调用的信息回报率**。

### 1.3 于是瓶颈不在"工具少"

十个工具不算少。瓶颈在三处：

**瓶颈 A：工具返回的是存储单位，不是决策单位。**
`knowledge.search` 返回 8 条 chunk，字段是 `chunk_id / item_id / content / score`。
模型看到的是八段文本，它答不出：

- 这八段属于哪几条**不同的**素材（`item_id` 有，但同一 item 会被切多块）？
- 这些素材的**来源等级**是什么？能不能引用？
- 这个选题有没有**反方证据**？
- 它们属于哪个**栏目**，符合 IP 定位吗？

要回答任何一个，都得再来一次 `knowledge.item`（不存在）、`claim.evidence`（不存在）、
`topic.context`（不存在）。预算不允许。

**瓶颈 B：步数预算把"多调用"这条路封死了。**
2 次/步、4 轮、0.5 元。所以**任何靠"多调几个工具拼信息"的设计都是错的**。

**瓶颈 C：没有"组织"类工具。**
写只有 `task.create` → 17 个固定 `task_type`。而"把这条素材挂到这个选题上"
不是任务，是一次关系写入。它既不在白名单里，也没有对应工具。**用户要的"随时
调用、组织"，缺的正是这个动词。**

---

## 2. 目标架构：三层，一个原则

```
┌─ 工具面（本文重点）─────────────────────────────────┐
│  ~17 个工具，按「创作动作」命名，不按模块命名        │
│  读宽（复合资源）、写窄（三个可逆动作）、执行受白名单 │
└──────────────────┬───────────────────────────────────┘
                   │ 复用现有 service，不新增业务逻辑
┌─ 服务面 ─────────┴───────────────────────────────────┐
│  retrieval · memory · context · brief · ask · export │
│  新增 3 个：bundle / capture / link                  │
└──────────────────┬───────────────────────────────────┘
                   │ v1 文档的 5 张表
┌─ 数据面 ─────────┴───────────────────────────────────┐
│  library · granularity · pillar_id · source_grade    │
│  knowledge_item_tags · topic_knowledge · usage_daily │
└──────────────────────────────────────────────────────┘
```

### 原则一：复合资源工具优先于单点工具（因为预算）

这是全文最重要的一条。**在 2 次/步、4 轮的预算下，工具的价值 = 单次返回的
决策信息量，不是工具总数。**

所以设计方向是：把现在需要 5 次调用才能拼出的东西，做成 1 次调用返回。

反例（不要做）：新增 `knowledge.item` / `claim.list` / `pillar.get` / `tag.list`
四个单点工具。它们会让工具清单变好看，但 agent 拿不到更多——因为调用次数不够。

正例：一个 `knowledge.context(topic_id)`，一次返回证据包（§3.1）。

### 原则二：读可以宽，写必须窄且可逆

| 类型 | 开几个 | 规则 |
|---|---|---|
| 读 | 尽可能宽 | 复合、带 `coverage`/`gaps`，让模型知道自己缺什么 |
| 写（新增） | **只 3 个** | `capture`（进 INBOX）、`link`（挂选题，可撤销）、`propose_atom`（候选） |
| 写（已有） | 3 个 | `task.create/retry/cancel`，白名单不变 |
| 写（禁止） | — | 不改 `confirmed_by_user=true` 的原子、不改 `visibility`、不直接发布 |

判据很简单：**能被一次 `DELETE` 撤回的写操作才允许直接暴露**。`capture` 进
INBOX 可以整条删；`link` 是一行关系；`propose_atom` 默认 `confirmed=false`。
而"改一条已确认的观点"撤不回来——它必须走任务 + 审批。

### 原则三：读可以复合，写必须原子

人要在任意时刻介入，能拦的只有**动作**，不是信息。所以两类工具的粒度必须相反：

- **读可以复合**：`topic.context` 一次返回一整个证据包。合并不损失可控性——它只是
  让 agent 少跑几趟，人能看到的材料反而更多。
- **写必须原子**：一次调用只做一件可命名、可撤销的事（`capture` / `link` / `tag`）。
  "写一篇稿"**不是**一个工具调用，是一串动作；每个动作单独出现在事件流里，人才能在
  第 3 步按下暂停。

反过来说：**一个写操作如果没法用一句话说清、也没法用一条 `DELETE` 撤回，它就不该是工具**，
而应该是任务（`task.create`）——任务有状态机、有重试、有审批，这两样才是它该有的护栏。

### 原则四：上下文与工作记忆属于 run，不属于对话

"上下文和记忆也是 agent 的"——现在两者都在别处：

- `context_service.compile()` 按 `conversation_id` 拼上下文，**每次请求从零拼**；
- `scratch` 是 `orchestrator.py` 里的进程内 `list[dict]`，run 一结束即消失；
- `memory_items` 是 workspace/user 级、双时态，记的是"我的看法"，不是"这次任务做到哪"。

长跑 agent 需要第三样东西：**run 级工作记忆**。它既不是对话历史，也不是长期记忆，
而是"这次任务的事实底稿"——查过哪些素材、否掉过哪个角度、还缺什么证据、人改过哪句指令。

一张薄表，不新增引擎：

```sql
CREATE TABLE agent_run_notes (
    run_id       uuid NOT NULL,
    workspace_id uuid NOT NULL,
    kind         text NOT NULL,   -- FACT / DECISION / REJECTED / GAP / INSTRUCTION
    content      text NOT NULL,
    ref_id       uuid,            -- 指向 item / topic / content，可为空
    pinned       boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now()
);
```

三个用途，一个比一个值钱：

1. **resume 后恢复现场**。没有它，`interrupt` 之后 agent 只能从零再查一遍。
2. **`REJECTED` 防止第三次提出同一个被否掉的角度**。这是长跑里最常见的浪费。
3. **`GAP` 直接喂给 `topic.context` 的 `coverage`**，让"还缺什么"变成可累积的状态，
   而不是每一轮重新猜。

`kind='INSTRUCTION'` 就是人介入的落点：那句话必须留痕，否则 resume 之后它忘了。

---

## 3. 工具清单（17 个，四组）

命名按**动作**，不按模块。`.` 分隔，与现有风格一致。

### 3.1 取景（3）— 让 agent 先知道"该写什么、不该写什么"

| 工具 | 入参 | 返回 | 副作用 |
|---|---|---|---|
| `workspace.brief` | — | `identity` / `pillars[].must_have/must_not` / `guards` / `title_rules`，来自 `workspace_briefs` | 读 |
| `pillar.list` | — | 栏目 id/name/weight/status | 读 |
| `topic.context` | `topic_id`、`budget_tokens` | **证据包**（见下） | 读 |

**`topic.context` 是本次设计的核心工具。** 它把现在需要 5 次调用才能拼出的
信息压成 1 次：

```json
{
  "topic": {"id": "...", "title": "...", "angle": "...", "fit_pillar_id": "..."},
  "pillar": {"name": "AI 商业观察", "must_have": ["具体案例"], "must_not": ["空泛结论"]},
  "guards": ["不喊口号", "不预测股价"],
  "evidence": [
    {"item_id": "...", "kind": "CASE", "library": "MATERIAL",
     "quote": "...", "source_grade": "PRIMARY", "source_url": "...",
     "relation": "SUPPORTS", "weight": 0.9}
  ],
  "contrasts": [
    {"item_id": "...", "quote": "...", "relation": "CONTRASTS", "note": "内容同质化"}
  ],
  "existing_positions": [
    {"memory_id": "...", "title": "...", "body": "...", "valid_from": "..."}
  ],
  "templates": [{"id": "...", "name": "反常识观点型", "skeleton": "现象：{scene}\n反常识：{claim}"}],
  "coverage": {"evidence": 6, "contrasts": 1, "gaps": ["缺少一手数据"]}
}
```

`coverage.gaps` 是关键：让模型知道自己**缺什么**，而不是假装证据齐全。这也是
`ToolResult.gaps` 字段（`registry.py:48`）本来就设计好的用途，现在只是喂对了内容。

### 3.2 取证（4）— 已知方向后，去取具体证据

| 工具 | 入参 | 返回 | 备注 |
|---|---|---|---|
| `knowledge.search` | `query` / `k` / `libraries` / `pillars` / `tag_ids` / `min_grade` | chunk + `item_id` + `library` + `source_grade` | **增强现有**，加 v1 §4.1 的过滤面 |
| `knowledge.item` | `item_id` | 原子全字段 + 所属 asset + 标签 + 被哪些选题引用 | 新增，回答"这条能支撑谁" |
| `claim.evidence` | `claim_id` 或 `topic_id` | `claims` + `claim_evidence(SUPPORTS/CONTRADICTS/CONTEXT)` + `evidence_spans` | 新增，接线现有取证层 |
| `material.contrast` | `topic_id` | `topic_knowledge` 中 `relation='CONTRASTS'` 的条目 | 新增，反方专查 |

`material.contrast` 单独列出来的理由：**反方证据值得一个独立工具名。**
模型看到"contrast"这个词，才会想起来问"有没有反例"。藏在 `topic.context` 的
一个字段里，它会被忽略。

### 3.3 组织（3）— 用户说的"组织"，就落在这三个

| 工具 | 入参 | 写入 | 可逆性 |
|---|---|---|---|
| `knowledge.capture` | `text` / `url` / `kind` / `library?` | `knowledge_items`，`library='INBOX'`、`granularity='ATOM'`、`origin='API'` | 整条可删 |
| `knowledge.link` | `topic_id` / `item_id` / `relation` / `weight?` | `topic_knowledge` | 一行可删 |
| `knowledge.tag` | `item_id` / `tag_id` / `source` | `knowledge_item_tags` | 一行可删 |

`knowledge.capture` 必须**幂等**：`sha256(normalized_text)` 相同则返回现有 item
的 id 并标 `duplicate=true`，不重复插入。理由和 `knowledge_assets` 的
`(workspace_id, sha256)` 唯一约束一致——素材重复入库比漏存更难清理。

### 3.4 产出与记账（4）+ 运维（3）

| 工具 | 作用 | 副作用 |
|---|---|---|
| `content.draft.request` | 包一层 `task.create(write_content)`，入参是 `topic_id` 而不是长 prompt | 写（任务） |
| `content.publish.register` | 写 `publications`（平台/url/published_at） | 写（可改） |
| `metrics.record` | UPSERT `performance_snapshots(publication_id, age_bucket)` | 写（可改） |
| `knowledge.usage` | 读 `knowledge_usage_daily` 聚合（调用率/复用率） | 读 |
| `task.list` / `task.retry` / `analytics.quality` | 现有，保留 | 原样 |

注意 `content.draft.request` 的入参设计：**传 `topic_id`，不传 prompt**。
传 prompt 等于让 agent 绕过定位层和证据层自己拼上下文——那正好把这套系统的
全部价值绕掉了。

### 3.5 不做 MCP：长跑能力放在 `/agent/runs` 上

**撤销初稿的 MCP 方案。** 理由：MCP 是给**别人家的客户端**接进来的协议；而这里的需求是
**同一个产品内部的自主执行**。多一层协议只多一个故障面和一套权限映射，换不到任何能力。

"一句话跑完整条流水线"真正缺的是 run 的**生命周期**，不是传输协议：

```http
POST /agent/runs            { "goal": "写一篇关于实时热点的文章" } → { run_id }
GET  /agent/runs/{id}       → 状态 / 当前步骤 / 已花成本 / 待人工确认项
GET  /agent/runs/{id}/events → SSE：每步 thought / tool / result，支持断线重连
POST /agent/runs/{id}/interrupt { "instruction": "别写观点型，要案例型" }
POST /agent/runs/{id}/resume    { "decision": "approve|reject", "note": "..." }
```

四条硬要求：

1. **run 必须跨小时存在。** 现在是一次 POST 内跑完、SSE 断线即丢；跑完整条七环要
   几分钟到几十分钟，这个形状撑不住。
2. **`scratch` 必须持久化**（见 §4.2）。它现在是 `orchestrator.py` 里的进程内
   `list[dict]`，run 结束即消失——resume 之后 agent 不记得自己查过什么、否掉过什么。
3. **状态必须人可读。** 介入的前提是"看得懂它在干什么"，不是等它跑完给个结果。
4. **成本要分段可见。** 一次长跑是 2–5 元的量级，不能只在结束时报总账。

### 3.6 agent 是司机，不是发动机

要让一句话驱动整条链，最省力也最正确的做法是：**让 agent 驾驶已有的七环，不要重写编排。**

七环（`chain_service`）已经有 agent 自己实现不了、也不该实现的东西：任务幂等
（`dedup_key`）、租约与重试、90 秒空窗容忍、`SKIP LOCKED` 并发、预算预留与
`llm_calls` 明细。重写一遍只会得到一套更差的。

所以"执行类"工具只有三个，全部围绕任务：

| 工具 | 作用 | 现状 |
|---|---|---|
| `task.create` | 发起一环 | 已有（17 项白名单） |
| `task.get` | 读一环的产出（`output` 只放指针，正文留业务表） | **缺**，现在只能在 `task.list` 里翻 |
| `task.wait` | 等一环结束，带超时，**不消耗决策步** | **缺**，现在只能反复 list，白烧步数 |

`task.wait` 是这次最被低估的一个工具：想等一个 3 分钟的深入任务，靠轮询
`task.list` 会把 6 步预算瞬间烧光；有了它，等待不占步，agent 才能"跑完整条链"。

---

## 4. 三个接口的细节

### 4.1 `knowledge.context` 的预算问题（最容易翻车的地方）

`registry.py:21` 有 `MAX_RESULT_CHARS = 8000`，超出就截成
`{"preview": ..., "note": "result truncated"}`。

这意味着"一次拿全"和"返回上限"是直接冲突的。上面那个 JSON 如果 evidence 有
20 条、每条带 500 字 quote，立刻爆掉，模型只看到前半段——**比拿不到更糟，
因为它不知道自己被截了**。

三条约束必须写进实现：

1. **quote 截断到 240 字**，`body` 一律不返回（`knowledge.item` 才返回全文）。
2. **`evidence` 按 `weight × recency` 排序后取前 8 条**，多余的只在
   `coverage.total` 里报数。
3. **`budget_tokens` 入参实际生效**：按 1 token ≈ 1.6 汉字估算，超出就减条数，
   并把 `truncated=true` 显式返回。`ToolResult.truncated` 字段已存在
   （`registry.py:49`），现在没人给它赋值——这次给它真值。

### 4.2 人的介入：三处挂起点，不是一个"审批"

"随时介入"要落到三个具体位置，缺一个都会退化成"只能等它跑完"：

| 挂起点 | 时机 | 机制 | 现在有没有 |
|---|---|---|---|
| **计划** | 开始 30 秒内 | agent 先交 3–6 步计划 + 预估成本，人可改可批 | ❌ |
| **动作** | 每个不可逆 / 对外动作前 | 挂起等 `resume(approve/reject)` | ⚠️ `approvals` 只管"稿件"，不管 run |
| **任意时刻** | 任何时候 | `interrupt(instruction)`：冻结 → 插一句话 → 继续 | ❌ |

第二处与 `AutonomyMode` 天然对齐：`SUGGEST` 每步都批，`SEMI_AUTO` 只在对外动作批，
`AUTO` 内部自主但对外仍批（这条硬规则 `models/runtime.py:279` 已写明，不用改）。

第三处才是"随时"的那个：它要求 run 能在**任意两次工具调用之间**停下，并要求
持久化的 scratch 能让 agent 在收到新指令后知道自己此前做到哪。所以 §3.5 的第 2 条
和这里是同一件事——**scratch 不落库，"随时介入"就只能做成"随时重来"**。

### 4.3 步数与预算要按"目标"定价，不按"回合"定价

现在的界是：`max_steps=6`、每步 2 次调用、`MAX_RETRIEVAL_ROUNDS=4`、`max_cost=0.5`。
这套数是按**一问一答**定的。跑整条链时它的算术不成立：

- 七环至少 5–6 个任务，每个任务前后各一次状态检查 → 光驱动就要 12 次调用，
  还没算取证；
- `MAX_RETRIEVAL_ROUNDS=4` 会在"深入"阶段就用完，agent 后面只能瞎猜。

改成**按目标定价**：`run.budget = {max_cost, max_steps, max_retrieval_rounds}`，
从 `AutonomyMode` 与任务类型推导。默认建议（先按这个跑，用数据再调）：

| 目标 | max_steps | max_cost | 说明 |
|---|---|---|---|
| 问答 / 查状态 | 6 | 0.5 | 维持现状 |
| 素材整理 / 挂选题 | 12 | 1.5 | 多轮检索 + 若干 link |
| 一句话写一篇 | 30 | 5.0 | 驾驶七环 + 取证 + 改写 |

超预算时**不是静默截断**，而是挂起到"动作"挂起点问人：继续 / 换方向 / 停。
这比现在的"到顶强制作答"诚实——后者会产出一篇证据不全的稿子。

### 4.4 工具 spec 需要三个新字段

```python
@dataclass(frozen=True)
class AgentToolSpec:
    name: str
    description: str
    side_effect: Literal["read", "write"]
    input_schema: dict[str, Any]
    handler: ...
    scope: Literal["SAFE", "GUARDED", "FORBIDDEN_AUTO"] = "SAFE"   # 新增
    max_calls_per_run: int | None = None                           # 新增
    deprecated_by: str | None = None                               # 新增
```

- `scope` 决定自治关系：`SAFE`（读）任意模式可调；`GUARDED`（capture / link / tag）
  必须 `SEMI_AUTO` 以上，且执行前挂起一次；`FORBIDDEN_AUTO`（发布、改已确认原子）
  恒需人工 —— 这条和 `AutonomyMode` 的硬规则一一对应，不再靠 handler 里手写 `if`。
- `max_calls_per_run` 防一个复合工具被反复调爆预算（`knowledge.context` 设 1）。
- `deprecated_by` 让工具能改名而不撕破事件流与历史 `ToolCall` 的可读性。

---

## 5. 重构计划：六个阶段

每阶段都**可独立上线、可独立回滚**。顺序有一处硬约束（§5.6）。

### 阶段 0：修接线（1 周，无迁移）

**这是投入产出比最高的一步，且它不依赖任何新表。**

- `context/builder.build()` 增加 `topic_id`（v1 §5.3）。有值时 evidence 段先放
  该 topic 的 `topic_events` + `claims`（按 weight 降序），再补最近事件。
- 现在深入阶段采的证据和成稿时喂给模型的证据**不是同一批**，这是个正在犯的错。

**验收**：抽 10 个已深入过的选题重新生成，统计 evidence 段里"本选题证据"的
占比，从当前近似 0 提到 ≥ 60%。

**回滚**：`topic_id` 默认 `None`，旧调用行为不变。

### 阶段 1：数据面（1-2 周，迁移 0074）

对应 v1 §3.2 / §3.3 / §3.5：

- `knowledge_items` 扩 12 列（`library` / `granularity` / `pillar_id` /
  `source_grade` / `rights` / `event_at` / `source_url` / `summary` /
  `created_by` / `origin` / `use_count` / `last_used_at`）
- 新表 `knowledge_item_tags`、`knowledge_usage_daily`
- 检索过滤面 + 记账（**分三档**：`RETRIEVED` / `INJECTED` / `CITED`）
- facets 端点 + 游标分页

`CITED` 这一段是白捡的：原子自带 `quote`，成稿后拿 `quote` 在正文里做子串匹配
即可判定"被引用"，**零模型成本**。

**验收**：随机 20 次检索后，`knowledge_usage_daily` 有对应行且 `stage` 分布合理；
facets 返回的计数与列表首屏一致。

**回滚**：`downgrade` 删表删列；应用侧开关 `KNOWLEDGE_ORG_FILTERS=off`。

### 阶段 2：连接面（1 周，迁移 0075）

- `topic_knowledge` + `knowledge_item_refs`（v1 §3.4 / §3.6）
- 工具：`knowledge.link`、`topic.context`、`material.contrast`
- `deepen_topic` 采到证据后自动挂载（`weight` 由模型给、可空）
- 数据脚本：`strategy_config.pillars` → `ip_content_pillars`（幂等，按 name 去重）

**验收**：任一选题能列出「支持 / 反方 / 来源」三类；任一原子能反查它被哪些选题
引用；栏目只有一个事实源（`brief_service` 不再读 `strategy_config.pillars`）。

**回滚**：删两表；脚本按 name 幂等可重跑。

### 阶段 3：工具面与长跑（2 周，无迁移）

- `AgentToolSpec` 加 `scope` / `max_calls_per_run` / `deprecated_by`
- 复合工具 `knowledge.context`（§4.1 的三条预算约束）
- 新增 `knowledge.capture` / `knowledge.item` / `claim.evidence` / `knowledge.tag`
- 新增 `task.get` / `task.wait`（§3.6）
- run 生命周期：`/agent/runs` 四端点 + scratch 持久化 + 计划审批（§3.5 / §4.2）
- 预算按目标定价，替换四个硬常量（§4.3）

**验收**：给一句话「写一篇关于实时热点的文章」，agent 在 10 分钟内产出定稿；
中途 `interrupt` 一次改方向（"要案例型不要观点型"）后仍能继续，且不重跑已完成的环节；
每步都能在 `/agent/runs/{id}/events` 里看到。

**回滚**：新端点在开关后；工具新增是纯增量；预算表可退回四个常量。

### 阶段 4：闭环（2 周，无迁移）

- `content.publish.register` → 写 `publications`
- `metrics.record` → UPSERT `performance_snapshots`
- `weekly_review` 任务 → 四段产出（本周表现 / 未闭环清单 / 可复用段落候选 / 一条建议）
- 回流：高完读段落 → 候选原子（`origin='RETRO'`、`confirmed_by_user=false`）

**注意 v1 里已强调的那条**：回流第一版**只输出候选**，不输出"哪个模板更好"。
一个人一周 3 篇，三个月 36 篇，按栏目×结构分桶后每格 1 篇——那是噪声，不是结论。
用噪声改选题方向，比不复盘更糟。

**验收**：发一篇 → 登记 → 录 3 个时间点数字 → 周报出现该篇；候选原子出现在
"未确认"清单里且需要人点。

### 阶段 5：原子化与模板（2 周，迁移 0076）

**放在最后，因为它最贵、也最可能"做完了但没用"。**

- `parse_knowledge` 增加分支：`source=asset_id`、`source_version_number` 为空
- `char_count <= 4000`：整篇一条 `DOCUMENT`，不调模型
- 长文档：入队 `extract_atoms`，`MAX_ATOMS_PER_ASSET = 200`（超出只留 DOCUMENT）
- `knowledge_templates`（v1 §3.7）+ 模板 CRUD

`extractor.py` 的三条防线全部复用、一条都不改：`quote` 去空白后必须是子串、
不修正、先调模型后开短事务。

**验收**：一份 1 万字报告产出 ≥ 8 条原子，每条 `quote` 都能在原文定位；
抽 20 条人工判断"是否是可复用的独立知识单元"，通过率 ≥ 70%。

---

### 5.6 顺序上的两条硬约束

1. **阶段 1 必须先于阶段 2**：`topic_knowledge` 的主键是 `item_id`，而"哪些
   item 属于哪个 library"是阶段 1 才定义的；先建连接表，自动挂载不知道去哪找素材。
2. **阶段 2 必须先于阶段 3 的 `knowledge.context`**：证据包里的 `contrasts`
   来自 `topic_knowledge`，没有它就返回空数组——一个永远为空的字段比没有更糟。

---

## 6. 度量：工具层自己的指标

`ToolCall` 表已经在记 `tool_key` / `status` / `latency_ms` / `input` / `output`，
所以下面四个指标**现在就能算**，不需要等任何改造：

```sql
-- 工具失败率（按工具）
select tool_key,
       count(*) filter (where status = 'FAILED')::float / count(*) as fail_rate,
       percentile_cont(0.5) within group (order by latency_ms)   as p50_ms
  from tool_calls
 where created_at > now() - interval '7 days'
 group by 1 order by fail_rate desc;

-- 截断率：说明工具有没有在"假装返回全量"
select tool_key,
       count(*) filter (where (output->>'truncated')::bool)::float / count(*) as trunc_rate
  from tool_calls
 where status = 'SUCCEEDED' and created_at > now() - interval '7 days'
 group by 1;
```

`trunc_rate` 是这次改造最该盯的数字。它高，说明复合工具设计失败——模型只看到
前半段还不知道。**目标 < 3%。**

业务侧五个指标沿用 v1 §9（调用率 / 复用率 / 覆盖度 / 产出效率 / 返工率），
其中调用率与复用率依赖阶段 1、2 的表。

---

## 7. 风险

| 风险 | 触发条件 | 处置 |
|---|---|---|
| 复合工具被截断，模型看到半份证据却以为完整 | evidence 条数多、quote 长 | §4.1 三条约束；`truncated` 必须显式返回；监控 `trunc_rate < 3%` |
| 步数预算被复合工具吃满 | 一次 `topic.context` 返回过大挤占后续调用 | `max_calls_per_run=1`；`budget_tokens` 默认 2000 |
| run 读不到数据（静默零行） | run 未绑定 workspace/user，或新表开了 RLS 无 policy | 每个 run 强制带 `workspace_id + user_id`，与现有 `AgentRun` 一致；迁移模板建表/建 policy/授权三段同 revision |
| 长跑跑到一半断线 | 部署、超时、人工关闭 | run 状态落库（§3.5）；`/events` 支持重连从 `last_event_id` 续；未完成的 run 进"待续"清单而不是 FAILED |
| `capture` 被刷成垃圾库 | 外部 agent 高频调用 | 只进 INBOX；`sha256` 幂等；单 run 上限 50 条；INBOX 有 7 天未清理告警 |
| 工具改名破坏外部客户端 | 直接改 `name` | 用 `deprecated_by` 双写一个版本周期 |
| 阶段 0 没做就上阶段 3 | 排期压缩 | 阶段 0 是唯一"没有它、后面全是空转"的一步，不许跳 |
| **开发与线上跑两套循环** | `deterministic` 由 `llm_provider == "stub"` 决定（`orchestrator.py:274`） | 测试环境验的是 `_deterministic_calls` 的预设链，线上跑的是模型决策，**两条路径互不覆盖**。至少要有一组 `provider=fake-llm` 的用例走模型分支，否则所有工具改动都只在预设链上被验证过 |

---

## 8. 不做什么

1. **不做无界 ReAct。** 有界不等于不要——循环本身已经是对的（§1.2）。不能放开的是
   那四个界。理由具体：`scratch[-6:]` 只回喂最近 6 条 observation，这是有意的
   token 控制，但也意味着**步数越长、模型对早期证据忘得越干净**；超过十几步之后，
   加步数不是加能力，是负收益。加上 0.5 元的 `reserve_upper_bound` 会把超支的 run
   直接判死，放宽步数必须同时改预算模型，否则只是把"答不出来"变成"跑到一半被掐"。
2. **不开放 17 个 `task_type` 给外部。** 白名单是安全边界，不是待办清单。
3. **不做运行时动态注册工具。** `agent_tool` 已用 `RuntimeError` 拦截重名
   （`registry.py:76`），编译期注册是特性，不是限制。
4. **不让 run 绕开 `execute_tool`。** 审计、RLS、`scope` 挂起都在这一个函数里。
5. **不把模板库做成"推荐引擎"。** 阶段 5 只做 CRUD + `use_count`，推荐是样本
   量够了之后的事。

---

## 9. 终态：产品与 Agent 会长成什么样

### 9.1 一句话

**三个入口、一个资产池、一条回流。** 人的工作从"找资料 + 拼结构"缩到"判断 + 点两下"。

### 9.2 三个真实场景（改造后的对话）

**早上，捕获**

> 用户："记一下，昨天那个客户说 AI 写的稿子一眼就能看出来。"
>
> Agent：调 `knowledge.capture` → 落 `library='INBOX'`、`granularity='ATOM'`。
> 回："已收进收件箱（AI 稿的识别度）。要不要挂到「AI 内容同质化」这个选题？"

现在的系统会回什么？什么都没有——**没有收件箱，也没有这个动词。** 你得开一个上传
弹窗，或者干脆忘掉。

**上午，写作**

> 用户："写 AI 商业观察，选题是「AI 真的降低了创作门槛吗」。"
>
> Agent：调 `topic.context(topic_id)` **一次**拿到：
> 栏目判据（`must_have`: 具体案例 / `must_not`: 空泛结论）+ 6 条支持证据（带
> `source_grade`）+ 1 条反方（内容同质化）+ 用户自己 2 条旧观点 + 反常识模板 →
> 再调 `content.draft.request(topic_id)`。

现在：`build()` 没有 `topic_id`，evidence 段按 `discovered_at` 取最近事件，**和这个
选题无关**；知识检索返回 8 段 chunk，不知道哪段属于哪个栏目。

**周日下午，复盘**

> 用户："上周发的那两篇登记一下。"
>
> Agent：`content.publish.register` ×2 → 提示录指标 → `metrics.record` ×6。
>
> 周报（`weekly_review`）："本周 2 篇。案例拆解型完读 41%，观点型 28%（样本各 1 篇，
> 仅供参考）。**你有 12 条素材 30 天没被任何选题引用**；「AI 商业观察」栏目缺一手
> 数据，3 个选题都只挂到媒体级来源。要不要把上周那篇里完读最高的两段存成候选素材？"

现在：三张表零写入，周报只有"今天做了什么"。

### 9.3 每个模块会发生什么

| 模块 | 现在 | 之后 |
|---|---|---|
| IP 定位 | 只服务选题和写作 | 多一个消费者：素材按 `pillar_id` 归档，"这个栏目还缺什么素材"可查 |
| 热点追踪 | 采事件 → 打分 → 呈现 | 新热点进来先查"你以前说过什么"，判据 + 历史证据 + 反方一起给编辑部 |
| 选题编辑部 | 发现、评分、选定、深入 | 每个选题带**研究完整度**（证据数 / 反方数 / 最高来源级别），证据不足的选题先补再写 |
| 知识库 | 存、切、检索 | 分区、原子、标签、归属、可信度、调用记录 |
| Writer | profile + 战略 + 最近事件 | 本选题证据包；引用可回查；不必引用整篇 PDF |
| 审核 | 一次 LLM 审核 + 人工 approve | 多了可核验的材料（`claim_evidence` / `rights` / `evidence_spans`）；**但自动核验 Agent 仍需单独做**，不在这份计划内 |
| 模板 | 只有 `asset_type='TEMPLATE'` 枚举值 | 六类骨架可调用、有 `use_count`、能关联样例 |
| 复盘 | 三张表，零写入 | 发布登记 → 指标 → 周报 → 回流候选 |
| Agent | 10 读 + 3 写，无组织动词，一问一答 | 15 个动词，可长跑、可中断、可恢复，驾驶七环 |

### 9.4 Agent 的能力面（终态）

**能查（8）**：`workspace.brief` / `pillar.list` / `topic.context` /
`knowledge.search` / `knowledge.item` / `claim.evidence` /
`material.contrast` / `knowledge.usage`

**能改（3，都可逆）**：`capture`（进收件箱）/ `link`（挂选题）/ `tag`（打标）

**能跑（3，全部走任务队列）**：`task.create`（发起一环）/ `task.get`（读产出指针）/
`task.wait`（等结束，不烧步数）。`content.draft.request(topic_id)` 是
`task.create(write_content)` 的糖——入参是选题，不是 prompt，防止 agent 绕过定位层
自己拼上下文。

**明确不能做**：

- 改 `confirmed_by_user=true` 的原子（撤不回来的写）
- 直接发布（对外动作恒需批，`AutonomyMode` 的硬规则）
- 改 `visibility`、改 `source_grade`
- 触发 17 项白名单之外的任何 `task_type`

**能记（1）**：`memory.remember`——把本轮确认的判断提升为 `memory_items`（双时态，
将来能被自己推翻）。现在记忆只由 `extract_memories` 从日报/对话里"挖"出来，
agent 没有"我确认这件事、记下来"的显式动作。

这条清单的意义在于：**能力面的形状本身就是产品定义。** 上面这 15 个动词，
就是"知识库能干什么"的全部答案。而 `task.create / get / wait` 这三个，是"一句话
跑完整条流水线"能成立的全部秘密——**agent 不是在重新编排，是在驾驶已有编排。**

### 9.5 项目本身会变成什么

1. **一个执行内核，两个操作面。** `/agent/runs` 是自主执行的入口（一句话 → 长跑），
   REST `/api/v1/*` 是人手动操作的界面，两者共用 `services/` 与七环，**没有第二套逻辑**。
2. **每个工具都有账。** `ToolCall` 已在记，加 `scope` 后能区分内部/外部调用。
3. **每条资产都有账。** `knowledge_usage_daily` 三档（`RETRIEVED` / `INJECTED` /
   `CITED`），"这个库到底值不值"第一次能自证。
4. **可迁移。** `atoms/*.md` + 原件 + 关系 + `pg_dump`，数据自主权从口号变成一条命令。

### 9.6 三件不会变的事（防止预期错位）

1. **模型能力不变。** 文字质量不会因为这次重构变好——它改的是"给模型什么材料"，
   不是"模型多聪明"。
2. **不会自动变准。** 复盘第一版只输出候选，不输出结论（样本量见 §5 阶段 4）。
3. **不会替你做编辑判断。** 七环里人仍然只点两次：选定、通过。这是设计，不是欠账。

---

## 10. 一页总结

- **可行性**：可行。注册表、审计、写入纪律、自治分级、以及 ReAct 循环本身（§1.2）
  五件已在，缺的是接口形状。
- **真瓶颈**：不是工具少，是工具返回"存储单位"。8 次调用的预算下，唯一出路是
  把 5 次拼装压成 1 次——`knowledge.context`。
- **关键取舍**：读宽写窄。写只开三个可逆动作（capture / link / tag），
  其余一律走任务 + 审批。
- **自主执行**：不做 MCP。长跑能力放在 `/agent/runs`——计划 / 动作 / 任意时刻三处挂起点；
  agent 驾驶七环而不重写它；上下文与工作记忆归 run，不归对话。
- **顺序**：先修 `build(topic_id)`（1 周、无迁移、立刻见效），再数据面、连接面、
  工具面、闭环，最后才是原子化。
- **判断标准**：`trunc_rate < 3%`，调用率 ≥ 40%，复用率 ≥ 25%，
  以及一个更朴素的问题——**用户能不能在对话里说"把这个挂到那个选题上"，然后它真的挂上了。**

> 一句话：**它现在是一个能查的助手，要变成一个能动手的同事。**
> 差别不在它知道多少，在它有没有那三个动词。
