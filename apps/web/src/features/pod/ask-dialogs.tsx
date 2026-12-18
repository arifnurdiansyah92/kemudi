import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { Loader2, Plus, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { podErrorText, useAnswer, useAsk, usePodCard } from '@/lib/pod/queries'
import type {
  Answer,
  Ask,
  AskKind,
  CardDetail,
  PodConfig,
} from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { ClientMessage, type MessageKind } from './client-message'
import {
  Choice,
  DateField,
  Field,
  Missing,
  ProofInput,
  TextField,
} from './form'
import { selectClass, today } from './form-utils'

/** Which of a signatory's rights covers a kind of question. */
const RIGHT: Record<AskKind, 'g1' | 'uat' | 'cr' | 'bast' | null> = {
  clarification: null,
  g1: 'g1',
  uat: 'uat',
  cr_offer: 'cr',
  cr_interim: 'cr',
  addendum: 'cr',
  bast: 'bast',
}

const MESSAGE: Partial<Record<AskKind, MessageKind>> = {
  clarification: 'clarification',
  g1: 'g1',
  uat: 'uat',
  cr_offer: 'cr_offer',
}

/** What counts as proof (the server checks it again). Both parties sign an
 * addendum and a BAST; a chat only clears up a question. */
const METHODS: Record<AskKind, string[]> = {
  clarification: ['email', 'minutes', 'signed_document', 'whatsapp'],
  g1: ['email', 'signed_document', 'e_signature', 'minutes'],
  uat: ['email', 'signed_document', 'e_signature', 'minutes'],
  cr_offer: ['email', 'signed_document', 'e_signature', 'minutes', 'letter'],
  cr_interim: ['email', 'signed_document', 'e_signature', 'minutes', 'letter'],
  addendum: ['signed_document', 'e_signature'],
  bast: ['signed_document', 'e_signature'],
}

const CHANNELS = ['email', 'whatsapp', 'meeting', 'letter'] as const
const COUNTS = ['passed', 'failed', 'undecided'] as const

type Shell = {
  config: PodConfig
  storyId: number
  onClose: () => void
}

function CardDialog({
  config,
  storyId,
  onClose,
  title,
  children,
}: Shell & {
  title: string
  children: (detail: CardDetail) => React.ReactNode
}) {
  const detail = usePodCard(config.project.id, storyId)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-xl'>
        <DialogHeader className='text-start'>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {detail.data &&
              `#${detail.data.card.ref} ${detail.data.card.subject}`}
          </DialogDescription>
        </DialogHeader>
        {detail.data ? (
          children(detail.data)
        ) : detail.isError ? (
          <p role='alert' className='text-sm text-destructive'>
            {podErrorText(detail.error)}
          </p>
        ) : (
          <Skeleton className='h-48 w-full' />
        )}
      </DialogContent>
    </Dialog>
  )
}

/* ---------- asking ---------- */

export function AskDialog(props: Shell & { kind: AskKind }) {
  const { t } = useTranslation('pod')
  return (
    <CardDialog {...props} title={t(`ask.title.${props.kind}`)}>
      {(detail) => <AskForm {...props} detail={detail} />}
    </CardDialog>
  )
}

function AskForm({
  config,
  kind,
  detail,
  onClose,
}: Shell & { kind: AskKind; detail: CardDetail }) {
  const { t } = useTranslation(['pod', 'common'])
  const project = config.project.id
  const ask = useAsk(project, detail.card.id)
  const right = RIGHT[kind]
  const people = detail.signatories
    .filter((s) => !right || s.may.includes(right))
    .map((s) => s.name)
  const [recipient, setRecipient] = useState(
    people[0] ?? detail.request?.requested_by ?? ''
  )
  const [channel, setChannel] = useState('email')
  const [date, setDate] = useState(today())
  const [links, setLinks] = useState<{ label: string; url: string }[]>([])
  const [sent, setSent] = useState(false)
  const needsLink = kind === 'uat' || kind === 'bast'
  const linksLabel = t(needsLink ? `ask.links.${kind}` : 'ask.links.other')
  const unlinked = needsLink && !links.some((l) => l.url.trim())
  const message = MESSAGE[kind]

  if (sent && message)
    return (
      <div className='grid gap-4'>
        <p className='text-sm'>{t('ask.sendNow')}</p>
        <ClientMessage
          projectId={project}
          storyId={detail.card.id}
          kind={message}
        />
        <DialogFooter>
          <Button onClick={onClose}>{t('common:actions.done')}</Button>
        </DialogFooter>
      </div>
    )

  return (
    <form
      className='grid gap-5'
      onSubmit={(e) => {
        e.preventDefault()
        ask.mutate(
          {
            kind,
            recipient,
            channel,
            package: links.filter((l) => l.url.trim()),
            ...(date !== today() && { asked_at: `${date}T09:00:00` }),
          },
          {
            onSuccess: () => {
              toast.success(t('ask.saved'))
              if (message && !detail.internal) setSent(true)
              else onClose()
            },
          }
        )
      }}
    >
      <p className='text-sm text-muted-foreground'>
        {t(`ask.hint.${kind}`, { count: detail.sla_days })}
      </p>
      <TextField
        label={t('ask.recipient')}
        value={recipient}
        list={people}
        onChange={setRecipient}
      />
      <Links label={linksLabel} value={links} onChange={setLinks} />
      <div className='grid gap-4 sm:grid-cols-2'>
        <Field label={t('ask.channel')}>
          {(id) => (
            <select
              id={id}
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
              className={selectClass}
            >
              {CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {t(`channel.${c}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <DateField label={t('ask.date')} value={date} onChange={setDate} />
      </div>
      {ask.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(ask.error)}
        </p>
      )}
      <DialogFooter className='items-center'>
        <Missing items={[unlinked && linksLabel, !date && t('ask.date')]} />
        <Button type='button' variant='outline' onClick={onClose}>
          {t('common:actions.cancel')}
        </Button>
        <Button type='submit' disabled={ask.isPending || unlinked || !date}>
          {ask.isPending && <Loader2 className='animate-spin' />}
          {t(`ask.submit.${kind}`)}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Links to what is put in front of the client; a repo path is fine too. */
function Links({
  label,
  value,
  onChange,
}: {
  label: string
  value: { label: string; url: string }[]
  onChange: (v: { label: string; url: string }[]) => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  const rows = value.length ? value : [{ label: '', url: '' }]
  const set = (i: number, url: string) =>
    onChange(rows.map((r, n) => (n === i ? { ...r, url } : r)))
  return (
    <div role='group' aria-label={label} className='grid gap-1.5'>
      <span className='text-sm font-medium'>{label}</span>
      {rows.map((r, i) => (
        <div key={i} className='flex gap-2'>
          <Input
            value={r.url}
            aria-label={`${label} ${i + 1}`}
            placeholder={t('ask.linkPlaceholder')}
            maxLength={1000}
            onChange={(e) => set(i, e.target.value)}
          />
          {rows.length > 1 && (
            <Button
              type='button'
              variant='ghost'
              size='icon'
              aria-label={t('common:actions.remove')}
              onClick={() => onChange(rows.filter((_, n) => n !== i))}
            >
              <X />
            </Button>
          )}
        </div>
      ))}
      <Button
        type='button'
        variant='ghost'
        size='sm'
        className='w-fit'
        disabled={!rows[rows.length - 1].url.trim()}
        onClick={() => onChange([...rows, { label: '', url: '' }])}
      >
        <Plus /> {t('ask.addLink')}
      </Button>
    </div>
  )
}

/* ---------- the answer ---------- */

export function AnswerDialog(props: Shell & { askId: number }) {
  const { t } = useTranslation('pod')
  return (
    <CardDialog {...props} title={t('answer.title')}>
      {(detail) => {
        const ask = detail.asks.find((a) => a.id === props.askId)
        return ask ? (
          <AnswerForm {...props} detail={detail} ask={ask} />
        ) : (
          <p className='text-sm'>{t('answer.gone')}</p>
        )
      }}
    </CardDialog>
  )
}

const ANSWERS: Answer[] = [
  'approved',
  'approved_with_notes',
  'rejected',
  'postponed',
  'withdrawn',
]

function AnswerForm({
  config,
  ask,
  detail,
  onClose,
}: Shell & { ask: Ask; detail: CardDetail }) {
  const { t } = useTranslation(['pod', 'common'])
  const format = useFormat()
  const save = useAnswer(config.project.id)
  const right = RIGHT[ask.kind]
  const signers = detail.signatories.filter(
    (s) => !right || s.may.includes(right)
  )
  // Only the client's own list may sign; for a clarification, and for an
  // internal product, anybody can answer.
  const listed = !!right && !detail.internal
  const [answer, setAnswer] = useState<Answer | ''>('')
  const [signer, setSigner] = useState(
    listed
      ? ((signers.find((s) => s.name === ask.recipient) ?? signers[0])?.name ??
          '')
      : ask.recipient
  )
  const [method, setMethod] = useState(METHODS[ask.kind][0])
  const [date, setDate] = useState(today())
  const [files, setFiles] = useState<File[]>([])
  const [links, setLinks] = useState<string[]>([])
  const [notes, setNotes] = useState('')
  const [number, setNumber] = useState('')
  const [counts, setCounts] = useState({
    passed: '',
    failed: '',
    undecided: '',
  })
  const gone = answer === 'withdrawn'
  const priced = right === 'cr'
  const count = (v: string) => (v === '' ? null : Number(v))
  const missing = [
    !answer && t('answer.label'),
    !gone && !signer.trim() && t('answer.signer'),
    !gone && !date && t('answer.date'),
    !gone && !files.length && !links.length && t('answer.proof'),
    !!answer && answer !== 'approved' && !notes.trim() && t('answer.notes'),
  ].filter((x): x is string => !!x)

  if (listed && !signers.length)
    return (
      <div className='grid gap-4'>
        <p className='text-sm'>{t('answer.noSigners')}</p>
        <DialogFooter>
          <Button variant='outline' onClick={onClose}>
            {t('common:actions.close')}
          </Button>
        </DialogFooter>
      </div>
    )

  return (
    <form
      className='grid gap-5'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          {
            ask: ask.id,
            files: gone ? [] : files,
            data: {
              answer,
              signer,
              position: signers.find((s) => s.name === signer)?.position ?? '',
              method: gone ? '' : method,
              notes,
              links: gone ? [] : links,
              number,
              ...(date !== today() && { answered_at: `${date}T12:00:00` }),
              ...(ask.kind === 'uat' && !gone
                ? {
                    passed: count(counts.passed),
                    failed: count(counts.failed),
                    undecided: count(counts.undecided),
                  }
                : {}),
            },
          },
          {
            onSuccess: () => {
              toast.success(t('answer.saved'))
              onClose()
            },
          }
        )
      }}
    >
      <p className='text-sm text-muted-foreground'>
        {t('answer.asked', {
          kind: t(`ask.kind.${ask.kind}`),
          date: format.date(ask.asked_at),
          recipient: ask.recipient || '-',
        })}
      </p>
      <Choice
        label={t('answer.label')}
        value={answer}
        onChange={setAnswer}
        options={ANSWERS.map((a) => ({
          value: a,
          label: t(`answer.${a}`),
          hint: t(`answer.hint.${a}`),
        }))}
      />
      {!gone && (
        <>
          {ask.kind === 'uat' && (
            <div className='grid grid-cols-3 gap-3'>
              {COUNTS.map((k) => (
                <TextField
                  key={k}
                  type='number'
                  whole
                  label={t(`answer.count.${k}`)}
                  value={counts[k]}
                  onChange={(v) => setCounts({ ...counts, [k]: v })}
                />
              ))}
            </div>
          )}
          <div className='grid gap-4 sm:grid-cols-2'>
            {listed ? (
              <Field label={t('answer.signer')} hint={t('answer.signerHint')}>
                {(id) => (
                  <select
                    id={id}
                    value={signer}
                    onChange={(e) => setSigner(e.target.value)}
                    className={selectClass}
                  >
                    {signers.map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.position ? `${s.name}, ${s.position}` : s.name}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
            ) : (
              <TextField
                label={t('answer.signer')}
                value={signer}
                onChange={setSigner}
              />
            )}
            <Field label={t('answer.method')} hint={t('answer.methodHint')}>
              {(id) => (
                <select
                  id={id}
                  value={method}
                  onChange={(e) => setMethod(e.target.value)}
                  className={selectClass}
                >
                  {METHODS[ask.kind].map((m) => (
                    <option key={m} value={m}>
                      {t(`method.${m}` as 'method.email')}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <DateField
              label={t('answer.date')}
              value={date}
              min={ask.asked_at.slice(0, 10)}
              onChange={setDate}
            />
            {ask.kind === 'addendum' && (
              <TextField
                label={t('answer.number')}
                value={number}
                onChange={setNumber}
              />
            )}
          </div>
          <ProofInput
            label={t('answer.proof')}
            hint={t(priced ? 'answer.proofPriced' : 'answer.proofHint')}
            files={files}
            links={links}
            onFiles={setFiles}
            onLinks={setLinks}
          />
        </>
      )}
      <TextField
        label={
          answer === 'approved' || !answer
            ? t('gate.notesOptional')
            : t('answer.notes')
        }
        value={notes}
        multiline
        onChange={setNotes}
      />
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      <DialogFooter className='items-center'>
        <Missing items={missing} />
        <Button type='button' variant='outline' onClick={onClose}>
          {t('common:actions.cancel')}
        </Button>
        <Button type='submit' disabled={save.isPending || missing.length > 0}>
          {save.isPending && <Loader2 className='animate-spin' />}
          {t('answer.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
