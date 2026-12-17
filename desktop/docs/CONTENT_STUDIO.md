# 内容分发工坊（贴图 / 文中配图 / 公众号导出）

这套实现替代了原先“换一个 `asset_type` 再排队生成文字变体”的链路，改成直接产出可发布、可复制、可下载的交付物。

## 1. 变体：平台优先的贴图卡组

入口：

- 资产库检查器 →「变体」→ 微信贴图 / 小红书贴图
- 资产库底部操作 →「贴图工坊」
- 工作流页顶部 →「贴图工坊」

每套分发包包含：

- 3:4 竖图卡组（1080×1440，最多 6 张）：封面、判断页、可选金句页、收尾页
- 平台发布文案：标题、正文、话题标签，带字数提示
- 4 套可沉淀到卡片的视觉主题：纸感编辑 / 夜读 / 珊瑚 / 松针
- 可逐页编辑眉题、标题、正文、页脚，支持增删判断页
- 复制发布文案、复制当前 PNG、下载当前 PNG、下载整套 ZIP
- 保存到资产库：以子资产形式挂到母文，资产库「变体」可继续打开；ZIP 内含 `images/`、`发布文案.txt`、`贴图脚本.md`、`manifest.json`

实现位置：

- 内容拆解与平台包：`src/lib/contentStudio.ts`
- Canvas 卡片渲染：`src/lib/cardRenderer.ts`
- 预览组件：`src/components/SocialCardCanvas.vue`
- 工坊弹窗：`src/components/SocialStudioModal.vue`
- 无依赖 ZIP：`src/lib/zip.ts`

本地草稿保存在 `localStorage`：

- 卡组：`xing.social.pack.v1.<assetId>.<platform>`
- 主题偏好：`xing.social.template.<platform>`

## 2. 文中配图：从正文提炼 16:9 信息图

入口：资产库底部「文中配图」，以及工作流页顶部「文中配图」。

不再依赖外部图库搜索和候选打分。每篇正文自动生成 2–4 张 1600×900 信息图：

- 速览卡：标题 + 概述 + 3 条关键判断
- 金句卡：关键判断 + 原文摘句
- 可统一切换视觉主题、编辑文本、调整插入段落、启用/隐藏、重新提炼
- 改动立即同步到工作流审稿预览，并写入 `localStorage`
- 支持复制当前 PNG、下载当前 PNG、下载全部 ZIP

实现位置：

- 配置与提炼：`src/lib/contentStudio.ts`（`buildDefaultArticleVisualConfig`）
- 面板：`src/components/IllustrationPanel.vue`
- 文章内渲染：`src/components/IllustratedBody.vue`
- 工作流入口：`src/views/WorkflowView.vue`

本地草稿键：`xing.article.visuals.v1.<workspaceId>.<contentId>.v<version>`；正文变化时通过指纹自动失效。

## 3. 公众号导出：图文一次复制

入口：

- 资产库底部操作 →「排版导出」
- 工作流页顶部 →「公众号导出」

行为：

- 统一使用前端渲染链路，不再保留第二个“服务端公众号”入口
- 主题切换、标题/摘要开关实时预览
- 将启用的文中信息图渲染为 16:9 PNG，并以 `data:image/png;base64` 内嵌到富文本 HTML
- 复制时写入 `text/html` + `text/plain`；桌面端优先走 Electron 原生 clipboard IPC，浏览器再走 Clipboard API 与隐藏 contenteditable 兜底
- 剪贴板失败时明确报错，不再把整段 HTML 源码当纯文本塞入剪贴板
- 提供「仅复制文字」「下载 HTML」；下载的 HTML 自带内联样式和嵌入图片，离线可看

实现位置：

- 弹窗：`src/components/WechatExportModal.vue`
- 内联与公众号兼容：`src/wechat/render.ts`
- 剪贴板：`src/lib/download.ts`、`electron/main.cjs`、`electron/preload.cjs`

## 验证

开发服务运行在 `http://localhost:5174` 时：

```bash
cd desktop
npm run build
npm run qa:studio
npm run qa:wechat
```

`qa:studio` 验证平台贴图、编辑、复制文案/PNG、ZIP 下载、保存回资产库；`qa:wechat` 验证主题切换、内嵌图片、内联样式与“仅复制文字”。
