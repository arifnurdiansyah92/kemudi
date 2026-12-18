import { useCallback, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  failed,
  podError,
  useChangeCard,
  useLookUp,
  usePodBoard,
  usePodConfig,
  useRelease,
  type PodError,
} from '@/lib/pod/queries'
import { STAGE_NAME, type PodConfig, type Stage } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { AnswerDialog, AskDialog } from './ask-dialogs'
import { FullPod, GateDialog } from './gate-dialog'
import { stepFor, type PodMove } from './moves'
import { PodActionsContext, type OpenDialog } from './pod-actions-context'
import { RequestDialog } from './request-dialog'

/** Wraps a project's pages: the board, the sheet and the status menu all move
 * cards through here, so a gate opens the same form from everywhere. */
export function PodActionsProvider({
  projectId,
  onOpenCard,
  children,
}: {
  projectId: number
  onOpenCard?: (ref: number) => void
  children: React.ReactNode
}) {
  const config = usePodConfig(projectId)
  if (!config.data?.enabled) return children
  return (
    <Provider config={config.data} onOpenCard={onOpenCard}>
      {children}
    </Provider>
  )
}

function Provider({
  config,
  onOpenCard,
  children,
}: {
  config: PodConfig
  onOpenCard?: (ref: number) => void
  children: React.ReactNode
}) {
  const { t } = useTranslation('pod')
  const project = config.project.id
  const board = usePodBoard(project, true)
  const change = useChangeCard(project)
  const [open, setOpen] = useState<OpenDialog | null>(null)
  const { mutateAsync, isPending } = change
  const { mutateAsync: release, isPending: releasing } = useRelease(project)
  const lookUp = useLookUp(project)

  // Awaited, not given callbacks: those of a first drag are dropped when a
  // second one follows before its answer.
  const plain = useCallback(
    async (m: PodMove, override?: string) => {
      try {
        await mutateAsync({
          story: m.story,
          from_stage: m.from,
          stage: m.to,
          lane: m.lane,
          ...(override && { kemudi_override: override }),
        })
        setOpen(null)
        return true
      } catch (e) {
        const error = podError(e)
        if (error.code === 'wip' || error.code === 'expedite')
          setOpen({ type: 'full', move: m, error })
        else if (error.code === 'moved')
          toast.error(
            t('errors.movedTo', {
              ref: m.ref,
              stage: STAGE_NAME[error.data.stage as Stage] ?? '?',
            })
          )
        else failed(e)
        return false
      }
    },
    [mutateAsync, t]
  )

  // What was read before the service went away must not hold a move back.
  const down = board.isError
  const cards = down ? undefined : board.data?.cards
  const move = useCallback(
    async (m: PodMove) => {
      const view = down ? null : (cards?.[m.story] ?? (await lookUp(m.story)))
      const step = stepFor(view, m.from, m.to)
      if (step.do === 'gate')
        setOpen({
          type: 'gate',
          story: m.story,
          gate: step.gate,
          outcome: step.outcome,
          pod: typeof m.lane === 'number' ? m.lane : null,
        })
      else if (step.do === 'ask')
        setOpen({ type: 'ask', story: m.story, kind: step.kind })
      else if (step.do === 'answer')
        setOpen({ type: 'answer', story: m.story, ask: step.ask })
      else if (step.do === 'release')
        await release(m.story).then(
          () => toast.success(t('next.released')),
          failed
        )
      else if (step.do === 'notes') {
        toast.warning(t('next.closeNotes'))
        onOpenCard?.(m.ref)
      } else if (step.do === 'restart') {
        if (await plain({ ...m, to: 'intake', lane: null }))
          toast.info(t('next.restarted', { ref: m.ref }))
      } else await plain(m)
    },
    [cards, down, lookUp, onOpenCard, plain, release, t]
  )

  const value = useMemo(
    () => ({ config, open: setOpen, move, moving: isPending || releasing }),
    [config, move, isPending, releasing]
  )
  const close = () => setOpen(null)

  return (
    <PodActionsContext.Provider value={value}>
      {children}
      {open?.type === 'gate' && (
        <GateDialog
          key={`${open.story}-${open.gate}`}
          config={config}
          storyId={open.story}
          gate={open.gate}
          outcome={open.outcome}
          pod={open.pod}
          onClose={close}
        />
      )}
      {open?.type === 'ask' && (
        <AskDialog
          config={config}
          storyId={open.story}
          kind={open.kind}
          onClose={close}
        />
      )}
      {open?.type === 'answer' && (
        <AnswerDialog
          config={config}
          storyId={open.story}
          askId={open.ask}
          onClose={close}
        />
      )}
      {open?.type === 'request' && (
        <RequestDialog config={config} onClose={close} onCreated={onOpenCard} />
      )}
      {open?.type === 'full' && (
        <FullDialog
          config={config}
          move={open.move}
          error={open.error}
          pending={isPending}
          onClose={close}
          onAnyway={(reason) => void plain(open.move, reason)}
        />
      )}
    </PodActionsContext.Provider>
  )
}

/** The pod is full, for a move that needs no other form. */
function FullDialog({
  config,
  move,
  error,
  pending,
  onClose,
  onAnyway,
}: {
  config: PodConfig
  move: PodMove
  error: PodError
  pending: boolean
  onClose: () => void
  onAnyway: (reason: string) => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  const [reason, setReason] = useState('')
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader className='text-start'>
          <DialogTitle>{t('conflict.title')}</DialogTitle>
          <DialogDescription>
            {t('conflict.move', { ref: move.ref, stage: STAGE_NAME[move.to] })}
          </DialogDescription>
        </DialogHeader>
        <FullPod
          error={error}
          config={config}
          pod={typeof move.lane === 'number' ? move.lane : null}
          mayOverride={error.data.can_override === true}
          mayWait={false}
          override={reason}
          onOverride={setReason}
          pending={pending}
          onAnyway={() => onAnyway(reason)}
        />
        <DialogFooter>
          <Button onClick={onClose}>
            {move.from
              ? t('conflict.leave', { stage: STAGE_NAME[move.from] })
              : t('common:actions.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
