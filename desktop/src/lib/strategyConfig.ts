export type StrategyConfig = Record<string, unknown>

export interface StrategySummary {
  positioning: string
  directions: string[]
  audience: string[]
}

export interface StrategyFormValues {
  positioning: string
  directions: string
  audience: string
}

function objectOf(value: unknown): StrategyConfig {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? { ...(value as StrategyConfig) }
    : {}
}

function textOf(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return ''
}

function splitText(value: string): string[] {
  return value
    .split(/[，,、\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function textList(value: unknown): string[] {
  if (typeof value === 'string') return splitText(value)
  if (!Array.isArray(value)) return []
  return value.map(textOf).filter(Boolean)
}

export function summarizeStrategy(config: StrategyConfig): StrategySummary {
  const compact = objectOf(config.strategy_config_for_system)
  const rawPositioning = config.positioning
  const positioningObject = objectOf(rawPositioning)
  const positioning =
    textOf(rawPositioning) ||
    textOf(positioningObject.one_liner) ||
    textOf(positioningObject.promise) ||
    textOf(positioningObject.metaphor) ||
    textOf(compact.positioning)

  const pillarNames = Array.isArray(config.pillars)
    ? config.pillars.map((item) => textOf(objectOf(item).name)).filter(Boolean)
    : []
  const directions = Array.from(
    new Set([
      ...pillarNames,
      ...textList(compact.content_directions),
      ...textList(config.content_directions),
    ]),
  )

  const audienceObject = objectOf(config.audience)
  const compactAudience = textList(compact.target_audience).join('，')
  const flatAudience = textList(config.target_audience).join('，')
  const audienceText = compactAudience || flatAudience || textOf(audienceObject.primary)

  return {
    positioning,
    directions,
    audience: splitText(audienceText),
  }
}

export function mergeStrategyForm(
  base: StrategyConfig | null,
  form: StrategyFormValues,
): StrategyConfig {
  const next: StrategyConfig = base ? (JSON.parse(JSON.stringify(base)) as StrategyConfig) : {}
  const positioning = form.positioning.trim()
  const directions = splitText(form.directions)
  const audience = splitText(form.audience)

  const isStructured =
    Boolean(objectOf(next.positioning).one_liner) ||
    'account' in next ||
    'pillars' in next ||
    'voice' in next ||
    'audience' in next

  if (!isStructured) {
    return {
      ...next,
      positioning,
      content_directions: directions,
      target_audience: audience,
    }
  }

  if (next.positioning && typeof next.positioning === 'object' && !Array.isArray(next.positioning)) {
    next.positioning = { ...objectOf(next.positioning), one_liner: positioning }
  } else if ('positioning' in next) {
    next.positioning = positioning
  }

  const compact = objectOf(next.strategy_config_for_system)
  if (Object.keys(compact).length) {
    compact.positioning = positioning
    compact.content_directions = directions
    compact.target_audience = Array.isArray(compact.target_audience)
      ? audience
      : audience.join('，')
    next.strategy_config_for_system = compact
  }

  const fullAudience = objectOf(next.audience)
  if ('audience' in next) {
    fullAudience.primary = audience.join('，')
    next.audience = fullAudience
  }

  if (directions.length || 'pillars' in next) {
    const existing = Array.isArray(next.pillars) ? next.pillars : []
    const byName = new Map(
      existing
        .map((item) => objectOf(item))
        .filter((item) => textOf(item.name))
        .map((item) => [textOf(item.name), item] as const),
    )
    const share = Number((1 / directions.length).toFixed(4))
    next.pillars = directions.map((name, index) => {
      const previous = byName.get(name)
      return previous
        ? { ...previous, id: textOf(previous.id) || `p${index + 1}`, name }
        : { id: `p${index + 1}`, name, rule: '', share }
    })
  }

  return next
}
