import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  failed,
  podErrorText,
  useClusterAction,
  useScorecard,
  useSnapshot,
  useSnapshots,
} from '@/lib/pod/queries'
import { METRICS, type Scorecard } from '@/lib/pod/types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { selectClass } from '@/features/pod/form-utils'
import { Dot } from '@/features/pod/signals'
import { metricNote, metricValue } from './metric-text'
import { Block } from './now'
import { NumbersDialog } from './numbers-dialog'
import { summaryText } from './summary'

const LEVEL = {
  stop: 'red',
  off: 'amber',
  ok: 'ok',
  open: 'none',
  none: 'none',
} as const
const ORDER = ['stop', 'off', 'open', 'ok', 'none']

/** The monthly flow review: eight metrics, the worst first, what the
 * go/no-go rule says, and where the days went. About the cluster's flow,
 * never about a pod or a person. */
export function ReviewTab({ clusterId }: { clusterId: number }) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const live = useScorecard(clusterId)
  const snapshots = useSnapshots(clusterId)
  const [picked, setPicked] = useState<number | null>(null)
  const kept = useSnapshot(clusterId, picked)
  const format = useFormat()
  const action = useClusterAction(clusterId)
  const [editing, setEditing] = useState(false)
  const [label, setLabel] = useState<string | null>(null)

  if (!live.data)
    return live.isError ? (
      <p role='alert' className='text-sm text-destructive'>
        {podErrorText(live.error)}
      </p>
    ) : (
      <Skeleton className='h-80 w-full' />
    )
  const card = picked ? kept.data?.data : live.data
  return (
    <div className='grid gap-8'>
      <div className='flex flex-wrap items-center gap-3'>
        <p className='text-sm text-muted-foreground'>
          {card &&
            t('period', {
              range: format.dateRange(card.period.start, card.period.end),
            })}
          {card?.period.week
            ? `, ${t('week', { week: card.period.week })}`
            : ''}
        </p>
        <span className='ms-auto flex flex-wrap items-center gap-2'>
          {!!snapshots.data?.length && (
            <select
              value={picked ?? ''}
              aria-label={t('snapshot.pick')}
              className={cn(selectClass, 'h-8 w-auto')}
              onChange={(e) => setPicked(Number(e.target.value) || null)}
            >
              <option value=''>{t('snapshot.live')}</option>
              {snapshots.data.map((s) => (
                <option key={s.id} value={s.id} disabled={!s.may_open}>
                  {`${s.label}, ${format.date(s.at)}`}
                  {!s.may_open && ` (${t('snapshot.closed')})`}
                </option>
              ))}
            </select>
          )}
          {live.data.may_edit && !picked && (
            <>
              <Button
                size='sm'
                variant='outline'
                onClick={() => setEditing(true)}
              >
                {t('numbers.open')}
              </Button>
              <Button size='sm' variant='outline' onClick={() => setLabel('')}>
                {t('snapshot.take')}
              </Button>
            </>
          )}
          <Button
            size='sm'
            variant='outline'
            disabled={!card}
            onClick={async () => {
              await navigator.clipboard.writeText(summaryText(t, format, card!))
              toast.success(t('common:status.copied'))
            }}
          >
            {t('summary.copy')}
          </Button>
        </span>
      </div>
      {label !== null && (
        <form
          className='flex flex-wrap items-end gap-2'
          onSubmit={(e) => {
            e.preventDefault()
            action.mutate(
              { method: 'POST', path: 'snapshots', body: { label } },
              {
                onSuccess: () => {
                  toast.success(t('snapshot.saved'))
                  setLabel(null)
                },
                onError: failed,
              }
            )
          }}
        >
          <label className='grid gap-1.5 text-sm font-medium'>
            {t('snapshot.name')}
            <Input
              autoFocus
              value={label}
              placeholder={t('snapshot.example')}
              className='w-64 font-normal'
              onChange={(e) => setLabel(e.target.value)}
            />
          </label>
          <Button
            type='submit'
            disabled={label.trim().length < 2 || action.isPending}
          >
            {t('common:actions.save')}
          </Button>
          <Button type='button' variant='ghost' onClick={() => setLabel(null)}>
            {t('common:actions.cancel')}
          </Button>
        </form>
      )}
      {!card ? (
        <Skeleton className='h-80 w-full' />
      ) : (
        <>
          <MetricTable card={card} />
          <Rule card={card} />
          <WhereTheDaysWent card={card} />
          <Watched card={card} />
        </>
      )}
      {editing && (
        <NumbersDialog
          clusterId={clusterId}
          card={live.data}
          onClose={() => setEditing(false)}
        />
      )}
    </div>
  )
}

function MetricTable({ card }: { card: Scorecard }) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const format = useFormat()
  const keys = [...METRICS].sort(
    (a, b) =>
      ORDER.indexOf(card.metrics[a].status) -
      ORDER.indexOf(card.metrics[b].status)
  )
  return (
    <div className='overflow-x-auto rounded-lg border bg-card'>
      <table className='w-full min-w-2xl text-sm'>
        <thead>
          <tr className='border-b text-xs text-muted-foreground'>
            <th className='px-4 py-2 text-start font-medium'>
              {t('table.metric')}
            </th>
            <th className='px-4 py-2 text-end font-medium'>{t('table.now')}</th>
            <th className='px-4 py-2 text-end font-medium'>
              {t('table.target')}
            </th>
            <th className='px-4 py-2 text-end font-medium'>
              {t('table.baseline')}
            </th>
            <th className='px-4 py-2 text-start font-medium'>
              {t('table.signal')}
            </th>
          </tr>
        </thead>
        <tbody className='divide-y'>
          {keys.map((key) => {
            const m = card.metrics[key]
            const note = metricNote(t, format, key, m)
            return (
              <tr key={key}>
                <th
                  scope='row'
                  className='px-4 py-2.5 text-start align-top font-medium'
                >
                  {t(`metric.${key}`)}
                  <span className='block text-xs font-normal text-muted-foreground'>
                    {t(`how.${key}`)}
                  </span>
                </th>
                <td className='px-4 py-2.5 text-end align-top whitespace-nowrap tabular-nums'>
                  {m.value === null ? (
                    <span className='text-muted-foreground'>{t('noData')}</span>
                  ) : (
                    <>
                      <span className='font-semibold'>
                        {metricValue(t, format, m, m.value)}
                      </span>
                      <span className='block text-xs text-muted-foreground'>
                        {t('table.n', { n: m.n })}
                      </span>
                    </>
                  )}
                </td>
                <td className='px-4 py-2.5 text-end align-top whitespace-nowrap text-muted-foreground tabular-nums'>
                  {m.target === null
                    ? '-'
                    : t(
                        key === 'cr_documented' ||
                          key === 'bus_factor' ||
                          key === 'pulse'
                          ? 'atLeast'
                          : 'atMost',
                        { value: metricValue(t, format, m, m.target) }
                      )}
                </td>
                <td className='px-4 py-2.5 text-end align-top whitespace-nowrap text-muted-foreground tabular-nums'>
                  {metricValue(t, format, m, m.baseline)}
                </td>
                <td className='px-4 py-2.5 align-top'>
                  <span className='flex items-baseline gap-2'>
                    <Dot level={LEVEL[m.status]} className='relative top-px' />
                    {m.status === 'stop'
                      ? t(`stop.${m.why}` as 'stop.under_80')
                      : t(`status.${m.status}`)}
                  </span>
                  {note && (
                    <span className='ms-4 block text-xs text-muted-foreground'>
                      {note}
                    </span>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** The rule agreed before the data came in. Kemudi reads it out;
 * the people in the meeting decide. */
function Rule({ card }: { card: Scorecard }) {
  const { t } = useTranslation('flow')
  const { rule } = card
  const conditions = ['lead_better', 'no_stop', 'two_pods'] as const
  return (
    <Block title={t('rule.title')}>
      <div className='grid gap-3 rounded-lg border bg-card p-4 text-sm'>
        <p>{t(`rule.says.${rule.says}`)}</p>
        <ul className='grid gap-1.5'>
          {conditions.map((c) => {
            const ok = rule.conditions[c]
            return (
              <li key={c} className='flex items-baseline gap-2'>
                <Dot
                  level={ok === null ? 'none' : ok ? 'ok' : 'amber'}
                  className='relative top-px'
                />
                {t(`rule.${c}`)}
                <span className='text-muted-foreground'>
                  {t(
                    ok === null ? 'rule.unknown' : ok ? 'rule.yes' : 'rule.no'
                  )}
                </span>
              </li>
            )
          })}
        </ul>
        <p className='text-xs text-muted-foreground'>{t('rule.note')}</p>
      </div>
    </Block>
  )
}

const PARTS = [
  ['build', 'bg-flow-build'],
  ['review', 'bg-flow-review'],
  ['client', 'bg-flow-client'],
] as const

/** One thin bar per finished bet on a shared scale, beside its figures: which
 * wait is worth shortening. */
function WhereTheDaysWent({ card }: { card: Scorecard }) {
  const { t } = useTranslation('flow')
  const format = useFormat()
  const rows = card.extra.where.filter((r) => r.build + r.review + r.client > 0)
  if (!rows.length) return null
  const longest = Math.max(...rows.map((r) => r.build + r.review + r.client))
  const n = (v: number) => format.number(v, { maximumFractionDigits: 1 })
  return (
    <Block title={t('where.title')}>
      <div className='overflow-x-auto rounded-lg border bg-card'>
        <table className='w-full min-w-2xl text-sm'>
          <thead>
            <tr className='border-b text-xs text-muted-foreground'>
              <th className='px-4 py-2 text-start font-medium'>
                {t('where.bet')}
              </th>
              <th className='w-2/5 px-4 py-2 text-start font-medium'>
                {t('where.days')}
              </th>
              {PARTS.map(([key, color]) => (
                <th key={key} className='px-3 py-2 text-end font-medium'>
                  <span className='inline-flex items-center gap-1.5'>
                    <span
                      aria-hidden='true'
                      className={cn('size-2 rounded-[2px]', color)}
                    />
                    {t(`where.${key}`)}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className='divide-y'>
            {rows.map((r) => {
              const total = r.build + r.review + r.client
              return (
                <tr key={r.ref}>
                  <th
                    scope='row'
                    className='max-w-56 truncate px-4 py-2 text-start font-normal'
                  >
                    <span className='text-muted-foreground tabular-nums'>
                      #{r.ref}
                    </span>{' '}
                    {r.subject}
                  </th>
                  <td className='px-4 py-2'>
                    <div
                      className='flex h-3 gap-0.5'
                      style={{ width: `${(total / longest) * 100}%` }}
                      title={PARTS.map(
                        ([key]) => `${t(`where.${key}`)}: ${n(r[key])}`
                      ).join(' · ')}
                    >
                      {PARTS.filter(([key]) => r[key] > 0).map(
                        ([key, color], i, shown) => (
                          <span
                            key={key}
                            className={cn(
                              'h-full min-w-0.5',
                              color,
                              i === shown.length - 1 && 'rounded-e-[4px]'
                            )}
                            style={{ flexGrow: r[key], flexBasis: 0 }}
                          />
                        )
                      )}
                    </div>
                  </td>
                  {PARTS.map(([key]) => (
                    <td key={key} className='px-3 py-2 text-end tabular-nums'>
                      {n(r[key])}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </Block>
  )
}

/** Watched without a target: SLE, throughput and AI spend. */
function Watched({ card }: { card: Scorecard }) {
  const { t } = useTranslation('flow')
  const format = useFormat()
  const { sle, throughput, ai_spend } = card.extra
  const live = throughput.reduce((n, w) => n + w.live, 0)
  return (
    <Block title={t('watched.title')}>
      <dl className='grid gap-3 rounded-lg border bg-card p-4 text-sm sm:grid-cols-3'>
        <div>
          <dt className='text-xs text-muted-foreground'>SLE</dt>
          <dd>
            {sle.days === null
              ? t('watched.noSle', { count: sle.n })
              : t(sle.all ? 'watched.sleAll' : 'watched.sle', {
                  days: sle.days,
                  count: sle.n,
                })}
          </dd>
        </div>
        <div>
          <dt className='text-xs text-muted-foreground'>
            {t('watched.throughput')}
          </dt>
          <dd>
            {throughput.length
              ? t('watched.perWeek', {
                  perWeek: format.number(live / throughput.length, {
                    maximumFractionDigits: 1,
                  }),
                  list: throughput.map((w) => w.live).join(', '),
                })
              : t('noData')}
          </dd>
        </div>
        <div>
          <dt className='text-xs text-muted-foreground'>
            {t('watched.aiSpend')}
          </dt>
          <dd>
            {ai_spend.median === null
              ? t('noData')
              : t('watched.aiMedian', {
                  median: format.rupiah(ai_spend.median),
                  total: format.rupiah(ai_spend.total),
                })}
          </dd>
        </div>
      </dl>
    </Block>
  )
}
