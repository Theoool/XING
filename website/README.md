# XING 官方网站

XING 星的品牌站与产品叙事页。独立静态站，不依赖后端、桌面端构建链或第三方运行时资源。

## 本地预览

在仓库根目录执行：

```powershell
python -m http.server 4175 --directory website
```

打开 <http://localhost:4175>。也可以直接用浏览器打开 `website/index.html`，但建议通过本地 HTTP 服务预览字体与懒加载资源。

## 目录

- `index.html`：单页结构、文案与可访问语义。
- `styles.css`：Signal Print 令牌、版式、动效与响应式规则。
- `main.js`：移动菜单、滚动显现、产品四屏切换、FAQ 手风琴与资产条跑马灯。
- `assets/product/`：来自桌面端 v5 界面的 WebP 产品截图。
- `assets/fonts/`：本地托管的 Archivo、JetBrains Mono 与站内文案子集化的 Noto Sans SC；许可见同目录 `LICENSE-*`。
- `assets/favicon.svg`：站点图标。

## 设计与内容基线

- 视觉遵循根目录 `design.md` 的 v5 Signal Print：留白、墨黑、单一信号橙、零圆角、发丝线与硬偏移投影。
- 叙事节奏参考产品型官网的黑白大场、居中产品舞台、交替功能长幅、深浅章节切换与 FAQ 收束；素材与文案均为 XING 原创。
- 产品能力表述以 `docs/PRD.md` 与 `docs/architecture/as-built.md` 为准，不把计划项写成已上线能力。
- 目前 CTA 均指向站内锚点；桌面端公测或候补名单接口确定后，再替换首屏与收尾主 CTA，不要在页面里放无法兑现的下载链接。

## 维护提示

- 桌面端界面变更后，重新生成 `assets/product/*.webp`，保持原始比例为 1440×812。
- Noto Sans SC 是当前文案的本地子集；新增生僻字会回退到系统中文字体。若新增较多文案，建议重新做子集化。
- 页面不发起任何外部网络请求；新增资源请继续本地化。
