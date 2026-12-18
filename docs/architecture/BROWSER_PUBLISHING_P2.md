# Browser Publishing P2

P2 在 P1 的设备配对与租约执行基础上增加四件事：

1. **审批**：任务先 `DRAFT`，由具备 `CONTENT_APPROVE` 权限的人审批为 `APPROVED`，之后才能入队。审批的是固定 payload；修改内容需新建任务。
2. **安全重试与失败分类**：`AUTH`、`CONTENT`、`PLATFORM_LAYOUT`、`TRANSIENT`、`AMBIGUOUS`、`DEVICE`、`CONFIG`。Worker 在打开编辑器前失败且未产生副作用时，服务端允许最多 3 次安全重试；一旦开始修改内容，后续失败只能人工处理。
3. **多平台 Adapter**：`WECHAT_DRAFT`、`XIAOHONGSHU_DRAFT`。小红书使用语义化 locator，先由本地 fixture 回归；登录缺失或页面改版会显式失败，不绕过验证。知乎暂不适配。
4. **发布后采样**：人工把 `AWAITING_FINAL_CLICK` 标为已发布后创建 `publications`，并安排 `1H/24H/72H/7D` 的 `browser_collection_jobs`。Worker 读取公众号首页近期发表卡片并 UPSERT `performance_snapshots`。

## 状态机

```text
DRAFT → APPROVED → QUEUED → PREPARING → AWAITING_FINAL_CLICK → PUBLISHED
                         ├→ AUTH_REQUIRED / LAYOUT_CHANGED / FAILED（安全时可重试）
                         └→ NEEDS_REVIEW（有副作用或结果不明确，不自动重试）
```

## 桌面端 UI

- 侧栏新增“发布”入口，进入独立的 `/publishing` 发布中心。
- 发布中心展示本机 Worker 状态、设备配对/撤销、平台账号绑定、KPI、全工作区发布队列。
- 新建任务弹窗从 READY 成稿选择内容与平台账号，允许按平台限制调整标题/正文，然后进入审批预览。
- 任务详情弹窗展示内容快照、执行尝试、失败分类、重试状态，以及公众号 1H/24H/72H/7D 采样结果。
- 内容编辑器里的发布卡收敛为轻量入口：快速创建、审批、入队、人工确认发布，并可跳转发布中心查看详情。
- 当前平台选项只保留公众号与小红书；知乎暂不适配。

## 隔离

- 采样 Worker 仍使用设备 token 和设备绑定会话；只新增了工作区级 `publications` 读取与 `performance_snapshots` 写入 RLS 策略。
- 采样任务也有独立 60 秒租约、fencing token 和最多 3 次重试，过期任务不会并发执行。
- 所有最终发表和“我已在平台发表”确认都由用户显式操作。
