import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { Download, Loader2, Plus, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  annexUrl,
  failed,
  podError,
  podErrorText,
  useChanges,
  useChangeStep,
  useDownload,
} from '@/lib/pod/queries'
import type { CardDetail, Change, EstimateLine } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { AmountField, AmountInput, Choice, TextField } from './form'
import { Part } from './part'
import { usePodActions } from './pod-actions-context'
import { Dot } from './signals'

const changeOpen = (c: Change) =>
  !['signed', 'rejected', 'free', 'withdrawn'].includes(c.state)

/** A change request on its card: where it stands, whose turn it is, and the
 * one step that person can take. */
export function ChangePanel({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const format = useFormat()
  const actions = usePodActions()!
  const get = useDownload()
  const change = detail.change!
  const { rights, card } = detail
  const step = useChangeStep(projectId, card.id)
  const estimating = ['recorded', 'estimating'].includes(change.state)
  const asked = (kind: string) =>
    detail.asks.some((a) => a.kind === kind && !a.answer)
  const ask = (kind: 'cr_offer' | 'cr_interim' | 'addendum') =>
    actions.open({ type: 'ask', story: card.id, kind })

  return (
    <Part
      title={change.code}
      aside={
        <span className='inline-flex items-center gap-1.5 text-xs text-muted-foreground'>
          <Dot
            level={
              change.state === 'signed' || change.state === 'free'
                ? 'ok'
                : change.late
                  ? 'amber'
                  : 'none'
            }
          />
          {t(`cr.state.${change.state}`)}
          {change.due &&
            changeOpen(change) &&
            ` · ${t('cr.due', { date: format.date(change.due, 'dayMonth') })}`}
        </span>
      }
    >
      <div className='grid gap-4 text-sm'>
        {changeOpen(change) && (
          <p className='text-muted-foreground'>
            {t(`cr.turn.${change.state}` as 'cr.turn.recorded')}
          </p>
        )}
        {change.money && change.totals && !estimating && (
          <Totals change={change} />
        )}
        {!estimating && change.schedule_effect && (
          <dl className='grid gap-2'>
            {(['scope_in', 'scope_out', 'schedule_effect'] as const).map(
              (k) =>
                change[k] && (
                  <div key={k}>
                    <dt className='text-xs text-muted-foreground'>
                      {t(`cr.${k}`)}
                    </dt>
                    <dd className='whitespace-pre-wrap'>{change[k]}</dd>
                  </div>
                )
            )}
          </dl>
        )}

        {estimating && rights.estimate && (
          // Not by the last change: the first draft saved is one, and what
          // was typed meanwhile would go with it.
          <EstimateForm key={change.id} detail={detail} projectId={projectId} />
        )}
        {change.state === 'deciding' && (
          <Deciding detail={detail} projectId={projectId} />
        )}

        <div className='flex flex-wrap gap-2 empty:hidden'>
          {change.state === 'offered' && rights.ask && !asked('cr_offer') && (
            <Button size='sm' onClick={() => ask('cr_offer')}>
              {t('cr.sendOffer')}
            </Button>
          )}
          {change.state === 'drafting' && rights.ask && (
            <>
              <Button size='sm' onClick={() => ask('addendum')}>
                {t('cr.sendAddendum')}
              </Button>
              {!asked('cr_interim') && (
                <Button
                  size='sm'
                  variant='outline'
                  onClick={() => ask('cr_interim')}
                >
                  {t('cr.askInterim')}
                </Button>
              )}
            </>
          )}
          {change.state === 'postponed' && rights.decide_cr && (
            <Button
              size='sm'
              variant='outline'
              disabled={step.isPending}
              onClick={() =>
                step.mutate({ step: 'reopen', body: {} }, { onError: failed })
              }
            >
              {t('cr.reopen')}
            </Button>
          )}
          {change.versions > 0 && change.money && (
            <Button
              size='sm'
              variant='outline'
              disabled={get.isPending}
              onClick={() =>
                get.mutate({
                  url: annexUrl(projectId, card.id),
                  name: `${change.code}.docx`,
                })
              }
            >
              <Download /> {t('cr.annex')}
            </Button>
          )}
        </div>
        {['offered', 'drafting', 'signing'].includes(change.state) &&
          rights.decide_cr && (
            <Withdraw
              pending={step.isPending}
              onWithdraw={(note) =>
                step.mutate(
                  { step: 'withdraw', body: { note } },
                  { onError: failed }
                )
              }
            />
          )}

        {change.decisions.length > 0 && (
          <ol className='grid gap-1.5'>
            {[...change.decisions].reverse().map((d) => (
              <li key={d.at}>
                <span className='font-medium'>
                  {t(`cr.outcome.${d.outcome}` as 'cr.outcome.accept')}
                </span>{' '}
                {d.reason}
                <span className='text-xs text-muted-foreground'>
                  {' '}
                  {d.by} · {format.date(d.at)}
                </span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </Part>
  )
}

/** The way back once the client has an offer: the label cannot change until
 * the request is withdrawn. */
function Withdraw({
  pending,
  onWithdraw,
}: {
  pending: boolean
  onWithdraw: (note: string) => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  const [note, setNote] = useState<string | null>(null)
  if (note === null)
    return (
      <Button
        size='sm'
        variant='ghost'
        className='w-fit'
        onClick={() => setNote('')}
      >
        {t('cr.withdraw')}
      </Button>
    )
  return (
    <form
      className='grid gap-2 rounded-md border p-3'
      onSubmit={(e) => {
        e.preventDefault()
        onWithdraw(note)
      }}
    >
      <TextField
        label={t('gate.reason')}
        hint={t('cr.withdrawHint')}
        value={note}
        onChange={setNote}
      />
      <div className='flex gap-2'>
        <Button
          type='submit'
          size='sm'
          variant='outline'
          disabled={pending || !note.trim()}
        >
          {t('cr.withdraw')}
        </Button>
        <Button
          type='button'
          size='sm'
          variant='ghost'
          onClick={() => setNote(null)}
        >
          {t('common:actions.cancel')}
        </Button>
      </div>
    </form>
  )
}

function Totals({ change }: { change: Change }) {
  const { t } = useTranslation('pod')
  const format = useFormat()
  const totals = change.totals!
  return (
    <div className='grid gap-1'>
      <p>
        <span className='font-medium tabular-nums'>
          {format.rupiah(change.amount_idr ?? totals.total_idr)}
        </span>{' '}
        <span className='text-muted-foreground'>
          {t('cr.forDays', { days: format.number(totals.days) })}
        </span>
      </p>
      <p className='text-xs text-muted-foreground tabular-nums'>
        {t('cr.breakdown', {
          human: format.rupiah(totals.human_idr),
          buffer: format.rupiah(totals.buffer_idr),
          ai: format.rupiah(totals.ai_idr),
        })}
      </p>
    </div>
  )
}

/** Person-days around the agent, per line; the agent's own time is not a line. */
function EstimateForm({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const change = detail.change!
  const overview = useChanges(projectId)
  const step = useChangeStep(projectId, detail.card.id)
  const rates = overview.data?.rates ?? {}
  const keys = overview.data?.lines ?? []
  const tier = String(detail.card.fields.risk_tier ?? '2')
  const [lines, setLines] = useState<
    { key: string; role: string; days: string; rate: string }[]
  >(() =>
    (change.estimate?.lines ?? []).map((l: EstimateLine) => ({
      key: l.key,
      role: l.role,
      days: String(l.days),
      rate: String(l.rate),
    }))
  )
  const [ai, setAi] = useState(String(change.estimate?.ai_idr || ''))
  const [buffer, setBuffer] = useState(
    change.estimate?.buffer_pct === undefined
      ? ''
      : String(change.estimate.buffer_pct)
  )
  const [note, setNote] = useState(change.estimate?.note ?? '')
  const [scopeIn, setScopeIn] = useState(change.scope_in)
  const [scopeOut, setScopeOut] = useState(change.scope_out)
  const [effect, setEffect] = useState(change.schedule_effect)

  // Every line at least once, also after a draft that left some empty, so
  // nobody forgets review or UAT.
  const rows = keys.length
    ? keys.flatMap((key) => {
        const mine = lines.filter((l) => l.key === key)
        return mine.length ? mine : [{ key, role: '', days: '', rate: '' }]
      })
    : lines
  const set = (i: number, patch: Partial<(typeof rows)[number]>) =>
    setLines(rows.map((r, n) => (n === i ? { ...r, ...patch } : r)))
  const human = rows.reduce(
    (sum, r) => sum + Number(r.days || 0) * Number(r.rate || 0),
    0
  )
  // Person-months are paid as worked: no buffer unless somebody asks for one.
  const usual =
    overview.data?.terms.type === 'man_month'
      ? 0
      : (overview.data?.buffer[tier] ?? 0)
  const pct = buffer === '' ? usual : Number(buffer)
  const total = Math.round(human * (1 + pct / 100)) + Number(ai || 0)
  const send = (submit: boolean) =>
    step.mutate(
      {
        step: 'estimate',
        body: {
          lines: rows
            .filter((r) => Number(r.days) > 0)
            .map((r) => ({
              key: r.key,
              role: r.role,
              days: Number(r.days),
              rate: Number(r.rate || 0),
            })),
          ai_idr: ai === '' ? null : Number(ai),
          buffer_pct: buffer === '' ? null : Number(buffer),
          note,
          scope_in: scopeIn,
          scope_out: scopeOut,
          schedule_effect: effect,
          submit,
        },
      },
      {
        onSuccess: () =>
          toast.success(t(submit ? 'cr.submitted' : 'common:status.saved')),
      }
    )

  return (
    <form
      className='grid gap-4'
      onSubmit={(e) => {
        e.preventDefault()
        send(true)
      }}
    >
      <div className='overflow-x-auto'>
        <table className='w-full min-w-md text-sm'>
          <thead>
            <tr className='text-start text-xs text-muted-foreground'>
              <th className='pb-1 text-start font-medium'>{t('cr.line')}</th>
              <th className='pb-1 text-start font-medium'>{t('cr.role')}</th>
              <th className='pb-1 text-start font-medium'>{t('cr.days')}</th>
              <th className='pb-1 text-start font-medium'>{t('cr.rate')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const name = t(`cr.lines.${r.key}` as 'cr.lines.spec')
              return (
                <tr key={i}>
                  <td className='py-0.5 pe-2'>{name}</td>
                  <td className='py-0.5 pe-2'>
                    <Input
                      value={r.role}
                      list='cr-roles'
                      aria-label={`${name}: ${t('cr.role')}`}
                      className='h-8'
                      onChange={(e) => {
                        const role = e.target.value
                        set(i, {
                          role,
                          // The contract's rate card fills in the rate.
                          ...(rates[role] && { rate: String(rates[role]) }),
                        })
                      }}
                    />
                  </td>
                  <td className='py-0.5 pe-2'>
                    <Input
                      type='number'
                      min={0}
                      step={0.25}
                      value={r.days}
                      aria-label={`${name}: ${t('cr.days')}`}
                      className='h-8 w-20'
                      onChange={(e) => set(i, { days: e.target.value })}
                    />
                  </td>
                  <td className='py-0.5 pe-2'>
                    <AmountInput
                      value={r.rate}
                      aria-label={`${name}: ${t('cr.rate')}`}
                      className='h-8 w-32'
                      onChange={(rate) => set(i, { rate })}
                    />
                  </td>
                  <td className='py-0.5 text-end'>
                    <Button
                      type='button'
                      variant='ghost'
                      size='icon'
                      className='size-7'
                      aria-label={t('cr.addSame', { line: name })}
                      title={t('cr.addSame', { line: name })}
                      onClick={() =>
                        setLines([
                          ...rows.slice(0, i + 1),
                          { key: r.key, role: '', days: '', rate: '' },
                          ...rows.slice(i + 1),
                        ])
                      }
                    >
                      <Plus />
                    </Button>
                    {rows.filter((x) => x.key === r.key).length > 1 && (
                      <Button
                        type='button'
                        variant='ghost'
                        size='icon'
                        className='size-7'
                        aria-label={`${t('common:actions.remove')}: ${name}`}
                        onClick={() => setLines(rows.filter((_, n) => n !== i))}
                      >
                        <X />
                      </Button>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
        <datalist id='cr-roles'>
          {Object.keys(rates).map((r) => (
            <option key={r} value={r} />
          ))}
        </datalist>
      </div>
      <div className='grid gap-4 sm:grid-cols-2'>
        <AmountField
          label={t('cr.ai')}
          hint={t('cr.aiHint')}
          value={ai}
          onChange={setAi}
        />
        <TextField
          label={t('cr.buffer')}
          hint={t('cr.bufferHint', { tier, pct: usual })}
          type='number'
          value={buffer}
          onChange={setBuffer}
        />
      </div>
      <p className='tabular-nums'>
        {t('cr.total')}{' '}
        <span className='font-semibold'>{format.rupiah(total)}</span>{' '}
        <span className='text-xs text-muted-foreground'>{t('cr.ppn')}</span>
      </p>
      <TextField
        label={t('cr.scope_in')}
        value={scopeIn}
        multiline
        onChange={setScopeIn}
      />
      <TextField
        label={t('cr.scope_out')}
        value={scopeOut}
        multiline
        onChange={setScopeOut}
      />
      <TextField
        label={t('cr.schedule_effect')}
        hint={t('cr.scheduleHint')}
        value={effect}
        multiline
        onChange={setEffect}
      />
      <TextField
        label={t('cr.note')}
        hint={t('cr.noteHint')}
        value={note}
        onChange={setNote}
      />
      {step.isError && (
        <p role='alert' className='text-destructive'>
          {podErrorText(step.error)}
        </p>
      )}
      <div className='flex flex-wrap gap-2'>
        <Button type='submit' size='sm' disabled={step.isPending}>
          {step.isPending && <Loader2 className='animate-spin' />}
          {t('cr.submit')}
        </Button>
        <Button
          type='button'
          size='sm'
          variant='outline'
          disabled={step.isPending}
          onClick={() => send(false)}
        >
          {t('cr.saveDraft')}
        </Button>
      </div>
    </form>
  )
}

const POSITIONS = ['agree', 'object'] as const
const OUTCOMES = ['accept', 'negotiate', 'postpone', 'reject', 'free'] as const

function Deciding({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation(['pod', 'common'])
  const change = detail.change!
  const { rights } = detail
  const step = useChangeStep(projectId, detail.card.id)
  const [outcome, setOutcome] = useState<(typeof OUTCOMES)[number] | ''>('')
  const [reason, setReason] = useState('')
  const [pmo, setPmo] = useState('')
  const [objection, setObjection] = useState('')
  const am = change.am_position
  const needsPmo = podError(step.error).code === 'pmo'

  return (
    <div className='grid gap-4'>
      {am.position ? (
        <p>
          {t(`cr.am.${am.position}`, { name: am.by })}
          {am.note && `: ${am.note}`}
        </p>
      ) : rights.am_position ? (
        <div className='grid gap-2 rounded-md border p-3'>
          <p className='font-medium'>{t('cr.am.yours')}</p>
          <TextField
            label={t('cr.am.note')}
            value={objection}
            onChange={setObjection}
          />
          <div className='flex gap-2'>
            {POSITIONS.map((position) => (
              <Button
                key={position}
                size='sm'
                variant='outline'
                disabled={
                  step.isPending || (position === 'object' && !objection.trim())
                }
                onClick={() =>
                  step.mutate(
                    { step: 'position', body: { position, note: objection } },
                    { onError: failed }
                  )
                }
              >
                {t(`cr.am.${position}_button`)}
              </Button>
            ))}
          </div>
        </div>
      ) : (
        <p className='text-muted-foreground'>{t('cr.am.waiting')}</p>
      )}
      {rights.decide_cr && (
        <form
          className='grid gap-3'
          onSubmit={(e) => {
            e.preventDefault()
            step.mutate({
              step: 'decision',
              body: { outcome, reason, pmo_ref: pmo },
            })
          }}
        >
          <Choice
            label={t('gate.decision')}
            value={outcome}
            onChange={setOutcome}
            options={OUTCOMES.map((o) => ({
              value: o,
              label: t(`cr.outcome.${o}`),
              hint: t(`cr.outcomeHint.${o}`),
            }))}
          />
          <TextField
            label={t('gate.reason')}
            value={reason}
            multiline
            onChange={setReason}
          />
          {needsPmo && (
            <TextField label={t('cr.pmo')} value={pmo} onChange={setPmo} />
          )}
          {step.isError && (
            <p role='alert' className='text-destructive'>
              {podErrorText(step.error)}
            </p>
          )}
          <Button
            type='submit'
            size='sm'
            className='w-fit'
            disabled={!outcome || !reason.trim() || step.isPending}
          >
            {t('cr.decide')}
          </Button>
        </form>
      )}
    </div>
  )
}
