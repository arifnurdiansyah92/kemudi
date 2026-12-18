import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { currentLanguage } from '@/i18n'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  failed,
  fetchHandover,
  podErrorText,
  useChangeCard,
  useNow,
} from '@/lib/pod/queries'
import {
  STAGE_NAME,
  type Brief,
  type Load,
  type Now,
  type Pod,
  type ReviewLine,
  type Signal,
  type Todo,
} from '@/lib/pod/types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { signalText } from '@/features/pod/signal-text'
import { Dot } from '@/features/pod/signals'

/** What to decide today, who may pull what, and Monday's list. */
export function NowTab({ clusterId }: { clusterId: number }) {
  const { t } = useTranslation(['flow', 'pod'])
  const format = useFormat()
  const now = useNow(clusterId)
  if (!now.data)
    return now.isError ? (
      <p role='alert' className='text-sm text-destructive'>
        {podErrorText(now.error)}
      </p>
    ) : (
      <Skeleton className='h-64 w-full' />
    )
  const d = now.data
  return (
    <div className='grid gap-8'>
      {now.isError && (
        <p role='status' className='text-sm text-muted-foreground'>
          {podErrorText(now.error)}
        </p>
      )}
      <Block title={t('decisions.title')} count={d.decisions.length}>
        {d.decisions.length === 0 ? (
          <Empty>
            {t('decisions.none', { date: format.date(d.next_review, 'long') })}
          </Empty>
        ) : (
          <List>
            {d.decisions.map((x) => (
              <Decision key={`${x.card.id}-${x.code}`} todo={x} />
            ))}
          </List>
        )}
      </Block>
      <Block title={t('room.title')}>
        <Room now={d} clusterId={clusterId} />
      </Block>
      <Block
        title={t('review.title', { date: format.date(d.next_review, 'long') })}
        count={d.review.length}
      >
        {d.review.length === 0 ? (
          <Empty>{t('review.none')}</Empty>
        ) : (
          <List>
            {d.review.map((r) => (
              <ReviewRow key={r.card.id} line={r} />
            ))}
          </List>
        )}
      </Block>
      <Block title={t('waiting.title')} count={d.waiting.length}>
        {d.waiting.length === 0 ? (
          <Empty>{t('waiting.none')}</Empty>
        ) : (
          <List>
            {d.waiting.map((a) => (
              <li
                key={a.id}
                className='flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5 text-sm'
              >
                <CardLink card={a.card} />
                <span className='ms-auto text-muted-foreground tabular-nums'>
                  {t('waiting.line', {
                    kind: t(`pod:ask.kind.${a.kind}`),
                    day: a.day,
                    sla: a.sla_days,
                    due: format.date(a.due, 'dayMonth'),
                    recipient: a.recipient || '-',
                  })}
                </span>
              </li>
            ))}
          </List>
        )}
      </Block>
      {d.watch.length > 0 && <Watch now={d} />}
    </div>
  )
}

export function Block({
  title,
  count,
  aside,
  children,
}: {
  title: string
  count?: number
  aside?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    // min-w-0: a wide table scrolls inside its box, not the page.
    <section className='min-w-0'>
      <div className='mb-2 flex flex-wrap items-center gap-2'>
        <h2 className='text-base font-semibold'>{title}</h2>
        {!!count && (
          <span className='text-xs text-muted-foreground tabular-nums'>
            {count}
          </span>
        )}
        {aside}
      </div>
      {children}
    </section>
  )
}

const List = ({ children }: { children: React.ReactNode }) => (
  <ul className='divide-y rounded-lg border bg-card'>{children}</ul>
)

const Empty = ({ children }: { children: React.ReactNode }) => (
  <p className='rounded-lg border border-dashed px-4 py-3 text-sm text-muted-foreground'>
    {children}
  </p>
)

function CardLink({ card, className }: { card: Brief; className?: string }) {
  return (
    <span className={cn('min-w-0', className)}>
      <Link
        to='/p/$slug/kanban'
        params={{ slug: card.project.slug }}
        search={{ ref: card.ref }}
        className='underline-offset-4 hover:underline'
      >
        <span className='text-muted-foreground tabular-nums'>#{card.ref}</span>{' '}
        {card.subject}
      </Link>
      <span className='block text-xs text-muted-foreground'>
        {[card.project.name, card.pod?.name, STAGE_NAME[card.stage]]
          .filter(Boolean)
          .join(' · ')}
      </span>
    </span>
  )
}

/** Codes that are not signals on a card: the pod is done, somebody decides.
 * The signals keep the board's words, from the board's own texts. */
function useTodoText(todo: Todo): string {
  const { t } = useTranslation('flow')
  const { t: onCard } = useTranslation(['pod', 'common'])
  if (todo.code === 'gate_ready')
    return t('decisions.gate_ready', { gate: todo.gate?.toUpperCase() })
  if (todo.code === 'release') return t('decisions.release')
  if (todo.code === 'cr_decide')
    return t('decisions.cr_decide', {
      cr: `CR-${String(todo.cr).padStart(3, '0')}`,
    })
  return signalText(onCard, todo as unknown as Signal)
}

function Decision({ todo }: { todo: Todo }) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const text = useTodoText(todo)
  return (
    <li className='grid gap-x-4 gap-y-1 px-4 py-2.5 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_10rem] sm:items-baseline'>
      <span className='flex items-baseline gap-2 font-medium'>
        <Dot level={todo.level || 'none'} className='relative top-px' />
        {text}
      </span>
      <CardLink card={todo.card} />
      <span className='text-xs text-muted-foreground sm:text-end'>
        {todo.person?.name ??
          (todo.role
            ? t(`pod:role.${todo.role}` as 'pod:role.pd_business')
            : '')}
      </span>
    </li>
  )
}

/** Who may pull: a limit spans every project, so it is per pod and nowhere
 * else on this page. */
function Room({ now, clusterId }: { now: Now; clusterId: number }) {
  const { t } = useTranslation(['flow', 'common'])
  const [writing, setWriting] = useState<Pod | null>(null)
  return (
    <div className='overflow-x-auto rounded-lg border bg-card'>
      <table className='w-full min-w-lg text-sm'>
        <thead>
          <tr className='border-b text-xs text-muted-foreground'>
            <th className='px-4 py-2 text-start font-medium'>
              {t('room.pod')}
            </th>
            <th className='px-4 py-2 text-start font-medium'>
              {STAGE_NAME.shaping}
            </th>
            <th className='px-4 py-2 text-start font-medium'>
              {t('room.build')}
            </th>
            <th className='px-4 py-2 text-start font-medium'>
              {t('room.client')}
            </th>
            <th />
          </tr>
        </thead>
        <tbody className='divide-y'>
          {now.cluster.pods.map((pod) => {
            const load = now.load.pods.find((p) => p.pod === pod.id)
            return (
              <tr key={pod.id}>
                <th scope='row' className='px-4 py-2 text-start font-medium'>
                  {pod.name}
                  <span className='block text-xs font-normal text-muted-foreground'>
                    {[pod.pd_business?.name, pod.pd_technical?.name]
                      .filter(Boolean)
                      .join(' + ')}
                  </span>
                </th>
                <Places part={load?.shaping} />
                <Places part={load?.build} />
                <td className='px-4 py-2 tabular-nums'>
                  {load?.client.count ?? 0}
                </td>
                <td className='px-4 py-2 text-end'>
                  <Button
                    size='sm'
                    variant='ghost'
                    onClick={() => setWriting(pod)}
                  >
                    {t('handover.write')}
                  </Button>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {writing && (
        <Handover
          clusterId={clusterId}
          pod={writing}
          onClose={() => setWriting(null)}
        />
      )}
    </div>
  )
}

function Places({ part }: { part?: Load['pods'][number]['shaping'] }) {
  const { t } = useTranslation('flow')
  if (!part) return <td className='px-4 py-2'>-</td>
  const free = part.count < part.limit
  const over = part.count > part.limit
  return (
    <td className='px-4 py-2'>
      <span className='tabular-nums'>
        {part.count}/{part.limit}
      </span>{' '}
      <span className='inline-flex items-center gap-1.5 text-xs text-muted-foreground'>
        {over && <Dot level='red' />}
        {over ? t('room.over') : free ? t('room.free') : t('room.full')}
      </span>
      <span className='block text-xs text-muted-foreground'>
        {part.cards.map((c) => `#${c.ref} (${c.project})`).join(', ')}
        {part.hidden > 0 && ` +${part.hidden}`}
      </span>
    </td>
  )
}

function ReviewRow({ line }: { line: ReviewLine }) {
  const { t } = useTranslation(['flow', 'pod'])
  const format = useFormat()
  const { card } = line
  const f = card.fields
  const facts = [
    f.appetite,
    f.service_class && f.service_class !== 'Standard' ? f.service_class : null,
    card.due_date && format.date(card.due_date, 'dayMonth'),
    f.risk_tier && `Tier ${f.risk_tier}`,
    line.label && t(`pod:label.${line.label.label}`),
  ].filter(Boolean)
  return (
    <li className='grid gap-x-4 gap-y-1 px-4 py-2.5 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:items-baseline'>
      <CardLink card={card} className={cn(line.postponed && 'opacity-60')} />
      <span className='grid gap-0.5 sm:text-end'>
        <span>
          {line.spent
            ? t('review.spent')
            : line.postponed
              ? t('review.postponed', {
                  date: format.date(line.until!, 'dayMonth'),
                })
              : line.waiting
                ? t('review.waiting')
                : line.missing.length
                  ? t('review.missing', {
                      items: line.missing
                        .map((k) => t(`pod:item.${k}` as 'pod:item.spec'))
                        .join(', '),
                    })
                  : t('review.ready')}
        </span>
        <span className='text-xs text-muted-foreground'>
          {facts.join(' · ')}
          {line.latest_start &&
            ` · ${t(line.too_late ? 'review.tooLate' : 'review.latestStart', {
              date: format.date(line.latest_start, 'dayMonth'),
            })}`}
        </span>
      </span>
    </li>
  )
}

/** Signals the pods act on themselves; here so nobody has to ask. */
function Watch({ now }: { now: Now }) {
  const { t } = useTranslation('flow')
  const { t: onCard } = useTranslation(['pod', 'common'])
  return (
    <details>
      <summary className='cursor-pointer text-sm text-muted-foreground'>
        {t('watch.title', { count: now.watch.length })}
      </summary>
      <ul className='mt-2 divide-y rounded-lg border bg-card'>
        {now.watch.map((s) => (
          <li
            key={`${s.card.id}-${s.code}`}
            className='grid gap-x-4 gap-y-1 px-4 py-2.5 text-sm sm:grid-cols-2 sm:items-baseline'
          >
            <span className='flex items-baseline gap-2'>
              <Dot level={s.level} className='relative top-px' />
              {signalText(onCard, s)}
            </span>
            <CardLink card={s.card} />
          </li>
        ))}
      </ul>
    </details>
  )
}

/** The daily hand-over, filled in with what Kemudi knows of the pod's day. */
function Handover({
  clusterId,
  pod,
  onClose,
}: {
  clusterId: number
  pod: Pod
  onClose: () => void
}) {
  const { t } = useTranslation(['flow', 'common'])
  const [draft, setDraft] = useState<Awaited<
    ReturnType<typeof fetchHandover>
  > | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asked, setAsked] = useState(false)
  if (!asked) {
    setAsked(true)
    fetchHandover(clusterId, pod.id, currentLanguage()).then(setDraft, setError)
  }
  const save = useChangeCard(draft?.project_id ?? 0)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className='sm:max-w-xl'>
        <DialogHeader className='text-start'>
          <DialogTitle>{t('handover.title', { pod: pod.name })}</DialogTitle>
          <DialogDescription>{t('handover.body')}</DialogDescription>
        </DialogHeader>
        {error ? (
          <p role='alert' className='text-sm text-destructive'>
            {podErrorText(error)}
          </p>
        ) : !draft ? (
          <Skeleton className='h-56 w-full' />
        ) : (
          <Textarea
            value={draft.text}
            rows={12}
            aria-label={t('handover.title', { pod: pod.name })}
            className='field-sizing-content max-h-[60vh] text-sm'
            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
          />
        )}
        <DialogFooter>
          <Button
            variant='outline'
            disabled={!draft}
            onClick={async () => {
              await navigator.clipboard.writeText(draft!.text)
              toast.success(t('common:status.copied'))
            }}
          >
            {t('common:actions.copy')}
          </Button>
          <Button
            disabled={!draft?.story_id || save.isPending}
            onClick={() =>
              save.mutate(
                { story: draft!.story_id!, comment: draft!.text },
                {
                  onSuccess: () => {
                    toast.success(t('handover.saved'))
                    onClose()
                  },
                  onError: failed,
                }
              )
            }
          >
            {t('handover.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
