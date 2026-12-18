/**
 * The pod workflow. Two services answer:
 * - kemudi-back (`/api/v1/kemudi-flow`): columns, lanes, pods, limits, bet
 *   fields. It works without Kemudi AI, so the board does too.
 * - the orchestrator (`/api/kemudi/pods`): gates, the client's answers, the
 *   appetite clock, contract labels, numbers.
 */
import type { Id } from '@/lib/taiga/types'

export const STAGES = [
  'intake',
  'shaping',
  'ready',
  'building',
  'review',
  'client',
  'live',
  'reviewed',
  'archived',
] as const
export type Stage = (typeof STAGES)[number]

/** Column names and commit slugs are English in both languages. */
export const STAGE_NAME: Record<Stage, string> = {
  intake: 'Intake',
  shaping: 'Shaping',
  ready: 'Ready',
  building: 'Building',
  review: 'Waiting for review',
  client: 'Waiting for client',
  live: 'Live',
  reviewed: 'Reviewed',
  archived: 'Archived',
}

export const FIELD_KEYS = [
  'problem',
  'outcome',
  'outcome_from',
  'outcome_to',
  'outcome_source',
  'out_of_scope',
  'rabbit_holes',
  'appetite',
  'service_class',
  'risk_tier',
  'data_class',
  'ai_budget',
  'contract_label',
  'clause',
  'source',
  'received',
  'requested_by',
  'g0_date',
  'g1_date',
  'build_start',
  'g2_date',
  'g3_date',
] as const
export type FieldKey = (typeof FIELD_KEYS)[number]
export type BetFields = Partial<Record<FieldKey, string | number>>

export const APPETITES = ['S', 'M', 'L'] as const
export const CLASSES = [
  'Standard',
  'Fixed date',
  'Expedite',
  'Intangible',
] as const
export const TIERS = ['1', '2', '3'] as const
export const DATA_CLASSES = [
  'Public',
  'Internal',
  'Personal data',
  'Client-confidential',
] as const
export const SOURCES = [
  'WhatsApp',
  'Email',
  'Meeting',
  'Phone',
  'Other',
] as const

export type Person = { id: Id; username: string; name: string }

export type Pod = {
  id: Id
  name: string
  limit_shaping: number
  limit_build: number
  pd_business: Person | null
  pd_technical: Person | null
}

export type Cluster = {
  id: Id
  name: string
  enforce: boolean
  expedite_limit: number
  delivery_manager: Person | null
  tech_anchor: Person | null
  apprentice: Person | null
  pods: Pod[]
  may_edit: boolean
}

export type ClusterProject = {
  id: Id
  slug: string
  name: string
  kind: 'client' | 'internal'
  archived?: boolean
}
export type ClusterWithProjects = Cluster & { projects: ClusterProject[] }

export type PodSettings = {
  client_name?: string
  sla_days?: number
  lang?: 'id' | 'en'
}

/** A project on the pod workflow (kemudi-back). */
export type PodConfig = {
  enabled: true
  project: { id: Id; slug: string; name: string }
  kind: 'client' | 'internal'
  account_manager: Person | null
  settings: PodSettings
  cluster: Cluster
  stages: Partial<Record<Stage, Id>>
  /** pod null: the Expedite lane. */
  lanes: { swimlane: Id; pod: Id | null }[]
  fields: Partial<Record<FieldKey, Id>>
  me: {
    id: Id
    name: string
    admin: boolean
    member: boolean
    delivery_manager: boolean
    tech_anchor: boolean
    apprentice: boolean
    account_manager: boolean
    pd_business: Id[]
    pd_technical: Id[]
    pods: Id[]
    may_override: boolean
  }
  health: {
    missing_columns: string[]
    renamed_columns: { name: string; now: string }[]
    missing_lanes: (Id | null)[]
    last_commit_at: string | null
    last_pull_at: string | null
  }
}
export type PodOff = {
  enabled: false
  was_enabled?: boolean
  may_set_up?: boolean
}

export type Lane = Id | 'expedite' | null

type LoadPart = {
  count: number
  hidden: number
  cards: {
    id: Id
    ref: number
    subject: string
    stage: Stage
    project: string
    slug: string
  }[]
}
export type Load = {
  pods: {
    pod: Id
    shaping: LoadPart & { limit: number }
    build: LoadPart & { limit: number }
    ready: LoadPart
    client: LoadPart
    small: LoadPart
  }[]
  expedite: LoadPart & { limit: number }
}

/** A card as kemudi-back knows it. */
export type PodCard = {
  id: Id
  ref: number
  project: Id
  subject: string
  stage: Stage | null
  lane: Lane
  blocked: boolean
  blocked_note: string
  created: string
  due_date: string | null
  tags: string[]
  assigned_to: Id | null
  version: number
  fields: BetFields
  pulls: {
    number: number
    title: string
    url: string
    state: 'open' | 'merged' | 'closed'
    draft: boolean
    ready_at: string | null
    first_review_at: string | null
  }[]
}

/* ---------- decisions and the clock (orchestrator) ---------- */

export type Gate = 'g0' | 'g1' | 'g2' | 'g3'
export type Label =
  | 'in_baseline'
  | 'cr_candidate'
  | 'needs_clarification'
  | 'no_contract'
export type AskKind =
  | 'clarification'
  | 'g1'
  | 'uat'
  | 'cr_offer'
  | 'cr_interim'
  | 'addendum'
  | 'bast'
export type Answer =
  | 'approved'
  | 'approved_with_notes'
  | 'rejected'
  | 'postponed'
  | 'withdrawn'

export type Clock = {
  size: string | null
  total: number | null
  used: number
  state: 'idle' | 'running' | 'paused' | 'ended'
  started: string | null
  last_day: string | null
  spent: boolean
  past_half: boolean
  on_last_day: boolean
}

/** The client's answer to G1; "approved with notes" counts once its notes
 * are closed. */
export type Signoff = 'open' | 'approved' | 'notes_open' | 'rejected'

export type Signal = { level: 'red' | 'amber' } & (
  | { code: 'incident'; minutes: number }
  | {
      code: 'signoff_missing'
      state: Exclude<Signoff, 'approved'> | 'missing'
    }
  | { code: 'appetite_spent'; used: number; total: number }
  | {
      code: 'blocked'
      hours: number
      days: number
      escalate: boolean
      note: string
    }
  | {
      code: 'client_late' | 'client_due' | 'client_remind'
      ask: Id
      kind: AskKind
      day: number
      sla: number
      due: string
    }
  | { code: 'review_waiting'; hours: number; pull: number | null }
  | { code: 'gate_unrecorded'; gate: Gate }
  | { code: 'past_half'; passed: number | null; total: number | null }
  | { code: 'last_day'; total: number }
  | { code: 'ask_unrecorded' }
  | { code: 'g3_due'; due: string }
  | { code: 'age'; days: number; limit: number; stage: Stage }
  | { code: 'label_missing' }
)

export type CardView = {
  id: Id
  ref: number
  kind: 'bet' | 'small' | 'expedite'
  stage: Stage | null
  lane: Lane
  clock: Clock | null
  signals: Signal[]
  label: { label: Label; clause: string } | null
  ask: { id: Id; kind: AskKind; asked_at: string; due: string } | null
  tests: { passed: number; total: number; at: string } | null
  gate: { gate: Gate; ready: number; of: number; missing: string[] } | null
  passed: Gate[]
  signoff: Signoff | null
  days_in_stage: number
  change: { number: number; state: ChangeState } | null
}

export type Board = {
  now: string
  today: string
  load: Load
  cards: Record<string, CardView>
}

export type GateItem = {
  key: string
  ok: boolean
  blocking: boolean
  kind: 'field' | 'label' | 'ask' | 'tick' | 'result'
  why: string
  evidence: string
  by: string
  at: string | null
  /** Only the Tech Anchor ticks it. */
  anchor: boolean
}

export type Evidence = {
  name: string
  url: string
  sha256: string
  attachment: Id | null
}

export type Ask = {
  id: Id
  story_id: Id
  story_ref: number
  kind: AskKind
  question: string
  package: { label: string; url: string }[]
  asked_at: string
  asked_by: string
  recipient: string
  channel: string
  sla_days: number
  due: string
  remind_on: string | null
  reminded_at: string | null
  escalated_at: string | null
  answer: Answer | null
  answered_at: string | null
  signer: string
  position: string
  method: string
  evidence: Evidence[]
  notes: string
  counts: {
    passed?: number
    failed?: number
    undecided?: number
    open_notes?: boolean
  }
  recorded_by: string
  days: number | null
}

export type Decision = {
  id: Id
  gate: Gate
  outcome: string
  decided_at: string
  recorded_by: string
  on_behalf: string
  notes: string
  open_items: { key: string; reason: string }[]
  data: Record<string, unknown>
}

export type ChangeState =
  | 'recorded'
  | 'estimating'
  | 'deciding'
  | 'offered'
  | 'drafting'
  | 'signing'
  | 'signed'
  | 'postponed'
  | 'rejected'
  | 'free'
  | 'withdrawn'

export type EstimateLine = {
  key: string
  role: string
  days: number
  rate: number
}

export type Change = {
  id: Id
  number: number
  code: string
  title: string
  story_id: Id
  story_ref: number
  state: ChangeState
  state_since: string
  due: string | null
  late: boolean
  schedule_effect: string
  scope_in: string
  scope_out: string
  am_position: {
    position?: 'agree' | 'object' | 'silent'
    note?: string
    by?: string
  }
  decisions: {
    outcome: string
    reason: string
    by: string
    at: string
    until: string | null
  }[]
  addendum: { number?: string; date?: string }
  versions: number
  money: boolean
  estimate?: {
    lines?: EstimateLine[]
    ai_idr?: number
    buffer_pct?: number
    note?: string
  }
  totals?: {
    days: number
    human_idr: number
    buffer_idr: number
    ai_idr: number
    total_idr: number
  }
  client_lines?: { key: string; amount_idr: number }[]
  amount_idr?: number
}

export type Rights = {
  decide: Record<
    Gate,
    { role: string; person: Person | null; may: boolean; on_behalf: string }
  >
  label: boolean
  ask: boolean
  tick: boolean
  anchor: boolean
  stand_in: boolean
  progress: boolean
  release: boolean
  estimate: boolean
  am_position: boolean
  decide_cr: boolean
  money: boolean
  override: boolean
}

export type Signatory = {
  name: string
  position: string
  email: string
  may: ('g1' | 'uat' | 'cr' | 'bast')[]
}

export type CardDetail = {
  card: PodCard
  view: CardView
  gates: Partial<Record<Gate, GateItem[]>>
  /** The line G1 adds for client-confidential data. */
  data_permission: GateItem
  decisions: Decision[]
  asks: Ask[]
  labels: {
    id: Id
    label: Label
    clause: string
    reason: string
    client_reason: string
    by: string
    at: string
  }[]
  request: {
    quote: string
    source: string
    received_on: string
    requested_by: string
    position: string
    related_ref: number | null
    evidence: Evidence[]
    by: string
  } | null
  after_signoff: boolean
  change: Change | null
  rights: Rights
  sla_days: number
  internal: boolean
  signatories: Signatory[]
}

export type Terms = {
  type?: 'lumpsum' | 'man_month' | 'mixed' | ''
  buyer?: 'government' | 'bumn' | 'private' | ''
  value_idr?: number | null
  our_name?: string
}

export type ContractSide = {
  signatories: Signatory[]
  terms: Terms
  ai_permission: {
    allowed: boolean
    signer?: string
    date?: string
    evidence?: string
    by?: string
  }
  ai_allowed: boolean
  may_edit: boolean
}

export type ChangesOverview = {
  changes: Change[]
  money: boolean
  terms: Terms
  lines: string[]
  buffer: Record<string, number>
  rates?: Record<string, number>
  agreed_idr?: number
  free_idr?: number
  share?: number | null
  free_share?: number | null
  cap?: number
  free_warning?: number
}

/* ---------- the cluster's page ---------- */

export type Brief = {
  project: { id: Id; slug: string; name: string }
  pod: { id: Id; name: string } | null
  id: Id
  ref: number
  subject: string
  stage: Stage
  kind: CardView['kind']
  clock: Clock | null
  due_date: string | null
  fields: BetFields
}

export type Todo = {
  card: Brief
  code: string
  role: string | null
  person: Person | null
  level: '' | 'red' | 'amber'
  gate?: Gate
  [detail: string]: unknown
}

export type ReviewLine = {
  card: Brief
  spent: boolean
  waiting: boolean
  until: string | null
  postponed: boolean
  missing: string[]
  label: CardView['label']
  latest_start: string | null
  too_late: boolean
}

export type Now = {
  cluster: Pick<
    Cluster,
    'id' | 'name' | 'delivery_manager' | 'tech_anchor' | 'pods' | 'may_edit'
  >
  projects: ClusterProject[]
  today: string
  load: Load
  decisions: Todo[]
  watch: ({ card: Brief } & Signal)[]
  review: ReviewLine[]
  waiting: (Ask & { card: Brief; day: number })[]
  next_review: string
}

export const METRICS = [
  'lead_time',
  'review_wait',
  'failure_rate',
  'rework',
  'cr_documented',
  'client_latency',
  'bus_factor',
  'pulse',
] as const
export type MetricKey = (typeof METRICS)[number]

export type Metric = {
  value: number | null
  n: number
  unit: 'days' | 'hours' | 'percent' | 'score'
  baseline: number | null
  target: number | null
  target_is_default: boolean
  status: 'none' | 'open' | 'ok' | 'off' | 'stop'
  why: string
  values?: number[]
  stopped?: number
  open?: number[] | number
  weeks?: { week: string; hours: number | null; n: number }[]
  unreviewed?: number
  failed?: number
  again?: number
  late?: number
  outside?: number
  over?: number
  single?: number | null
  first?: number | null
  rounds?: { on: string; value: number }[]
}

export type Scorecard = {
  cluster: { id: Id; name: string }
  period: {
    start: string
    end: string
    week: number | null
    stated: { start: string; end: string } | null
  }
  metrics: Record<MetricKey, Metric>
  extra: {
    sle: { n: number; days: number | null; all: boolean }
    throughput: { week: string; live: number }[]
    ai_spend: { n: number; median: number | null; total: number }
    where: {
      ref: number
      subject: string
      days: number | null
      appetite: string | null
      build: number
      review: number
      client: number
    }[]
  }
  rule: {
    says: 'go' | 'adjust' | 'stop' | 'unknown'
    stops: MetricKey[]
    conditions: Record<'lead_better' | 'no_stop' | 'two_pods', boolean | null>
  }
  typed: {
    id: Id
    metric: string
    on: string
    value: number
    of: number | null
    note: string
    by: string
  }[]
  targets: {
    metric: MetricKey
    baseline: number | null
    target: number | null
    note: string
    by: string
    at: string
  }[]
  projects: string[]
  may_edit: boolean
}

export type ClusterSettings = {
  calendar: {
    tz: string
    start: string
    end: string
    holidays: Record<string, string>
  }
  limits: Record<string, number>
  default_limits: Record<string, number>
  period: { start: string; end: string } | null
  may_edit: boolean
}

/* ---------- setup (kemudi-back) ---------- */

export type SetupPlan = {
  columns: {
    stage: Stage
    name: string
    action: 'keep' | 'rename' | 'create' | 'merge'
    was: string | null
    cards: number
  }[]
  lanes: {
    name: string
    pod: Id | null
    action: 'keep' | 'create' | 'remove' | 'other'
    cards: number
  }[]
  fields: {
    key: FieldKey
    name: string
    action: 'keep' | 'create' | 'extend'
  }[]
  modules: { name: string; to: boolean }[]
  problems: {
    code: 'unmapped' | 'pod_has_cards' | 'awaiting_merge'
    status?: Id
    name?: string
    cards: number
    refs?: number[]
  }[]
  cards_to_pod: number
  /** Finished cards whose column opens, and open ones whose column closes. */
  reopened: number
  closed: number
  applied: boolean
}
