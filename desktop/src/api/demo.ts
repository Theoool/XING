/** 演示数据。
 *
 * 桌面端要能被单独打开评审：后端没起、或者账号是新的，界面不能只剩空态。
 * 所有数据经 `api/index.ts` 的同一组函数返回，形状与真实响应一致，
 * 所以接上后端时不需要改任何组件 —— 这是「可演示」与「可上线」的折中。
 */
import type {
  Asset,
  Brief,
  Draft,
  HotTopic,
  Idea,
  OpinionPoint,
  Profile,
  Session,
  Task,
} from './types'

const now = new Date('2026-12-05T10:24:00+08:00')
const iso = (daysAgo: number, hour = 9) => {
  const d = new Date(now)
  d.setDate(d.getDate() - daysAgo)
  d.setHours(hour, 12, 0, 0)
  return d.toISOString()
}

export const demoWorkspaces = [
  { id: 'ws-1', name: '晚风与算法', status: 'ACTIVE', role: 'OWNER' as const },
  { id: 'ws-2', name: '深水区工作室', status: 'ACTIVE', role: 'EDITOR' as const },
]

export const demoUser = {
  id: 'u-1',
  email: 'linshen@example.com',
  display_name: '林深',
}

const bodyOf = (title: string, paragraphs: string[]) =>
  `# ${title}\n\n${paragraphs.join('\n\n')}`

export const demoAssets: Asset[] = [
  {
    id: 'a-1',
    title: '为什么你的 AI 功能没人用：三个被忽略的采用成本',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '把「AI 功能采用率低」拆成学习成本、信任成本、切换成本三层，并给出可测的降低方式。',
    source_type: 'UPLOAD',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: 'c-1',
    current_version_number: 3,
    created_at: iso(96),
    updated_at: iso(88),
    ready_at: iso(88),
    tags: ['AI 产品', '采用率', '方法'],
    current_version: {
      id: 'v-1',
      version_number: 3,
      body: bodyOf('为什么你的 AI 功能没人用', [
        '去年我访谈了 14 个团队，他们的 AI 功能上线三个月后，周活跃使用率中位数只有 6.8%。这不是模型能力问题：同一批产品里，用户对「模型好不好」的评价普遍在 4 分以上（5 分制）。',
        '真正的阻力是采用成本。我把它拆成三层：学习成本（我要不要重新学一套操作）、信任成本（我敢不敢把这件事交给它）、切换成本（我原来的流程要不要改）。三层里任何一层过高，功能就会被绕过。',
        '一个反直觉的发现是：把模型准确率从 78% 提到 88%，使用率几乎没有变化；而把「一键撤销」做出来，使用率涨了 2.3 倍。用户不是不信任模型，是不信任自己无法挽回。',
      ]),
      created_at: iso(88),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-2',
    title: '内容资产的复利：从「写完就沉」到「可检索的库存」',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '资产不是文件夹，是可被引用的最小单位；没有引用关系的归档只是另一种丢弃。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: 'c-1',
    current_version_number: 2,
    created_at: iso(74),
    updated_at: iso(70),
    ready_at: iso(70),
    tags: ['内容资产', '知识管理'],
    current_version: {
      id: 'v-2',
      version_number: 2,
      body: bodyOf('内容资产的复利', [
        '大多数人的内容库是一个文件夹：按年份、按平台、按项目。文件夹解决的是「放在哪」，不解决「什么时候会再用到」。',
        '资产化的分界线是引用。当一段文字能被另一篇内容引用，并且引用关系可回溯，它才从「存档」变成「库存」。库存有周转率，存档只有体积。',
        '所以我们把资产的最小单位定在「可独立成立的判断」，而不是「一篇文章」。一篇文章里可能有六个可复用的判断，只按篇归档，等于把六个库存单位打包成一个不可拆的箱子。',
      ]),
      created_at: iso(70),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-3',
    title: '写作不是生成，是选择：AI 协作里的十个判断点',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '把 AI 写作拆成十个必须由人做的判断，说明哪些环节不该自动化。',
    source_type: 'UPLOAD',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 1,
    created_at: iso(61),
    updated_at: iso(61),
    ready_at: iso(60),
    tags: ['AI 写作', '方法', '观点'],
    current_version: {
      id: 'v-3',
      version_number: 1,
      body: bodyOf('写作不是生成，是选择', [
        '把写作交给模型的人，通常会在第三步放弃：生成很快，但每一句都不像自己。问题不在文风，在于判断被跳过了。',
        '一篇有观点的文章，至少包含十个判断：写给谁、站在哪、反对谁、用什么证据、先说什么、哪里留白、哪个例子、什么语气、结尾落在哪、以及「这句是不是过了」。',
        '工具能做的是把十个判断变成十个可修改的默认值，而不是替你做十个决定。判断被跳过的稿子，读起来总是「正确但无关」。',
      ]),
      created_at: iso(61),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-4',
    title: '2026 内容团队的五个成本结构变化',
    asset_type: 'NOTE',
    asset_kind: 'SOURCE',
    status: 'DRAFT',
    summary: '一份未完成的观察笔记：生成成本下降后，筛选与验证成本反而上升。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 1,
    created_at: iso(22),
    updated_at: iso(4),
    ready_at: null,
    tags: ['行业观察', '成本'],
    current_version: {
      id: 'v-4',
      version_number: 1,
      body: bodyOf('2026 内容团队的五个成本结构变化', [
        '生成成本下降了接近两个数量级，但内容团队的人并没有减少。省下来的钱去了三个地方：筛选、验证、以及「解释为什么不用 AI 生成的那版」。',
        '第二个变化是审稿成本前置。以前审的是成稿，现在审的是简报和证据 —— 因为成稿改起来太贵，而简报改起来便宜。',
        '第三个变化还没想清楚：当所有团队都能一天产 20 篇，渠道的分发能力成了真正的瓶颈，内容的边际价值在下降。这条需要更多数据。',
      ]),
      created_at: iso(4),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-5',
    title: '给独立创作者的定价笔记：不要按篇卖',
    asset_type: 'NOTE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '按篇定价会把创作变成计件；按结果或按周期定价才能覆盖思考成本。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: 'c-2',
    current_version_number: 1,
    created_at: iso(120),
    updated_at: iso(118),
    ready_at: iso(118),
    tags: ['定价', '独立创作'],
    current_version: {
      id: 'v-5',
      version_number: 1,
      body: bodyOf('不要按篇卖', [
        '按篇报价最舒服，也最危险。它把「想清楚」这段时间变成了免费工作，而想清楚往往占一篇稿子 60% 的价值。',
        '更合理的是按周期（一个月的选题与产出）或按结果（一次发布带来的线索）报价。前者覆盖思考，后者覆盖风险。',
        '我试过把报价单改成「诊断 + 三轮内容 + 一次复盘」，同样的工作量，客单价提高了 40%，且客户更少改需求 —— 因为诊断本身已经是交付物。',
      ]),
      created_at: iso(118),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-6',
    title: '「只有我能写」是一个可验证的命题吗',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '用三个判据检验选题的独特性：独占材料、独占经历、独占立场。',
    source_type: 'UPLOAD',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 2,
    created_at: iso(45),
    updated_at: iso(40),
    ready_at: iso(40),
    tags: ['选题', '观点', '方法'],
    current_version: {
      id: 'v-6',
      version_number: 2,
      body: bodyOf('「只有我能写」是可验证的', [
        '每次选题会都会有人说「这个只有我们能写」。多数时候这句话没有信息量，因为它不可反驳。',
        '我给它加了三个判据：你有别人没有的材料吗（数据、访谈、内部文档）；你有别人没有的经历吗（踩过这个坑、做过这个决策）；你有一个会被同行反对的立场吗。三条至少占一条，才叫独占。',
        '第三条最容易被忽略，也最有效。一个不会被任何人反对的观点，通常也不值得写。',
      ]),
      created_at: iso(40),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-7',
    title: '别做热点榜：热点只有和资产求交集才有价值',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'DRAFT',
    summary: '反对把热点做成独立入口，主张「资产匹配度权重高于热度」。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 1,
    created_at: iso(15),
    updated_at: iso(2),
    ready_at: null,
    tags: ['热点', '选题', '观点'],
    current_version: {
      id: 'v-7',
      version_number: 1,
      body: bodyOf('别做热点榜', [
        '热点榜是所有内容工具最容易做的功能，也是最没有护城河的功能：抓几个源，按时间排序，谁都能做。',
        '对创作者真正有用的不是「外面在讨论什么」，而是「这件事我有没有资格写」。所以排序的主权重必须是资产匹配度，而不是热度。热度决定时效，匹配度决定资格。',
        '如果一个热点和你所有资产的相关度都低于阈值，正确做法是明确告诉你「你不适合写」，而不是把它塞进列表让你焦虑。',
      ]),
      created_at: iso(2),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-8',
    title: '从 0 到 1 的内容系统：先有检索，再有生成',
    asset_type: 'ARTICLE',
    asset_kind: 'SOURCE',
    status: 'READY',
    summary: '建设顺序决定了系统命运：先做生成会得到玩具，先做检索会得到工具。',
    source_type: 'UPLOAD',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: 'c-2',
    current_version_number: 1,
    created_at: iso(180),
    updated_at: iso(176),
    ready_at: iso(176),
    tags: ['系统设计', '检索', '方法'],
    current_version: {
      id: 'v-8',
      version_number: 1,
      body: bodyOf('先有检索，再有生成', [
        '内容系统最容易走错的顺序是先接生成。因为生成看得见效果，检索看不见。',
        '但没有检索的生成，只能产出「平均正确」的内容：它不知道你三年前写过什么，也不知道你反对过什么。',
        '检索还有一个隐性收益：它逼你把资产整理成可被切分的单位。这件事做完，生成只是最后一公里的问题。',
      ]),
      created_at: iso(176),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-9',
    title: '一篇稿子的返工，通常发生在简报阶段',
    asset_type: 'NOTE',
    asset_kind: 'SOURCE',
    status: 'DRAFT',
    summary: '观察：80% 的结构性返工可以追溯到简报缺少「读者状态」这一栏。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 1,
    created_at: iso(9),
    updated_at: iso(6),
    ready_at: null,
    tags: ['写作流程', '简报'],
    current_version: {
      id: 'v-9',
      version_number: 1,
      body: bodyOf('返工发生在简报阶段', [
        '统计了自己过去 30 篇稿子的返工原因：真正因为文笔修改的只有 4 篇，其余 26 篇都是结构问题。',
        '结构问题的共同点是「不知道读者已经知道什么」。简报里如果只写「受众：产品经理」，写出来的东西一定对着空气说话。',
        '后来我强制自己在简报里写「读者状态」：他已经知道什么、卡在哪、最可能反驳什么。写完这三句，结构问题少了一大半。',
      ]),
      created_at: iso(6),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-10',
    title: 'AI 产品的信任设计：撤销比准确率更重要',
    asset_type: 'POST',
    asset_kind: 'DERIVED',
    status: 'READY',
    summary: '由长文派生的短帖：一个可撤销的按钮，比三个百分点的准确率更能提升采用率。',
    source_type: 'GENERATED',
    source_ref: 'a-1',
    parent_asset_id: 'a-1',
    variant_group_id: 'g-1',
    collection_id: null,
    current_version_number: 1,
    created_at: iso(30),
    updated_at: iso(30),
    ready_at: iso(30),
    tags: ['AI 产品', '信任'],
    current_version: {
      id: 'v-10',
      version_number: 1,
      body: '把 AI 功能准确率从 78% 提到 88%，使用率几乎没变。\n\n把「一键撤销」做出来，使用率涨了 2.3 倍。\n\n用户不是不信任模型，是不信任自己无法挽回。',
      created_at: iso(30),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-11',
    title: '简报：为什么你的 AI 功能没人用（重写版）',
    asset_type: 'BRIEF',
    asset_kind: 'DERIVED',
    status: 'READY',
    summary: '面向产品负责人的重写简报，核心从「准确率」转向「可挽回性」。',
    source_type: 'GENERATED',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: null,
    current_version_number: 1,
    created_at: iso(3),
    updated_at: iso(3),
    ready_at: iso(3),
    tags: ['简报', 'AI 产品'],
    current_version: {
      id: 'v-11',
      version_number: 1,
      body: '读者：做过一个 AI 功能、但使用率没起来的产品负责人。\n命题：采用阻力不在模型，在「无法挽回」。',
      created_at: iso(3),
      created_by: 'u-1',
    },
  },
  {
    id: 'a-12',
    title: '发布清单：一次内容复盘的十二个问题',
    asset_type: 'TEMPLATE',
    asset_kind: 'COMPOSED',
    status: 'READY',
    summary: '季度复盘模板，用于判断哪些资产真的被复用。',
    source_type: 'PASTE',
    source_ref: null,
    parent_asset_id: null,
    variant_group_id: null,
    collection_id: 'c-2',
    current_version_number: 1,
    created_at: iso(200),
    updated_at: iso(150),
    ready_at: iso(150),
    tags: ['模板', '复盘'],
    current_version: {
      id: 'v-12',
      version_number: 1,
      body: '1. 这一季被引用最多的三个判断是什么？\n2. 哪些资产从未被引用，为什么？\n3. 哪一篇的返工次数最高？',
      created_at: iso(150),
      created_by: 'u-1',
    },
  },
]

export const demoTags = [
  'AI 产品',
  '采用率',
  '方法',
  '内容资产',
  '知识管理',
  'AI 写作',
  '观点',
  '行业观察',
  '成本',
  '定价',
  '独立创作',
  '选题',
  '热点',
  '系统设计',
  '检索',
  '写作流程',
  '简报',
  '信任',
  '模板',
  '复盘',
]

export const demoCollections = [
  { id: 'c-1', name: 'AI 产品方法论', count: 2 },
  { id: 'c-2', name: '独立创作者经营', count: 3 },
]

export const demoHotTopics: HotTopic[] = [
  {
    event_id: 'h-1',
    title: '多家公司开始给 AI 生成内容加「可撤销」与「来源标注」强制规范',
    summary:
      '监管与平台侧同时收紧：生成内容需标注来源，且用户有权一键撤回已提交的生成结果。对做 AI 功能的产品团队是直接影响。',
    url: 'https://example.com/news/ai-labeling',
    source_published_at: iso(0, 8),
    discovered_at: iso(0, 9),
    freshness_score: 0.96,
    asset_match_score: 0.91,
    final_score: 0.93,
    suitable: true,
    fit_reason: '你在《为什么你的 AI 功能没人用》里已经论证过「可挽回性」比准确率更影响采用，这条正好是它的政策版本。',
    matched_asset_ids: ['a-1', 'a-10'],
    matched_terms: ['可撤销', '来源标注', '采用'],
  },
  {
    event_id: 'h-2',
    title: '内容平台上线「作者资产库」功能，支持跨账号引用历史内容',
    summary: '平台开始把历史内容当资产运营，创作者的旧文第一次能被结构化复用。',
    url: 'https://example.com/news/creator-library',
    source_published_at: iso(1, 14),
    discovered_at: iso(1, 15),
    freshness_score: 0.88,
    asset_match_score: 0.84,
    final_score: 0.86,
    suitable: true,
    fit_reason: '与《内容资产的复利》同一命题，且你有一组未发布的成本观察可以接上。',
    matched_asset_ids: ['a-2', 'a-4'],
    matched_terms: ['资产库', '复用'],
  },
  {
    event_id: 'h-3',
    title: '某头部模型发布长上下文降价 60%',
    summary: '长文处理成本大幅下降，整本文档级检索的可行性提高。',
    url: 'https://example.com/news/context-price',
    source_published_at: iso(2, 11),
    discovered_at: iso(2, 12),
    freshness_score: 0.71,
    asset_match_score: 0.52,
    final_score: 0.63,
    suitable: true,
    fit_reason: '和你的系统设计文章相关，但更偏工程视角，需要补一段成本测算才成立。',
    matched_asset_ids: ['a-8'],
    matched_terms: ['上下文', '成本'],
  },
  {
    event_id: 'h-4',
    title: '「AI 写作已死」话题在社交平台发酵',
    summary: '一批创作者公开宣布停用 AI 写作工具，理由是「读起来都一样」。',
    url: 'https://example.com/news/ai-writing-backlash',
    source_published_at: iso(3, 20),
    discovered_at: iso(3, 21),
    freshness_score: 0.62,
    asset_match_score: 0.78,
    final_score: 0.68,
    suitable: true,
    fit_reason: '你在《写作不是生成，是选择》里给过解释框架，可以正面回应而不是跟风。',
    matched_asset_ids: ['a-3'],
    matched_terms: ['AI 写作', '同质化'],
  },
  {
    event_id: 'h-5',
    title: '某消费品牌因营销文案事实错误致歉',
    summary: '文案中的一组数据被指与公开报告不符，品牌方下架全部物料。',
    url: 'https://example.com/news/brand-apology',
    source_published_at: iso(4, 10),
    discovered_at: iso(4, 11),
    freshness_score: 0.44,
    asset_match_score: 0.21,
    final_score: 0.31,
    suitable: false,
    fit_reason: '你的资产里没有品牌营销与合规方向的材料，写这条只能复述新闻。',
    matched_asset_ids: [],
    matched_terms: [],
  },
  {
    event_id: 'h-6',
    title: '独立创作者订阅收入报告：中位数下降 12%',
    summary: '一份覆盖 2000 名创作者的年度报告，订阅收入中位数首次下降。',
    url: 'https://example.com/news/creator-revenue',
    source_published_at: iso(6, 9),
    discovered_at: iso(6, 10),
    freshness_score: 0.28,
    asset_match_score: 0.66,
    final_score: 0.41,
    suitable: true,
    fit_reason: '和你的定价笔记直接相关，但数据已过 7 天，建议作为背景材料而非选题。',
    matched_asset_ids: ['a-5'],
    matched_terms: ['订阅', '收入'],
  },
]

export const demoBrief: Brief = {
  working_title: '把「可撤销」做进产品：AI 功能采用率的隐藏杠杆',
  goal: '说服做过 AI 功能但采用率停滞的产品负责人，把「可挽回性」当作一等指标，而不是继续追准确率。',
  audience: '有 1–2 年 AI 功能经验的产品负责人与设计负责人',
  audience_state:
    '他们已经做过至少一个 AI 功能，看过准确率报表，也做过用户访谈；卡点是「用户说好但不用」。他们最可能反驳的是：撤销只是交互细节，不可能带来 2 倍差异。',
  angle: '不讨论模型能力，只讨论「错误发生之后用户能否收回」这一个变量，并用两组真实数据对照。',
  thesis: 'AI 功能的采用瓶颈不是「它会不会错」，而是「它错了以后我能不能收回来」；把可撤销性做成产品能力，比提升准确率更能改变使用率。',
  keywords: ['可撤销', '采用率', '信任设计', 'AI 产品'],
  title_options: [
    '把「可撤销」做进产品：AI 采用率的隐藏杠杆',
    '准确率提到 88%，使用率没动：问题在别处',
    '用户不是不信模型，是不信自己收不回来',
    'AI 功能采用率的三个成本，只有一个能靠设计解决',
    '为什么「一键撤销」比三个点的准确率更值钱',
    '从 6.8% 到 15%：一次只改交互的采用率实验',
    '别再加准确率了：先给用户一条退路',
    'AI 产品的信任设计：可挽回性优先于正确性',
  ],
  hook: '把模型准确率从 78% 提到 88%，周活跃使用率几乎没有变化。同一批用户里，我们只加了一个「一键撤销」，使用率涨了 2.3 倍。',
  outline: [
    {
      heading: '一个被反复误诊的问题',
      purpose: '让读者确认自己遇到过：功能上线、数据不动、团队归因为「模型不够好」。',
      key_points: [
        '14 个团队的采用率中位数是 6.8%，而模型满意度评分在 4 分以上',
        '「满意度高但不使用」不是矛盾，是两个不同的量',
      ],
      evidence_refs: [1],
      est_chars: 500,
    },
    {
      heading: '把采用成本拆成三层',
      purpose: '给读者一个可操作的诊断框架，而不是一个结论。',
      key_points: ['学习成本：要不要重学一套操作', '信任成本：敢不敢把事交给它', '切换成本：原流程要不要改'],
      evidence_refs: [1],
      est_chars: 700,
    },
    {
      heading: '为什么提升准确率没有用',
      purpose: '回应读者最可能的反驳：准确率总该有点用。',
      key_points: ['78% → 88% 的使用率变化在噪声范围内', '准确率的收益被「每次都要检查」抵消'],
      evidence_refs: [1, 2],
      est_chars: 600,
    },
    {
      heading: '可撤销性是一个产品能力，不是交互细节',
      purpose: '把结论落到可执行的设计动作上。',
      key_points: ['撤销要覆盖「已提交」「已对外」两种状态', '撤销的入口必须在结果旁边，不在设置里', '2.3 倍提升来自「敢试」而不是「用得爽」'],
      evidence_refs: [2, 3],
      est_chars: 800,
    },
    {
      heading: '给产品负责人的三条检查项',
      purpose: '让读者当天就能用，形成收藏与转发。',
      key_points: ['你的功能里，用户犯错后第一步要做什么', '这个动作需要几次点击、是否可逆', '有没有一个指标在度量「撤回率」'],
      evidence_refs: [],
      est_chars: 400,
    },
  ],
  story_beats: [
    '开场用一组反差数据，不用故事',
    '中段承认准确率有价值，但指出它被检查成本抵消',
    '结尾不给宏大结论，只给三条检查项',
  ],
  style: '第一人称、短句、少形容词；数据先于观点；每节结尾留一句可以被引用的话。',
  cta: '如果你正在做 AI 功能，留言说说你们有没有「撤回率」这个指标。',
  risks: [
    '2.3 倍来自单团队实验，样本量小，需在文中明确说明，不能写成普适结论',
    '不要暗示「准确率不重要」，否则会被工程团队反驳',
  ],
  evidence_gaps: ['缺少第二个团队的对照数据', '缺少撤销功能的实现成本估算'],
}

export const demoEvidence = [
  {
    ref: 1,
    asset_id: 'a-1',
    asset_title: '为什么你的 AI 功能没人用：三个被忽略的采用成本',
    quote: '去年我访谈了 14 个团队，他们的 AI 功能上线三个月后，周活跃使用率中位数只有 6.8%。',
    score: 0.94,
  },
  {
    ref: 2,
    asset_id: 'a-1',
    asset_title: '为什么你的 AI 功能没人用：三个被忽略的采用成本',
    quote: '把模型准确率从 78% 提到 88%，使用率几乎没有变化；而把「一键撤销」做出来，使用率涨了 2.3 倍。',
    score: 0.91,
  },
  {
    ref: 3,
    asset_id: 'a-10',
    asset_title: 'AI 产品的信任设计：撤销比准确率更重要',
    quote: '用户不是不信任模型，是不信任自己无法挽回。',
    score: 0.88,
  },
]

export const demoDraft: Draft = {
  asset_id: 'a-draft-1',
  brief_id: 'b-1',
  title: '把「可撤销」做进产品：AI 功能采用率的隐藏杠杆',
  chars: 2840,
  body: `## 一个被反复误诊的问题

先说一组让人不太舒服的数字。去年我访谈了 14 个团队，他们的 AI 功能上线三个月后，周活跃使用率中位数只有 6.8%[1]。同一批产品里，用户对「模型好不好」的评分普遍在 4 分以上（5 分制）。

满意度高，使用率低。多数团队把这两件事解释成「用户还没养成习惯」，然后继续优化模型。半年后数据还是不动。

## 把采用成本拆成三层

我倾向于把阻力拆成三层：学习成本、信任成本、切换成本。三层里任何一层过高，功能就会被绕过——不是被拒绝，是被绕过，用户不会告诉你，他只是不用。

学习成本最容易被看见，所以也最常被过度优化。真正的黑洞通常是第二层。

## 为什么提升准确率没有用

一个反直觉的发现：把模型准确率从 78% 提到 88%，使用率几乎没有变化；而把「一键撤销」做出来，使用率涨了 2.3 倍[2]。

原因不复杂。准确率提升带来的是「更少出错」，但用户的实际成本不是出错本身，而是「每次都要检查一遍」。只要检查成本还在，90% 和 78% 对使用意愿的影响就是同一量级。

## 可撤销性是一个产品能力

用户不是不信任模型，是不信任自己无法挽回[3]。

这句话听起来像文案，但它是一个设计约束：撤销必须覆盖「已提交」和「已对外」两种状态；入口必须在结果旁边，而不是在设置里；并且要有一个指标在度量撤回率。

## 给产品负责人的三条检查项

一，你的功能里，用户犯错后的第一步要做什么？二，这个动作需要几次点击，是否可逆？三，你有没有一个指标在度量「撤回率」？

三条里有一条答不上来，先别加准确率。`,
  fact_check: [
    {
      claim: '14 个团队的 AI 功能上线三个月后，周活跃使用率中位数 6.8%',
      verdict: 'SUPPORTED',
      evidence_ref: 1,
      note: '与原文一致，含样本量与时间口径。',
    },
    {
      claim: '准确率 78% → 88%，使用率涨 2.3 倍（撤销）',
      verdict: 'CONFLICT',
      evidence_ref: 2,
      note: '原文是两个独立观察：准确率提升「几乎没有变化」，撤销带来 2.3 倍。初稿把两句并成一句因果，容易被读成同一实验的对照。建议拆开写。',
    },
    {
      claim: '用户对模型评分普遍在 4 分以上',
      verdict: 'SUPPORTED',
      evidence_ref: 1,
      note: '原文有「5 分制」口径，初稿保留。',
    },
    {
      claim: '撤销要覆盖「已提交」「已对外」两种状态',
      verdict: 'UNVERIFIED',
      evidence_ref: null,
      note: '这是你的判断，不是资产中的事实。建议标为「我的经验」，避免读者当成调研结论。',
    },
  ],
}

export const demoProfile: Profile = {
  id: 'p-1',
  display_name: '林深',
  headline: '写 AI 产品与内容系统的独立作者',
  positioning:
    '不做工具测评，只写「为什么用不起来」：从采用成本、信任设计与内容资产化的角度，拆解 AI 产品在真实团队里的落地阻力。',
  differentiation:
    '多数 AI 内容在讲能力边界，你在讲组织与心理成本；并且习惯用自己访谈过的团队数据说话，而不是引用二手报告。',
  target_audience: '做 AI 功能的产品负责人、设计负责人，以及有存量内容想系统化的独立创作者。',
  audience_pain: '功能做出来了但没人用；内容写了很多但复利为零；知道该系统化，但不知道从哪一步开始。',
  business_goal: '以深度文章建立专业信任，转化为顾问与工作坊合作。',
  voice: { tone: '克制、第一人称', rhythm: '短句为主，段落不超过四行', banned: ['赋能', '闭环', '抓手'] },
  current_version_number: 4,
  updated_at: iso(3),
  evidence: [
    {
      field: 'positioning',
      asset_id: 'a-1',
      asset_title: '为什么你的 AI 功能没人用',
      quote: '真正的阻力是采用成本。我把它拆成三层：学习成本、信任成本、切换成本。',
    },
    {
      field: 'differentiation',
      asset_id: 'a-6',
      asset_title: '「只有我能写」是一个可验证的命题吗',
      quote: '三条至少占一条，才叫独占：独占材料、独占经历、独占立场。',
    },
    {
      field: 'target_audience',
      asset_id: 'a-9',
      asset_title: '一篇稿子的返工，通常发生在简报阶段',
      quote: '简报里如果只写「受众：产品经理」，写出来的东西一定对着空气说话。',
    },
  ],
}

export const demoOpinionMap: OpinionPoint[] = [
  {
    content_id: 'a-8',
    title: '从 0 到 1 的内容系统：先有检索，再有生成',
    observed_at: iso(176),
    statement: '内容系统的建设顺序应该是先检索后生成。',
    quote: '先做生成会得到玩具，先做检索会得到工具。',
  },
  {
    content_id: 'a-2',
    title: '内容资产的复利',
    observed_at: iso(70),
    statement: '资产化的分界线是「能否被引用」。',
    quote: '当一段文字能被另一篇内容引用，并且引用关系可回溯，它才从存档变成库存。',
  },
  {
    content_id: 'a-3',
    title: '写作不是生成，是选择',
    observed_at: iso(61),
    statement: 'AI 应该提供可修改的默认值，而不是替人做判断。',
    quote: '判断被跳过的稿子，读起来总是「正确但无关」。',
  },
  {
    content_id: 'a-1',
    title: '为什么你的 AI 功能没人用',
    observed_at: iso(88),
    statement: '采用阻力的核心是信任成本，而信任成本可以由「可撤销」降低。',
    quote: '用户不是不信任模型，是不信任自己无法挽回。',
  },
  {
    content_id: 'a-7',
    title: '别做热点榜',
    observed_at: iso(2),
    statement: '热点只有和资产求交集才有价值，匹配度权重应高于热度。',
    quote: '热度决定时效，匹配度决定资格。',
  },
]

export const demoSessions: Session[] = [
  {
    id: 's-1',
    goal: '重写「AI 功能没人用」，面向产品负责人',
    audience: '产品负责人',
    format: '长文',
    status: 'DRAFTED',
    idea_count: 7,
    accepted_count: 1,
    updated_at: iso(0, 9),
    resolved_asset_count: 8,
  },
  {
    id: 's-2',
    goal: '围绕内容资产化写一个系列',
    audience: '独立创作者',
    format: '系列长文',
    status: 'IDEAS_READY',
    idea_count: 6,
    accepted_count: 0,
    updated_at: iso(2, 16),
    resolved_asset_count: 12,
  },
]

export const demoIdeas: Idea[] = [
  {
    id: 'i-1',
    title: '把「可撤销」做进产品',
    one_liner: '采用率停滞的团队，缺的不是准确率，是一条退路。',
    thesis: '可挽回性是一等产品指标，它比准确率更能改变使用率。',
    angle: '只改交互，不改模型，用两组数据对照。',
    why_now: '监管与平台同时开始要求「可撤回」，这条从方法论变成了合规议题。',
    why_you: '你在《为什么你的 AI 功能没人用》里已经用 14 个团队的数据论证过这一层。',
    type: 'CONTRAST',
    fit: 92,
    novelty: 74,
    risk: 38,
    effort: 42,
    status: 'SELECTED',
    source_assets: [
      { id: 'a-1', title: '为什么你的 AI 功能没人用' },
      { id: 'a-10', title: 'AI 产品的信任设计' },
    ],
  },
  {
    id: 'i-2',
    title: '内容库存的周转率',
    one_liner: '把内容库当库存管理：算周转，不算数量。',
    thesis: '资产的价值由被引用次数决定，而不是篇数。',
    angle: '用「周转率」这个财务词替换「知识管理」这个虚词。',
    why_now: '平台开始做作者资产库，旧文复用第一次有了基础设施。',
    why_you: '你在《内容资产的复利》里已经给出「引用即资产」的判据。',
    type: 'ANGLE',
    fit: 86,
    novelty: 81,
    risk: 30,
    effort: 55,
    status: 'PROPOSED',
    source_assets: [{ id: 'a-2', title: '内容资产的复利' }],
  },
  {
    id: 'i-3',
    title: '反热点：为什么我不做热点榜',
    one_liner: '热点榜是最容易做、也最没有护城河的功能。',
    thesis: '热点必须与资产求交集，否则只是焦虑放大器。',
    angle: '公开反对一个行业共识，并给出替代排序公式。',
    why_now: '「AI 写作已死」正在发酵，正好可以正面回应。',
    why_you: '你有一篇未发布的草稿《别做热点榜》，观点已经成型。',
    type: 'TOPIC',
    fit: 79,
    novelty: 88,
    risk: 62,
    effort: 35,
    status: 'PROPOSED',
    source_assets: [{ id: 'a-7', title: '别做热点榜' }],
  },
  {
    id: 'i-4',
    title: '返工发生在简报阶段',
    one_liner: '80% 的结构性返工，源于简报里没写「读者已经知道什么」。',
    thesis: '简报的质量决定返工率，而不是文笔。',
    angle: '用自己的 30 篇返工统计做证据，给一份简报检查清单。',
    why_now: '生成成本下降后，团队开始把审稿成本前移。',
    why_you: '你在《一篇稿子的返工》里已经做了 30 篇的归因统计。',
    type: 'REVIVE',
    fit: 84,
    novelty: 66,
    risk: 24,
    effort: 30,
    status: 'PROPOSED',
    source_assets: [{ id: 'a-9', title: '一篇稿子的返工，通常发生在简报阶段' }],
  },
]

function task(
  id: string,
  task_type: string,
  status: Task['status'],
  created_at: string,
  extra: Partial<Task> = {},
): Task {
  return {
    id,
    task_type,
    status,
    priority: 10,
    input: {},
    output: null,
    error: null,
    depends_on: [],
    dedup_key: null,
    started_at: null,
    completed_at: null,
    created_at,
    ...extra,
  }
}

export const demoTasks: Task[] = [
  task('t-1', 'write_content', 'SUCCEEDED', iso(0, 9), {
    started_at: iso(0, 9),
    completed_at: iso(0, 9),
    output: { content_id: 'a-draft-1' },
  }),
  task('t-2', 'fact_check', 'SUCCEEDED', iso(0, 9), {
    started_at: iso(0, 9),
    completed_at: iso(0, 9),
  }),
  task('t-3', 'extract_atoms', 'RUNNING', iso(0, 10), { started_at: iso(0, 10) }),
  task('t-4', 'hot_pool_refresh', 'FAILED', iso(1, 6), {
    started_at: iso(1, 6),
    completed_at: iso(1, 6),
    error: { code: 'SOURCE_FORBIDDEN', message: '来源 example.com 返回 403，已自动停用该源' },
  }),
]
