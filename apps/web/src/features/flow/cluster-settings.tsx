import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  podErrorText,
  useClusterAction,
  useClusterSettings,
} from '@/lib/pod/queries'
import type { ClusterSettings, ClusterWithProjects } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { TextField } from '@/features/pod/form'
import { ClusterEditor } from './cluster-editor'
import { parseHolidays, toText } from './holidays'
import { Block } from './now'
import { usePeople } from './use-people'

/** What the cluster agreed on: people and pods, working days, limits, and the
 * period the scorecard is about. */
export function ClusterSettingsTab({
  cluster,
}: {
  cluster: ClusterWithProjects
}) {
  const { t } = useTranslation('flow')
  const people = usePeople(cluster.projects.map((p) => p.id))
  const settings = useClusterSettings(cluster.id)
  return (
    <div className='grid max-w-3xl gap-10'>
      <Block title={t('people.title')}>
        {cluster.may_edit ? (
          <ClusterEditor
            // Names saved elsewhere show up here again.
            key={JSON.stringify(cluster.pods.map((p) => p.id))}
            cluster={cluster}
            people={people}
          />
        ) : (
          <p className='text-sm text-muted-foreground'>{t('people.onlyDm')}</p>
        )}
      </Block>
      {settings.data ? (
        <Agreements
          // By what it says, not by when it was read: coming back to the tab
          // reads it again, and must not empty a half-filled form.
          key={JSON.stringify(settings.data)}
          clusterId={cluster.id}
          data={settings.data}
        />
      ) : settings.isError ? (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(settings.error)}
        </p>
      ) : (
        <Skeleton className='h-64 w-full' />
      )}
    </div>
  )
}

const LIMITS = [
  'intake',
  'shaping',
  'ready',
  'review_hours',
  'blocked_hours',
] as const

function Agreements({
  clusterId,
  data,
}: {
  clusterId: number
  data: ClusterSettings
}) {
  const { t } = useTranslation(['flow', 'common'])
  const format = useFormat()
  const save = useClusterAction(clusterId)
  const [limits, setLimits] = useState(data.limits)
  const [start, setStart] = useState(data.calendar.start)
  const [end, setEnd] = useState(data.calendar.end)
  const [holidays, setHolidays] = useState(() => toText(data.calendar.holidays))
  const [from, setFrom] = useState(data.period?.start ?? '')
  const [until, setUntil] = useState(data.period?.end ?? '')
  const parsed = parseHolidays(holidays)
  const years = [
    ...new Set(Object.keys(parsed.days).map((d) => d.slice(0, 4))),
  ].sort()
  const off = !data.may_edit

  return (
    <form
      className='grid gap-8'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          {
            method: 'PUT',
            path: 'settings',
            body: {
              limits,
              calendar: {
                tz: data.calendar.tz,
                start,
                end,
                holidays: parsed.days,
              },
              ...(from && until && { period: { start: from, end: until } }),
            },
          },
          { onSuccess: () => toast.success(t('common:status.saved')) }
        )
      }}
    >
      <Block title={t('agreed.period')}>
        <p className='mb-3 text-sm text-muted-foreground'>
          {t('agreed.periodHint')}
        </p>
        <div className='grid max-w-md gap-4 sm:grid-cols-2'>
          <TextField
            label={t('agreed.from')}
            type='date'
            value={from}
            disabled={off}
            onChange={setFrom}
          />
          <TextField
            label={t('agreed.until')}
            type='date'
            value={until}
            disabled={off}
            onChange={setUntil}
          />
        </div>
      </Block>
      <Block title={t('agreed.limits')}>
        <p className='mb-3 text-sm text-muted-foreground'>
          {t('agreed.limitsHint')}
        </p>
        <ul className='divide-y rounded-lg border bg-card text-sm'>
          {LIMITS.map((k) => (
            <li key={k} className='flex items-center gap-3 px-4 py-2'>
              <label htmlFor={`limit-${k}`} className='flex-1'>
                {t(`agreed.limit.${k}`)}
              </label>
              <Input
                id={`limit-${k}`}
                type='number'
                min={1}
                value={limits[k] ?? ''}
                disabled={off}
                className='h-8 w-20'
                onChange={(e) =>
                  setLimits({ ...limits, [k]: Number(e.target.value) || 1 })
                }
              />
              <span className='w-24 text-xs text-muted-foreground'>
                {t(k.endsWith('hours') ? 'agreed.hours' : 'agreed.days')}
              </span>
            </li>
          ))}
        </ul>
      </Block>
      <Block title={t('agreed.calendar')}>
        <p className='mb-3 text-sm text-muted-foreground'>
          {t('agreed.calendarHint')}
        </p>
        <div className='mb-4 grid max-w-xs grid-cols-2 gap-4'>
          <TextField
            label={t('agreed.opens')}
            type='time'
            value={start}
            disabled={off}
            onChange={setStart}
          />
          <TextField
            label={t('agreed.closes')}
            type='time'
            value={end}
            disabled={off}
            onChange={setEnd}
          />
        </div>
        <label htmlFor='holidays' className='text-sm font-medium'>
          {t('agreed.holidays')}
        </label>
        <Textarea
          id='holidays'
          value={holidays}
          disabled={off}
          rows={10}
          spellCheck={false}
          aria-invalid={!!parsed.bad || undefined}
          className='mt-1.5 max-h-96 font-mono text-xs'
          onChange={(e) => setHolidays(e.target.value)}
        />
        <p className='mt-1.5 text-xs text-muted-foreground'>
          {parsed.bad ? (
            <span role='alert' className='text-destructive'>
              {t('agreed.badHoliday', { line: parsed.bad })}
            </span>
          ) : (
            t('agreed.holidaysHint', {
              count: Object.keys(parsed.days).length,
              years: years.join(', ') || '-',
              example: format.date('2027-03-10'),
            })
          )}
        </p>
      </Block>
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      {!off && (
        <Button
          type='submit'
          className='w-fit'
          disabled={save.isPending || !!parsed.bad}
        >
          {t('common:actions.save')}
        </Button>
      )}
    </form>
  )
}
