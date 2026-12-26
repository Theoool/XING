# desktop/AGENTS.md

继承根目录 [AGENTS.md](../AGENTS.md) 的全部规则；本文件只列桌面端差异项。技术栈：Electron + Vue 3 + Vite + Naive UI + Pinia + vue-router + TanStack Query。

## 命令（在本目录执行）

- 开发：`npm run dev`（Vite :5174，`/api` 代理到 :8000）、`npm run dev:desktop`（先构建 browser-worker 再起 Electron）
- 门禁：`npm run check`（`lint` + `test:unit` + `typecheck`）、`npm run build`
- 单测：`npm run test:unit`（Vitest + jsdom + @vue/test-utils），测试与组件同目录：`Foo.test.ts`

## 约定

- 视觉/交互以根目录 `design.md`（v5 Signal Print）为唯一基线，原型 `docs/design-preview.html` 为视觉参考（冲突时以 `design.md` 为准）；`docs/archive/DESIGN_SYSTEM.md` 是已废止的 v2 存档。改样式走 `src/styles/signal.css` / `tokens.css` 的令牌与既有类名，不写行内魔法值。
- 现有目录：`src/views` 页面、`src/components` 组件（`article/`、`publication/`、`viral/` 子目录）、`src/composables`、`src/stores`、`src/api`、`src/lib`、`src/router.ts`、`src/styles`。
- 调用后端前先看 `docs/API.md` 与 `src/api` 现有封装，不绕过封装直接 fetch；改调用后跑 `make frontend-api-check`（仓库根目录）。
- 演示模式（后端不可达或点「用演示数据看看」）下写操作不落库；修 bug 不要用演示数据掩盖后端问题。
- `scripts/*.cjs` 多为一次性 QA/截图脚本，依赖正在运行的服务（未挂 `package.json` 入口的已移入 `scripts/archive/`）；截图产物写入 `.shots/`（已 gitignore），不要提交。
- 过期文档已移入 `docs/archive/`（见其 `README.md`）；新文档写到本目录 `docs/`，不要写进归档。
