/**
 * 公众号排版主题。
 *
 * 主题 CSS 来自开源项目「文颜」@wenyan-md/core 3.0.13（Apache-2.0），
 * 以及其收录的 Typora 主题作者。桌面端只做本地渲染与内联，不再依赖后端
 * 生成 HTML。授权与出处见同目录 THIRD_PARTY_NOTICES.md。
 */
import defaultCss from './themes/default.css?raw'
import lapisCss from './themes/lapis.css?raw'
import maizeCss from './themes/maize.css?raw'
import orangeheartCss from './themes/orangeheart.css?raw'
import phycatCss from './themes/phycat.css?raw'
import pieCss from './themes/pie.css?raw'
import purpleCss from './themes/purple.css?raw'
import rainbowCss from './themes/rainbow.css?raw'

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
}

export const WECHAT_THEMES: WechatTemplate[] = [
  {
    id: 'default',
    name: '默认',
    tagline: '黑白留白 · 长文阅读',
    description: '文颜默认版式：克制的标题层级与引用块，适合长文和深度阅读。',
    tags: ['长文', '通用'],
    accent: '#111827',
    paper: '#ffffff',
    author: '文颜 Wenyan',
    css: defaultCss,
  },
  {
    id: 'orangeheart',
    name: '橙心',
    tagline: '暖橙标题 · 最常见爆款',
    description: 'Orange Heart 主题：橙红标题块与暖色引用，公众号里最常见的一类版式。',
    tags: ['爆款', '品牌稿'],
    accent: '#ef7060',
    paper: '#fff9f9',
    author: 'evgo2017',
    css: orangeheartCss,
  },
  {
    id: 'pie',
    name: '派',
    tagline: '红黑锐利 · 科技评论',
    description: 'Pie 主题：红色章节线与锐利标题，适合科技、产品和商业评论。',
    tags: ['科技', '评论'],
    accent: '#da282a',
    paper: '#ffffff',
    author: 'kevinzhao2233',
    css: pieCss,
  },
  {
    id: 'lapis',
    name: '青蓝',
    tagline: '冷蓝克制 · 理性专业',
    description: 'Lapis 主题：冷蓝点缀与清晰层级，适合行业分析与专业内容。',
    tags: ['行业分析', '职场'],
    accent: '#4870ac',
    paper: '#ffffff',
    author: 'YiNN',
    css: lapisCss,
  },
  {
    id: 'maize',
    name: '麦穗',
    tagline: '琥珀暖调 · 生活叙事',
    description: 'Maize 主题：琥珀色标题与柔和底色，适合生活方式与品牌故事。',
    tags: ['生活方式', '故事'],
    accent: '#e49123',
    paper: '#fffdf8',
    author: 'BEATREE',
    css: maizeCss,
  },
  {
    id: 'purple',
    name: '紫罗兰',
    tagline: '紫色点缀 · 知识卡片',
    description: 'Purple 主题：紫色强调与轻卡片感，适合干货清单和教程。',
    tags: ['干货', '教程'],
    accent: '#745fb5',
    paper: '#ffffff',
    author: 'hliu202',
    css: purpleCss,
  },
  {
    id: 'phycat',
    name: '物理猫 · 薄荷',
    tagline: '薄荷绿 · 层级清晰',
    description: '物理猫薄荷主题：薄荷绿标题与图标装饰，层次清楚、辨识度高。',
    tags: ['知识', '清单'],
    accent: '#3db8bf',
    paper: '#ffffff',
    author: 'sumruler',
    css: phycatCss,
  },
  {
    id: 'rainbow',
    name: '彩虹',
    tagline: '粉色分割 · 轻快活泼',
    description: 'Rainbow 主题：粉色标题底与轻快分隔，适合轻松、口语化的稿子。',
    tags: ['口语化', '轻内容'],
    accent: '#e88f8f',
    paper: '#fffafa',
    author: 'thezbm',
    css: rainbowCss,
  },
]

export function getWechatTheme(id: string): WechatTemplate {
  return WECHAT_THEMES.find((theme) => theme.id === id) ?? WECHAT_THEMES[0]
}
