# IP 测试卡（ip_cards）

给「IP 风格成稿 / 脚本 / 文案」评测用的**人格与语体规格**。一张卡 = 一个可被写进工作区
`ip_profiles` + `creator_voices` 的虚构测试人格。

- **不存原文**：卡里不摘录任何受版权保护的长文。`exemplars` 是**按公开风格仿写**的锚点
  （不是原句），只用来把句长、节奏、叙事距离说清楚。
- **一张卡只测一种体裁**：`content_type` 取 `ARTICLE`（公众号长文）/ `VIDEO_SCRIPT`
  （口播稿）/ `POST`（小红书短图文）/ `DIALOGUE`（对话稿，连麦 / 访谈整理）。
- **题目是我们自己的**：`topics` 是为这次评测新写的原创题目，不复用对方的原题。

## 现有四张卡（2026-12-26）

| 卡 | 平台 | 体裁 | 一句话 |
|---|---|---|---|
| `banfo.json` | 微信公众号 | `ARTICLE` | 半佛仙人：暴躁吐槽、讲账、掀桌 |
| `xiaolinshuo.json` | B 站 / 抖音 | `VIDEO_SCRIPT` | 小Lin说：语速快、比喻多、像唠嗑 |
| `xushiyu.json` | 小红书 | `POST` | 深夜徐老师：闺蜜夜聊、先共情再给动作 |
| `longfei.json` | 抖音（直播连麦切片） | `DIALOGUE` | 龙飞律师：连麦问答、强冲突、先问房本再问退路 |

## 字段

```jsonc
{
  "schema": "ip-card.v1",
  "id": "banfo",                    // 也是评测 workspace 的名字后缀
  "display_name": "半佛仙人",         // -> ip_profiles.display_name
  "platform": "微信公众号",
  "content_type": "ARTICLE",        // 这张卡只测这一种体裁
  "headline": "...",                // -> ip_profiles.headline
  "positioning": "...",             // -> ip_profiles.positioning
  "domain": "...",                  // -> ip_profiles.domain
  "target_audience": "...",         // -> ip_profiles.target_audience
  "audience_pain": "...",           // -> ip_profiles.audience_pain
  "differentiation": "...",         // -> ip_profiles.differentiation
  "bio": "...",                     // -> ip_profiles.bio
  "voice": {
    "tone": "...",                  // 语气（会进风格段）
    "habits": ["..."],               // 表达习惯（confidence >= 0.4 时才渲染）
    "banned": ["..."],               // 禁用词（硬约束）
    "avoid_patterns": ["..."]        // 少用的句式
  },
  "exemplars": [                     // 语感参照；单条 <= 400 字，装配时截到 260 字
    {"role": "OPENING", "text": "..."},
    {"role": "TRANSITION", "text": "..."},
    {"role": "CLOSING", "text": "..."},
    {"role": "TITLE_SET", "text": "..."}
  ],
  "metrics_target": {                // 手估区间，只用于观察，不作门禁
    "source": "hand-estimated（未经原语料校准）",
    "ranges": {"sentence.mean": [12, 24], "...": [0, 1]}
  },
  "topics": [                        // 本次评测的原创题目（每条 = 一次 editorial run）
    {
      "slug": "banfo-ai-customer-service",
      "title": "...",
      "angle": "...",
      "audience": "...",
      "must_cover": ["...", "...", "..."],
      "source_hint": "..."
    }
  ]
}
```

## 约定

1. **风格段预算 900 token（约 900 个汉字）**：`habits` + `banned` + `avoid_patterns` + `tone`
   + `exemplars` 会被 `xing.style.context.render` 按顺序装，装不下就整段丢弃。
   改卡后请用 `scripts/eval/eval_ip_voice.py --dry-run` 看实际渲染出来的段落。
2. `metrics_target` 是**手估**的：第一次真跑之后用生成稿的实测值回填，才有校准意义。
3. 需要新卡时复制一份改 `id`、`display_name`、`content_type`，跑 `--dry-run` 校验。
4. 这些卡只是**测试资产**，不代表任何真实作者的授权；只做内部评测，不对外发布生成稿。
