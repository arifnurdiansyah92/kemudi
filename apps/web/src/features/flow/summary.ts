import type { useFormat } from '@/i18n/format'
import type { useTranslation } from 'react-i18next'
import { METRICS, type Scorecard } from '@/lib/pod/types'
import { metricNote, metricValue } from './metric-text'

/** The one-page summary for the PMO, as text to paste. */
export function summaryText(
  t: ReturnType<typeof useTranslation<['flow', 'pod', 'common']>>['t'],
  format: ReturnType<typeof useFormat>,
  card: Scorecard
): string {
  const { period } = card
  const lines = [
    t('summary.title', {
      cluster: card.cluster.name,
      range: format.dateRange(period.start, period.end),
    }),
    '',
    ...METRICS.map((key) => {
      const m = card.metrics[key]
      const value =
        m.value === null ? t('noData') : metricValue(t, format, m, m.value)
      const status =
        m.status === 'stop'
          ? t(`stop.${m.why}` as 'stop.under_80')
          : t(`status.${m.status}`)
      const rest = [
        m.target !== null &&
          t('summary.target', { value: metricValue(t, format, m, m.target) }),
        m.baseline !== null &&
          t('summary.baseline', {
            value: metricValue(t, format, m, m.baseline),
          }),
        m.value !== null && status,
        metricNote(t, format, key, m),
      ].filter(Boolean)
      return `- ${t(`metric.${key}`)}: ${value}${rest.length ? ` (${rest.join('; ')})` : ''}`
    }),
    '',
    t(`rule.says.${card.rule.says}`),
  ]
  return lines.join('\n')
}
