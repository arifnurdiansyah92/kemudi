import type { TFunction } from 'i18next'
import {
  STAGE_NAME,
  type CardView,
  type Clock,
  type PodCard,
  type Signal,
} from '@/lib/pod/types'

type T = TFunction<['pod', 'common']>

/** One sentence for what somebody has to act on. */
export function signalText(t: T, s: Signal): string {
  switch (s.code) {
    case 'blocked':
      return s.days > 0
        ? t('signal.blockedDays', { count: s.days })
        : t('signal.blocked')
    case 'client_late':
      return t('signal.client_late', { day: s.day, sla: s.sla })
    case 'client_remind':
      return t('signal.client_remind', { day: s.day, sla: s.sla })
    case 'review_waiting':
      return t('signal.review_waiting', { hours: Math.round(s.hours) })
    case 'signoff_missing':
      return t(`signal.signoff.${s.state}`)
    case 'gate_unrecorded':
      return t('signal.gate_unrecorded', { gate: s.gate.toUpperCase() })
    case 'past_half':
      return s.total
        ? t('signal.past_half', { passed: s.passed, total: s.total })
        : t('signal.past_half_uncounted')
    case 'age':
      return t('signal.age', {
        days: s.days,
        limit: s.limit,
        stage: STAGE_NAME[s.stage],
      })
    default:
      return t(`signal.${s.code}`)
  }
}

/** "day 4 of 10", "paused at day 6 of 10", "day 6 of 5". */
export function clockText(t: T, clock: Clock | null): string {
  if (!clock || clock.state === 'idle') return ''
  const of = { used: clock.used, total: clock.total ?? 0 }
  if (!clock.total) return t('clock.noSize', of)
  if (clock.state === 'paused') return t('clock.paused', of)
  if (clock.state === 'ended') return t('clock.ended', of)
  return t('clock.running', of)
}

const DATA = {
  'Personal data': 'dataClass.personal',
  'Client-confidential': 'dataClass.confidential',
} as const

/** The muted line of a card: size, clock and tier, then only what is out of
 * the ordinary. */
export function factsOf(
  t: T,
  date: (d: string) => string,
  view: CardView | undefined,
  card: Pick<PodCard, 'fields' | 'due_date'> | undefined
): string[] {
  const f = card?.fields ?? {}
  const kind = view?.kind
  const out: string[] = []
  if (kind === 'small') out.push(t('card.small'))
  const size = view?.clock?.size ?? f.appetite
  if (size && kind !== 'small') out.push(String(size))
  const clock = clockText(t, view?.clock ?? null)
  if (clock) out.push(clock)
  if (f.risk_tier && kind !== 'small')
    out.push(t('card.tier', { tier: f.risk_tier }))
  if (f.service_class === 'Fixed date' && card?.due_date)
    out.push(t('card.fixed', { date: date(card.due_date) }))
  const data = DATA[f.data_class as keyof typeof DATA]
  if (data) out.push(t(data))
  if (
    view?.label &&
    view.label.label !== 'in_baseline' &&
    view.label.label !== 'no_contract'
  )
    out.push(t(`label.${view.label.label}`))
  if (view?.change && !['signed', 'withdrawn'].includes(view.change.state))
    out.push(`CR-${String(view.change.number).padStart(3, '0')}`)
  return out
}
