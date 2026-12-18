import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import type { CardView, PodCard, Signal } from '@/lib/pod/types'
import { cn } from '@/lib/utils'
import { factsOf, signalText } from './signal-text'

/** The dot carries the colour; the words stay ink, which amber text on paper
 * would not be readable enough for. */
export function SignalLine({
  signal,
  className,
}: {
  signal: Signal
  className?: string
}) {
  const { t } = useTranslation(['pod', 'common'])
  return (
    <span
      className={cn(
        'inline-flex items-baseline gap-1.5 text-xs font-medium',
        className
      )}
    >
      <Dot level={signal.level} />
      <span>{signalText(t, signal)}</span>
    </span>
  )
}

export function Dot({
  level,
  className,
}: {
  level: 'red' | 'amber' | 'ok' | 'none'
  className?: string
}) {
  return (
    <span
      aria-hidden='true'
      className={cn(
        'size-2 shrink-0 rounded-full',
        level === 'red' && 'bg-destructive',
        level === 'amber' && 'bg-warning',
        level === 'ok' && 'bg-success',
        level === 'none' && 'bg-muted-foreground/40',
        className
      )}
    />
  )
}

export function Facts({
  view,
  card,
  className,
}: {
  view: CardView | undefined
  card: Pick<PodCard, 'fields' | 'due_date'> | undefined
  className?: string
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const facts = factsOf(t, (d) => format.date(d, 'dayMonth'), view, card)
  if (!facts.length) return null
  return (
    <span
      className={cn('text-xs text-muted-foreground tabular-nums', className)}
    >
      {facts.join(' · ')}
    </span>
  )
}
