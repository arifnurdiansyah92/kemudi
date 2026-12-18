import {
  STAGES,
  type AskKind,
  type CardView,
  type Gate,
  type Lane,
  type PodConfig,
  type Stage,
} from '@/lib/pod/types'

const rank = (s: Stage | null) => (s ? STAGES.indexOf(s) : -1)
const GATES: Gate[] = ['g0', 'g1', 'g2', 'g3']
/** The gate a card has been through once it stands in a column. */
const LAST_GATE: Partial<Record<Stage, Gate>> = {
  shaping: 'g0',
  ready: 'g1',
  building: 'g1',
  review: 'g1',
  client: 'g1',
  live: 'g2',
  reviewed: 'g3',
}

type Step =
  | { do: 'move' }
  | { do: 'gate'; gate: Gate; outcome?: string }
  | { do: 'ask'; kind: AskKind }
  | { do: 'answer'; ask: number }
  | { do: 'release' }
  /** The client's notes on G1 are still open: that is done on the card. */
  | { do: 'notes' }
  /** Out of the archive: back to Intake, where G0 decides again. */
  | { do: 'restart' }

/**
 * What moving a card means. Passing a gate is a decision, so the move opens
 * its form and the form does the move; everything else just moves.
 *
 * Without `view` (Kemudi AI is down) every move goes through: the board works
 * on its own, and says afterwards which gate nobody wrote down.
 */
export function stepFor(
  view: CardView | null | undefined,
  from: Stage | null,
  to: Stage
): Step {
  if (!view || view.kind !== 'bet' || from === to) return { do: 'move' }
  const passed = new Set(view.passed)
  const started = passed.has('g0')

  if (from === 'archived')
    return to === 'intake' || (to === 'reviewed' && passed.has('g3'))
      ? { do: 'move' }
      : { do: 'restart' }

  if (to === 'archived') {
    // A finished bet is only filed; a running one is stopped, with a reason.
    if (from === 'reviewed') return { do: 'move' }
    return { do: 'gate', gate: 'g0', outcome: started ? 'stop' : 'reject' }
  }
  if (rank(to) < rank(from)) {
    if (view.ask?.kind === 'uat' && from === 'client')
      return { do: 'answer', ask: view.ask.id }
    if (from === 'reviewed') return { do: 'move' }
    if ((to === 'shaping' || to === 'intake') && started && from !== 'shaping')
      return { do: 'gate', gate: 'g0', outcome: 'reshape' }
    return { do: 'move' }
  }
  const last = LAST_GATE[to]
  const missing =
    last && GATES.slice(0, GATES.indexOf(last) + 1).find((g) => !passed.has(g))
  if (missing) return { do: 'gate', gate: missing }
  // Past Shaping only with the client's signature under G1.
  if (
    rank(to) <= rank('client') &&
    last === 'g1' &&
    view.signoff !== 'approved'
  )
    return view.ask?.kind === 'g1'
      ? { do: 'answer', ask: view.ask.id }
      : view.signoff === 'notes_open'
        ? { do: 'notes' }
        : { do: 'ask', kind: 'g1' }
  if (to === 'client' && !view.ask) return { do: 'ask', kind: 'uat' }
  if (to === 'live') return { do: 'release' }
  return { do: 'move' }
}

export type PodMove = {
  story: number
  ref: number
  from: Stage | null
  to: Stage
  lane: Lane
}

/** The pod (or Expedite) a Taiga swimlane stands for. */
export function laneOf(config: PodConfig, swimlane: number | null): Lane {
  const lane = config.lanes.find((l) => l.swimlane === swimlane)
  return lane ? (lane.pod ?? 'expedite') : null
}
