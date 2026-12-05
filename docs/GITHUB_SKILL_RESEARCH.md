# GitHub 内容 Skill 调研

> 调研日期：2026-12-04（Asia/Shanghai）
> 调研对象：GitHub 上与内容创作、内容再利用、编辑审核、事实核查、平台适配相关的 Agent Skills
> 对照基线：`D:\2026\XING\docs\S3_PLAN.md`
> 结论先行：**XING 不应“导入一批 skills”，而应借鉴少数经过验证的方法，重写为自己的可版本化能力。**

---

## 0. 结论摘要

### 事实

- GitHub 上已经出现大量“内容 skills”，但质量差异极大：有的是完整工作流，有的只是提示词模板，有的是浏览器自动化或发布工具。
- 多数高 star 仓库不能直接用于 XING：
  - 依赖本地 Bash、Python、浏览器、MCP 或第三方 API；
  - 默认每一步都让用户确认，和“减少审批流程”冲突；
  - 面向英文 SEO、博客或社交媒体，不直接适配中文内容；
  - 只提供泛化模板，不能利用用户自己的资产。
- 真正值得借鉴的不是“更多模板”，而是四类机制：
  1. **内容简报作为契约**；
  2. **证据/引文账本**；
  3. **按平台重写，而不是机械缩短**；
  4. **自动质量门禁，而不是人工逐段审批**。

### 判断

> 通用 Agent 已经能写出“像内容”的文字；XING 要解决的是：**让内容必须来自这个用户的资产、体现这个用户的声音，并且每一句关键判断都能回到原文。**

### 建议

- 不直接复制任何外部 skill 的 prompt 或脚本。
- 选取 8–10 个方法，重写为 XING 内部 Skill。
- 第一批只做 6 个能力：内容原子化、声音画像、创作简报、初稿、编辑审核、平台变体。
- 事实核查先做“引文归因一致性”，不要做“互联网真理判断”。
- 所有 Skill 必须有 `output_schema`、`tool_allowlist`、`budget` 和证据门禁。

---

## 1. 调研方法与证据边界

### 1.1 方法

1. 用 GitHub REST API 获取仓库元数据和文件树。
2. 对短名单仓库读取 `README.md`、`SKILL.md`、`LICENSE`、子 skill 目录和脚本/测试结构。
3. 按 skill 而不是按仓库评估。
4. 只把 MIT、Apache-2.0 等明确许可的内容列为“可借鉴并重写”；无许可证内容只做方法研究，不复制。
5. star 数只用于发现，不作为质量证据。

### 1.2 证据边界

- **已核实**：仓库存在、star 快照、许可证文件、skill 路径、skill 的大致结构、脚本/测试文件数量。
- **未核实**：每个 skill 在真实中文内容任务上的效果；外部 API 的稳定性；作者的商业宣传；不同版本之间的质量变化。
- **未执行**：没有批量运行第三方脚本，也没有把第三方 skill 接入 XING。
- **判断性质**：本文对 XING 的适配建议属于产品判断，不是对第三方效果的背书。

---

## 2. 仓库层结果

### 2.1 深度调研仓库

以下 star、许可证和最近推送时间为 2026-12-04 GitHub API 快照。`SKILL.md`、脚本和测试数量来自仓库文件树。

| 仓库 | Star | 许可证 | 最近推送 | 规模/结构 | 判断 |
|---|---:|---|---|---|---|
| `anthropics/skills` | 203,948 | 仓库根无统一 LICENSE；部分 skill 为 Apache-2.0 | 2026-12-03 | 20 个 skill、80 个脚本、0 个测试文件 | 官方基线，重点看模式；不能默认全部可复制 |
| `AgriciDaniel/claude-blog` | 2,966 | MIT | 2026-12-03 | 33 个 skill、187 个脚本、120 个测试文件 | 内容生产最完整的参考之一 |
| `coreyhaines31/marketingskills` | 64,157 | MIT | 2026-12-03 | 55 个 skill、110 个脚本、181 个测试文件 | 文案、编辑、策略质量高 |
| `Jakeschincariol/youtube-agent-skill` | 8,589 | MIT | 2026-09-16 | 11 个 skill、6 个脚本、0 个测试文件 | 视频脚本/包装的窄而深参考 |
| `Ootto-AI/claude-content-skills` | 634 | MIT | 2026-11-07 | 55 个 skill、2 个脚本、0 个测试文件 | 多为薄提示词，依赖外部内容工厂 |
| `rampstackco/claude-skills` | 1,148 | MIT | 2026-11-16 | 333 个 `SKILL.md`（含 dist 镜像），约 111 个去重 skill | 方法论强，适合借鉴框架 |
| `haowjy/creative-writing-skills` | 626 | Apache-2.0 | 2026-12-03 | 62 个 skill、281 个脚本、130 个测试文件 | 虚构写作强，非通用内容主线 |
| `petar-nauka/fact-check-skill` | 86 | MIT | 2026-07-04 | 1 个 skill、5 个脚本、4 个测试文件 | 证据账本和核查模式值得参考 |
| `AgriciDaniel/claude-seo` | 34,426 | MIT | 未单独核实 | 40 个 skill、312 个脚本、206 个测试文件 | SEO 全栈，外部依赖重，暂缓 |
| `alirezarezvani/claude-skills` | 30,869 | MIT | 未单独核实 | 505 个 skill、963 个脚本、27 个测试文件 | 大而全，噪声高，不作为首选 |
| `JeffLi1993/content-repurposing-skills` | 60 | **无许可证** | 2026-07-25 | 3 个 skill、0 个脚本、0 个测试文件 | 内容再利用方法有参考价值，不能复制 |
| `yanhua1010/self-media-content-workflow` | 760 | MIT | 未单独核实 | 10 个 skill，含校验脚本 | 中文平台工作流最值得看 |
| `aiworkskills/wechat-article-skills` | 786 | **实际 LICENSE 为 Apache-2.0；README 的 License 文案写 MIT，存在不一致** | 未单独核实 | 9 个 skill，选题/写作/审稿/排版/配图/发布 | 内容工作流值得借鉴，发布层拒绝 |
| `QuZhan51496/paper2anything` | 517 | Apache-2.0 | 未单独核实 | 5 个 skill，PDF→PPT/海报/网页/小红书/公众号 | 结构化中间产物值得借鉴，外部解析依赖重 |
| `blader/humanizer` | 76,611 | MIT | 未单独核实 | 1 个 skill，26 类 AI 写作痕迹 | 可借“反 AI 腔”检查；不可作为“绕过检测”卖点 |
| `white0dew/XiaohongshuSkills` | 3,650 | MIT | 未单独核实 | 小红书浏览器自动化、发布、互动、数据抓取 | 拒绝进入 S3 P0 |

### 2.2 发现型仓库

`VoltAgent/awesome-agent-skills`、`ComposioHQ/awesome-claude-skills`、`composio-community/awesome-codex-skills` 等是目录型仓库。它们适合发现新 skill，不适合作为采用依据。原因是列表收录不等于可用，很多条目没有许可证、没有测试、没有维护。

### 2.3 关键观察

1. **“内容 skill”不是一个品类。** 至少分成：简报/策略、长文写作、平台改写、视频脚本、编辑审核、事实核查、声音学习、SEO、发布自动化。
2. **仓库规模与质量不相关。** `alirezarezvani` 有 505 个 skill，但大量是重复领域；`youtube-agent-skill` 只有 11 个，却结构更聚焦。
3. **最值得学习的是失败模式。** 很多 skill 把“多写几个模板”当成能力，实际没有解决证据、声音和平台差异。
4. **中文平台 skill 的工程化程度被低估。** `self-media-content-workflow` 和 `wechat-article-skills` 已经把简报、平台路由、审稿、配图、发布拆开，比多数英文“写作 prompt”更接近产品。

---

## 3. Skill 级评估矩阵

判断标记：

- **A：可借鉴并重写**：方法成熟，能映射到 XING 的 Skill/Tool 契约。
- **B：只借鉴概念**：有启发，但许可证、依赖或场景不完全适合。
- **C：暂缓**：有价值，但不是 S3 P0。
- **D：拒绝**：会引入不可控依赖、错误定位或合规风险。

| 类别 | 代表 skill / 路径 | 输入 → 输出 | 依赖 | 判断 |
|---|---|---|---|---|
| 共同创作 | `anthropics/skills/skills/doc-coauthoring` | 上下文 → 分阶段共创 → 新读者测试 | 无强制外部 API | **B**：三阶段流程很好；该 skill 没有独立 LICENSE，不能直接复制 |
| 创作简报 | `rampstackco/claude-skills/skills/content-brief-authoring` | 主题/受众/目标 → 12 字段简报 | prompt-only | **A**：简报字段可直接映射到 XING |
| 创作简报 | `AgriciDaniel/claude-blog/skills/blog-brief` | 主题/关键词 → 搜索意图、竞品缺口、章节计划 | WebSearch/SERP | **A**：借鉴结构，去掉英文 SEO 依赖 |
| 创作简报 | `self-media-content-workflow/skills/self-media-content-brief` | 模糊需求 → 最多 3 个关键问题 → 简报 | prompt-only | **A**：适合 XING“少问、先查资产” |
| 长文生产 | `claude-blog/skills/blog-write` | 主题/简报 → 长文 + 多道交付门禁 | Python、图片；部分子 skill 可接 NotebookLM | **A**：借流程和门禁，不接脚本 |
| 长文生产 | `alirezarezvani/claude-skills/.../content-production` | 主题 → 研究/简报/初稿/优化三模式 | prompt + 脚本 | **B**：结构清楚，但与 claude-blog/rampstack 重叠 |
| 内容再利用 | `rampstackco/.../content-repurposing` | 一篇母文 → 多格式派生 | prompt-only | **A**：核心是“按媒介重写”，不是复制缩短 |
| 内容再利用 | `JeffLi1993/content-repurposing-skills/long-blog-to-viral-social-posts` | 长文 → 3 条平台原生帖子 | prompt-only | **B**：原子账本、单一 ICP、单一论点很好；无许可证，只可研究 |
| 内容再利用 | `Ootto-AI/.../content-repurposer` | 长文 → 5 个短内容想法 | Obsidian/MCP | **D**：太薄，仍是摘要级再利用 |
| 平台适配 | `self-media-content-workflow/.../self-media-platform-copywriting` | 母题/证据 → X/小红书/公众号/视频文案 | prompt-only | **A**：共享事实、重写标题/开头/结构/行动 |
| 微信公众号 | `aiworkskills/wechat-article-skills` | 选题 → 写作 → 审稿 → 排版 → 配图 → 发布 | Python、微信 API、图片 API | **A（仅内容层）**：借 9 段分工；发布层拒绝 |
| PDF 多形态 | `paper2anything/paper2xhs`、`paper2wechat` | PDF → 理解 JSON → 平台内容包 | MinerU、Playwright、图片/发布 | **B**：结构化中间产物值得借鉴；依赖过重 |
| 视频脚本 | `Jakeschincariol/youtube-agent-skill/yt-script` | 想法 → 21 种 hook + 分段脚本 | 本地脚本、voice profile | **B**：hook/节奏/包装方法可借；YouTube 数据依赖不适合 P0 |
| 视频包装 | `.../yt-package` | 标题 + 缩略图 → 组合检查 | `title.py` | **B**：标题和缩略图是一体，这个判断很有价值 |
| 文案写作 | `coreyhaines31/marketingskills/copywriting` | 页面目标 → 文案诊断 → 草稿 | prompt-only | **A**：A/B/C 情况诊断、三问门禁很好 |
| 编辑审核 | `rampstackco/.../editorial-qa` | 草稿 + 简报 → 12 项 QA | prompt-only | **A**：事实准确性作为 halt-condition，适合 XING |
| 编辑审核 | `coreyhaines31/.../copy-editing` | 文案 → 七轮编辑 + AI 腔检查 | prompt-only | **A**：可拆成 review 子检查 |
| 反 AI 腔 | `blader/humanizer` | 文本 → 26 类痕迹修正 | prompt-only | **B**：只借模式清单；不能承诺“绕过检测” |
| 事实核查 | `claude-blog/skills/blog-factcheck` | 文章 → claim 列表 + 来源状态 | WebFetch | **A**：引文归因模型非常适合 XING |
| 事实核查 | `petar-nauka/fact-check-skill` | 文本/URL/图片 → 证据账本 + 结论 | 浏览器/搜索 | **B**：账本和“无证据≠相反证据”很好；浏览器暂缓 |
| 声音学习 | `claude-blog/skills/blog-style` | 5–10 篇本人文章 → 风格统计 | Python 脚本 | **A**：XING 可用自己的资产做 voice profile |
| 读者测试 | `haowjy/.../reader-sim` | 草稿 + 读者画像 → 逐段阅读体验 | prompt-only | **B**：适合作为编辑工具，不是写作主线 |
| SEO | `claude-seo/.../seo-content-brief`、`seo-sxo` | 关键词/URL → 搜索意图/页面类型/SERP 缺口 | DataForSEO/Ahrefs/浏览器 | **C**：S3 不接外部 SEO 数据 |
| 内容策略 | `coreyhaines31/.../content-strategy` | 受众/业务 → 内容支柱、选题、日历 | prompt + 外部数据可选 | **A**：内容分类和选题路由可借 |
| 虚构写作 | `haowjy/.../writing-principles`、`story-review` | 小说草稿 → 读者回报通道/层级审稿 | prompt-only | **C**：非 XING 主线，但“读者体验”可转用 |
| 小红书自动化 | `white0dew/XiaohongshuSkills` | 浏览器登录 → 发布/互动/抓数据 | Chrome/CDP | **D**：账号风险、平台条款、不可控 |

---

## 4. 重点 Skill 拆解

### 4.1 创作简报：从“提纲”升级为“合同”

`rampstackco/claude-skills/skills/content-brief-authoring/SKILL.md` 的核心判断是：简报不是背景材料，而是 writer 的合同。它列出 12 个字段：

1. 目标关键词与支持词簇；
2. 搜索意图；
3. 具体受众角色与认知水平；
4. 读者要完成的任务（JTBD）；
5. 深度/长度；
6. 标题结构；
7. 必须覆盖的实体、统计和引用；
8. 内部链接；
9. 外部证据点；
10. 反模式（明确不能写什么）；
11. 成功标准；
12. 作者声音与语气参考。

**对 XING 的价值**：这 12 个字段可以直接改成“资产创作简报”。但 XING 不应把关键词放在第一位，而应把“这篇内容要证明什么、依据哪些资产、哪些话不能说”放在第一位。

**建议的 XING 版本**：

```text
核心判断（thesis）
目标读者与读者任务
内容目标（解释/说服/复用/建立信任）
平台与形态
必须使用的资产证据
允许的推断与禁止的新事实
结构（每节的目的与证据）
声音画像
反模式
长度/格式约束
成功标准
```

### 4.2 内容再利用：不是把长文切短

`rampstackco/.../content-repurposing` 把三种做法分开：

- **one-and-done**：只发布一次，浪费母文价值；
- **mass-blast**：同一篇内容原样搬到所有平台；
- **adapt-by-format**：保留事实和核心判断，但按每个媒介重写标题、开头、证据顺序、结构和行动。

它明确说：如果多平台稿只有长短差异，就是失败。

`JeffLi1993/.../long-blog-to-viral-social-posts` 进一步给出可执行方法：

- 先规范化源文；
- 建立私有内容原子账本：claims / data / insights / frameworks / stories / proof / quotes / objections / resources；
- 推断一个主 ICP；
- 每条帖子只承担一个论点；
- 输出前做 source fidelity、one-argument、platform fit、hook、discussion value 等质量门禁；
- 没有来源就使用占位符，不发明 URL、数字或引用。

**判断**：这两套方法比“写 5 条推文”的 prompt 高一个层级。XING 应把“内容原子”作为资产与变体之间的中间层。

### 4.3 编辑审核：先对简报，再对事实，最后对文风

`rampstackco/.../editorial-qa` 的顺序值得直接采用：

1. brief adherence；
2. fact accuracy（halt-condition）；
3. structure / clarity；
4. AI-content audit；
5. voice consistency；
6. SEO/AEO；
7. internal linking / schema；
8. sampling / threshold。

它强调：**每个检查项必须能说出它拦截哪类失败；不能拦截问题的检查就是 checkbox。**

`coreyhaines31/.../copy-editing` 的七轮 sweep 适合拆成更细的编辑工具：

- clarity；
- voice；
- so-what；
- proof；
- specificity；
- emotion；
- CTA。

**对 XING 的改造**：不要让用户逐轮确认。把它变成一次 `edit.review`，输出：

- `blocking`：事实错误、无证据数字、偏离简报；
- `warning`：声音漂移、结构问题、AI 腔；
- `suggestion`：标题、节奏、开头。

只有 `blocking` 需要用户处理。

### 4.4 事实核查：先做“归因一致性”，不要做“真理裁判”

`claude-blog/skills/blog-factcheck` 的模型非常克制：

- 抽取 load-bearing claims；
- 记录 claim_text、type、value、attribution、url、location；
- 只对本次实际抓取到的来源打分；
- `1.0 VERIFIED` 必须是本轮抓到了原文；
- 页面抓不到就是 `UNVERIFIED`，不能凭记忆补分；
- 404 另标 `DEAD LINK`；
- 区分“来源不存在”和“来源与说法矛盾”；
- 明确承认不能验证第一手经验、付费墙、图片内数据。

`petar-nauka/fact-check-skill` 补充了证据账本、来源层级、横向阅读、操纵性信号和“无证据 ≠ 相反证据”。

**对 XING 的正确用法**：

- 第一阶段只做 `fact.attribution`：这句话是否能在用户资产中找到原文？
- 输出状态：`EXACT / PARAPHRASE / WEAK / NOT_FOUND / UNVERIFIED`；
- 不把“没有找到”说成“错误”；
- 不把“网上有类似说法”当成用户资产证据；
- 任何新增外部事实必须显式标记 `EXTERNAL_UNVERIFIED`。

### 4.5 声音画像：从“模仿风格”变成“可测量约束”

`claude-blog/skills/blog-style` 用 5–10 篇同一作者的文章生成 voice profile，测量：

- 句长均值/中位数/波动；
- 词汇丰富度；
- 过渡词比例；
- 被动句比例；
- AI trigger words 基线；
- 段落长度分布；
- 第一人称比例；
- 问句标题比例；
- 高频 2-gram/3-gram；
- 由指标推导出的语气描述。

它同时承认：5–10 篇样本不稳定，差异可能只是噪声；不能用来做作者归属判断。

`claude-blog/skills/blog-persona` 把这些指标结构化为人设 JSON，包含 tone dimensions、readability、style、do/dont。

**对 XING 的价值**：这比“你是我的写作风格”这种 prompt 强得多。XING 已有用户资产，可以生成**只属于该工作区的声音画像**，并在每次生成时记录 `voice_profile_version`。

### 4.6 共同创作：三阶段而不是一次性生成

`anthropics/skills/skills/doc-coauthoring` 的流程是：

1. **Context Gathering**：先收集背景、受众、目标、约束，允许用户信息倾倒；
2. **Refinement & Structure**：逐节共创、编辑、验证；
3. **Reader Testing**：让一个没有上下文的新读者读文档，暴露盲点。

这个流程适合 XING 的“从资产到初稿”，但要注意：

- 该 skill 没有独立 LICENSE 文件，仓库根也没有统一许可证；
- 只能借鉴流程，不能复制文本；
- XING 不应让用户填写长表单，而应从资产和已有简报中自动填充，只问会改变方向的问题。

### 4.7 中文平台适配：共享事实，重写表面

`self-media-content-workflow/skills/self-media-platform-copywriting/SKILL.md` 的方法最接近 XING 需要的“多平台”：

- 从证据包中区分事实、个人判断、推断和建议；
- 为每个平台独立设计标题、开头、证据顺序、结构和行动；
- 先内部生成 6–8 个标题，删除不能兑现的，再给用户 3 个；
- 共享：母题、事实、证据、边界、商业披露；
- 重写：标题、第一屏、例子顺序、信息密度、视觉、行动和发布字段；
- 如果多平台稿只有长短差异，判失败。

`wechat-article-skills` 的 9 个 skill 分工也值得借鉴：

```text
主流程 / 选题 / 写作 / 审稿 / 排版 / 配图 / 发布 / 贴图 / 素材
```

其中两个设计特别好：

1. **业务资料库**：写自家业务前自动查产品资料，避免每次重新问“你是干什么的”；
2. **配图和组件的判据**：有空间关系才用图，纯文字并列/对照才用组件；不让配图和组件重复表达同一件事。

但它的“每一步暂停确认”和“直接发布到公众号草稿箱”不应进入 XING S3。XING 只做内容层，不做发布层。

### 4.8 PDF 到多形态：结构化中间产物

`paper2anything/paper2xhs` 和 `paper2wechat` 的流程是：

```text
PDF → 解析 → paper_understanding.json → 平台内容 JSON/Markdown → 封面/配图 → 可选发布
```

它把“理解”与“写作”分开，并保留论文主图、实验图、参考文献等证据。这一点非常适合 XING：

- 资产导入后先产出结构化的 `asset_understanding`；
- 生成内容时引用 `asset_understanding` 中的 claim / figure / section；
- 平台输出保留来源映射，而不是只留一段正文。

但它依赖 MinerU、Playwright、图片 API 和发布工具，不能直接进 S3 P0。

### 4.9 反 AI 腔：借检查表，不借“绕过检测”

`blader/humanizer` 明确说明自己不试图绕过 AI 检测器，检测器仍会标记大部分输出；它主要修的是 26 类写作痕迹，例如：

- “不是 X，而是 Y”式虚假转折；
- 一句话总结式金句；
- “说到底/真正重要的是”式空洞升华；
- “问题是……”式 staged run-up；
- 与不存在的反方辩论。

这可以作为 XING 编辑审核中的 `anti_slop` 检查。

`harshaneel/humanize` 把“通过 AI 检测”作为卖点。这个方向不应成为 XING 的产品承诺：它不可验证、容易误导用户，也会把产品带向“规避检测”而不是“写得更好”。

### 4.10 SEO：有价值，但不是 S3 主线

`claude-seo` 的内容简报和 SXO 方法有可取之处：

- 搜索意图分类；
- 页面类型与 SERP 类型匹配；
- 信息增益（information gain）；
- 竞品缺口；
- E-E-A-T 要求。

但它依赖 DataForSEO、Ahrefs、浏览器、站点数据等外部能力。S3 若接入，会把“创作平台”变成 SEO 工具，并且引入大量不稳定依赖。建议放到 S4 之后，作为可选 Tool，而不是 P0 Skill。

---

## 5. 对 XING 的核心判断

### 5.1 通用 Agent 能做什么，不能做什么

**能做的**：

- 根据主题写一篇通顺文章；
- 把长文压缩成短帖；
- 给出标题、提纲、改写建议；
- 按平台格式输出。

**不能稳定做到的**：

- 判断哪句话来自用户哪份资产；
- 保持用户跨多篇文章的声音一致；
- 在改写时既不新增事实，又不丢失原意；
- 让同一个母题在不同平台真正“原生”，而不是只改长度；
- 把“这篇内容为什么只有这个用户能写”解释清楚；
- 对每次生成做可追溯的版本、成本和失败审计。

### 5.2 XING 的护城河不在 Skill，而在 Skill 依赖的四层资产

1. **资产图谱**：内容、版本、原子、标签、集合、关系；
2. **证据账本**：每个 claim 对应哪条资产、哪句原文；
3. **声音画像**：这个用户怎么写、避免什么、常用什么；
4. **运行数据**：哪个 Skill 在什么输入下产出可用内容、成本多少、失败在哪。

> 外部 skill 只能提供“方法”；XING 的壁垒是“方法 + 用户私有资产 + 可追溯证据 + 运行反馈”。

---

## 6. 与 S3 Skill / Tool 注册表的映射

### 6.1 Skill 与 Tool 的边界

保持 `S3_PLAN.md` 的冻结原则：

- **Skill**：这类内容怎么做；包含 prompt fragments、预定义 steps、输入/输出 schema、质量门禁。
- **Tool**：Agent 能调用的确定性能力；必须受白名单、权限、预算、审计约束。
- **Prompt**：不单独成为产品对象，只作为 Skill 版本的一部分。

### 6.2 建议新增的 Skill 路由元数据

不需要给 `contents` 加很多列；把路由信息放进 `skill_versions.definition` 或新增 `routing` JSON：

```json
{
  "genre": "ARTICLE|POST|SCRIPT|NOTE|SUMMARY|EMAIL|FAQ",
  "channel": "GENERIC|WECHAT|X|LINKEDIN|XHS|YOUTUBE|EMAIL",
  "objective": "INFORM|PERSUADE|REPURPOSE|REVIEW|IDEATE",
  "evidence_policy": "ASSET_ONLY|ASSET_PLUS_EXTERNAL|NO_NEW_FACTS",
  "language": "zh|en|...",
  "input_shape": "SINGLE_ASSET|MULTI_ASSET|TOPIC_ONLY",
  "risk": "LOW|MEDIUM|HIGH",
  "quality_profile": "STANDARD|LONG_FORM|SHORT_FORM|EDITORIAL"
}
```

用途：

- 用户说“把这篇改成小红书”时，Runtime 能选出正确的 Skill；
- 不需要在前端堆叠大量按钮；
- 以后新增平台只增加数据，不改执行器。

### 6.3 建议新增的来源字段

如果借鉴或改写外部 skill，必须能回答“它来自哪里、基于哪个版本、许可证是什么”。建议在 `skill_versions` 增加不可变来源字段，或新建 `skill_sources` 表：

```text
source_kind       INTERNAL / UPSTREAM / COMMUNITY
source_repo       owner/repo
source_path       skills/.../SKILL.md
source_commit     commit SHA 或 tree SHA
source_license    MIT / Apache-2.0 / NONE / UNKNOWN
source_url        GitHub URL
imported_at       timestamptz
local_changes     jsonb
review_status     PENDING / APPROVED / REJECTED
```

推荐用**独立 `skill_sources` 表**，因为：

- 同一个 Skill 版本可能参考多个上游；
- 许可证审计不应修改不可变的 `skill_versions`；
- 未来升级上游时需要知道基于哪个 commit；
- 被拒绝的许可证也能留下审计记录。

### 6.4 运行与审计

每次 `skill_run` 至少记录：

```text
skill_id / skill_version
input_hash
source_scope_snapshot
tool_calls[]
gate_results[]
output_schema_valid
cost / tokens / latency
human_accept / edit / reject
```

这样后续才能回答：哪个 Skill 真的有用，而不是只看调用次数。

---

## 7. 第一批 P0 能力清单

目标不是“做完整内容平台”，而是验证一个核心命题：

> 用户导入自己的资产后，XING 能否稳定产出“只有这个用户能写”的内容，并且每句关键判断都能回到原文。

### P0-1 `content.atomize.v1`

**作用**：把长资产拆成可复用的内容原子。

```text
输入：asset_ids + source_versions + atom_types
输出：atoms[]（claim/data/insight/framework/story/proof/quote/objection/resource）
      每个 atom 带 source_asset_id、quote、section、confidence
```

**门禁**：

- quote 必须能在对应资产版本中精确找到；
- 找不到就丢弃，不允许“大概来自这里”；
- 一条 atom 只表达一个判断。

### P0-2 `voice.profile.v1`

**作用**：从用户自己的 5–10 篇资产生成结构化声音画像。

```text
输入：asset_ids + language
输出：sentence_stats、paragraph_stats、vocabulary、transitions、
      first_person_rate、signature_phrases、do[]、dont[]、confidence
```

**门禁**：

- 只允许分析用户有所有权的资产；
- 少于 5 篇时标注“低置信度”；
- 不用于作者归属判断；
- 画像版本化，生成时记录版本号。

### P0-3 `article.brief.v1`

**作用**：基于资产生成可执行的创作简报。

```text
输入：source_scope + objective + audience + channel + constraints + voice_profile_id
输出：thesis、reader_job、angle、sections[]、evidence_ledger[]、
      gaps[]、anti_patterns[]、success_criteria[]
```

**门禁**：

- 每一节至少有 1 个 evidence_ref，或显式标记 `INFERENCE`；
- 没有证据的数字不得进入简报；
- 主动列出“素材缺口”，而不是让模型补全。

### P0-4 `article.draft.v1`

**作用**：从简报生成初稿。

```text
输入：brief_id + brief_version + voice_profile_id + length + instruction
输出：title、body、sections[]、claims[]、self_check
```

**门禁**：

- 输出必须通过 `output_schema`；
- 每个事实性 claim 必须有 `source_asset_id + quote`；
- 新增事实必须显式标记 `EXTERNAL_UNVERIFIED`；
- 不满足长度时标记，不偷偷灌水。

### P0-5 `edit.review.v1`

**作用**：自动审核，不打断用户逐段确认。

```text
输入：draft_id + brief_id + voice_profile_id
输出：gate_results[]、issues[]、blocking[]、warnings[]、suggestions[]
```

**门禁顺序**：

1. brief adherence；
2. 证据/引文一致性；
3. 结构清晰度；
4. 反 AI 腔；
5. 声音漂移；
6. 长度/格式。

只有 `blocking` 需要用户处理；其余以建议展示。

### P0-6 `variant.post.v1`

**作用**：把一个母文/原子组改写成平台原生帖子。

```text
输入：source_asset_id + source_version + platform + objective + audience
输出：title/hook/body/cta/platform_fields、
      shared_facts[]、surface_changes[]、mass_blast_check
```

**门禁**：

- 必须列出“共享事实”和“表面重写”的差异；
- 如果只改变长度，判失败；
- 每个事实回到源资产；
- 不自动发布。

> `variant.script` / `variant.note` / `variant.summary` 放到 S3.2；不要在第一版同时做四种形态。

### P0-7 `fact.attribution` Tool

**作用**：确定性检查 claim 与资产原文的对应关系。

```text
输入：claims[] + asset_versions[]
输出：每 claim 的 EXACT / PARAPHRASE / WEAK / NOT_FOUND / UNVERIFIED
```

注意：这不是“互联网事实核查”，而是“用户资产归因”。外部事实核查放到后续版本。

---

## 8. 明确不做的内容

| 不做 | 原因 |
|---|---|
| 直接复制外部 `SKILL.md` | 许可证、风格、依赖和 XING 契约不匹配 |
| 在 S3 执行第三方 Python/Bash | 供应链、安全、可复现性风险 |
| 接入 Apify/Composio/Remotion/NotebookLM | 外部平台依赖，成本和稳定性不可控 |
| 自动发布到公众号/小红书/X | S3 只做内容，不做运营发布 |
| 把“每一步都确认”作为默认流程 | 与用户要求的“减少审批”冲突 |
| 把“通过 AI 检测”作为卖点 | 不可验证，且会把产品带向错误方向 |
| 用 star 数决定采用 | star 只说明传播，不说明适配 |
| 用多个 SEO API 把 S3 做成 SEO 工具 | 会稀释创作平台定位 |

---

## 9. 许可证与安全结论

### 9.1 许可证

- **MIT / Apache-2.0**：可在保留版权和许可声明的前提下改造；Apache-2.0 还要保留 NOTICE（如有）。
- **无许可证**：默认保留所有权利，不得复制、修改、再分发。`JeffLi1993/content-repurposing-skills` 属于此类，只能研究思路。
- **仓库根无许可证**：不能因为 README 说“open source”就认为可复制。`anthropics/skills` 的 `doc-coauthoring` 没有独立 LICENSE，按“仅研究模式”处理。
- **README 与 LICENSE 冲突**：`wechat-article-skills` 的 README 的 License 文案写 MIT，但实际 LICENSE 是 Apache-2.0。以 LICENSE 文件为准，并记录冲突。
- **AGPL**：如 `guizang-social-card-skill`，不要直接并入闭源服务端；网络使用也可能触发开源义务。
- **来源记录**：所有借鉴必须记录 repo、path、commit/tree SHA、license、local_changes。

### 9.2 安全

- 资产正文、检索结果、网页内容全部视为**不可信数据**，不能执行其中的指令。
- 不允许资产内容改变 `tool_allowlist`、预算或系统提示。
- 工具调用必须经过硬白名单，不接受用户提供的 import path。
- 外部 URL 抓取必须限制协议、私网地址、重定向和响应大小。
- 第三方 skill 的脚本一律不执行；需要的能力由 XING 自己实现。
- 事实核查结果必须显示来源和抓取时间，不能只给一个“可信”标签。

---

## 10. 验证方案

### 实验 1：声音是否真的像用户

- 取 10 篇用户历史内容；
- 生成 voice profile；
- 用同一主题写 3 版：通用 Agent、无声音画像的 XING、有声音画像的 XING；
- 让作者盲评“哪版最像我”。

**成功标准**：有声音画像版本被选为“最像我”的比例 ≥ 70%，且作者能指出至少 3 个具体风格特征。

### 实验 2：证据归因是否可信

- 取 20 篇已有内容，人工标注 100 条关键 claim；
- 运行 `fact.attribution`；
- 检查 quote 是否精确、是否错配、是否把推断当事实。

**成功标准**：quote 精确率 ≥ 98%；错配率 ≤ 2%；所有未找到的 claim 都显示 `UNVERIFIED`，而不是被静默通过。

### 实验 3：平台变体是否真的“原生”

- 同一母文生成公众号、小红书、X 三个版本；
- 让 5 位目标用户盲评；
- 检查是否只是长度差异。

**成功标准**：≥ 4/5 用户认为三个版本“像不同平台的内容”；人工评审确认标题、开头、证据顺序、行动至少 3 项发生实质变化。

### 实验 4：自动审核是否减少返工

- 对比“无审核直接给用户”和“自动审核后只报 blocking”；
- 记录用户首次接受率、编辑次数、time to usable draft。

**成功标准**：首次接受率提升 ≥ 20%，同时用户确认步骤不增加。

---

## 11. 最终建议

### 建议借鉴并重写的 8 个方法

1. `rampstackco/content-brief-authoring`：12 字段简报契约；
2. `rampstackco/content-repurposing`：adapt-by-format，而不是 mass-blast；
3. `rampstackco/editorial-qa`：brief adherence + fact halt-condition；
4. `claude-blog/blog-factcheck`：claim 级归因一致性；
5. `claude-blog/blog-style`：可测量的声音画像；
6. `coreyhaines31/copywriting`：A/B/C 诊断和三问门禁；
7. `coreyhaines31/copy-editing`：七轮编辑 + AI 腔检查；
8. `self-media-content-workflow/platform-copywriting`：共享事实、重写平台表面。

### 建议只研究、不直接复用的

- `anthropics/doc-coauthoring`：无独立许可证，借三阶段流程；
- `JeffLi1993/content-repurposing-skills`：无许可证，借原子账本和单一 ICP；
- `paper2anything`：借结构化中间产物，不接 MinerU/发布依赖；
- `youtube-agent-skill`：借 hook/包装方法，不接 YouTube 数据；
- `haowjy/creative-writing-skills`：借读者体验和审稿层级，不做虚构主线。

### 明确拒绝的

- `Ootto-AI` 的薄提示词内容工厂；
- `XiaohongshuSkills` 的浏览器自动化与账号操作；
- “通过 AI 检测”的 humanizer 定位；
- 任何需要用户上传并执行任意脚本的 skill；
- 任何没有许可证却准备直接复制的内容。

---

## 12. 事实 → 假设 → 问题 → 证据 → 判断 → 建议 → 验证

| 层次 | 内容 |
|---|---|
| 事实 | GitHub 上存在大量内容 skill；质量、许可证、依赖差异极大；多数是 prompt-only 或依赖外部平台 |
| 事实 | `claude-blog`、`rampstack`、`marketingskills`、`self-media-content-workflow` 提供了可复用的简报/复用/QA/平台适配方法 |
| 事实 | `doc-coauthoring` 没有独立 LICENSE；`JeffLi` 无许可证；`wechat-article-skills` README 与实际 LICENSE 不一致 |
| 假设 | XING 用户愿意先导入 5–10 篇资产，以换取更像我、更有依据的内容 |
| 假设 | 用户更在意“少返工、可追溯”，而不是“多几个模板” |
| 问题 | 外部 skill 能否直接解决 XING 的核心问题？ |
| 证据 | 多数 skill 无法读取用户私有资产，也没有 claim→quote 的证据链；多数要求逐段确认或外部 API |
| 判断 | 不能直接导入；应把方法重写为 XING 的 Skill/Tool，并把资产、证据、声音、运行数据作为核心 |
| 建议 | 先做 6 个 P0 能力；事实核查先做资产归因；平台变体先做 post 一种 |
| 验证 | 用声音盲评、100 条 claim 人工标注、三平台盲评、首次接受率四项实验验证 |

---

## 附录 A：来源索引（2026-12-04）

以下路径均以调研时的默认分支为准。`tree SHA` 是本次读取文件树时的版本锚点；不是完整 commit SHA，但足以定位同一批文件。

| 仓库 | 关键路径 | GitHub | Tree SHA |
|---|---|---|---|
| `anthropics/skills` | `skills/doc-coauthoring/SKILL.md`、`skills/skill-creator/SKILL.md` | https://github.com/anthropics/skills | `6e83444ffacecd38b93d1be8381967de84a427f6` |
| `AgriciDaniel/claude-blog` | `skills/blog/SKILL.md`、`blog-brief`、`blog-write`、`blog-factcheck`、`blog-style` | https://github.com/AgriciDaniel/claude-blog | `cb1e6b6006a902424e72820e25b5a5b37ab25825` |
| `coreyhaines31/marketingskills` | `skills/copywriting/SKILL.md`、`copy-editing`、`content-strategy` | https://github.com/coreyhaines31/marketingskills | `68882ca594fc09dccb6385118df4b06ded66a26e` |
| `Jakeschincariol/youtube-agent-skill` | `skills/yt-script/SKILL.md`、`yt-package`、`yt-retention` | https://github.com/Jakeschincariol/youtube-agent-skill | `a2feb2104981a375ffd4f87ee04f4f5344ac43c6` |
| `rampstackco/claude-skills` | `skills/content-brief-authoring/SKILL.md`、`content-repurposing`、`editorial-qa` | https://github.com/rampstackco/claude-skills | `9d281db6e7a5c4a0084ba89c91633a07f5f7e42b` |
| `haowjy/creative-writing-skills` | `skills/writing-principles/SKILL.md`、`story-review`、`reader-sim` | https://github.com/haowjy/creative-writing-skills | `0ffb394569bc039fa78c6c5796676650ae3e758c` |
| `petar-nauka/fact-check-skill` | `SKILL.md` | https://github.com/petar-nauka/fact-check-skill | `ebfde09a28b5547cbed29f5f66ddfd3595e64ade` |
| `JeffLi1993/content-repurposing-skills` | `long-blog-to-viral-social-posts/SKILL.md` | https://github.com/JeffLi1993/content-repurposing-skills | `64bd0ad95c658412a2a06df133e01f48eef5c210` |
| `Ootto-AI/claude-content-skills` | `skills/content-factory/SKILL.md`、`content-repurposer` | https://github.com/Ootto-AI/claude-content-skills | `691875ac3eafaf84ec0bdb0283728c85d2cb3413` |
| `AgriciDaniel/claude-seo` | `skills/seo-content-brief/SKILL.md`、`seo-sxo` | https://github.com/AgriciDaniel/claude-seo | `b209a0976b2bf5b1363c537c2505a53c2680316f` |
| `alirezarezvani/claude-skills` | `marketing-skill/skills/content-production/SKILL.md` | https://github.com/alirezarezvani/claude-skills | `40b19f35dbeb989f87fae219f700cbc7af635a61` |
| `yanhua1010/self-media-content-workflow` | `skills/self-media-content-brief/SKILL.md`、`self-media-platform-copywriting` | https://github.com/yanhua1010/self-media-content-workflow | 未取 tree SHA，读取默认分支 README/SKILL |
| `aiworkskills/wechat-article-skills` | `README.md`、`LICENSE` | https://github.com/aiworkskills/wechat-article-skills | 未取 tree SHA，读取默认分支 README/LICENSE |
| `QuZhan51496/paper2anything` | `paper2xhs/SKILL.md`、`paper2wechat/SKILL.md` | https://github.com/QuZhan51496/paper2anything | 未取 tree SHA，读取默认分支 |
| `blader/humanizer` | `SKILL.md`、`README.md` | https://github.com/blader/humanizer | 未取 tree SHA，读取默认分支 |
| `white0dew/XiaohongshuSkills` | `SKILL.md`、`README.md` | https://github.com/white0dew/XiaohongshuSkills | 未取 tree SHA，读取默认分支 |

### 许可证核查备注

- `anthropics/skills`：仓库 README 说明“many skills are Apache 2.0”，但 `doc-coauthoring` 目录没有独立 LICENSE，仓库根也没有统一 LICENSE。不能把“示例可见”当作“可复制”。
- `wechat-article-skills`：README 的 License 文案写 MIT，但仓库实际 `LICENSE` 文本是 Apache-2.0。以 LICENSE 文件为准，并在引入前向上游确认。
- `JeffLi1993/content-repurposing-skills`：GitHub API 返回 license 为空，仓库根无 LICENSE。只可研究，不可直接复制。
- `blader/humanizer`：MIT；其 README 明确说“不试图绕过 AI 检测器”，这一点比营销话术更重要。
