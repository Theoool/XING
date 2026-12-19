import { describe, expect, it } from 'vitest'

import { mergeStrategyForm, summarizeStrategy } from './strategyConfig'

const structured = {
  account: { name: '云中旧时', genre: '个人随笔' },
  positioning: {
    one_liner: '一个中年人的槽边观察。',
    promise: '不给答案，给一个准确的说法。',
  },
  strategy_config_for_system: {
    positioning: '旧的精简定位',
    content_directions: ['吃', '日常现场'],
    target_audience: '30-45 岁城市读者',
  },
  audience: { primary: '30-45 岁城市读者，受过较好教育' },
  pillars: [
    { name: '吃', rule: '食物是引子', share: 0.15 },
    { name: '日常现场', rule: '有具体画面', share: 0.3 },
  ],
  voice: { syntax: '短句为主' },
}

describe('strategyConfig', () => {
  it('summarizes structured configs without rendering [object Object]', () => {
    const summary = summarizeStrategy(structured)
    expect(summary.positioning).toBe('一个中年人的槽边观察。')
    expect(summary.directions).toEqual(['吃', '日常现场'])
    expect(summary.audience).toEqual(['30-45 岁城市读者'])
  })

  it('preserves structured fields while applying the simple form', () => {
    const merged = mergeStrategyForm(structured, {
      positioning: '凌晨在槽边抬头。',
      directions: '吃，旧事',
      audience: '城市读者，中年读者',
    })
    expect(merged.account).toEqual({ name: '云中旧时', genre: '个人随笔' })
    expect(merged.voice).toEqual({ syntax: '短句为主' })
    expect(merged.positioning).toEqual({
      one_liner: '凌晨在槽边抬头。',
      promise: '不给答案，给一个准确的说法。',
    })
    expect(merged.audience).toEqual({ primary: '城市读者，中年读者' })
    expect(merged.pillars).toEqual([
      { id: 'p1', name: '吃', rule: '食物是引子', share: 0.15 },
      { id: 'p2', name: '旧事', rule: '', share: 0.5 },
    ])
    expect((merged.strategy_config_for_system as Record<string, unknown>).positioning).toBe(
      '凌晨在槽边抬头。',
    )
  })

  it('keeps the flat API shape for new strategies', () => {
    expect(
      mergeStrategyForm(null, {
        positioning: 'AI 产品观察',
        directions: 'AI 采用率，可撤销性',
        audience: '产品负责人',
      }),
    ).toEqual({
      positioning: 'AI 产品观察',
      content_directions: ['AI 采用率', '可撤销性'],
      target_audience: ['产品负责人'],
    })
  })
})
