# XING Browser Worker

这是 XING 的本地浏览器执行层。P0 验证了专用 Chrome 基础假设，P1 接入设备配对和任务租约，P2 增加小红书草稿 Adapter、审批/失败分类与发布后采样：

> Playwright 是否能稳定控制一个独立 Profile 的真实 Chrome，并在 Worker 多次重启后继续操作同一个任务标签页，而不误导关闭浏览器或重复创建标签页？

当前实现包含公众号/小红书草稿准备与公众号发布后指标采样；仍不包含任何最终自动发表能力。

## 已实现

- 自动发现正式版 Google Chrome，也可用 `XING_CHROME_PATH` / `--chrome` 指定；
- 每个 profile 使用独立 `user-data-dir`；
- 使用 `--remote-debugging-port=0` 和 `DevToolsActivePort` 发现动态端口；
- 只通过 `127.0.0.1` 使用 `playwright-core.chromium.connectOverCDP()`；
- profile 独占锁、Chrome PID、CDP 端口和受管状态的持久化；
- Worker 重启后重新连接已有 Chrome，不重复启动 Chrome；
- 通过 CDP `targetId` 找回原任务标签页，不依赖页面 URL；
- 任务结束只关闭受管标签页，Chrome 继续运行；
- 显式 `stop` 通过 CDP `Browser.close` 关闭受管 Chrome；
- 本地夹具页完成标题/正文填写、图片附件设置和本地草稿保存；
- 本地夹具只写 `localStorage`，没有网络请求和真实发布能力；
- 公众号 P0 探针可识别登录态、打开编辑器、填写标题/正文、插入 1 张本地图片并点击唯一的“保存为草稿”按钮；
- 公众号探针会重新加载首页确认草稿恰有一条，重复执行不会重复建稿。

## 运行

需要 Node.js 22+ 和正式版 Google Chrome。

```bash
cd browser-worker
npm ci
npm run check
npm test
npm run test:chrome
```

`test:chrome` 会启动真实 Chrome，依次在多个独立 Node 进程中执行：

```text
p0 prepare → status → p0 verify → p0 verify → p0 cleanup → stop
```

这会验证 Worker 退出后重新连接同一个 Chrome 和同一个标签页，并验证重复验证不会多开标签页。

## P1：控制面接入

P1 新增：

- 一次性配对码兑换与设备 token 保存在本机 `.device-auth.json`；\n- 本机安装 ID 保存在 `.device-identity.json`，同一台电脑重复配对会复用原设备记录与绑定账号；
- 设备心跳、任务领取、任务续租、fencing token 与结果回写；
- `WECHAT_DRAFT` 通用公众号草稿 Adapter：把任务 payload 中已内联排版的 HTML 快照粘贴进公众号编辑器，保留小标题、加粗、列表、引用、表格和内嵌图片（data URL 会由公众号自动上传）；旧任务没有快照时由 Worker 本地降级生成基础排版 HTML；
- Electron 主进程自动启动/停止本地 Worker；
- 桌面端内容发布面板中的设备配对、Profile 绑定、任务排队和状态展示。

命令行联调：

```bash
cd browser-worker
npm run build

# 在 XING 桌面端或 API 生成一次性配对码后兑换
node dist/cli.js pair XXXX-XXXX-XXXX --api-base http://localhost:8000 --device-name "办公室电脑"

# 执行一轮队列任务
node dist/cli.js worker once

# 常驻执行（Electron 打包后由桌面端自动拉起）
node dist/cli.js worker run
```

Worker 会先通过 `POST /api/v1/browser-agent/heartbeat` 上报在线状态，再领取
`WECHAT_DRAFT` 任务。执行期间每约 12 秒续租并上报阶段；成功后提交
`PREPARED`，服务端把任务置为 `AWAITING_FINAL_CLICK`，不会自动点击“发表”。

设备 token 只写入本机 profile 根目录下的 `.device-auth.json`（权限尽量设为 0600），
不上传 Cookie、密码或平台登录态；撤销设备后该 token 立即失效。

## P2：多平台、审批与采样

P2 新增：

- 两个草稿 kind：`WECHAT_DRAFT`、`XIAOHONGSHU_DRAFT`。
- 小红书使用语义化 DOM locator + 本地页面夹具测试；真实账号尚未登录时不会绕过登录，
  页面变化或需要登录会分别回写 `LAYOUT_CHANGED` / `AUTH_REQUIRED`。知乎暂不接入。
- 发布任务先审批再入队，失败结果保存 `failure_category` 与 `retryable`；
  只有确认未开始修改编辑器内容的临时失败才允许安全重试。
- Worker 在发布任务为空时会继续领取到期的 `WECHAT_POST_METRICS` 采样任务，
  从公众号首页“近期发表”卡片只读提取阅读/点赞/留言/分享等数字，写入性能快照。
- 服务端在人工确认发布后自动安排 `1H / 24H / 72H / 7D` 采样。

小红书的真实账号联调仍需先在专用 Profile 中人工登录；在未登录前，
Adapter 会停在安全的失败状态，不会尝试绕过验证码或最终发布。

## 手动使用

```bash
npm run build

# 在独立 profile 中打开一个 https 页面，由用户自己登录或操作
node dist/cli.js open --profile wechat-main --url https://mp.weixin.qq.com/

# 查看受管 Chrome 状态
node dist/cli.js status --profile wechat-main

# 关闭整个受管 Chrome；普通任务不会调用这个命令
node dist/cli.js stop --profile wechat-main
```

npm 11 在部分组合下会把 `--profile`、`--url` 当成 npm 配置项吞掉。执行 `npm run p0` 时请使用位置参数：

```bash
npm run p0 -- open wechat-main https://mp.weixin.qq.com/
```

P0 夹具可以单独运行：

```bash
node dist/cli.js p0 prepare --profile fixture --profiles-dir ./.runtime/profiles
node dist/cli.js p0 verify  --profile fixture --profiles-dir ./.runtime/profiles
node dist/cli.js p0 cleanup --profile fixture --profiles-dir ./.runtime/profiles
node dist/cli.js stop        --profile fixture --profiles-dir ./.runtime/profiles
```

### 公众号 P0 草稿探针

先用 `open` 打开并手动登录 `https://mp.weixin.qq.com/`，然后执行：

```bash
node dist/cli.js wechat preflight --profile wechat-p0
node dist/cli.js wechat prepare   --profile wechat-p0
node dist/cli.js wechat verify    --profile wechat-p0
node dist/cli.js wechat cleanup   --profile wechat-p0
```

`prepare` 只做以下操作并严格校验按钮文案：

- 在现有公众号首页寻找“新的创作 → 文章”；
- 切换到新打开的编辑标签页并等待 ProseMirror 编辑区就绪；
- 填写标题和正文；
- 通过图片工具栏选择一张本地 PNG，并确认正文中只有 1 张图片；
- 点击唯一的“保存为草稿”按钮；
- 重新加载公众号首页，确认同标题草稿恰有一条。

它不会查找或点击“发表”。`cleanup` 只关闭受管的编辑标签页，不删除公众号草稿箱里的测试草稿。测试草稿标题为 `XING P0 草稿验证（可删除）`，验证完成后可以在公众号草稿箱中手动删除。

默认 profile 根目录：

- Windows：`%LOCALAPPDATA%\XING\browser-profiles`
- macOS：`~/Library/Application Support/XING/browser-profiles`
- Linux：`$XDG_DATA_HOME/xing/browser-profiles` 或 `~/.local/share/xing/browser-profiles`

可用 `XING_BROWSER_PROFILES_DIR` 覆盖。

## 两个必须保持的 Playwright 语义

1. **断开不等于关闭 Chrome。**  
   对 `connectOverCDP()` 返回的 `Browser` 调用 `browser.close()`，只会断开 Playwright 连接，不会关闭外部 Chrome。Worker 正常退出前必须断开连接，否则 Node 进程会被连接句柄挂住。

2. **关闭整浏览器必须用 CDP。**  
   只有显式 `stop` 才通过一个 browser-level CDP Session 发送 `Browser.close`。普通任务结束只关闭自己通过 `targetId` 找回的标签页。

## 安全边界

- 不复用、不连接用户的日常 Chrome；
- Profile 只保存在本机，不读取或上传 Cookie、密码；
- 调试端口只绑定 `127.0.0.1`；
- Profile 名称经过严格校验，不能通过路径穿越离开 profile 根目录；
- 不包含 stealth、指纹伪造、验证码绕过或自动最终发布；
- `open` 只接受 `https://` 地址。

## P0 通过记录

在本机 Windows、Node.js 24.19.0、Chrome 158.0.8127.108 上，`npm run test:chrome` 的 18 个检查全部通过，包括：

- 新 Worker 启动独立 Chrome；
- 动态 CDP 端口可以被 Playwright 连接；
- 标题、正文和本地图片完成填写；
- 夹具页只保存本地草稿；
- Worker 退出后 Chrome 仍在运行；
- 新 Worker 进程重新连接同一 PID、同一标签页；
- 重复验证没有新增任务标签页；
- 清理只关闭任务标签页，Chrome 仍保持运行；
- 显式 `stop` 能终止受管 Chrome。

公众号真实账号草稿链路也已通过：

- 专用 `wechat-p0` Profile 保持登录；
- 通过首页“新的创作 → 文章”打开新编辑器；
- 新标签页必须 `bringToFront()` 后 ProseMirror 标题与正文编辑区才稳定可见；
- 标题实际上是 `#js_title_main` 下的 ProseMirror，原始 `#title` textarea 被 CSS 隐藏，不能直接填写；
- 本地 PNG 通过图片工具栏上传并插入正文，正文中保持 1 张图片；
- 只点击唯一的“保存为草稿”，首页近期草稿回读恰有 1 条同标题记录；
- 新 Worker 进程重连原标签页后，标题、正文和图片数量回读一致；
- 连续执行 `prepare` 不会新增第二条草稿。

测试草稿保留在公众号草稿箱中，标题为 `XING P0 草稿验证（可删除）`，没有执行任何最终发布。