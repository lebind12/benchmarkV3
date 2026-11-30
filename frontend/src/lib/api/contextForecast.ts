import { z } from 'zod'

export const CONTEXT_FORECAST_WORKFLOW = 'section_ai_forecast_context'

const score = z.number().int().nonnegative()
const time = z.string().datetime({ offset: true })
const articleLink = z.string().url().refine((url) => /^https?:\/\//i.test(url))
const source = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('article'), label: z.string(), url: articleLink, published_at: time.nullish() }),
  z.object({ kind: z.literal('standings'), label: z.string(), as_of: time }),
  z.object({
    kind: z.literal('results'),
    label: z.string(),
    matches: z.array(z.object({
      date: time, home: z.string(), away: z.string(), home_score: score, away_score: score,
    })).min(1),
  }),
])
const claim = z.object({ text: z.string().min(1), source })
const card = z.object({
  one_liner: claim.nullable(),
  context: z.array(claim),
  standings: z.array(z.object({
    side: z.enum(['home', 'away']), rank: z.number().int().positive(),
    points: z.number().int(), as_of: time,
  })),
  reasons: z.array(claim),
})
const forecastSchema = z.object({
  score: z.string().regex(/^\d+-\d+$/).nullable(),
  context_card: z.discriminatedUnion('version', [
    card.extend({ version: z.literal('context-card-1') }),
    card.extend({
      version: z.literal('context-card-2'),
      outlook: z.array(z.object({ text: z.string().min(1), evidence_numbers: z.array(z.number().int().positive()).min(1) })),
      limitations: z.array(z.string()),
      context_topic: z.enum(['table_stakes', 'advancement', 'reunion', 'rivalry']).nullable().optional(),
    }),
  ]),
})

export type ContextForecast = z.infer<typeof forecastSchema>

export function readContextForecast(value: unknown): ContextForecast | null {
  const result = forecastSchema.safeParse(value)
  return result.success ? result.data : null
}
