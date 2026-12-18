import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { Copy, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  evidenceUrl,
  failed,
  podErrorText,
  useChangeCard,
  useCloseNotes,
  useCopyText,
  useDownload,
  usePodCard,
  usePodCardFields,
  useProgress,
  useRelease,
  useRemind,
  useWarn,
} from '@/lib/pod/queries'
import {
  APPETITES,
  CLASSES,
  DATA_CLASSES,
  TIERS,
  type Answer,
  type Ask,
  type AskKind,
  type BetFields,
  type CardDetail,
  type FieldKey,
  type PodConfig,
  type Signal,
} from '@/lib/pod/types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { ChangePanel } from './change-panel'
import { Checklist } from './checklist'
import { ClientMessage } from './client-message'
import { AmountField, Choice, TextField } from './form'
import { LabelEditor } from './label-editor'
import { Part } from './part'
import { usePodActions } from './pod-actions-context'
import { clockText } from './signal-text'
import { Dot, SignalLine } from './signals'

/**
 * The pod's part of a card: what needs doing, the next gate with what it
 * asks for, the client's answers, and the bet itself. Only the open gate has
 * inputs; what is settled is text.
 */
export function BetPanel({
  projectId,
  storyId,
  editable,
}: {
  projectId: number
  storyId: number
  editable: boolean
}) {
  const { t } = useTranslation('pod')
  const actions = usePodActions()
  const detail = usePodCard(projectId, storyId, !!actions)
  const lost = detail.isError && !detail.data
  const plain = usePodCardFields(storyId, !!actions && lost)
  if (!actions) return null

  if (lost)
    return (
      <Part title={t('bet.title')}>
        <p role='status' className='mb-3 text-sm text-muted-foreground'>
          {podErrorText(detail.error)}
        </p>
        {plain.data && (
          <BetFieldsView
            projectId={projectId}
            storyId={storyId}
            fields={plain.data.fields}
            editable={editable}
            fixed={false}
          />
        )}
      </Part>
    )
  if (!detail.data)
    return (
      <div className='border-b px-6 py-5'>
        <Skeleton className='h-32 w-full' />
      </div>
    )
  const d = detail.data
  const bet = d.view.kind === 'bet'
  return (
    <>
      {detail.isError && (
        <p
          role='status'
          className='border-b px-6 py-3 text-sm text-muted-foreground'
        >
          {podErrorText(detail.error)}
        </p>
      )}
      <NeedsDoing detail={d} projectId={projectId} />
      {bet && (
        <NextStep detail={d} projectId={projectId} config={actions.config} />
      )}
      <Client detail={d} projectId={projectId} />
      {(bet || d.labels.length > 0) && (
        <ContractLabel detail={d} projectId={projectId} />
      )}
      {d.change && <ChangePanel detail={d} projectId={projectId} />}
      <Part
        title={
          d.view.kind === 'bet' ? t('bet.title') : t(`bet.kind.${d.view.kind}`)
        }
        aside={bet && <CopyButtons detail={d} projectId={projectId} />}
      >
        <BetFieldsView
          projectId={projectId}
          storyId={storyId}
          fields={d.card.fields}
          editable={editable}
          fixed={d.view.passed.includes('g0')}
          size={d.view.clock?.size}
        />
      </Part>
      {d.decisions.length > 0 && <Decisions detail={d} />}
    </>
  )
}

/* ---------- what needs doing ---------- */

function NeedsDoing({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const format = useFormat()
  const { view } = detail
  const clock = view.clock
  const running = clock && clock.state !== 'idle'
  if (!view.signals.length && !running) return null
  return (
    <section className='grid gap-3 border-b px-6 py-4'>
      {running && clock.total && (
        <div className='grid gap-1.5'>
          <p className='text-sm tabular-nums'>
            <span className='font-medium'>{clockText(t, clock)}</span>
            {clock.last_day && (
              <span className='text-muted-foreground'>
                {' · '}
                {t(clock.spent ? 'clock.ended_on' : 'clock.ends_on', {
                  date: format.date(clock.last_day, 'long'),
                })}
              </span>
            )}
          </p>
          <div
            role='progressbar'
            aria-valuemin={0}
            aria-valuemax={clock.total}
            aria-valuenow={Math.min(clock.used, clock.total)}
            aria-label={t('clock.label')}
            className='h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-muted'
          >
            <div
              className={cn(
                'h-full',
                clock.spent ? 'bg-destructive' : 'bg-foreground/60'
              )}
              style={{
                width: `${Math.min(100, (clock.used / clock.total) * 100)}%`,
              }}
            />
          </div>
        </div>
      )}
      {view.signals.map((s) => (
        <div
          key={s.code}
          className='flex flex-wrap items-center justify-between gap-x-4 gap-y-2'
        >
          <SignalLine signal={s} className='text-sm' />
          <SignalAction signal={s} detail={detail} projectId={projectId} />
        </div>
      ))}
      {running && clock.state !== 'ended' && detail.rights.progress && (
        <Tests detail={detail} projectId={projectId} />
      )}
    </section>
  )
}

function SignalAction({
  signal,
  detail,
  projectId,
}: {
  signal: Signal
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const actions = usePodActions()!
  const remind = useRemind(projectId)
  const warn = useWarn(projectId, detail.card.id)
  const story = detail.card.id
  const small = { size: 'sm', variant: 'outline' } as const

  if (signal.code === 'appetite_spent')
    return (
      <Button
        {...small}
        onClick={() =>
          actions.open({ type: 'gate', story, gate: 'g0', outcome: 'reshape' })
        }
      >
        {t('do.decideG0')}
      </Button>
    )
  if (signal.code === 'gate_unrecorded')
    return (
      <Button
        {...small}
        onClick={() => actions.open({ type: 'gate', story, gate: signal.gate })}
      >
        {t('do.record', { gate: signal.gate.toUpperCase() })}
      </Button>
    )
  if (signal.code === 'g3_due')
    return (
      <Button
        {...small}
        onClick={() => actions.open({ type: 'gate', story, gate: 'g3' })}
      >
        {t('do.record', { gate: 'G3' })}
      </Button>
    )
  if (signal.code === 'signoff_missing' && detail.rights.ask) {
    const asked = detail.asks.find((a) => a.kind === 'g1' && !a.answer)
    if (asked)
      return (
        <Button
          {...small}
          onClick={() => actions.open({ type: 'answer', story, ask: asked.id })}
        >
          {t('client.recordAnswer')}
        </Button>
      )
    if (signal.state === 'notes_open') return null // closed under "Client"
    return (
      <Button
        {...small}
        onClick={() => actions.open({ type: 'ask', story, kind: 'g1' })}
      >
        {t('next.ask')}
      </Button>
    )
  }
  if (signal.code === 'ask_unrecorded' && detail.rights.ask)
    return (
      <Button
        {...small}
        onClick={() => actions.open({ type: 'ask', story, kind: 'uat' })}
      >
        {t('do.recordAsk')}
      </Button>
    )
  if (
    (signal.code === 'client_remind' ||
      signal.code === 'client_due' ||
      signal.code === 'client_late') &&
    detail.rights.ask
  ) {
    const escalate = signal.code !== 'client_remind'
    return (
      <Button
        {...small}
        disabled={remind.isPending}
        onClick={() =>
          remind.mutate(
            { ask: signal.ask, escalate },
            {
              onSuccess: () => toast.success(t('do.noted')),
              onError: failed,
            }
          )
        }
      >
        {t(escalate ? 'do.tellAm' : 'do.reminded')}
      </Button>
    )
  }
  if (signal.code === 'past_half' && detail.rights.progress)
    return (
      <Button
        {...small}
        disabled={warn.isPending}
        onClick={() =>
          warn.mutate('', {
            onSuccess: () => toast.success(t('do.warned')),
            onError: failed,
          })
        }
      >
        {t('do.warnDm')}
      </Button>
    )
  return null
}

/** "Tests passing [3] of [12]": the pod counts them, nobody's CI is asked. */
function Tests({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const save = useProgress(projectId, detail.card.id)
  const now = detail.view.tests
  const [passed, setPassed] = useState(now ? String(now.passed) : '')
  const [total, setTotal] = useState(now ? String(now.total) : '')
  const changed =
    passed !== String(now?.passed ?? '') || total !== String(now?.total ?? '')
  return (
    <form
      className='flex flex-wrap items-center gap-2 text-sm'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          { passed: Number(passed), total: Number(total) },
          { onError: failed }
        )
      }}
    >
      <span>{t('tests.passing')}</span>
      <Input
        type='number'
        min={0}
        value={passed}
        aria-label={t('tests.passed')}
        className='h-8 w-16'
        onChange={(e) => setPassed(e.target.value)}
      />
      <span>{t('tests.of')}</span>
      <Input
        type='number'
        min={1}
        value={total}
        aria-label={t('tests.total')}
        className='h-8 w-16'
        onChange={(e) => setTotal(e.target.value)}
      />
      {changed && passed !== '' && Number(total) > 0 ? (
        <Button
          type='submit'
          size='sm'
          variant='outline'
          disabled={save.isPending}
        >
          {t('common:actions.save')}
        </Button>
      ) : (
        now && (
          <span className='text-xs text-muted-foreground'>
            {t('tests.counted', { when: format.timeAgo(now.at) })}
          </span>
        )
      )}
    </form>
  )
}

/* ---------- the next step ---------- */

function NextStep({
  detail,
  projectId,
  config,
}: {
  detail: CardDetail
  projectId: number
  config: PodConfig
}) {
  const { t } = useTranslation('pod')
  const actions = usePodActions()!
  const release = useRelease(projectId)
  const { card, view, rights } = detail
  const gate = view.gate?.gate
  const items = gate ? (detail.gates[gate] ?? []) : []
  const move = (to: 'shaping' | 'building') =>
    void actions.move({
      story: card.id,
      ref: card.ref,
      from: card.stage,
      to,
      lane: card.lane,
    })
  const pod = config.cluster.pods.find((p) => p.id === card.lane)
  const passed = new Set(view.passed)
  const building = ['building', 'review', 'client'].includes(card.stage ?? '')

  let before: React.ReactNode = null
  if (card.stage === 'intake' && passed.has('g0'))
    before = (
      <Step text={t('next.waitsForPod', { pod: pod?.name ?? 'Pod' })}>
        <Button size='sm' onClick={() => move('shaping')}>
          {t('next.pull')}
        </Button>
      </Step>
    )
  else if (card.stage === 'shaping' && view.signoff === 'notes_open')
    before = <Step text={t('next.closeNotes')} />
  else if (card.stage === 'shaping' && passed.has('g1') && !view.ask)
    before = (
      <Step text={t('next.askSignoff')}>
        {rights.ask && (
          <Button
            size='sm'
            onClick={() =>
              actions.open({ type: 'ask', story: card.id, kind: 'g1' })
            }
          >
            {t('next.ask')}
          </Button>
        )}
      </Step>
    )
  else if (card.stage === 'ready' && view.signoff === 'approved')
    before = (
      <Step text={t('next.locked')}>
        <Button size='sm' onClick={() => move('building')}>
          {t('next.build')}
        </Button>
      </Step>
    )
  else if (building && passed.has('g2'))
    before = rights.release && (
      <Step text={t('next.release')}>
        <Button
          size='sm'
          disabled={release.isPending}
          onClick={() =>
            release.mutate(card.id, {
              onSuccess: () => toast.success(t('next.released')),
              onError: failed,
            })
          }
        >
          {t('next.released_button')}
        </Button>
      </Step>
    )
  else if (
    building &&
    card.stage !== 'client' &&
    passed.has('g1') &&
    rights.ask
  )
    before = (
      <Step text={t('next.uat')}>
        <Button
          size='sm'
          variant='outline'
          onClick={() =>
            actions.open({ type: 'ask', story: card.id, kind: 'uat' })
          }
        >
          {t('next.sendUat')}
        </Button>
      </Step>
    )

  if (!before && !gate) return null
  const decider = gate ? rights.decide[gate] : null
  const ready = items.filter((i) => i.ok).length
  return (
    <Part
      title={
        gate
          ? t('next.gate', { gate: t(`gate.${gate}.name`) })
          : t('next.title')
      }
      aside={
        gate && (
          <span className='text-xs text-muted-foreground tabular-nums'>
            {t('next.ready', { ready, of: items.length })}
          </span>
        )
      }
    >
      <div className='grid gap-3'>
        {before}
        {gate && decider && (
          <>
            <p className='text-sm text-muted-foreground'>
              {t(`gate.${gate}.question`)}
            </p>
            <Checklist
              projectId={projectId}
              storyId={card.id}
              gate={gate}
              items={items}
              rights={rights}
            />
            {decider.may ? (
              <Button
                size='sm'
                className='w-fit'
                variant={before ? 'outline' : 'default'}
                onClick={() =>
                  actions.open({ type: 'gate', story: card.id, gate })
                }
              >
                {t('do.record', { gate: gate.toUpperCase() })}
              </Button>
            ) : (
              <p className='text-xs text-muted-foreground'>
                {decider.person
                  ? t('gate.decidedByPerson', {
                      name: decider.person.name,
                      role: t(`role.${decider.role}` as 'role.pd_business'),
                    })
                  : t('gate.decidedByRole', {
                      role: t(`role.${decider.role}` as 'role.pd_business'),
                    })}
              </p>
            )}
          </>
        )}
      </div>
    </Part>
  )
}

function Step({
  text,
  children,
}: {
  text: string
  children?: React.ReactNode
}) {
  return (
    <div className='flex flex-wrap items-center justify-between gap-3 text-sm'>
      <p className='min-w-0 flex-1 basis-56'>{text}</p>
      {children}
    </div>
  )
}

/* ---------- the client ---------- */

function Client({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const actions = usePodActions()!
  const format = useFormat()
  const { asks, request, rights } = detail
  const open = asks.filter((a) => !a.answer)
  const done = asks.filter((a) => a.answer)
  if (!asks.length && !request && !rights.ask) return null
  const said = (kind: AskKind, ...answers: (Answer | null)[]) =>
    asks.some((a) => a.kind === kind && answers.includes(a.answer))
  const ask = (kind: AskKind) =>
    actions.open({ type: 'ask', story: detail.card.id, kind })
  // The handover paper (BAST) follows an accepted UAT, once.
  const bast =
    !detail.internal &&
    said('uat', 'approved', 'approved_with_notes') &&
    !said('bast', null, 'approved', 'approved_with_notes')
  return (
    <Part
      title={detail.internal ? t('client.sponsor') : t('client.title')}
      aside={
        rights.ask && (
          <span className='ms-auto flex flex-wrap'>
            {bast && (
              <Button size='sm' variant='ghost' onClick={() => ask('bast')}>
                {t('ask.title.bast')}
              </Button>
            )}
            {!said('clarification', null) && (
              <Button
                size='sm'
                variant='ghost'
                onClick={() => ask('clarification')}
              >
                {t('client.ask')}
              </Button>
            )}
          </span>
        )
      }
    >
      <div className='grid gap-4'>
        {open.map((a) => (
          <OpenAsk key={a.id} ask={a} detail={detail} projectId={projectId} />
        ))}
        {request && (
          <div className='grid gap-1.5 text-sm'>
            <blockquote className='border-s-2 ps-3 whitespace-pre-wrap'>
              {request.quote || t('client.noQuote')}
            </blockquote>
            <p className='text-xs text-muted-foreground'>
              {t('client.requested', {
                by:
                  [request.requested_by, request.position]
                    .filter(Boolean)
                    .join(', ') || '-',
                source: request.source || '-',
                date: request.received_on
                  ? format.date(request.received_on)
                  : '-',
              })}
              {request.related_ref &&
                ` · ${t('client.related', { ref: request.related_ref })}`}
            </p>
            <Proof files={request.evidence} projectId={projectId} />
          </div>
        )}
        {done.length > 0 && (
          <ol className='grid gap-3'>
            {done.map((a) => (
              <AnsweredAsk
                key={a.id}
                ask={a}
                detail={detail}
                projectId={projectId}
              />
            ))}
          </ol>
        )}
      </div>
    </Part>
  )
}

function OpenAsk({
  ask,
  detail,
  projectId,
}: {
  ask: Ask
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const actions = usePodActions()!
  const format = useFormat()
  const [reminder, setReminder] = useState(false)
  return (
    <div className='grid gap-3 rounded-md border p-3'>
      <div className='grid gap-0.5 text-sm'>
        <p className='font-medium'>{t(`ask.kind.${ask.kind}`)}</p>
        <p className='text-muted-foreground'>
          {t('client.waiting', {
            asked: format.date(ask.asked_at, 'dayMonth'),
            due: format.date(ask.due, 'long'),
            recipient: ask.recipient || '-',
          })}
        </p>
        {ask.reminded_at && (
          <p className='text-xs text-muted-foreground'>
            {t('client.remindedOn', {
              date: format.date(ask.reminded_at, 'dayMonth'),
            })}
          </p>
        )}
      </div>
      {detail.rights.ask && (
        <div className='flex flex-wrap gap-2'>
          <Button
            size='sm'
            onClick={() =>
              actions.open({
                type: 'answer',
                story: detail.card.id,
                ask: ask.id,
              })
            }
          >
            {t('client.recordAnswer')}
          </Button>
          <Button
            size='sm'
            variant='outline'
            aria-expanded={reminder}
            onClick={() => setReminder(!reminder)}
          >
            {t('client.reminderText')}
          </Button>
        </div>
      )}
      {reminder && (
        <ClientMessage
          projectId={projectId}
          storyId={detail.card.id}
          kind='remind'
        />
      )}
    </div>
  )
}

function AnsweredAsk({
  ask,
  detail,
  projectId,
}: {
  ask: Ask
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const close = useCloseNotes(projectId)
  const [note, setNote] = useState('')
  const open = ask.counts.open_notes
  return (
    <li className='grid gap-1 text-sm'>
      <p className='flex flex-wrap items-baseline gap-x-2'>
        <Dot
          level={
            open
              ? 'amber'
              : ask.answer === 'approved' ||
                  ask.answer === 'approved_with_notes'
                ? 'ok'
                : 'none'
          }
          className='relative top-px self-center'
        />
        <span className='font-medium'>
          {t(`ask.kind.${ask.kind}`)}: {t(`answer.${ask.answer!}`)}
        </span>
        {ask.answered_at && (
          <span className='text-xs text-muted-foreground'>
            {[
              ask.signer,
              format.date(ask.answered_at),
              ask.days !== null && t('client.took', { count: ask.days }),
            ]
              .filter(Boolean)
              .join(' · ')}
          </span>
        )}
      </p>
      {ask.kind === 'uat' && ask.counts.passed !== undefined && (
        <p className='text-xs text-muted-foreground'>
          {t('client.counts', {
            passed: ask.counts.passed,
            failed: ask.counts.failed,
            undecided: ask.counts.undecided ?? 0,
          })}
        </p>
      )}
      {ask.notes && <p className='whitespace-pre-wrap'>{ask.notes}</p>}
      <Proof
        files={ask.evidence}
        projectId={projectId}
        locked={CR_ASKS.includes(ask.kind) && !detail.rights.money}
      />
      {open && detail.rights.tick && (
        <form
          className='mt-1 flex flex-wrap gap-2'
          onSubmit={(e) => {
            e.preventDefault()
            close.mutate({ ask: ask.id, note }, { onError: failed })
          }}
        >
          <Input
            value={note}
            aria-label={t('client.notesDone')}
            placeholder={t('client.notesDone')}
            className='h-8 min-w-48 flex-1'
            onChange={(e) => setNote(e.target.value)}
          />
          <Button
            type='submit'
            size='sm'
            variant='outline'
            disabled={!note.trim() || close.isPending}
          >
            {t('client.closeNotes')}
          </Button>
        </form>
      )}
    </li>
  )
}

/** A signed offer or addendum holds the price. */
const CR_ASKS: AskKind[] = ['cr_offer', 'cr_interim', 'addendum']

/** The kept copies: they stay even when somebody deletes the attachment. */
function Proof({
  files,
  projectId,
  locked,
}: {
  files: { name: string; url: string; sha256: string }[]
  projectId: number
  /** Only the names, for somebody who may not see the price. */
  locked?: boolean
}) {
  const get = useDownload()
  if (!files.length) return null
  return (
    <ul className='flex flex-wrap gap-x-3 gap-y-1 text-xs'>
      {files.map((f) => (
        <li key={f.sha256 || f.url}>
          {locked && !f.url ? (
            <span className='text-muted-foreground'>{f.name}</span>
          ) : f.url ? (
            <a
              href={f.url}
              target='_blank'
              rel='noreferrer'
              className='text-primary underline-offset-4 hover:underline'
            >
              {f.name}
            </a>
          ) : (
            <button
              type='button'
              className='text-primary underline-offset-4 hover:underline'
              onClick={() =>
                get.mutate({
                  url: evidenceUrl(projectId, f.sha256, f.name),
                  name: f.name,
                })
              }
            >
              {f.name}
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}

/* ---------- the contract label ---------- */

function ContractLabel({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const now = detail.labels[0]
  const [editing, setEditing] = useState(false)
  const may = detail.rights.label
  if (!now && !may) return null
  const form = may && (editing || !now)
  return (
    <Part
      title={t('label.title')}
      aside={
        now &&
        may &&
        !editing && (
          <Button
            size='sm'
            variant='ghost'
            className='ms-auto'
            onClick={() => setEditing(true)}
          >
            {t('common:actions.edit')}
          </Button>
        )
      }
    >
      {form ? (
        <LabelEditor
          key={now?.id ?? 0}
          projectId={projectId}
          detail={detail}
          onSaved={() => setEditing(false)}
          onCancel={now ? () => setEditing(false) : undefined}
        />
      ) : (
        now && (
          <div className='grid gap-1 text-sm'>
            <p>
              <span className='font-medium'>{t(`label.${now.label}`)}</span>
              {now.clause && ` · ${now.clause}`}
            </p>
            {now.reason && <p>{now.reason}</p>}
            <p className='text-xs text-muted-foreground'>
              {t('label.by', { name: now.by, date: format.date(now.at) })}
            </p>
          </div>
        )
      )}
    </Part>
  )
}

/* ---------- the bet ---------- */

const FIRST = ['problem', 'outcome'] as const
const SHOWN = [
  'problem',
  'outcome',
  'out_of_scope',
  'rabbit_holes',
  'appetite',
  'service_class',
  'risk_tier',
  'data_class',
  'ai_budget',
] as const satisfies FieldKey[]

function BetFieldsView({
  projectId,
  storyId,
  fields,
  editable,
  fixed,
  size,
}: {
  projectId: number
  storyId: number
  fields: BetFields
  editable: boolean
  /** G0 settled the appetite. */
  fixed: boolean
  size?: string | null
}) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const save = useChangeCard(projectId)
  const [draft, setDraft] = useState<BetFields | null>(null)
  const value = (k: FieldKey) => String(draft?.[k] ?? fields[k] ?? '')
  const set = (k: FieldKey) => (v: string) =>
    setDraft((d) => ({ ...d, [k]: v }))

  if (!draft) {
    const text = (k: FieldKey) => {
      const v = fields[k]
      if (k === 'outcome') {
        const change =
          (fields.outcome_from || fields.outcome_to) &&
          t('bet.fromTo', {
            from: fields.outcome_from ?? '?',
            to: fields.outcome_to ?? '?',
          })
        return [
          v,
          change,
          fields.outcome_source &&
            t('bet.measured', { by: fields.outcome_source }),
        ]
          .filter(Boolean)
          .join(' · ')
      }
      if (k === 'appetite') {
        const s = size ?? v
        return s ? t(`option.appetite.${s}` as 'option.appetite.S') : ''
      }
      if (!v) return ''
      if (k === 'ai_budget') return format.rupiah(Number(v))
      if (k === 'service_class' || k === 'risk_tier' || k === 'data_class')
        return t(`option.${k}.${v}` as 'option.risk_tier.1')
      return String(v)
    }
    const rows = SHOWN.map((k) => [k, text(k)] as const)
    const filled = rows.filter(([, v]) => v)
    return (
      <div className='grid gap-3'>
        {filled.length > 0 ? (
          <dl className='grid grid-cols-[minmax(7rem,max-content)_1fr] gap-x-4 gap-y-2 text-sm'>
            {filled.map(([k, v]) => (
              <div key={k} className='contents'>
                <dt className='text-muted-foreground'>{t(`field.${k}`)}</dt>
                <dd className='min-w-0 whitespace-pre-wrap'>{v}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className='text-sm text-muted-foreground'>{t('bet.empty')}</p>
        )}
        {editable && (
          <Button
            size='sm'
            variant='outline'
            className='w-fit'
            onClick={() => setDraft({})}
          >
            {filled.length ? t('bet.edit') : t('bet.fill')}
          </Button>
        )}
      </div>
    )
  }

  const choices = {
    appetite: APPETITES,
    service_class: CLASSES,
    risk_tier: TIERS,
    data_class: DATA_CLASSES,
  } as const
  return (
    <form
      className='grid gap-4'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          { story: storyId, fields: draft },
          { onSuccess: () => setDraft(null), onError: failed }
        )
      }}
    >
      {FIRST.map((k) => (
        <TextField
          key={k}
          label={t(`field.${k}`)}
          hint={t(`field.hint.${k}`)}
          value={value(k)}
          multiline={k === 'problem'}
          onChange={set(k)}
        />
      ))}
      <div className='grid gap-4 sm:grid-cols-3'>
        {(['outcome_from', 'outcome_to', 'outcome_source'] as const).map(
          (k) => (
            <TextField
              key={k}
              label={t(`field.${k}`)}
              value={value(k)}
              onChange={set(k)}
            />
          )
        )}
      </div>
      {(['out_of_scope', 'rabbit_holes'] as const).map((k) => (
        <TextField
          key={k}
          label={t(`field.${k}`)}
          hint={t(`field.hint.${k}`)}
          value={value(k)}
          multiline
          onChange={set(k)}
        />
      ))}
      {(Object.keys(choices) as (keyof typeof choices)[])
        .filter((k) => k !== 'appetite' || !fixed)
        .map((k) => (
          <Choice<string>
            key={k}
            label={t(`field.${k}`)}
            value={value(k)}
            onChange={set(k)}
            options={choices[k].map((v) => ({
              value: v,
              label: t(`option.${k}.${v}` as 'option.risk_tier.1'),
              hint: t(`option.hint.${k}.${v}` as 'option.hint.risk_tier.1'),
            }))}
          />
        ))}
      <AmountField
        label={t('field.ai_budget')}
        value={value('ai_budget')}
        className='max-w-52'
        onChange={set('ai_budget')}
      />
      <div className='flex gap-2'>
        <Button type='submit' size='sm' disabled={save.isPending}>
          {save.isPending && <Loader2 className='animate-spin' />}
          {t('common:actions.save')}
        </Button>
        <Button
          type='button'
          size='sm'
          variant='ghost'
          onClick={() => setDraft(null)}
        >
          {t('common:actions.cancel')}
        </Button>
      </div>
    </form>
  )
}

/** [path at the server, what the button says] */
const BET_TEXT = ['text/bet', 'bet.copyBet'] as const
const TEXTS = [BET_TEXT, ['text/spec', 'bet.copySpec']] as const
const LATE_TEXTS = [BET_TEXT, ['text/g3', 'bet.copyG3']] as const

function CopyButtons({
  detail,
  projectId,
}: {
  detail: CardDetail
  projectId: number
}) {
  const { t } = useTranslation('pod')
  const copy = useCopyText(projectId, detail.card.id)
  const late = detail.card.stage === 'live' || detail.card.stage === 'reviewed'
  return (
    <span className='ms-auto flex flex-wrap gap-1'>
      {(late ? LATE_TEXTS : TEXTS).map(([path, label]) => (
        <Button
          key={path}
          size='sm'
          variant='ghost'
          disabled={copy.isPending}
          onClick={() => copy.mutate(path)}
        >
          <Copy /> {t(label)}
        </Button>
      ))}
    </span>
  )
}

function Decisions({ detail }: { detail: CardDetail }) {
  const { t } = useTranslation('pod')
  const format = useFormat()
  return (
    <Part title={t('decisions.title')}>
      <ol className='grid gap-3 text-sm'>
        {detail.decisions.map((g) => (
          <li key={g.id} className='grid gap-0.5'>
            <p>
              <span className='font-medium'>
                {g.gate.toUpperCase()}:{' '}
                {t(`outcome.${g.outcome}` as 'outcome.pass')}
              </span>
              <span className='text-xs text-muted-foreground'>
                {' '}
                {g.on_behalf
                  ? t('decisions.behalf', {
                      owner: g.on_behalf,
                      by: g.recorded_by,
                    })
                  : g.recorded_by}
                {' · '}
                {format.date(g.decided_at)}
              </span>
            </p>
            {g.open_items.length > 0 && (
              <p className='text-xs text-muted-foreground'>
                {t('decisions.open', {
                  items: g.open_items
                    .map((i) => t(`item.${i.key}` as 'item.spec'))
                    .join(', '),
                  reason: g.open_items[0].reason,
                })}
              </p>
            )}
            {g.notes && <p className='whitespace-pre-wrap'>{g.notes}</p>}
          </li>
        ))}
      </ol>
    </Part>
  )
}
