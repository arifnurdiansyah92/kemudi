import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  podError,
  podErrorText,
  useGate,
  usePodCard,
  type PodError,
} from '@/lib/pod/queries'
import {
  APPETITES,
  CLASSES,
  DATA_CLASSES,
  TIERS,
  type BetFields,
  type CardDetail,
  type FieldKey,
  type Gate,
  type GateItem,
  type Pod,
  type PodConfig,
} from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Checklist } from './checklist'
import { ClientMessage } from './client-message'
import { conflictText } from './conflict-text'
import { AmountField, Choice, DateField, Missing, TextField } from './form'
import { today } from './form-utils'
import { LabelEditor } from './label-editor'

type Props = {
  config: PodConfig
  storyId: number
  gate: Gate
  outcome?: string
  /** The pod whose lane the card was dropped in. */
  pod?: number | null
  onClose: () => void
}

/** One dialog for the four gates, however it was opened: a drag, the status
 * menu or the button in the sheet. Saving it moves the card. */
export function GateDialog(props: Props) {
  const { t } = useTranslation('pod')
  const { config, storyId, gate, onClose } = props
  const detail = usePodCard(config.project.id, storyId)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-xl'>
        <DialogHeader className='text-start'>
          <DialogTitle>{t(`gate.${gate}.name`)}</DialogTitle>
          <DialogDescription>
            {t(`gate.${gate}.question`)}
            {detail.data &&
              ` #${detail.data.card.ref} ${detail.data.card.subject}`}
          </DialogDescription>
        </DialogHeader>
        {detail.data ? (
          // Also after a refresh failed: what is typed must not go with it.
          <GateForm {...props} detail={detail.data} />
        ) : detail.isError ? (
          <p role='alert' className='text-sm text-destructive'>
            {podErrorText(detail.error)}
          </p>
        ) : (
          <Skeleton className='h-56 w-full' />
        )}
      </DialogContent>
    </Dialog>
  )
}

const PASSES: Record<Gate, string[]> = {
  g0: ['pass', 'reshape', 'split'],
  g1: ['pass'],
  g2: ['pass'],
  g3: ['reached', 'partly', 'missed'],
}

/** What can be decided about this card now. */
function outcomesFor(gate: Gate, detail: CardDetail): string[] {
  const started = detail.view.passed.includes('g0')
  if (gate === 'g0') {
    if (detail.card.stage === 'intake')
      return started ? ['postpone', 'reject'] : ['pass', 'postpone', 'reject']
    return started ? ['reshape', 'split', 'stop'] : ['pass', 'stop']
  }
  return gate === 'g3' ? PASSES.g3 : ['pass', 'return']
}

/** Bet fields G0 settles in the meeting itself; the rest shows up in the
 * dialog only when it is still empty. */
const SETTLED = ['appetite', 'service_class', 'risk_tier'] as const
const TEXTS = [
  'problem',
  'outcome',
  'outcome_from',
  'outcome_to',
  'out_of_scope',
  'rabbit_holes',
] as const

function GateForm({
  config,
  gate,
  outcome: preset,
  pod: lane,
  detail,
  onClose,
}: Props & { detail: CardDetail }) {
  const { t } = useTranslation(['pod', 'common'])
  const project = config.project.id
  const { card, rights } = detail
  const save = useGate(project, card.id)
  const allowed = outcomesFor(gate, detail)
  const pods = config.lanes
    .map((l) => config.cluster.pods.find((p) => p.id === l.pod))
    .filter((p): p is Pod => !!p)

  const [outcome, setOutcome] = useState(
    preset && allowed.includes(preset)
      ? preset
      : gate === 'g3'
        ? ''
        : allowed[0]
  )
  const [fields, setFields] = useState<BetFields>({})
  const [pod, setPod] = useState<number | null>(
    lane ??
      (typeof card.lane === 'number' ? card.lane : null) ??
      (pods.length === 1 ? pods[0].id : null)
  )
  const [notes, setNotes] = useState('')
  const [openReason, setOpenReason] = useState('')
  const [date, setDate] = useState(today())
  const [released, setReleased] = useState(false)
  const [recipient, setRecipient] = useState(
    detail.signatories.find((s) => s.may.includes('g1'))?.name ??
      detail.request?.requested_by ??
      ''
  )
  const [result, setResult] = useState({
    result: '',
    lesson: '',
    failed: false,
    incidents: '',
    ai_spend: '',
  })
  const [rest, setRest] = useState('')
  const [full, setFull] = useState<PodError | null>(null)
  const [override, setOverride] = useState('')
  const [sent, setSent] = useState(false)
  // Which fields were empty when the dialog opened: they must not vanish
  // under the cursor once something is typed.
  const [empty] = useState(() => TEXTS.filter((k) => !card.fields[k]))

  const value = (k: FieldKey) => String(fields[k] ?? card.fields[k] ?? '')
  const set = (k: FieldKey) => (v: string) =>
    setFields((f) => ({ ...f, [k]: v }))
  const decider = rights.decide[gate]
  const passing = PASSES[gate].includes(outcome)
  // The server goes by the class on the card; this form may be changing it.
  const secret = gate === 'g1' && value('data_class') === 'Client-confidential'
  const items = [
    ...(secret ? [detail.data_permission] : []),
    ...(detail.gates[gate] ?? []).filter((i) => i.key !== 'data_permission'),
  ]
  const filled = (i: GateItem) => {
    if (i.key === 'result') return !!result.result.trim()
    if (i.key === 'lesson') return !!result.lesson.trim()
    if (i.kind !== 'field') return i.ok
    const also: FieldKey[] = i.key === 'outcome' ? ['outcome_to'] : []
    return [i.key as FieldKey, ...also].every((k) => value(k).trim())
  }
  const checks = passing && outcome !== 'split'
  const missing = checks ? items.filter((i) => i.blocking && !filled(i)) : []
  const open = checks ? items.filter((i) => !i.blocking && !filled(i)) : []
  const needsLabel = missing.some((i) => i.kind === 'label')
  const left = [
    !outcome && t('gate.decision'),
    gate === 'g0' &&
      passing &&
      outcome !== 'split' &&
      pods.length > 0 &&
      !pod &&
      t('gate.pod'),
    ...missing.map((i) => t(`item.${i.key}` as 'item.spec')),
    !missing.length &&
      open.length > 0 &&
      !openReason.trim() &&
      t('gate.reason'),
    !!outcome && !passing && !notes.trim() && t('gate.reason'),
    outcome === 'split' && rest.trim().length < 3 && t('gate.splitName'),
    outcome === 'split' && !value('appetite') && t('field.appetite'),
    !date && t('gate.date'),
  ].filter((x): x is string => !!x)

  if (sent)
    return (
      <div className='grid gap-4'>
        <p className='text-sm'>{t('gate.g1.sendNow')}</p>
        <ClientMessage projectId={project} storyId={card.id} kind='g1' />
        <DialogFooter>
          <Button onClick={onClose}>{t('common:actions.done')}</Button>
        </DialogFooter>
      </div>
    )

  function submit(extra: Record<string, unknown> = {}) {
    const changed = Object.fromEntries(
      Object.entries(fields).filter(
        ([k, v]) => v !== (card.fields[k as FieldKey] ?? '')
      )
    )
    save.mutate(
      {
        gate,
        outcome,
        notes,
        open_reason: open.length ? openReason : '',
        fields: !passing
          ? {}
          : outcome === 'split' // the same size again is a decision too
            ? { ...changed, appetite: value('appetite') }
            : changed,
        pod: gate === 'g0' ? pod : null,
        ...(date !== today() && { decided_at: `${date}T12:00:00` }),
        ...(gate === 'g1' && passing && { ask: { kind: 'g1', recipient } }),
        ...(gate === 'g2' && { released }),
        ...(gate === 'g3' && {
          result: {
            ...result,
            incidents:
              result.incidents === '' ? null : Number(result.incidents),
            ai_spend: result.ai_spend === '' ? null : Number(result.ai_spend),
          },
        }),
        ...(outcome === 'split' && { split: { subject: rest } }),
        ...extra,
      },
      {
        onSuccess: () => {
          toast.success(
            t('gate.saved', {
              gate: gate.toUpperCase(),
              outcome: t(`outcome.${outcome}` as 'outcome.pass'),
            })
          )
          if (gate === 'g1' && outcome === 'pass' && !detail.internal)
            setSent(true)
          else onClose()
        },
        onError: (e) => {
          const error = podError(e)
          setFull(error.code === 'wip' ? error : null)
        },
      }
    )
  }

  if (!decider.may)
    return (
      <div className='grid gap-4'>
        <p className='text-sm'>
          {decider.person
            ? t('gate.decidedByPerson', {
                name: decider.person.name,
                role: t(`role.${decider.role}` as 'role.pd_business'),
              })
            : t('gate.decidedByRole', {
                role: t(`role.${decider.role}` as 'role.pd_business'),
              })}
        </p>
        <Checklist
          projectId={project}
          storyId={card.id}
          gate={gate}
          items={items}
          rights={rights}
        />
        <DialogFooter>
          <Button variant='outline' onClick={onClose}>
            {t('common:actions.close')}
          </Button>
        </DialogFooter>
      </div>
    )

  // Not a form: Enter in a line of text must not decide a gate, and the
  // label and the evidence lines inside are forms of their own.
  return (
    <div className='grid gap-5'>
      <Choice
        label={t('gate.decision')}
        value={outcome}
        onChange={setOutcome}
        options={allowed.map((o) => ({
          value: o,
          label: t(`outcome.${o}` as 'outcome.pass'),
          hint: t(`outcome.hint.${gate}.${o}` as 'outcome.hint.g0.pass'),
        }))}
      />

      {gate === 'g0' && passing && (
        <>
          {outcome !== 'split' && pods.length > 1 && (
            <Choice
              label={t('gate.pod')}
              value={pod ? String(pod) : ''}
              onChange={(v) => setPod(Number(v))}
              options={pods.map((p) => ({
                value: String(p.id),
                label: p.name,
                hint: [p.pd_business?.name, p.pd_technical?.name]
                  .filter(Boolean)
                  .join(' + '),
              }))}
            />
          )}
          {SETTLED.map((k) =>
            outcome === 'split' && k !== 'appetite' ? null : (
              <Choice
                key={k}
                label={
                  outcome === 'split'
                    ? t('gate.splitAppetite')
                    : t(`field.${k}`)
                }
                value={value(k)}
                onChange={set(k)}
                options={(k === 'appetite'
                  ? APPETITES
                  : k === 'risk_tier'
                    ? TIERS
                    : CLASSES.filter(
                        (c) => c === 'Standard' || c === 'Fixed date'
                      )
                ).map((v) => ({
                  value: v,
                  label: t(`option.${k}.${v}` as 'option.appetite.S'),
                  hint: t(`option.hint.${k}.${v}` as 'option.hint.appetite.S'),
                }))}
              />
            )
          )}
          {outcome !== 'split' &&
            empty.map((k) => (
              <TextField
                key={k}
                label={t(`field.${k}`)}
                hint={t(`field.hint.${k}`)}
                value={value(k)}
                multiline={['problem', 'out_of_scope', 'rabbit_holes'].includes(
                  k
                )}
                onChange={set(k)}
              />
            ))}
        </>
      )}

      {gate === 'g0' && outcome === 'split' && (
        <TextField
          label={t('gate.splitName')}
          hint={t('gate.splitHint')}
          value={rest}
          onChange={setRest}
        />
      )}

      {gate === 'g1' && passing && (
        <Choice
          label={t('field.data_class')}
          value={value('data_class')}
          onChange={set('data_class')}
          options={DATA_CLASSES.map((v) => ({
            value: v,
            label: t(`option.data_class.${v}`),
            hint: t(`option.hint.data_class.${v}`),
          }))}
        />
      )}

      {checks && needsLabel && rights.label && (
        <section className='grid gap-2 rounded-md border p-3'>
          <h3 className='text-sm font-medium'>{t('label.title')}</h3>
          <LabelEditor projectId={project} detail={detail} />
        </section>
      )}

      {checks && (
        <Checklist
          projectId={project}
          storyId={card.id}
          gate={gate}
          items={items}
          rights={rights}
          // What this form asks for itself, the footer lists while empty.
          hide={(i) =>
            i.kind === 'result' ||
            i.kind === 'field' ||
            (i.kind === 'label' && rights.label && !i.ok)
          }
        />
      )}

      {gate === 'g1' && passing && (
        <TextField
          label={t('gate.g1.recipient')}
          hint={t('gate.g1.recipientHint', { count: detail.sla_days })}
          value={recipient}
          list={detail.signatories.map((s) => s.name)}
          onChange={setRecipient}
        />
      )}

      {gate === 'g2' && passing && (
        <label className='flex items-start gap-2 text-sm'>
          <Checkbox
            checked={released}
            onCheckedChange={(v) => setReleased(v === true)}
            className='mt-0.5'
          />
          <span>
            {t('gate.g2.released')}
            <span className='block text-xs text-muted-foreground'>
              {t('gate.g2.releasedHint')}
            </span>
          </span>
        </label>
      )}

      {gate === 'g3' && (
        <>
          <TextField
            label={t('gate.g3.result')}
            hint={t('gate.g3.resultHint', {
              outcome: card.fields.outcome ?? t('common:status.none'),
              to: card.fields.outcome_to ?? '?',
            })}
            value={result.result}
            multiline
            onChange={(v) => setResult({ ...result, result: v })}
          />
          <TextField
            label={t('gate.g3.lesson')}
            hint={t('gate.g3.lessonHint')}
            value={result.lesson}
            multiline
            onChange={(v) => setResult({ ...result, lesson: v })}
          />
          <div className='grid gap-4 sm:grid-cols-2'>
            <TextField
              label={t('gate.g3.incidents')}
              type='number'
              whole
              value={result.incidents}
              onChange={(v) => setResult({ ...result, incidents: v })}
            />
            <AmountField
              label={t('gate.g3.aiSpend')}
              value={result.ai_spend}
              onChange={(v) => setResult({ ...result, ai_spend: v })}
            />
          </div>
          <label className='flex items-center gap-2 text-sm'>
            <Checkbox
              checked={result.failed}
              onCheckedChange={(v) =>
                setResult({ ...result, failed: v === true })
              }
            />
            {t('gate.g3.failed')}
          </label>
        </>
      )}

      {open.length > 0 && !missing.length && (
        <TextField
          label={t('gate.openReason', {
            items: open
              .map((i) => t(`item.${i.key}` as 'item.spec'))
              .join(', '),
          })}
          value={openReason}
          onChange={setOpenReason}
        />
      )}

      <TextField
        label={passing ? t('gate.notesOptional') : t('gate.reason')}
        hint={t('gate.notesHint')}
        value={notes}
        multiline
        onChange={setNotes}
      />

      <DateField
        label={t('gate.date')}
        value={date}
        onChange={setDate}
        className='max-w-44'
      />

      {decider.on_behalf && (
        <p className='text-xs text-muted-foreground'>
          {t('gate.onBehalf', { name: decider.on_behalf })}
        </p>
      )}

      {full ? (
        <FullPod
          error={full}
          config={config}
          pod={pod}
          mayOverride={rights.override}
          mayWait={
            gate === 'g0' && outcome === 'pass' && card.stage === 'intake'
          }
          override={override}
          onOverride={setOverride}
          pending={save.isPending}
          onWait={() => submit({ pull: false })}
          onAnyway={() => submit({ override })}
        />
      ) : (
        save.isError && (
          <p role='alert' className='text-sm text-destructive'>
            {podErrorText(save.error)}
          </p>
        )
      )}

      <DialogFooter className='items-center'>
        <Missing items={left} />
        <Button type='button' variant='outline' onClick={onClose}>
          {t('common:actions.cancel')}
        </Button>
        <Button
          type='button'
          disabled={save.isPending || left.length > 0}
          onClick={() => submit()}
        >
          {save.isPending && <Loader2 className='animate-spin' />}
          {t('gate.record', { gate: gate.toUpperCase() })}
        </Button>
      </DialogFooter>
    </div>
  )
}

/** "Pod A is still building #118 in SIMPEG": finish that first, or the
 * Delivery Manager says why not. */
export function FullPod({
  error,
  config,
  pod,
  mayOverride,
  mayWait,
  override,
  onOverride,
  pending,
  onWait,
  onAnyway,
}: {
  error: PodError
  config: PodConfig
  pod: number | null
  mayOverride: boolean
  mayWait: boolean
  override: string
  onOverride: (v: string) => void
  pending: boolean
  onWait?: () => void
  onAnyway: () => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  return (
    <section
      role='alert'
      className='grid gap-3 rounded-md border border-destructive/40 p-3'
    >
      <p className='text-sm'>{conflictText(t, error, config, pod)}</p>
      {mayOverride && (
        <TextField
          label={t('conflict.reason')}
          value={override}
          onChange={onOverride}
        />
      )}
      <div className='flex flex-wrap gap-2'>
        {mayWait && onWait && (
          <Button
            type='button'
            size='sm'
            variant='outline'
            disabled={pending}
            onClick={onWait}
          >
            {t('conflict.wait')}
          </Button>
        )}
        {mayOverride && (
          <Button
            type='button'
            size='sm'
            variant='outline'
            disabled={pending || !override.trim()}
            onClick={onAnyway}
          >
            {t('conflict.anyway')}
          </Button>
        )}
      </div>
    </section>
  )
}
