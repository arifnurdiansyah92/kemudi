import { createContext, useContext, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  closestCorners,
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragOverEvent,
  type UniqueIdentifier,
} from '@dnd-kit/core'
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { ChevronsLeftRight, ChevronsRightLeft, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { failed, useLoad, usePodBoard, usePodCards } from '@/lib/pod/queries'
import {
  STAGE_NAME,
  type CardView,
  type Lane,
  type Load,
  type Pod,
  type PodCard,
  type PodConfig,
  type Stage,
} from '@/lib/pod/types'
import { api } from '@/lib/taiga/client'
import type { Project, UserStory } from '@/lib/taiga/types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { UserAvatar } from '@/components/user-avatar'
import type { Density } from '@/features/kanban/story-card'
import { useFolded } from '@/features/kanban/use-folded'
import { useRefParam } from '@/features/project/use-project'
import { StatusDot } from '@/features/story/parts'
import { usePodActions } from './pod-actions-context'
import { signalText } from './signal-text'
import { Dot, Facts, SignalLine } from './signals'

const COLUMNS: Stage[] = [
  'shaping',
  'ready',
  'building',
  'review',
  'client',
  'live',
  'reviewed',
]

/** A row of the board: the Expedite lane, a pod, or cards no pod has yet. */
type Row = { key: string; lane: Lane; pod?: Pod }
type Cells = Record<string, number[]>
const cellKey = (row: string, stage: Stage) => `${row}:${stage}`
const INTAKE = 'intake:intake'

const rowOf = (lane: Lane) =>
  lane === 'expedite' ? 'expedite' : lane === null ? 'none' : `pod-${lane}`

type Props = {
  project: Project
  config: PodConfig
  stories: UserStory[] | undefined
  editable: boolean
  density: Density
  showArchived: boolean
}

/**
 * The pod board: column names once on top, Expedite first, then the requests
 * nobody has decided on, then one row per pod with what it may still pull.
 * Passing a gate opens its form (pod-actions.tsx); the form moves the card.
 */
export function PodBoard({
  project,
  config,
  stories,
  editable,
  density,
  showArchived,
}: Props) {
  const { t } = useTranslation('pod')
  const qc = useQueryClient()
  const actions = usePodActions()
  const board = usePodBoard(project.id, true)
  const cards = usePodCards(project.id, true)
  const load = useLoad(config.cluster.id)
  const { folded, toggle } = useFolded(project.id)

  const stageOf = useMemo(
    () =>
      new Map(Object.entries(config.stages).map(([s, id]) => [id, s as Stage])),
    [config.stages]
  )
  const laneOf = useMemo(
    () =>
      new Map<number, Lane>(
        config.lanes.map((l) => [l.swimlane, l.pod ?? 'expedite'])
      ),
    [config.lanes]
  )
  const byId = useMemo(
    () => new Map((stories ?? []).map((s) => [s.id, s])),
    [stories]
  )
  const flow = useMemo(
    () => new Map((cards.data?.cards ?? []).map((c) => [c.id, c])),
    [cards.data]
  )
  const place = (s: UserStory) => ({
    stage: stageOf.get(s.status) ?? ('intake' as Stage),
    lane: s.swimlane === null ? null : (laneOf.get(s.swimlane) ?? null),
  })

  const columns: Stage[] = showArchived ? [...COLUMNS, 'archived'] : COLUMNS
  // The pods of this project, the viewer's own first.
  const rows = useMemo<Row[]>(() => {
    const here = new Set(config.lanes.map((l) => l.pod))
    const mine = new Set(config.me.pods)
    const pods = config.cluster.pods
      .filter((p) => here.has(p.id))
      .sort((a, b) => Number(mine.has(b.id)) - Number(mine.has(a.id)))
    const lost = (stories ?? []).some((s) => {
      const at = place(s)
      return at.lane === null && at.stage !== 'intake'
    })
    return [
      { key: 'expedite', lane: 'expedite' as const },
      ...pods.map((pod) => ({ key: rowOf(pod.id), lane: pod.id, pod })),
      ...(lost ? [{ key: 'none', lane: null }] : []),
    ]
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, stories])

  const cells = useMemo(() => {
    const c: Cells = { [INTAKE]: [] }
    for (const row of rows)
      for (const stage of columns) c[cellKey(row.key, stage)] = []
    const sorted = [...(stories ?? [])].sort(
      (a, b) => a.kanban_order - b.kanban_order
    )
    for (const s of sorted) {
      const { stage, lane } = place(s)
      if (stage === 'intake' && lane !== 'expedite') c[INTAKE].push(s.id)
      // An incident in Intake waits in its own lane, where everybody looks.
      else if (stage === 'intake') c[cellKey('expedite', 'shaping')]?.push(s.id)
      else (c[cellKey(rowOf(lane), stage)] ?? c[INTAKE]).push(s.id)
    }
    return c
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stories, rows, showArchived, stageOf, laneOf])

  const [dragCells, setDragCells] = useState<Cells | null>(null)
  const [activeId, setActiveId] = useState<number | null>(null)
  const view = dragCells ?? cells
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  )
  const cellOf = (c: Cells, id: UniqueIdentifier) =>
    typeof id === 'string' && id.startsWith('cell:')
      ? id.slice(5)
      : Object.keys(c).find((k) => c[k].includes(Number(id)))

  function onDragOver({ active, over }: DragOverEvent) {
    if (!over || !dragCells) return
    const from = cellOf(dragCells, active.id)
    const to = cellOf(dragCells, over.id)
    if (!from || !to || from === to) return
    setDragCells((c) => {
      if (!c) return c
      const target = [...c[to]]
      const at = target.indexOf(Number(over.id))
      target.splice(at >= 0 ? at : target.length, 0, Number(active.id))
      return {
        ...c,
        [from]: c[from].filter((id) => id !== Number(active.id)),
        [to]: target,
      }
    })
  }

  async function reorder(story: UserStory, list: number[]) {
    // The order in Intake is the order of Monday's review. Taiga takes a
    // neighbour of the same lane only, and a request that waits for its pod
    // has the pod's lane already.
    const at = list.indexOf(story.id)
    const near = (id: number) => byId.get(id)?.swimlane === story.swimlane
    const after = list.slice(0, at).reverse().find(near)
    const before = list.slice(at + 1).find(near)
    try {
      await api.post('/userstories/bulk_update_kanban_order', {
        project_id: project.id,
        status_id: story.status,
        swimlane_id: story.swimlane ?? undefined,
        after_userstory_id: after,
        before_userstory_id: after ? undefined : before,
        bulk_userstories: [story.id],
      })
    } catch (error) {
      failed(error)
    } finally {
      qc.invalidateQueries({ queryKey: ['stories', project.id] })
    }
  }

  function onDragEnd({ active, over }: DragEndEvent) {
    const c = dragCells
    setActiveId(null)
    setDragCells(null)
    const story = byId.get(Number(active.id))
    const to = c && over ? cellOf(c, over.id) : undefined
    if (!c || !over || !story || !to || !actions) return
    const from = place(story)
    const [rowKey, stage] = to.split(':') as [string, Stage]
    const row = rows.find((r) => r.key === rowKey)
    if (cells[to].includes(story.id)) {
      let list = c[to]
      const a = list.indexOf(story.id)
      const b = list.indexOf(Number(over.id))
      if (b >= 0 && b !== a) list = arrayMove(list, a, b)
      if (list.join() !== cells[to].join()) void reorder(story, list)
      return
    }
    const lane = to === INTAKE ? from.lane : (row?.lane ?? null)
    void actions.move({
      story: story.id,
      ref: story.ref,
      from: from.stage,
      to: stage,
      lane: to === INTAKE && lane === 'expedite' ? null : lane,
    })
  }

  const face = (
    id: number,
    props?: Partial<React.ComponentProps<typeof PodCardFace>>
  ) => {
    const story = byId.get(id)
    return story ? (
      <PodCardFace
        project={project}
        story={story}
        view={board.data?.cards[id]}
        card={flow.get(id)}
        density={density}
        {...props}
      />
    ) : null
  }

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCorners}
      autoScroll={{ threshold: { x: 0.05, y: 0.1 }, acceleration: 6 }}
      onDragStart={({ active }) => {
        setActiveId(Number(active.id))
        setDragCells(cells)
      }}
      onDragOver={onDragOver}
      onDragEnd={onDragEnd}
      onDragCancel={() => {
        setActiveId(null)
        setDragCells(null)
      }}
    >
      {board.isError && (
        <p role='status' className='mb-3 text-sm text-muted-foreground'>
          {t('board.aiDown')}
        </p>
      )}
      <div className='-mx-4 flex-1 overflow-auto px-4 pb-4'>
        <Requests
          ids={stories ? view[INTAKE] : undefined}
          editable={editable}
          face={face}
          onNew={() => actions?.open({ type: 'request' })}
        />
        {/* As wide as its columns, so the sticky header spans all of them. */}
        <div className='min-w-max'>
          <div
            role='row'
            className='sticky top-0 z-10 flex gap-2 bg-background py-2'
          >
            {columns.map((stage) => (
              <ColumnHead
                key={stage}
                stage={stage}
                name={
                  project.us_statuses.find((s) => s.id === config.stages[stage])
                    ?.name ?? STAGE_NAME[stage]
                }
                color={
                  project.us_statuses.find((s) => s.id === config.stages[stage])
                    ?.color ?? '#70728F'
                }
                count={rows.reduce(
                  (n, r) => n + (view[cellKey(r.key, stage)]?.length ?? 0),
                  0
                )}
                folded={folded.has(config.stages[stage] ?? 0)}
                onToggle={() => toggle(config.stages[stage] ?? 0)}
              />
            ))}
          </div>
          {rows.map((row) => {
            const empty =
              row.key === 'expedite' &&
              columns.every((s) => !view[cellKey(row.key, s)]?.length)
            return (
              <section
                key={row.key}
                aria-label={rowTitle(t, row)}
                className='mb-3 border-t pt-2'
              >
                <RowHead
                  title={rowTitle(t, row)}
                  row={row}
                  load={load.data}
                  here={config.project.slug}
                  mine={!!row.pod && config.me.pods.includes(row.pod.id)}
                />
                <div
                  className={cn('flex gap-2', empty && !activeId && 'hidden')}
                >
                  {columns.map((stage) => (
                    <Cell
                      key={stage}
                      id={cellKey(row.key, stage)}
                      label={t('board.cell', {
                        stage: STAGE_NAME[stage],
                        row: rowTitle(t, row),
                      })}
                      ids={stories ? view[cellKey(row.key, stage)] : undefined}
                      folded={folded.has(config.stages[stage] ?? 0)}
                      editable={editable}
                      face={face}
                    />
                  ))}
                </div>
              </section>
            )
          })}
        </div>
      </div>
      <DragOverlay>{activeId && face(activeId, { lifted: true })}</DragOverlay>
    </DndContext>
  )
}

function rowTitle(
  t: ReturnType<typeof useTranslation<'pod'>>['t'],
  row: Row
): string {
  if (row.pod) return row.pod.name
  return row.lane === 'expedite' ? 'Expedite' : t('board.noPod')
}

/** Requests without a decision: they belong to no pod until G0. */
function Requests({
  ids,
  editable,
  face,
  onNew,
}: {
  ids: number[] | undefined
  editable: boolean
  face: (id: number) => React.ReactNode
  onNew: () => void
}) {
  const { t } = useTranslation('pod')
  const { setNodeRef, isOver } = useDroppable({ id: `cell:${INTAKE}` })
  return (
    <section aria-labelledby='pod-requests' className='mb-3'>
      <div className='mb-2 flex items-center gap-2'>
        <h2 id='pod-requests' className='text-sm font-semibold'>
          {t('board.requests')}
        </h2>
        {ids && (
          <span className='text-xs text-muted-foreground tabular-nums'>
            {ids.length}
          </span>
        )}
        <Button size='sm' variant='outline' className='ms-2' onClick={onNew}>
          <Plus /> {t('board.newRequest')}
        </Button>
      </div>
      <div
        ref={setNodeRef}
        className={cn(
          'flex min-h-16 gap-2 overflow-x-auto rounded-lg bg-muted/70 p-2',
          isOver && 'bg-accent'
        )}
      >
        {!ids ? (
          <Skeleton className='h-16 w-60 bg-card' />
        ) : ids.length === 0 ? (
          <p className='self-center px-2 text-sm text-muted-foreground'>
            {t('board.noRequests')}
          </p>
        ) : (
          <SortableContext items={ids} strategy={verticalListSortingStrategy}>
            {ids.map((id) => (
              <Draggable
                key={id}
                id={id}
                disabled={!editable}
                className='w-60 shrink-0'
              >
                {face(id)}
              </Draggable>
            ))}
          </SortableContext>
        )}
      </div>
    </section>
  )
}

function ColumnHead({
  stage,
  name,
  color,
  count,
  folded,
  onToggle,
}: {
  stage: Stage
  name: string
  color: string
  count: number
  folded: boolean
  onToggle: () => void
}) {
  const { t } = useTranslation('board')
  if (folded)
    return (
      <div className='flex w-10 shrink-0 justify-center'>
        <Button
          variant='ghost'
          size='icon'
          className='size-7'
          title={`${name} (${count})`}
          aria-label={t('kanban.column.unfold', { status: name })}
          onClick={onToggle}
        >
          <ChevronsLeftRight />
        </Button>
      </div>
    )
  return (
    <div
      role='columnheader'
      data-stage={stage}
      className='group/head flex w-60 shrink-0 items-center gap-2 px-1'
    >
      <StatusDot color={color} />
      <h3 className='truncate text-sm font-semibold'>{name}</h3>
      <span className='text-xs text-muted-foreground tabular-nums'>
        {count}
      </span>
      <Button
        variant='ghost'
        size='icon'
        className='ms-auto size-6 text-muted-foreground opacity-0 group-hover/head:opacity-100 focus-visible:opacity-100'
        aria-label={t('kanban.column.fold', { status: name })}
        onClick={onToggle}
      >
        <ChevronsRightLeft />
      </Button>
    </div>
  )
}

/** Whose row it is, and whether the pod may pull: the limit spans two columns
 * and every project of the cluster, so it stands here and not on a column. */
function RowHead({
  title,
  row,
  load,
  here,
  mine,
}: {
  title: string
  row: Row
  load: Load | undefined
  /** This board's project: a limit may be taken up by a card of another. */
  here: string
  mine: boolean
}) {
  const { t } = useTranslation('pod')
  const pod = load?.pods.find((p) => p.pod === row.pod?.id)
  const people = [row.pod?.pd_business?.name, row.pod?.pd_technical?.name]
    .filter(Boolean)
    .join(' + ')
  return (
    <div
      className={cn(
        'sticky start-0 mb-2 flex w-fit flex-wrap items-baseline gap-x-3 gap-y-1',
        // Brass marks you: your own pod.
        mine && 'border-s-[3px] border-ring ps-2'
      )}
    >
      <h2 className='text-sm font-semibold'>{title}</h2>
      {people && (
        <span className='text-xs text-muted-foreground'>{people}</span>
      )}
      {pod && (
        <>
          <Limit name='Shaping' part={pod.shaping} here={here} />
          <Limit name='Building + review' part={pod.build} here={here} />
          {pod.client.count > 0 && (
            <span className='text-xs text-muted-foreground tabular-nums'>
              {t('board.withClient', { count: pod.client.count })}
            </span>
          )}
        </>
      )}
      {row.lane === 'expedite' && load && (
        <Limit name={t('board.active')} part={load.expedite} here={here} />
      )}
    </div>
  )
}

function Limit({
  name,
  part,
  here,
}: {
  name: string
  part: Load['pods'][number]['shaping'] | Load['expedite']
  here: string
}) {
  const { t } = useTranslation('pod')
  const over = part.count > part.limit
  // A full limit over an empty row needs its reason: the card is elsewhere.
  const away = part.cards.filter((c) => c.slug !== here)
  return (
    <span className='inline-flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground tabular-nums'>
      {over && <Dot level='red' />}
      {name}{' '}
      <span className={cn('text-foreground', over && 'font-semibold')}>
        {part.count}/{part.limit}
      </span>
      {over && <span className='sr-only'>{t('board.over')}</span>}
      {away.map((c) => (
        <Link
          key={c.id}
          to='/p/$slug/kanban'
          params={{ slug: c.slug }}
          search={{ ref: c.ref }}
          title={c.subject}
          className='underline-offset-4 hover:underline'
        >
          {t('conflict.card', { ref: c.ref, project: c.project })}
        </Link>
      ))}
      {part.hidden > 0 && t('conflict.hidden', { count: part.hidden })}
    </span>
  )
}

function Cell({
  id,
  label,
  ids,
  folded,
  editable,
  face,
}: {
  id: string
  label: string
  ids: number[] | undefined
  folded: boolean
  editable: boolean
  face: (id: number) => React.ReactNode
}) {
  const { setNodeRef, isOver } = useDroppable({ id: `cell:${id}` })
  if (folded)
    return (
      <div
        ref={setNodeRef}
        aria-label={label}
        className={cn(
          'flex w-10 shrink-0 justify-center rounded-lg bg-muted/70 pt-2 text-xs text-muted-foreground tabular-nums',
          isOver && 'bg-accent'
        )}
      >
        {ids?.length || ''}
      </div>
    )
  return (
    <div
      ref={setNodeRef}
      role='group'
      aria-label={label}
      className={cn(
        'min-h-16 w-60 shrink-0 rounded-lg bg-muted/70 p-1.5',
        isOver && 'bg-accent'
      )}
    >
      {!ids ? (
        <Skeleton className='h-16 w-full bg-card' />
      ) : (
        <SortableContext items={ids} strategy={verticalListSortingStrategy}>
          <div className='space-y-1.5'>
            {ids.map((card) => (
              <Draggable key={card} id={card} disabled={!editable}>
                {face(card)}
              </Draggable>
            ))}
          </div>
        </SortableContext>
      )}
    </div>
  )
}

/** What the card's button says about picking it up with the keyboard. */
const DragHint = createContext<{ describedBy?: string; role?: string }>({})

function Draggable({
  id,
  disabled,
  className,
  children,
}: {
  id: number
  disabled: boolean
  className?: string
  children: React.ReactNode
}) {
  const { t } = useTranslation('board')
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id, disabled })
  return (
    <div
      ref={setNodeRef}
      style={{
        transform: CSS.Translate.toString(transform),
        transition,
      }}
      className={cn(isDragging && 'opacity-40', className)}
      {...listeners}
      onKeyDown={(e) => {
        // Space picks the card up; Enter opens it, like any button.
        if (e.key !== 'Enter') listeners?.onKeyDown?.(e)
      }}
    >
      <DragHint.Provider
        value={
          disabled
            ? {}
            : {
                describedBy: attributes['aria-describedby'],
                role: t('kanban.card.draggable'),
              }
        }
      >
        {children}
      </DragHint.Provider>
    </div>
  )
}

/**
 * Title, then the one thing somebody has to do, then the facts. A card
 * without a dot needs nobody.
 */
function PodCardFace({
  project,
  story,
  view,
  card,
  density,
  lifted,
}: {
  project: Project
  story: UserStory
  view: CardView | undefined
  card: PodCard | undefined
  density: Density
  lifted?: boolean
}) {
  const { t } = useTranslation(['pod', 'common'])
  const { open } = useRefParam()
  const hint = useContext(DragHint)
  const assignee = project.members.find((m) => m.id === story.assigned_to)
  const signal = view?.signals[0]
  const more = (view?.signals.length ?? 0) - 1
  // Without the orchestrator the card still says that it is blocked.
  const blocked = !view && story.is_blocked
  const line = signal ? (
    <SignalLine signal={signal} />
  ) : (
    blocked && (
      <span className='inline-flex items-center gap-1.5 text-xs font-medium'>
        <Dot level='red' /> {t('signal.blocked')}
      </span>
    )
  )
  return (
    <button
      type='button'
      onClick={() => open(story.ref)}
      aria-label={[
        `#${story.ref} ${story.subject}`,
        ...(view?.signals.map((s) => signalText(t, s)) ?? []),
      ].join('. ')}
      aria-roledescription={hint.role}
      aria-describedby={hint.describedBy}
      className={cn(
        'grid w-full cursor-pointer rounded-md border bg-card text-start text-sm shadow-xs outline-none hover:border-foreground/20 focus-visible:ring-2 focus-visible:ring-ring',
        density === 'compact' ? 'gap-0.5 px-2.5 py-1.5' : 'gap-1.5 p-2.5',
        lifted && 'rotate-1 cursor-grabbing shadow-lg'
      )}
    >
      {density === 'compact' ? (
        <>
          <span className='flex items-baseline gap-2 leading-snug'>
            <span className='shrink-0 text-xs text-muted-foreground tabular-nums'>
              #{story.ref}
            </span>
            <span className='line-clamp-1'>{story.subject}</span>
            {assignee && (
              <UserAvatar
                user={assignee}
                className='ms-auto size-4 shrink-0 self-center'
              />
            )}
          </span>
          {line || <Facts view={view} card={card} />}
        </>
      ) : (
        <>
          <span className='line-clamp-3 leading-snug'>{story.subject}</span>
          {line}
          <Facts view={view} card={card} />
          {density === 'detailed' &&
            view?.signals
              .slice(1)
              .map((s) => <SignalLine key={s.code} signal={s} />)}
          <span className='flex items-center gap-2 text-xs text-muted-foreground'>
            <span className='tabular-nums'>#{story.ref}</span>
            {more > 0 && density !== 'detailed' && (
              <span>{t('card.more', { count: more })}</span>
            )}
            {assignee && (
              <UserAvatar user={assignee} className='ms-auto size-5' />
            )}
          </span>
        </>
      )}
    </button>
  )
}
