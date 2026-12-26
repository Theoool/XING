# 桌面端一次性脚本归档

一次性 QA/截图/debug 脚本，未被 `package.json` 引用（也不被其它脚本或检查脚本调用；原在 `desktop/scripts/` 根下，2026-12-26 移入本目录）。

> 仍留在 `desktop/scripts/` 的：`package.json` 挂入口的 9 个（`shot.cjs`、`shot-wechat-modal.cjs`、`proxy-test.cjs`、`oauth-test.cjs`、`responsive-matrix.cjs`、`qa-studio.cjs`、`qa-wechat-copy.cjs`、`qa-wechat-compat.cjs`、`qa-illustrations.cjs`），以及 `extract-api-contracts.cjs`（被 `scripts/dev/check_frontend_api.py` 调用，`make frontend-api-check` 依赖）。