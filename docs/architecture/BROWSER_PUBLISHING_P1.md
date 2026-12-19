# Browser Publishing P1

P1 把本地 `browser-worker` 接到 XING 控制面。目标不是自动最终发布，而是让
已配对设备可靠地领取一个发布准备任务、在专用 Chrome Profile 中保存公众号草稿，
并在 Worker 重启、租约过期或旧消息迟到时保持状态安全。

## 数据边界

| 表 | 职责 |
|---|---|
| `browser_devices` | 工作区内的本机 Worker 身份；只存设备 token 哈希，不存用户 Cookie |
| `platform_accounts` | 设备上的平台 Profile 绑定；只存 `profile_key`，不存密码和浏览器状态 |
| `publish_jobs` | 不可变的发布意图（标题/正文 payload、内容版本、账号、幂等键） |
| `publish_attempts` | 每次领取的租约、fencing token、阶段、结果和错误 |

`publications` 仍然只记录已经确认发生的发布事实。公众号草稿准备成功只写
`publish_jobs.state = AWAITING_FINAL_CLICK`，不会写 `publications`。

## 状态机

```text
DRAFT → QUEUED → PREPARING → AWAITING_FINAL_CLICK
                          ├→ AUTH_REQUIRED ─┐
                          ├→ LAYOUT_CHANGED ├→ 可重新入队
                          ├→ FAILED ────────┘
                          └→ NEEDS_REVIEW（人工检查，不自动重试）

DRAFT / QUEUED / AWAITING_FINAL_CLICK / 失败态 → CANCELLED
```

`PREPARING` 或 `AWAITING_FINAL_CLICK` 时，同一 `platform_account_id` 不允许再有
第二个活动任务。`CANCELLED` 只关闭 XING 任务，不删除公众号草稿。

## 设备认证与 RLS

设备 token 不经过用户会话：

1. 用户在 XING 生成 10 分钟有效的一次性配对码；库中只存 SHA-256。
2. Worker `POST /api/v1/browser-agent/pair` 兑换配对码，得到只展示一次的设备 token。
3. 后续请求用独立 Bearer token。认证查询通过 `app.browser_device_token_hash`
   的窄 RLS 策略读取自己的设备行。
4. 认证成功后，服务端把会话绑定到该设备的 `workspace_id + device_id`；所有
   `platform_accounts`、`publish_jobs`、`publish_attempts` 查询只能落在该设备内。
5. 撤销设备后 token 立即失效。

## 租约与 fencing

- 领取使用 `FOR UPDATE SKIP LOCKED`，一次只把一个 `QUEUED` 任务置为 `PREPARING`。
- 每次领取生成独立 `lease_id` 和单调递增 `fencing_token`；领取、心跳、完成都必须同时匹配。
- 租约默认 60 秒，Worker 执行期间定时续租；阶段更新也带租约校验。
- 租约过期后任务转为 `NEEDS_REVIEW`，不会自动重试：因为 Worker 可能已经创建了草稿。
- 迟到的旧 Worker 心跳或完成请求返回 `PUBLISH_LEASE_LOST`，不会覆盖新状态。
- Worker 正常结束只断开 Playwright 连接，专用 Chrome 保持运行；只有显式 `stop` 才关闭 Chrome。

## 公众号 Adapter

`WECHAT_DRAFT` Adapter 的执行顺序：

```text
PREFLIGHT → OPENING_EDITOR → FILLING → SAVING_DRAFT → VERIFYING
```

安全约束：

- 编辑器里填写的是任务 payload 的标题与公众号 HTML 排版快照，不使用 P0 固定文案；正文通过富文本粘贴写入，保留小标题、强调、列表、引用、表格和内嵌配图；
- 新编辑标签页必须 `bringToFront()` 后等待 ProseMirror 真正可见；
- 只允许点击唯一且文案严格等于“保存为草稿”的按钮；
- 保存前检查空白编辑页或内容完全匹配的任务页，拒绝覆盖其他文章；
- 保存后重新加载公众号首页，要求同标题草稿恰有一条；
- 不搜索、不点击“发表”。

## 本机执行

Electron 主进程只负责配对码兑换和 Worker 子进程生命周期，不暴露任意 IPC。
桌面端通过预加载桥暴露有限的 `browserWorker.status/pair/start/stop/onEvent`。
Worker 通过主动 HTTPS 请求领取任务，打开的 CDP 端口只监听 `127.0.0.1`。

设备 token 存在本机 profiles 根目录的 `.device-auth.json`（尽力设置 0600），
不上传 XING。发布任务结束只关闭受管编辑页，保留草稿和 Chrome 进程。