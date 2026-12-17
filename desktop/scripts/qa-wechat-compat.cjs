/* 公众号排版兼容性回归：直接验证渲染内核，不依赖弹窗 DOM。
 * 运行前需启动桌面端 dev server（默认 http://localhost:5174）。
 */
const { chromium } = require('playwright-core')
const os = require('node:os')
const path = require('node:path')

const exe =
  process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ||
  path.join(
    process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
    'ms-playwright',
    'chromium-1248',
    'chrome-win64',
    'chrome.exe',
  )

const body = [
  '# 测试文章标题',
  '',
  '## 第一节 核心判断',
  '',
  '第一段包含 **加粗**、*强调*、[外部链接](https://example.com/a?x=1&y=2) 与 [公众号文章](https://mp.weixin.qq.com/s/abc) 以及 `inline code`。',
  '',
  '> 引用内容第一行',
  '>',
  '> 引用内容第二行',
  '',
  '### 小节标题',
  '',
  '- 列表项一',
  '  - 嵌套项 A',
  '  - 嵌套项 B',
  '- 列表项二',
  '',
  '1. 有序一',
  '2. 有序二',
  '',
  '- [x] 已完成任务',
  '- [ ] 未完成任务',
  '',
  '| 指标 | 数值 | 说明 |',
  '| --- | ---: | --- |',
  '| 转化率 | 12.5% | 一个很长很长的说明文字，用来测试窄屏下表格是否会溢出容器 |',
  '| 复盘 | 8 | 另一列 |',
  '',
  '---',
  '',
  '![封面](https://example.com/a.jpg)',
  '',
  '```js',
  "const hello = 'world';",
  'function test() {',
  '  return hello;',
  '}',
  '```',
  '',
  '<script>alert(1)</script>',
  '<div style="display:flex">raw</div>',
].join('\n')

async function main() {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 900 } })
    await page.goto(process.env.WECHAT_QA_URL || 'http://localhost:5174/', { waitUntil: 'networkidle' })
    const result = await page.evaluate(async (markdown) => {
      const { buildArticleHtml, inlineWechatHtml } = await import('/src/wechat/render.ts')
      const { WECHAT_THEMES } = await import('/src/wechat/themes.ts')
      const failures = []
      const signatures = new Set()
      let checked = 0

      for (const theme of WECHAT_THEMES) {
        const base = buildArticleHtml({
          title: '测试文章标题',
          summary: '这是一段摘要',
          body: markdown,
          themeId: theme.id,
          withTitle: true,
        })
        const injected = base.replace(
          '<p style="',
          '<figure data-xing-visual="v1" style="margin:26px 0;text-align:center;break-inside:avoid;"><img src="data:image/png;base64,iVBORw0KGgo=" alt="卡片" style="display:block;width:100%;height:auto;"><figcaption style="color:#888;font-size:12px;">图注</figcaption></figure><p style="',
        )
        const once = inlineWechatHtml(injected, '')
        const twice = inlineWechatHtml(once, '')
        const doc = new DOMParser().parseFromString(once, 'text/html')
        const root = doc.body.firstElementChild
        const badStyles = []
        for (const el of doc.querySelectorAll('[style]')) {
          for (const prop of ['display', 'position', 'gap', 'animation', 'transition', 'filter', 'transform', 'box-shadow']) {
            const value = el.style.getPropertyValue(prop)
            if (!value) continue
            if (prop === 'display') {
              if (/flex|grid/.test(value)) badStyles.push(`${prop}:${value}`)
            } else {
              badStyles.push(`${prop}:${value}`)
            }
          }
          const style = el.getAttribute('style') || ''
          if (/var\(|calc\(|fit-content|max-content|min-content|gradient\(/.test(style)) badStyles.push(style)
        }

        const checks = {
          stable: once === twice,
          noForbiddenTags: !/<(?:ul|ol|li|blockquote|style|script|iframe|pre)\b/i.test(once),
          noUnsafeStyles: badStyles.length === 0,
          noMetaAttrs: !/\s(?:class|id|data-[a-z-]+)=/i.test(once),
          titleOnce: (once.match(/测试文章标题/g) || []).length === 1,
          footnote: /参考链接/.test(once) && /example\.com\/a\?x=1&amp;y=2/.test(once),
          internalLink: Boolean(root?.querySelector('a[href="https://mp.weixin.qq.com/s/abc"]')),
          lists: /•/.test(once) && /◦/.test(once) && /1\./.test(once) && /☑/.test(once) && /☐/.test(once),
          table: Boolean(root?.querySelector('table')) && /width:\s*100%;/.test(root.querySelector('table').getAttribute('style') || ''),
          code: /&nbsp;&nbsp;return/.test(once) && /<br>/.test(once),
          media: Boolean(root?.querySelector('img[src="https://example.com/a.jpg"]')),
          visual: Boolean(root?.querySelector('img[alt="卡片"]')) && Boolean(root?.querySelector('figcaption')),
          textColor: Boolean(root?.querySelector('p')?.style.color),
          lineHeight: Boolean(root?.querySelector('p')?.style.lineHeight.endsWith('px')),
        }
        for (const [name, ok] of Object.entries(checks)) {
          if (!ok) failures.push(`${theme.id}: ${name}`)
        }
        signatures.add(root?.querySelector('h2')?.getAttribute('style') || '')
        checked += 1
      }
      if (signatures.size < 4) failures.push('themes look identical')
      return { checked, failures }
    }, body)

    console.log(result)
    if (result.failures.length) throw new Error(`公众号排版兼容性检查失败：${result.failures.join(', ')}`)
    console.log(`公众号排版兼容性检查通过（${result.checked} 套主题）`)
  } finally {
    await browser.close()
  }
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
