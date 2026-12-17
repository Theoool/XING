# 公众号排版适配调研与落地方案

日期：2026-12-16

## 1. 结论

公众号排版不应让模型直接输出最终 HTML/CSS。更稳的方案是：

`受限的语义化 Markdown / JSON 内容 → 确定性排版渲染器 → 复制前兼容归一化 → 公众号原生剪贴板 →（可选）官方草稿箱 API`

分层原因：

- 模型擅长写内容，不擅长稳定遵守公众号清洗规则；直接输出 HTML 会把「内容正确」和「平台兼容」耦合成一次不可测试的生成。
- 主题切换、局部编辑、图片上传、脚注转换都应该独立于模型。
- 公众号兼容性会随编辑器与暗黑模式变化，必须能用固定样例做回归验证。

## 2. 开源方案对比

星标数为 2026-12-16 的近似值，许可证以仓库为准。

| 项目 | 许可证 | 活跃度 / 规模 | 最值得复用的部分 | 建议 |
| --- | --- | --- | --- | --- |
| [doocs/md](https://github.com/doocs/md) | WTFPL | ~13.6k stars，2026-12 仍活跃 | 完整公众号 Markdown 编辑器、主题、MCP/CLI、渲染与复制流程 | 最成熟的全产品参考；如果要独立编辑器可考虑 fork，但体量大，不建议把整套 UI 塞进现有产品 |
| [WeMD](https://github.com/tenngoxars/WeMD) | MIT | ~1.0k stars，2026-12 高频更新 | 复制兼容层、CSS 变量展开、伪元素物化、表格/公式处理、暗黑模式预览、可视化主题 | 许可证最友好，适合借鉴或直接 vendor 兼容代码；`@wemd/core` 未发 npm，需要源码集成 |
| [Wenyan Core](https://github.com/caol64/wenyan-core) / [文颜 MCP](https://github.com/caol64/wenyan-mcp) | Apache-2.0 | core 3.0.13 已发 npm（2026-11）；MCP ~1.4k stars，2026-12 活跃 | 浏览器可用的 Markdown 排版核心；MCP 中有公众号草稿箱与图片上传的可运行实现 | 适合作为渲染/发布参考；单独用 core 仍要补复制归一化 |
| [tiptap-appmsg-editor](https://github.com/KID-1912/tiptap-appmsg-editor) | 仓库无 LICENSE 文件，package.json 标 ISC | ~105 stars，2025-01 后基本停更 | Tiptap 公众号富文本 schema、工具栏、样式库开发规范 | 只作编辑器功能参考，不直接复用代码；需要所见即所得时基于 Tiptap 自建受限 schema |
| [jitOffice/wx-editor](https://github.com/jitOffice/wx-editor) | GPL-3.0 | 6 stars，2026-07 更新 | Vue 3 + WangEditor 的公众号编辑器示例 | 体量小且是 copyleft，只适合参考交互 |
| [mdnice/markdown-nice](https://github.com/mdnice/markdown-nice) | GPL-3.0 | ~4.7k stars，2023 后停更 | 早期公众号 Markdown 编辑器与主题 | 不建议嵌入新项目 |
| [lyricat/wechat-format](https://github.com/lyricat/wechat-format) | 未声明许可证 | 已停止维护 | 早期 Markdown → 微信 HTML 思路 | 不建议采用 |

## 3. 为什么不让模型直接输出排版 HTML

1. **不可回归测试**：同一提示词每次生成的标签、内联样式和结构都可能变化，无法保证粘贴结果。
2. **公众号会二次清洗**：模型写出的 `display:flex`、`position:absolute`、CSS 变量、`::before`、`<style>`、class 选择器很容易被剥离，预览与最终效果不一致。
3. **无法稳定编辑**：主题切换和局部改稿需要语义结构；混入 HTML 后，编辑器很难知道一段文字是标题、引用还是装饰块。
4. **安全风险**：原始 HTML/CSS 需要额外 sanitize，模型输出 `<script>`、外链、iframe 的成本远高于限制为 Markdown。
5. **体积与字符上限**：全内联样式已经比纯文本大，再叠加模型自造布局、base64 图片，很容易触碰公众号内容限制。

更合适的模型输出契约：

- 只输出语义化 Markdown：`##` / `###`、段落、粗体、斜体、引用、列表、不超过 3 列的表格、代码围栏、独立成行的图片和分隔线。
- 禁止原始 HTML、`style=`、`class=`、CSS、脚本、SVG、iframe。
- 链接统一写成 `[文字](url)`，由渲染器把非公众号链接转成文末参考。
- 表格最多 3 列；超过 3 列的对照内容改用列表或拆分表格。

## 4. 公众号适配中最容易踩的坑

- **样式必须内联**：不依赖 `<style>`、class、CSS 变量；复制前要展开变量。
- **伪元素不可依赖**：`::before` / `::after` 必须物化成真实节点。
- **flex/grid/定位不可作为骨架**：用 block、inline-block、表格、边框、背景色完成布局。
- **原生列表标记会被重置**：把 `ul`/`ol`/`li` 展开为带显式项目符号的 `section` 行。
- **原生引用块会叠加宿主样式**：复制前把 `blockquote` 转成带内联样式的 `section`。
- **表格在手机上会溢出**：`width:100%; max-width:100%; table-layout:fixed; word-break:break-word`；列数超过 3 时优先改结构。
- **外部链接正文不可点击**：保留 `mp.weixin.qq.com` 链接，其余转成上标序号 + 文末参考链接。
- **代码空白会被吞**：按行转 `<br>`、空格转 `&nbsp;`，不依赖 `<pre>` 的 whitespace。
- **字体、背景和颜色继承不稳定**：复制归一化时把直接文本的 `color`、块背景下沉为显式内联样式，并把无单位 `line-height` 转成像素。
- **图片不是复制就万事大吉**：正文图片应上传到公众号素材并替换为 `mmbiz.qpic.cn` 地址；base64 信息图只适合短稿/兜底。实测两张大信息图会让剪贴板 HTML 从几 KB 涨到约 466 KB。
- **暗黑模式是另一套渲染**：不要把亮色预览当作最终效果，需要单独预览与校验。

## 5. 推荐架构

```text
选题/写作模型
  ↓ 只输出受限 Markdown 或 JSON blocks
规范化内容（标题/摘要/正文/图片/来源）
  ↓
确定性渲染器（主题 token → 全内联、无伪元素、无 CSS 变量的 HTML）
  ↓
复制兼容归一化（标签/属性/样式白名单，列表、引用、表格、文本颜色、行高）
  ↓
桌面端原生剪贴板（Electron clipboard.write） ──→ 用户粘贴到公众号后台
  ↓（可选、最稳的图片方案）
公众号草稿箱 API：上传正文图 → 替换为 mmbiz URL → draft/add 创建草稿
```

### 如果需要所见即所得编辑

不要直接开放任意 HTML/CSS 编辑，而是在同一套语义 block 上做受限编辑器：

- 基于 Tiptap / ProseMirror 定义 block schema：paragraph、heading、blockquote、list、table、image、code、divider、callout。
- 工具栏只改语义与主题 token（字号、行高、强调色、版式预设），不直接存 style 字符串。
- 导出时走同一个渲染器和归一化器，保证编辑器、预览、剪贴板、草稿箱四处一致。
- 如果目标是快速获得完整 Markdown 编辑器，优先评估直接嵌入/移植 WeMD（MIT）或 fork doocs/md（WTFPL），而不是从零重做主题和图片管线。

## 6. 本次在 XING 落地的内容

- `desktop/src/wechat/themes.ts`：主题从「整份 Typora CSS」改为安全视觉 token，共 8 套；不再依赖 flex、伪元素、CSS 变量、`fit-content` 和 data-URI 背景图。
- `desktop/src/wechat/render.ts`：
  - 使用 `marked.lexer` 的 AST 做确定性渲染，禁止原始 HTML 进入最终结构；
  - 列表符号/任务列表物化，引用转 `section`，表格固定宽度与安全换行，代码块用 `<br>` + `&nbsp;`；
  - 外部链接默认转文末参考链接；公众号文章链接保留可点击；
  - `inlineWechatHtml` 做样式/属性白名单归一化，移除 `id/class/data-*/position/flex/grid/var()/伪元素` 等风险，并保留文中信息图等安全图片节点；
  - 输出幂等，可重复归一化而不改变结构。
- `src/xing/prompts/blocks.py`：明确模型只能输出语义化 Markdown，禁止原始 HTML/CSS 和 Emoji 假排版，表格限定 3 列内。
- `desktop/scripts/qa-wechat-compat.cjs` + `npm run qa:wechat:compat`：覆盖 8 套主题、链接、脚注、列表、表格、代码、图片、注入信息图、样式白名单和幂等性。
- `desktop/src/wechat/THIRD_PARTY_NOTICES.md`：补齐开源出处与许可证说明。
- 工作区现有的 Electron `clipboard.write` IPC 与手机宽度预览弹窗可以直接复用这套渲染结果。

## 7. 下一步优先级

1. **P0 真实公众号后台回归**：准备标题/摘要/段落/引用/多级列表/3 列表格/长代码/外链/正文图/信息图/深色模式样例；在桌面与手机微信里逐项保存草稿后检查。剪贴板测试只能证明「复制了什么」，不能证明公众号最终保留了什么。
2. **P0 草稿箱 API + 图片上传**：用 `draft/add` 创建草稿；正文图片先上传素材，HTML 中替换为公众号素材 URL 后再提交。可参考文颜 MCP 的 Apache-2.0 实现，注意公众号后台 IP 白名单。
3. **P1 暗黑模式预览**：参考 WeMD 的 MIT 暗黑模式算法；Markdown 预览和复制结果保持一致。
4. **P1 可选 Tiptap 编辑器**：放在同一套 block schema 上，只开放版式预设，不让用户输入任意 HTML。
5. **P2 收口后端旧渲染器**：`src/xing/services/wechat_templates.py` 与桌面端渲染逻辑重复，后续应统一输出或明确标记为兼容导出 API，避免两套结果继续漂移。

## 8. 验收标准

- 任何主题的复制结果都不包含 `<style>`、class、id、data-*、CSS 变量、伪元素、flex/grid、position、fit-content。
- 列表项目符号、引用块、表格、代码缩进、外链脚注在预览与剪贴板 HTML 中一一对应。
- 同一篇内容切换 8 套主题，结构不变、只改变 token 样式。
- 至少 1 篇长文 + 1 篇富结构文章通过真实公众号保存草稿检查。
- 图片发布链路改为公众号素材 URL 后，剪贴板 HTML 体积稳定在可控范围。
