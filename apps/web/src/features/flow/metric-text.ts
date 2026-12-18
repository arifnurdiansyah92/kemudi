import type { useFormat } from '@/i18n/format'
import type { useTranslation } from 'react-i18next'
import type { Metric, MetricKey } from '@/lib/pod/types'

type T = ReturnType<typeof useTranslation<['flow', 'pod', 'common']>>['t']
type F = ReturnType<typeof useFormat>

export function metricValue(
  t: T,
  format: F,
  metric: Pick<Metric, 'unit'>,
  value: number | null
): string {
  if (value === null) return '-'
  const n = format.number(value, { maximumFractionDigits: 1 })
  return metric.unit === 'percent'
    ? `${n}%`
    : metric.unit === 'score'
      ? n
      : t(`unit.${metric.unit}`, { n })
}

/** What stands behind a number, in one line. */
export function metricNote(t: T, format: F, key: MetricKey, m: Metric): string {
  const n = (v: number) => format.number(v, { maximumFractionDigits: 1 })
  const parts: string[] = []
  if (key === 'lead_time') {
    if (m.n > 0 && m.n < 5) parts.push((m.values ?? []).map(n).join(', '))
    if (m.stopped) parts.push(t('note.stopped', { count: m.stopped }))
    const open = Array.isArray(m.open) ? m.open : []
    if (open.length)
      parts.push(t('note.open', { count: open.length, oldest: open[0] }))
  }
  if (key === 'review_wait' && m.unreviewed)
    parts.push(t('note.unreviewed', { count: m.unreviewed }))
  if (key === 'failure_rate' && m.n)
    parts.push(t('note.failed', { failed: m.failed, count: m.n }))
  if (key === 'rework' && m.n)
    parts.push(t('note.again', { again: m.again, count: m.n }))
  if (key === 'cr_documented' && m.n)
    parts.push(t('note.documented', { late: m.late, outside: m.outside }))
  if (key === 'client_latency' && m.over)
    parts.push(t('note.over', { count: m.over }))
  if (key === 'bus_factor' && m.single)
    parts.push(t('note.single', { count: m.single }))
  if (key === 'pulse' && m.n > 1 && m.first !== null && m.first !== undefined)
    parts.push(t('note.first', { value: n(m.first) }))
  return parts.filter(Boolean).join(' · ')
}
