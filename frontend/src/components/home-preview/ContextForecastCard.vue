<script setup lang="ts">
import { computed, useId } from 'vue'
import type { ContextForecast } from '@/lib/api/contextForecast'
import InlineEmphasis from '@/features/match-preview/InlineEmphasis.vue'

type Team = { name: string; badge_url: string | null }
const props = defineProps<{ forecast: ContextForecast; home: Team; away: Team }>()
const card = computed(() => props.forecast.context_card)
const outlookCard = computed(() => card.value.version === 'context-card-2' ? card.value : null)
const cardId = useId()
const teams = computed(() => [props.home, props.away])
const digits = computed(() => props.forecast.score?.split('-'))
const dateFormat = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: 'long', day: 'numeric',
})
const standingPair = computed(() => {
  const home = card.value.standings.find((row) => row.side === 'home')
  const away = card.value.standings.find((row) => row.side === 'away')
  return home && away && home.as_of === away.as_of ? [home, away] : []
})

const pointsScenario = /^[^,.!?]+(?:위해|하려면)\s+(?:(?:최소|반드시)\s+)?승점\s*\d+점(?:이|을)?\s*(?:확보해야 합니다|얻어야 합니다|따내야 합니다|필요합니다)[.?!]?$/u
const advancement = /(?:승자|승리한 팀|이긴 팀|승리하면)[^.!?]*(?:준결승|결승|다음 라운드|다음 단계)[^.!?]*진출/u
const topicLabels = {
  table_stakes: '승점의 의미',
  advancement: '진출 조건',
  reunion: '친정팀과의 재회',
  rivalry: '라이벌전',
}
const contextBadge = computed(() => {
  const topic = outlookCard.value?.context_topic
  if (topic !== undefined) return topic ? topicLabels[topic] : null
  if (standingPair.value.length) return '승점의 의미'
  return card.value.context.some(({ text }) => advancement.test(text)) ? '진출 조건' : null
})

const contextTexts = computed(() => card.value.context.flatMap(({ text, source }) => {
  if (source.kind !== 'standings') return [text]
  const standings = standingPair.value.filter((row) =>
    row.as_of === source.as_of
    && new RegExp(`\\b${row.rank}위.*승점\\s*${row.points}(?!\\d)`, 'u').test(source.label),
  )
  if (!standings.length) return [text]

  const snapshots = standings.map((standing) => ({
    prefix: new RegExp(
      `^(?:현재\\s+)?(?:리그\\s+)?${standing.rank}위\\s*\\(\\s*승점\\s*${standing.points}점?\\s*\\)\\s*(?:에\\s*(?:위치한|자리한|있는)\\s*|로\\s*)?`,
      'u',
    ),
    sentence: new RegExp(
      `^(?:[^,.!?]+(?:은|는|이|가)\\s+)?(?:현재\\s+)?(?:리그\\s+)?${standing.rank}위\\s*(?:[·,]|이며|이고|로)\\s*승점\\s*${standing.points}점?(?:입니다|이다|을 기록 중입니다)?[.!?]?$`,
      'u',
    ),
  }))
  const sentences = text.match(/[^.!?]+[.!?]?/gu) ?? [text]
  const remaining = sentences.flatMap((sentence) => {
    const trimmed = sentence.trim()
    if (snapshots.some((snapshot) => snapshot.sentence.test(trimmed))) return []
    const withoutSnapshot = snapshots.reduce((line, snapshot) => line.replace(snapshot.prefix, ''), trimmed)
    return withoutSnapshot !== trimmed && pointsScenario.test(withoutSnapshot) ? [] : [withoutSnapshot]
  }).join(' ').trim()
  return remaining ? [remaining] : []
}))
</script>

<template>
  <section class="context-preview" aria-label="경기 맥락 프리뷰" data-testid="context-forecast-card">
    <div class="context-preview__hero">
      <div class="context-preview__match">
        <div>
          <img v-if="home.badge_url" class="context-preview__crest" :src="home.badge_url" :alt="home.name + ' 엠블럼'">
          <strong>{{ home.name }}</strong><small>홈</small>
        </div>
        <div v-if="digits">
          <small class="context-preview__score-label">AI 예상 스코어</small>
          <b class="context-preview__score">{{ digits.join(' : ') }}</b>
        </div>
        <div v-else><small>예상 스코어 없음</small></div>
        <div>
          <img v-if="away.badge_url" class="context-preview__crest" :src="away.badge_url" :alt="away.name + ' 엠블럼'">
          <strong>{{ away.name }}</strong><small>원정</small>
        </div>
      </div>
      <div v-if="card.one_liner" class="context-preview__one-line">
        <h2>한 줄 프리뷰</h2>
        <p><InlineEmphasis :text="card.one_liner.text" /></p>
      </div>
    </div>
    <div :class="{ 'context-preview__columns': outlookCard }" :data-testid="outlookCard ? 'context-card-columns' : undefined">
      <section v-if="card.context.length || standingPair.length" class="context-preview__context" :data-testid="outlookCard ? 'context-stakes' : undefined">
        <div class="context-preview__context-header">
          <h2>경기의 맥락</h2>
          <span v-if="contextBadge" class="context-preview__badge">{{ contextBadge }}</span>
        </div>
        <p v-for="text in contextTexts" :key="text">
          <InlineEmphasis :text="text" />
        </p>
        <ul v-if="standingPair.length" class="context-preview__standings">
          <li v-for="(standing, index) in standingPair" :key="standing.side">
            <strong>{{ teams[index]?.name }}</strong>
            <b>{{ standing.rank }}위 · 승점 {{ standing.points }}</b>
          </li>
        </ul>
      </section>
      <section v-if="outlookCard" class="context-preview__pane" data-testid="context-outlook">
        <h2>AI 경기 전망</h2>
        <p v-for="paragraph in outlookCard.outlook" :key="paragraph.text">
          <InlineEmphasis :text="paragraph.text" />
          <span class="context-preview__citations">
            <a v-for="number in paragraph.evidence_numbers" :key="number"
              :href="`#${cardId}-reason-${number}`" :aria-label="`스코어 근거 ${number}번 보기`">[{{ number }}]</a>
          </span>
        </p>
      </section>
    </div>
    <section v-if="card.reasons.length" class="context-preview__forecast"
      :class="{ 'context-preview__pane': outlookCard }" :data-testid="outlookCard ? 'context-score-evidence' : undefined">
      <h2 v-if="outlookCard">{{ digits ? `예상 스코어 ${digits.join(':')}의 근거` : '예상 스코어 검토 근거' }}</h2>
      <h2 v-else>AI 경기 전망</h2>
      <ol :class="outlookCard ? 'context-preview__numbered' : 'context-preview__reasons'">
        <li v-for="(claim, index) in card.reasons" :id="outlookCard ? `${cardId}-reason-${index + 1}` : undefined" :key="claim.text">
          <p><InlineEmphasis :text="claim.text" /></p>
          <a v-if="claim.source.kind === 'article'" :href="claim.source.url" target="_blank" rel="noreferrer noopener">{{ claim.source.label }}</a>
          <details v-else-if="claim.source.kind === 'results'">
            <summary>{{ outlookCard ? '경기 기록 상세' : claim.source.label }}</summary>
            <ul>
              <li v-for="match in claim.source.matches" :key="match.date + match.home">
                {{ dateFormat.format(new Date(match.date)) }} · {{ match.home }} {{ match.home_score }}–{{ match.away_score }} {{ match.away }}
              </li>
            </ul>
          </details>
          <small v-else>{{ claim.source.label }}</small>
        </li>
      </ol>
    </section>
    <ul v-if="outlookCard?.limitations.length" class="context-preview__limits" aria-label="자료 한계">
      <li v-for="limitation in outlookCard.limitations" :key="limitation">{{ limitation }}</li>
    </ul>
  </section>
</template>

<style scoped>
.context-preview {
  --card: #121824;
  --surface: #171f2c;
  --border: #293549;
  --score-start: #1b293b;
  --score-end: #141d2b;
  --text: #e7ecf5;
  --muted: #aabbd0;
  --accent: #abcdfb;
  color-scheme: dark;
  background: var(--card);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: clamp(12px, 3vw, 24px);
  margin: 16px 0;
  line-height: 1.65;
  overflow-wrap: anywhere;
  word-break: keep-all;
}
.context-preview h2 { margin: 0 0 8px; font-weight: 750; font-size: 18px; }
.context-preview p { margin: 0; }
.context-preview p + p { margin-top: 6px; }
.context-preview small { display: block; color: var(--muted); }
.context-preview a, .context-preview summary { color: var(--accent); text-underline-offset: 3px; overflow-wrap: anywhere; }
.context-preview summary { cursor: pointer; }
.context-preview :is(a, summary):focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.context-preview__hero {
  padding: clamp(12px, 3vw, 22px);
  border: 1px solid var(--border);
  border-radius: 12px;
  background: linear-gradient(115deg, var(--score-start), var(--score-end));
}
.context-preview__match {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.13fr) minmax(0, 1fr);
  align-items: center;
  gap: 6px;
  text-align: center;
}
.context-preview__crest { width: clamp(52px, 8vw, 75px); height: clamp(52px, 8vw, 75px); object-fit: contain; margin: 0 auto 6px; }
.context-preview__score { display: block; font-size: clamp(33px, 6vw, 60px); line-height: 1.2; white-space: nowrap; font-variant-numeric: tabular-nums; }
.context-preview__score-label { color: var(--accent); font-weight: 700; }
.context-preview__one-line { border-top: 1px solid var(--border); margin-top: 12px; padding-top: 12px; }
.context-preview__one-line h2 { font-size: 13px; color: var(--accent); margin-bottom: 4px; }
.context-preview__context { background: var(--surface); margin-top: 18px; padding: clamp(12px, 3vw, 20px); border-radius: 10px; border: 1px solid var(--border); }
.context-preview__context-header { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.context-preview__badge { background: #392d24; color: #ffcc99; border-radius: 5px; padding: 2px 8px; font-size: 12px; font-weight: 700; }
.context-preview__standings { margin: 10px 0 0; padding: 0; list-style: none; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.context-preview__standings li { background: #111927; border-radius: 8px; padding: 8px 10px; min-width: 0; }
.context-preview__standings b { display: block; color: var(--accent); }
.context-preview__forecast { margin-top: 20px; }
.context-preview__reasons { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.context-preview__reasons > li { border: 1px solid var(--border); background: var(--surface); padding: 12px; border-radius: 9px; }
.context-preview__reasons :is(a, details, small) { display: block; margin-top: 8px; font-size: 13px; }
.context-preview__reasons details ul { padding-left: 16px; margin: 4px 0 0; }
.context-preview__columns { margin-top: 14px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.context-preview__pane { background: var(--surface); padding: clamp(12px, 3vw, 20px); border-radius: 10px; border: 1px solid var(--border); min-width: 0; }
.context-preview__columns .context-preview__context { margin: 0; min-width: 0; }
.context-preview__citations { display: inline-flex; gap: 4px; margin-inline-start: 5px; font-size: .8em; }
.context-preview__forecast.context-preview__pane { margin-top: 14px; }
.context-preview__numbered { margin: 0; padding-left: 1.75em; }
.context-preview__numbered > li { padding: 10px 0; scroll-margin: 16px; }
.context-preview__numbered > li + li { border-top: 1px solid var(--border); }
.context-preview__numbered > li::marker { color: var(--accent); font-weight: 700; }
.context-preview__numbered > li:target { outline: 1px solid var(--accent); outline-offset: 4px; }
.context-preview__numbered :is(a, details, small) { display: block; margin-top: 4px; font-size: 13px; }
.context-preview__numbered details ul { padding-left: 16px; margin: 4px 0 0; }
.context-preview__limits { padding-left: 1.5em; margin-bottom: 0; color: var(--muted); font-size: 13px; }
@media (max-width: 620px) {
  .context-preview__columns { grid-template-columns: minmax(0, 1fr); }
  .context-preview__reasons { grid-template-columns: minmax(0, 1fr); }
}
</style>
