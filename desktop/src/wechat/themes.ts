/**
 * 公众号排版主题。
 *
 * 不再直接把 Typora/文颜的整份 CSS 套在 marked 输出上：那类 CSS 依赖
 * ::before/::after、CSS 变量、flex、fit-content 等浏览器能力，公众号编辑器
 * 粘贴时会按自己的白名单清洗，导致预览和最终文章不一致。
 *
 * 现在主题只声明安全的视觉 token，由 render.ts 生成全内联、无伪元素、
 * 无 CSS 变量的 HTML。`css` 字段保留给旧调用方做预览/兼容，但不再承载
 * 关键排版逻辑。
 *
 * 视觉方向参考 @wenyan-md/core（Apache-2.0）内置主题及 Typora 主题作者；
 * 公众号复制兼容策略参考 WeMD（MIT）与 doocs/md。详见同目录
 * THIRD_PARTY_NOTICES.md。
 */

export type WechatH1Style = 'center' | 'left'
export type WechatH2Style = 'center-rule' | 'accent-block' | 'bar' | 'soft-block' | 'numbered'
export type WechatH3Style = 'bar' | 'bullet' | 'underlined' | 'plain'
export type WechatQuoteStyle = 'left-bar' | 'soft-card' | 'minimal'

export interface WechatThemeTokens {
  bodyFont: string
  headingFont: string
  monoFont: string
  bodySize: number
  lineHeight: number
  letterSpacing: string
  textColor: string
  headingColor: string
  mutedColor: string
  accent: string
  accentOn: string
  accentSoft: string
  quoteBg: string
  quoteBorder: string
  quoteColor: string
  inlineCodeBg: string
  inlineCodeColor: string
  codeBg: string
  codeBorder: string
  codeColor: string
  tableHeaderBg: string
  tableBorder: string
  tableZebra: string
  divider: string
  h1Style: WechatH1Style
  h2Style: WechatH2Style
  h3Style: WechatH3Style
  quoteStyle: WechatQuoteStyle
  imageRadius: number
}

export interface WechatTemplate {
  id: string
  name: string
  tagline: string
  description: string
  tags: string[]
  accent: string
  paper: string
  author: string
  css: string
  tokens: WechatThemeTokens
}

const SANS = "-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei','Noto Sans SC',sans-serif"
const SERIF = "'Songti SC','STSong','Noto Serif SC',SimSun,serif"
const MONO = "Menlo,Consolas,'Courier New',monospace"

interface ThemeSeed extends Omit<WechatTemplate, 'css' | 'tokens'> {
  tokens: Omit<WechatThemeTokens, 'bodyFont' | 'headingFont' | 'monoFont' | 'accent' | 'accentOn'>
  headingFont?: 'sans' | 'serif'
}

function compileTheme(seed: ThemeSeed): WechatTemplate {
  const tokens: WechatThemeTokens = {
    bodyFont: SANS,
    headingFont: seed.headingFont === 'serif' ? SERIF : SANS,
    monoFont: MONO,
    accent: seed.accent,
    accentOn: '#ffffff',
    ...seed.tokens,
  }
  // 仅为外部调试保留一份不含变量的静态 CSS；真正复制走 render.ts 的内联样式。
  const css = `/* XING 微信安全主题：${seed.name}（样式由 render.ts 内联生成） */\n#wenyan{font-family:${tokens.bodyFont};font-size:${tokens.bodySize}px;line-height:${tokens.lineHeight};color:${tokens.textColor};}`
  return { ...seed, tokens, css }
}

const THEMES: ThemeSeed[] = [
  {
    id: 'default',
    name: '默认',
    tagline: '黑白留白 · 长文阅读',
    description: '克制的标题层级与大留白，适合长文、观点稿和需要安静阅读节奏的内容。',
    tags: ['长文', '通用'],
    accent: '#1f2937',
    paper: '#ffffff',
    author: 'XING · 参考文颜默认主题',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.86,
      letterSpacing: '0.3px',
      textColor: '#2f3338',
      headingColor: '#111827',
      mutedColor: '#6b7280',
      accentSoft: '#f3f4f6',
      quoteBg: '#f7f7f5',
      quoteBorder: '#9ca3af',
      quoteColor: '#4b5563',
      inlineCodeBg: '#f3f4f6',
      inlineCodeColor: '#b42318',
      codeBg: '#f7f7f5',
      codeBorder: '#e5e7eb',
      codeColor: '#1f2937',
      tableHeaderBg: '#f3f4f6',
      tableBorder: '#d1d5db',
      tableZebra: '#fafafa',
      divider: '#e5e7eb',
      h1Style: 'center',
      h2Style: 'center-rule',
      h3Style: 'plain',
      quoteStyle: 'left-bar',
      imageRadius: 4,
    },
  },
  {
    id: 'orangeheart',
    name: '橙心',
    tagline: '暖橙标题块 · 高辨识度',
    description: '暖橙标题块与暖色引用，情绪和品牌稿都容易一眼识别；装饰全部用实体色块实现。',
    tags: ['爆款', '品牌稿'],
    accent: '#ef7060',
    paper: '#fff9f9',
    author: 'XING · 参考 Orange Heart',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.82,
      letterSpacing: '0.2px',
      textColor: '#3f3f3f',
      headingColor: '#2d2d2d',
      mutedColor: '#7a6f6c',
      accentSoft: '#fff0ed',
      quoteBg: '#fff9f9',
      quoteBorder: '#ef7060',
      quoteColor: '#6a737d',
      inlineCodeBg: '#f6efed',
      inlineCodeColor: '#d84f40',
      codeBg: '#faf7f6',
      codeBorder: '#f0dfdb',
      codeColor: '#333333',
      tableHeaderBg: '#fff1ee',
      tableBorder: '#ef9b90',
      tableZebra: '#fffafa',
      divider: '#f1d9d4',
      h1Style: 'left',
      h2Style: 'accent-block',
      h3Style: 'plain',
      quoteStyle: 'soft-card',
      imageRadius: 5,
    },
  },
  {
    id: 'pie',
    name: '派',
    tagline: '红黑锐利 · 评论感',
    description: '红色章节线与利落标题，适合科技、产品、商业评论；用左侧竖线和实体圆点替代伪元素。',
    tags: ['科技', '评论'],
    accent: '#d7262a',
    paper: '#ffffff',
    author: 'XING · 参考 Pie',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.84,
      letterSpacing: '0.2px',
      textColor: '#2b2b2b',
      headingColor: '#202020',
      mutedColor: '#858585',
      accentSoft: '#fff1ef',
      quoteBg: '#fffafa',
      quoteBorder: '#d7262a',
      quoteColor: '#626262',
      inlineCodeBg: '#fff1ef',
      inlineCodeColor: '#d7262a',
      codeBg: '#f7f7f7',
      codeBorder: '#e7e7e7',
      codeColor: '#242424',
      tableHeaderBg: '#fff1ef',
      tableBorder: '#e8aaa8',
      tableZebra: '#fffdfd',
      divider: '#efd1d0',
      h1Style: 'center',
      h2Style: 'bar',
      h3Style: 'bullet',
      quoteStyle: 'left-bar',
      imageRadius: 4,
    },
  },
  {
    id: 'lapis',
    name: '青蓝',
    tagline: '冷蓝克制 · 理性专业',
    description: '冷蓝点缀与清晰层级，适合行业分析、职场方法和需要可信感的专业内容。',
    tags: ['行业分析', '职场'],
    accent: '#3f66a1',
    paper: '#ffffff',
    author: 'XING · 参考 Lapis',
    headingFont: 'serif',
    tokens: {
      bodySize: 16,
      lineHeight: 1.86,
      letterSpacing: '0.25px',
      textColor: '#303a49',
      headingColor: '#1d2a3d',
      mutedColor: '#6f7d90',
      accentSoft: '#edf3fa',
      quoteBg: '#f5f8fc',
      quoteBorder: '#4b73ad',
      quoteColor: '#4f5e72',
      inlineCodeBg: '#edf3fa',
      inlineCodeColor: '#325b98',
      codeBg: '#f5f7fa',
      codeBorder: '#d8e2f0',
      codeColor: '#273445',
      tableHeaderBg: '#eaf2fb',
      tableBorder: '#a6bcd9',
      tableZebra: '#f8fafc',
      divider: '#d9e4f1',
      h1Style: 'left',
      h2Style: 'soft-block',
      h3Style: 'bar',
      quoteStyle: 'left-bar',
      imageRadius: 5,
    },
  },
  {
    id: 'maize',
    name: '麦穗',
    tagline: '琥珀暖调 · 生活叙事',
    description: '琥珀标题与柔和暖底，适合生活方式、人物故事和节奏偏慢的长文。',
    tags: ['生活方式', '故事'],
    accent: '#d98517',
    paper: '#fffdf8',
    author: 'XING · 参考 Maize',
    headingFont: 'serif',
    tokens: {
      bodySize: 16,
      lineHeight: 1.88,
      letterSpacing: '0.3px',
      textColor: '#3b3329',
      headingColor: '#2d251c',
      mutedColor: '#897a68',
      accentSoft: '#fcf2e1',
      quoteBg: '#fffbf4',
      quoteBorder: '#d98517',
      quoteColor: '#615648',
      inlineCodeBg: '#fbf2e4',
      inlineCodeColor: '#a8620b',
      codeBg: '#fbf7ef',
      codeBorder: '#e9dcc8',
      codeColor: '#3b3329',
      tableHeaderBg: '#fcf1df',
      tableBorder: '#d8b57f',
      tableZebra: '#fffdf9',
      divider: '#ebdfcd',
      h1Style: 'left',
      h2Style: 'bar',
      h3Style: 'bullet',
      quoteStyle: 'soft-card',
      imageRadius: 5,
    },
  },
  {
    id: 'purple',
    name: '紫罗兰',
    tagline: '紫色编号 · 知识卡片',
    description: '紫色章节编号与浅紫卡片，适合干货清单、教程和方法论文章。',
    tags: ['干货', '教程'],
    accent: '#6d57ad',
    paper: '#ffffff',
    author: 'XING · 参考 Purple',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.85,
      letterSpacing: '0.25px',
      textColor: '#393346',
      headingColor: '#2b2438',
      mutedColor: '#786f88',
      accentSoft: '#f3effb',
      quoteBg: '#f9f6fe',
      quoteBorder: '#745fb5',
      quoteColor: '#554c67',
      inlineCodeBg: '#f1ecfa',
      inlineCodeColor: '#5d499c',
      codeBg: '#f8f6fb',
      codeBorder: '#e3dcf0',
      codeColor: '#342d42',
      tableHeaderBg: '#f1ecfa',
      tableBorder: '#b7a9d8',
      tableZebra: '#fcfbfe',
      divider: '#e8e1f4',
      h1Style: 'left',
      h2Style: 'numbered',
      h3Style: 'bar',
      quoteStyle: 'left-bar',
      imageRadius: 6,
    },
  },
  {
    id: 'phycat',
    name: '物理猫 · 薄荷',
    tagline: '薄荷绿 · 层级清晰',
    description: '薄荷绿标题块与清晰层级，适合知识拆解、工具清单和结构化的实操文章。',
    tags: ['知识', '清单'],
    accent: '#229da5',
    paper: '#ffffff',
    author: 'XING · 参考 Phycat',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.84,
      letterSpacing: '0.25px',
      textColor: '#293639',
      headingColor: '#173a3e',
      mutedColor: '#63787c',
      accentSoft: '#e7f7f7',
      quoteBg: '#f2fbfb',
      quoteBorder: '#229da5',
      quoteColor: '#3d5a5d',
      inlineCodeBg: '#e7f7f7',
      inlineCodeColor: '#0a7b83',
      codeBg: '#f3fafb',
      codeBorder: '#c4e6e8',
      codeColor: '#1f3a3e',
      tableHeaderBg: '#e7f7f7',
      tableBorder: '#9bd4d8',
      tableZebra: '#f8fdfd',
      divider: '#d3edef',
      h1Style: 'center',
      h2Style: 'soft-block',
      h3Style: 'bar',
      quoteStyle: 'soft-card',
      imageRadius: 6,
    },
  },
  {
    id: 'rainbow',
    name: '彩虹',
    tagline: '粉橙柔调 · 轻快口语',
    description: '柔粉标题底与轻快配色，适合口语化表达、轻内容和个人随笔。',
    tags: ['口语化', '轻内容'],
    accent: '#cc6666',
    paper: '#fffafa',
    author: 'XING · 参考 Rainbow',
    headingFont: 'sans',
    tokens: {
      bodySize: 16,
      lineHeight: 1.84,
      letterSpacing: '0.3px',
      textColor: '#463c3c',
      headingColor: '#2f2727',
      mutedColor: '#8c7777',
      accentSoft: '#fff0f0',
      quoteBg: '#fffafa',
      quoteBorder: '#8fbcff',
      quoteColor: '#6b5c5c',
      inlineCodeBg: '#fff0f0',
      inlineCodeColor: '#be5757',
      codeBg: '#fcf7f7',
      codeBorder: '#f0dddd',
      codeColor: '#443636',
      tableHeaderBg: '#fff1e3',
      tableBorder: '#ecd3b3',
      tableZebra: '#fffafa',
      divider: '#f2dddd',
      h1Style: 'left',
      h2Style: 'soft-block',
      h3Style: 'underlined',
      quoteStyle: 'soft-card',
      imageRadius: 5,
    },
  },
]

export const WECHAT_THEMES: WechatTemplate[] = THEMES.map(compileTheme)

export function getWechatTheme(id: string): WechatTemplate {
  return WECHAT_THEMES.find((theme) => theme.id === id) ?? WECHAT_THEMES[0]
}
