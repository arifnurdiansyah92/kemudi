import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { podErrorText, useClusterAction } from '@/lib/pod/queries'
import { METRICS, type MetricKey, type Scorecard } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { DateField, Field, TextField } from '@/features/pod/form'
import { selectClass, today } from '@/features/pod/form-utils'

const TYPED = ['pulse', 'modules', 'outside', 'willing'] as const

/** Baselines and targets (locked once set: a change says why), and the
 * numbers only a person has. */
export function NumbersDialog({
  clusterId,
  card,
  onClose,
}: {
  clusterId: number
  card: Scorecard
  onClose: () => void
}) {
  const { t } = useTranslation(['flow', 'common'])
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-xl'>
        <DialogHeader className='text-start'>
          <DialogTitle>{t('numbers.title')}</DialogTitle>
          <DialogDescription>{t('numbers.body')}</DialogDescription>
        </DialogHeader>
        <Targets clusterId={clusterId} card={card} />
        <Typed clusterId={clusterId} card={card} />
      </DialogContent>
    </Dialog>
  )
}

const num = (v: string) => (v.trim() === '' ? null : Number(v))

function Targets({ clusterId, card }: { clusterId: number; card: Scorecard }) {
  const { t } = useTranslation(['flow', 'common'])
  const format = useFormat()
  const save = useClusterAction(clusterId)
  const [metric, setMetric] = useState<MetricKey>('lead_time')
  const set = card.targets.filter((x) => x.metric === metric)
  const now = set[0]
  const [baseline, setBaseline] = useState<string | null>(null)
  const [target, setTarget] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const pick = (m: MetricKey) => {
    setMetric(m)
    setBaseline(null)
    setTarget(null)
    setNote('')
    save.reset()
  }
  const show = (v: string | null, kept: number | null | undefined) =>
    v ?? (kept === null || kept === undefined ? '' : String(kept))
  return (
    <form
      className='grid gap-4 border-t pt-4'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          {
            method: 'PUT',
            path: `targets/${metric}`,
            body: {
              baseline: num(show(baseline, now?.baseline)),
              target: num(show(target, now?.target)),
              note,
            },
          },
          {
            onSuccess: () => {
              toast.success(t('common:status.saved'))
              pick(metric)
            },
          }
        )
      }}
    >
      <h3 className='text-sm font-semibold'>{t('numbers.targets')}</h3>
      <Field label={t('table.metric')} hint={t(`how.${metric}`)}>
        {(id) => (
          <select
            id={id}
            value={metric}
            className={selectClass}
            onChange={(e) => pick(e.target.value as MetricKey)}
          >
            {METRICS.map((m) => (
              <option key={m} value={m}>
                {t(`metric.${m}`)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <div className='grid gap-4 sm:grid-cols-2'>
        <TextField
          label={t('table.baseline')}
          type='number'
          value={show(baseline, now?.baseline)}
          onChange={setBaseline}
        />
        <TextField
          label={t('table.target')}
          hint={t('numbers.targetHint')}
          type='number'
          value={show(target, now?.target)}
          onChange={setTarget}
        />
      </div>
      {now && (
        <TextField
          label={t('numbers.why')}
          hint={t('numbers.locked', {
            name: now.by,
            date: format.date(now.at),
          })}
          value={note}
          onChange={setNote}
        />
      )}
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      <Button
        type='submit'
        size='sm'
        className='w-fit'
        disabled={
          save.isPending ||
          (baseline === null && target === null) ||
          (!!now && !note.trim())
        }
      >
        {t('numbers.lock')}
      </Button>
    </form>
  )
}

function Typed({ clusterId, card }: { clusterId: number; card: Scorecard }) {
  const { t } = useTranslation(['flow', 'common'])
  const format = useFormat()
  const save = useClusterAction(clusterId)
  const [metric, setMetric] = useState<(typeof TYPED)[number]>('pulse')
  const [on, setOn] = useState(today())
  const [value, setValue] = useState('')
  const [of, setOf] = useState('')
  const [note, setNote] = useState('')
  const pair = metric === 'modules' || metric === 'willing'
  const earlier = card.typed.filter((x) => x.metric === metric).slice(0, 5)
  return (
    <form
      className='grid gap-4 border-t pt-4'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          {
            method: 'POST',
            path: 'typed',
            body: { metric, on, value: Number(value), of: num(of), note },
          },
          {
            onSuccess: () => {
              toast.success(t('common:status.saved'))
              setValue('')
              setOf('')
              setNote('')
            },
          }
        )
      }}
    >
      <h3 className='text-sm font-semibold'>{t('numbers.typed')}</h3>
      <Field label={t('numbers.which')} hint={t(`typed.hint.${metric}`)}>
        {(id) => (
          <select
            id={id}
            value={metric}
            className={selectClass}
            onChange={(e) =>
              setMetric(e.target.value as (typeof TYPED)[number])
            }
          >
            {TYPED.map((m) => (
              <option key={m} value={m}>
                {t(`typed.${m}`)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <div className='grid gap-4 sm:grid-cols-3'>
        <TextField
          label={t(pair ? `typed.value.${metric}` : 'numbers.value')}
          type='number'
          value={value}
          onChange={setValue}
        />
        {pair && (
          <TextField
            label={t('numbers.of')}
            type='number'
            value={of}
            onChange={setOf}
          />
        )}
        <DateField label={t('numbers.on')} value={on} onChange={setOn} />
      </div>
      <TextField label={t('numbers.note')} value={note} onChange={setNote} />
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      <Button
        type='submit'
        size='sm'
        className='w-fit'
        disabled={save.isPending || !on || value === '' || (pair && of === '')}
      >
        {t('numbers.add')}
      </Button>
      {earlier.length > 0 && (
        <ul className='grid gap-1 text-xs text-muted-foreground'>
          {earlier.map((x) => (
            <li key={x.id} className='tabular-nums'>
              {format.date(x.on)}: {format.number(x.value)}
              {x.of !== null && ` / ${format.number(x.of)}`}
              {x.note && ` · ${x.note}`} · {x.by}
            </li>
          ))}
        </ul>
      )}
    </form>
  )
}
