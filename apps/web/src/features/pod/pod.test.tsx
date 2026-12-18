import { AxiosError } from 'axios'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { routeTree } from '@/routeTree.gen'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render } from 'vitest-browser-react'
import { userEvent } from 'vitest/browser'
import { useAuthStore } from '@/stores/auth-store'
import type {
  Board,
  CardDetail,
  CardView,
  Change,
  GateItem,
  Load,
  PodCard,
  PodConfig,
} from '@/lib/pod/types'
import { api } from '@/lib/taiga/client'
import { refreshLists } from '@/lib/taiga/items'
import type { AuthUser } from '@/lib/taiga/types'

/** One project on the pod workflow, seen by its Delivery Manager. */
const NAMES = [
  'Intake',
  'Shaping',
  'Ready',
  'Building',
  'Waiting for review',
  'Waiting for client',
  'Live',
  'Reviewed',
  'Archived',
]
const project = {
  id: 7,
  slug: 'demo',
  name: 'SIMPEG',
  is_kanban_activated: true,
  is_backlog_activated: false,
  i_am_admin: true,
  my_permissions: ['view_us', 'modify_us', 'add_us', 'comment_us'],
  members: [],
  tags_colors: {},
  task_statuses: [],
  points: [],
  roles: [],
  us_statuses: NAMES.map((name, i) => ({
    id: i + 1,
    name,
    slug: name.toLowerCase().replace(/ /g, '-'),
    color: '#70728F',
    order: i,
    is_closed: i >= 7,
    is_archived: i === 8,
    wip_limit: null,
  })),
}
const rani = { id: 1, username: 'rani', name: 'Rani Putri' }
const pod = {
  id: 3,
  name: 'Pod A',
  limit_shaping: 1,
  limit_build: 1,
  pd_business: { id: 2, username: 'sari', name: 'Sari Ayu' },
  pd_technical: { id: 4, username: 'dimas', name: 'Dimas Bayu' },
}
const config: PodConfig = {
  enabled: true,
  project: { id: 7, slug: 'demo', name: 'SIMPEG' },
  kind: 'client',
  account_manager: null,
  settings: { client_name: 'Dinas Contoh', sla_days: 3, lang: 'en' },
  cluster: {
    id: 5,
    name: 'Cluster 1',
    enforce: true,
    expedite_limit: 1,
    delivery_manager: rani,
    tech_anchor: null,
    apprentice: null,
    pods: [pod],
    may_edit: true,
  },
  stages: {
    intake: 1,
    shaping: 2,
    ready: 3,
    building: 4,
    review: 5,
    client: 6,
    live: 7,
    reviewed: 8,
    archived: 9,
  },
  lanes: [
    { swimlane: 30, pod: null },
    { swimlane: 31, pod: 3 },
  ],
  fields: { problem: 50 },
  me: {
    id: 1,
    name: 'Rani Putri',
    admin: true,
    member: true,
    delivery_manager: true,
    tech_anchor: false,
    apprentice: false,
    account_manager: false,
    pd_business: [],
    pd_technical: [],
    pods: [3],
    may_override: true,
  },
  health: {
    missing_columns: [],
    renamed_columns: [],
    missing_lanes: [],
    last_commit_at: null,
    last_pull_at: null,
  },
}

const story = (id: number, status: number, subject: string, lane = 31) => ({
  id,
  ref: id,
  version: 1,
  subject,
  status,
  status_extra_info: { name: '', color: '', is_closed: false },
  swimlane: status === 1 ? null : lane,
  assigned_to: null,
  tags: [],
  epics: [],
  tasks: [],
  total_points: null,
  is_blocked: false,
  kanban_order: id,
  due_date: null,
  project: 7,
  watchers: [],
  created_date: '2027-01-11T02:00:00Z',
  modified_date: '2027-01-11T02:00:00Z',
})
const stories = [
  story(127, 4, 'Monthly recap per unit'),
  story(131, 1, 'Report can be downloaded as Excel'),
]

const view = (id: number, more: Partial<CardView>): CardView => ({
  id,
  ref: id,
  kind: 'bet',
  stage: 'intake',
  lane: null,
  clock: null,
  signals: [],
  label: null,
  ask: null,
  tests: null,
  gate: null,
  passed: [],
  signoff: null,
  days_in_stage: 0,
  change: null,
  ...more,
})
const building = view(127, {
  stage: 'building',
  lane: 3,
  passed: ['g0', 'g1'],
  signoff: 'approved',
  clock: {
    size: 'M',
    total: 10,
    used: 6,
    state: 'running',
    started: '2027-01-13T02:00:00Z',
    last_day: '2027-01-26',
    spent: false,
    past_half: true,
    on_last_day: false,
  },
  signals: [{ code: 'past_half', level: 'amber', passed: 3, total: 12 }],
})

const part = (cards: number[], limit = 1, hidden = 0) => ({
  count: cards.length + hidden,
  hidden,
  limit,
  cards: cards.map((ref) => ({
    id: ref,
    ref,
    subject: 'x',
    stage: 'building' as const,
    project: 'SIMPEG',
    slug: 'demo',
  })),
})
const load: Load = {
  pods: [
    {
      pod: 3,
      shaping: part([]),
      build: part([127]),
      ready: part([]),
      client: part([]),
      small: part([]),
    },
  ],
  expedite: part([]),
}
const board: Board = {
  now: '',
  today: '2027-01-20',
  load,
  cards: {
    127: building,
    131: view(131, {
      signals: [{ code: 'label_missing', level: 'amber' }],
      gate: { gate: 'g0', ready: 2, of: 6, missing: ['outcome', 'label'] },
    }),
  },
}

const item = (key: string, more: Partial<GateItem> = {}): GateItem => ({
  key,
  ok: false,
  blocking: true,
  kind: 'field',
  why: 'missing',
  evidence: '',
  anchor: false,
  by: '',
  at: null,
  ...more,
})
const decide = (role: string) => ({
  role,
  person: rani,
  may: true,
  on_behalf: '',
})
const card = {
  id: 131,
  ref: 131,
  project: 7,
  subject: 'Report can be downloaded as Excel',
  stage: 'intake',
  lane: null,
  blocked: false,
  blocked_note: '',
  created: '2027-01-11T02:00:00Z',
  due_date: null,
  tags: [],
  assigned_to: null,
  version: 1,
  fields: { problem: 'The recap takes 3 days' },
  pulls: [],
} as PodCard
const detail: CardDetail = {
  card,
  view: board.cards[131],
  gates: {
    g0: [
      item('problem', { ok: true, why: '' }),
      item('outcome'),
      item('outcome_from', { blocking: false }),
      item('label', { ok: true, kind: 'label', why: '' }),
      item('service_class'),
      item('risk_tier'),
      item('appetite'),
    ],
  },
  data_permission: item('data_permission', { kind: 'tick' }),
  decisions: [],
  asks: [],
  labels: [
    {
      id: 1,
      label: 'in_baseline',
      clause: 'Pasal 4.2',
      reason: '',
      client_reason: '',
      by: 'Sari Ayu',
      at: '2027-01-11T03:00:00Z',
    },
  ],
  request: null,
  after_signoff: false,
  change: null,
  rights: {
    decide: {
      g0: decide('delivery_manager'),
      g1: decide('pd_business'),
      g2: decide('pd_technical'),
      g3: decide('delivery_manager'),
    },
    label: true,
    ask: true,
    tick: true,
    anchor: true,
    stand_in: false,
    progress: true,
    release: true,
    estimate: true,
    am_position: false,
    decide_cr: true,
    money: true,
    override: true,
  },
  sla_days: 3,
  internal: false,
  signatories: [],
}

function refusal(status: number, data: unknown) {
  const error = new AxiosError('refused')
  error.response = { status, data } as AxiosError['response']
  return error
}

let sent: { method: string; url: string; body: unknown }[] = []
/** What a test changes about the world: the answer to a GET, or undefined. */
let onGet: (url: string) => unknown = () => undefined
let client: QueryClient
let gateAnswer: () => unknown = () => ({ data: detail })
let aiDown = false
let served = detail

function serve() {
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => {
    const own = await onGet(url)
    if (own !== undefined) return { data: own }
    if (url === '/projects/by_slug') return { data: project }
    if (url === '/kemudi-flow/projects/7') return { data: config }
    if (url === '/kemudi-flow/projects/7/cards')
      return {
        data: {
          load,
          cards: [
            card,
            {
              ...card,
              id: 127,
              ref: 127,
              stage: 'building',
              lane: 3,
              fields: { risk_tier: '2', appetite: 'M' },
            },
          ],
        },
      }
    if (url === '/kemudi-flow/clusters/5/load') return { data: load }
    if (url === '/kemudi-flow/clusters') return { data: [] }
    if (url === '/userstories') return { data: stories }
    if (url === '/resolver') return { data: { project: 7, us: 131 } }
    if (url === '/userstories/by_ref') return { data: stories[1] }
    if (url.startsWith('/pods/')) {
      if (aiDown) throw refusal(502, 'Bad gateway')
      if (url === '/pods/projects/7/board') return { data: board }
      if (url.endsWith('/message/received'))
        return { data: { text: 'Dear Laras, recorded as TG-140.' } }
      return { data: served }
    }
    return { data: [] }
  })
  vi.spyOn(api, 'post').mockImplementation(async (url: string, body) => {
    sent.push({ method: 'POST', url, body })
    if (url.endsWith('/gate')) return gateAnswer()
    if (url.endsWith('/requests'))
      return { data: { card: { ...card, id: 140, ref: 140 }, queued: false } }
    if (url === '/kemudi-flow/cards')
      return { data: { ...card, id: 141, ref: 141 } }
    return { data: {} }
  })
  vi.spyOn(api, 'patch').mockImplementation(async (url: string, body) => {
    sent.push({ method: 'PATCH', url, body })
    return { data: card }
  })
}

async function open(path = '/p/demo/kanban') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  client = queryClient
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}

describe('the pod board', () => {
  beforeEach(() => {
    sent = []
    onGet = () => undefined
    aiDown = false
    served = detail
    gateAnswer = () => ({ data: detail })
    useAuthStore
      .getState()
      .setSession({ token: 't', refresh: 'r', user: { id: 1 } as AuthUser })
    serve()
  })
  afterEach(() => {
    vi.restoreAllMocks()
    useAuthStore.getState().reset()
  })

  it('shows requests apart, the pod with its limits, and one signal per card', async () => {
    const screen = await open()
    const requests = screen.getByRole('region', { name: 'Requests' })
    await expect
      .element(requests.getByRole('button', { name: /^#131/ }))
      .toBeVisible()
    const lane = screen.getByRole('region', { name: 'Pod A' })
    await expect.element(lane.getByText('Sari Ayu + Dimas Bayu')).toBeVisible()
    await expect.element(lane.getByText('1/1')).toBeVisible()
    await expect
      .element(lane.getByText('Past half, 3 of 12 tests pass'))
      .toBeVisible()
    await expect
      .element(lane.getByText('M · day 6 of 10 · Tier 2'))
      .toBeVisible()
    // Points belong to sprints, and Expedite is only a heading when empty.
    await expect
      .element(screen.getByRole('region', { name: 'Expedite' }))
      .toBeVisible()
  })

  it('keeps working when Kemudi AI does not answer', async () => {
    aiDown = true
    const screen = await open()
    await expect
      .element(screen.getByText(/Kemudi AI does not answer/))
      .toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: /^#127/ }))
      .toBeVisible()
    await expect.element(screen.getByText('M · Tier 2')).toBeVisible()
  })

  it('records G0 only when the bet is complete, and moves the card with it', async () => {
    const screen = await open('/p/demo/kanban?ref=131')
    await screen.getByRole('button', { name: 'Record G0' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G0 Bet' })
    const record = dialog.getByRole('button', { name: 'Record G0' })
    await expect.element(record).toBeDisabled()
    await expect
      .element(dialog.getByText(/Still missing: Outcome metric and target/))
      .toBeVisible()
    await dialog.getByRole('radio', { name: 'M, 2 weeks' }).click()
    await dialog.getByRole('radio', { name: 'Standard' }).click()
    await dialog.getByRole('radio', { name: 'Tier 2' }).click()
    await dialog.getByLabelText('Outcome metric').fill('Time to make the recap')
    await dialog.getByLabelText('Target').fill('1 day')
    // What may stay open needs a reason.
    await expect.element(record).toBeDisabled()
    await dialog
      .getByLabelText(/Why go on without: Where the metric is today/)
      .fill('Measured this week')
    await expect.element(record).toBeEnabled()
    await record.click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({
      url: '/pods/projects/7/cards/131/gate',
      body: {
        gate: 'g0',
        outcome: 'pass',
        pod: 3,
        open_reason: 'Measured this week',
        fields: {
          appetite: 'M',
          service_class: 'Standard',
          risk_tier: '2',
          outcome: 'Time to make the recap',
          outcome_to: '1 day',
        },
      },
    })
    await expect.element(dialog).not.toBeInTheDocument()
  })

  it('names the bet in the way and lets the Delivery Manager go on with a reason', async () => {
    gateAnswer = () => {
      throw refusal(409, {
        detail: {
          code: 'wip',
          message: 'full',
          limit: 1,
          pod: 3,
          hidden: 1,
          cards: [{ ref: 118, project: 'SIMPEG' }],
        },
      })
    }
    const screen = await open('/p/demo/kanban?ref=131')
    await screen.getByRole('button', { name: 'Record G0' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G0 Bet' })
    for (const name of ['S, 1 week', 'Standard', 'Tier 1'])
      await dialog.getByRole('radio', { name }).click()
    await dialog.getByLabelText('Outcome metric').fill('Recap')
    await dialog.getByLabelText('Today').fill('3 days')
    await dialog.getByLabelText('Target').fill('1 day')
    await dialog.getByLabelText('Out of scope').fill('Charts')
    await dialog.getByLabelText('Rabbit holes').fill('Old format')
    await dialog.getByRole('button', { name: 'Record G0' }).click()
    await expect
      .element(
        dialog.getByText(
          /Pod A is still busy with #118 in SIMPEG, 1 card in a project you cannot open/
        )
      )
      .toBeVisible()
    const anyway = dialog.getByRole('button', { name: 'Pull anyway' })
    await expect.element(anyway).toBeDisabled()
    gateAnswer = () => ({ data: detail })
    await dialog
      .getByRole('button', { name: 'Record it, wait in Intake' })
      .click()
    await expect.poll(() => sent.length).toBe(2)
    expect(sent[1].body).toMatchObject({ pull: false })
  })

  it('records a request with its proof and drafts the message to the client', async () => {
    const screen = await open()
    await screen.getByRole('button', { name: 'New request' }).click()
    const dialog = screen.getByRole('dialog', { name: 'New request' })
    const save = dialog.getByRole('button', { name: 'Record request' })
    await dialog
      .getByLabelText("Title, in the client's words")
      .fill('Report as Excel')
    await dialog
      .getByLabelText('The request, as written')
      .fill('Can we get Excel?')
    await dialog.getByLabelText('Requested by').fill('Laras')
    await expect.element(dialog.getByText('Still missing: Proof')).toBeVisible()
    await expect.element(save).toBeDisabled()
    const link = dialog.getByLabelText('or paste a link')
    await link.fill('wa.me/123')
    await expect.element(save).toBeDisabled()
    await link.fill('https://wa.me/123')
    await expect.element(save).toBeEnabled() // counts before Enter or blur
    await link.fill('')
    await userEvent.upload(
      dialog.getByTestId('proof-files'),
      new File(['chat'], 'chat.png', { type: 'image/png' })
    )
    await save.click()
    await expect.poll(() => sent.length).toBe(1)
    const body = sent[0].body as FormData
    expect(JSON.parse(String(body.get('data')))).toMatchObject({
      subject: 'Report as Excel',
      quote: 'Can we get Excel?',
      source: 'WhatsApp',
      requested_by: 'Laras',
    })
    expect((body.get('files') as File).name).toBe('chat.png')
    await expect
      .element(screen.getByRole('dialog', { name: '#140 is in Kemudi' }))
      .toBeVisible()
    await expect
      .element(screen.getByLabelText('Message to the client'))
      .toHaveValue('Dear Laras, recorded as TG-140.')
  })

  it('saves a label inside a gate without deciding the gate', async () => {
    const g0 = detail.gates.g0!.filter((i) => i.key !== 'label')
    served = {
      ...detail,
      labels: [],
      gates: { g0: [...g0, item('label', { kind: 'label' })] },
    }
    vi.spyOn(api, 'put').mockImplementation(async (url: string, body) => {
      sent.push({ method: 'PUT', url, body })
      return { data: detail }
    })
    const screen = await open('/p/demo/kanban?ref=131')
    await screen.getByRole('button', { name: 'Record G0' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G0 Bet' })
    await dialog.getByRole('radio', { name: 'In baseline' }).click()
    await dialog.getByLabelText('Clause').fill('4.2')
    await userEvent.keyboard('{Enter}')
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({
      method: 'PUT',
      url: '/pods/projects/7/cards/131/label',
      body: { label: 'in_baseline', clause: '4.2' },
    })
  })

  it('shows a bet without points, sprints or a second set of its fields', async () => {
    const screen = await open('/p/demo/kanban?ref=131')
    const sheet = screen.getByRole('dialog')
    await expect.element(sheet.getByText('Next: G0 Bet')).toBeVisible()
    await expect
      .element(sheet.getByText('In baseline · Pasal 4.2'))
      .toBeVisible()
    await expect
      .element(sheet.getByText('The recap takes 3 days'))
      .toBeVisible()
    expect(sheet.getByText('Points').elements()).toHaveLength(0)
    expect(sheet.getByText('Sprint').elements()).toHaveLength(0)
  })

  /** Opens the sheet of one card that is the whole board. */
  async function sheetOf(
    at: { stage: PodCard['stage']; status: number; lane?: number | null },
    seen: Partial<CardView>,
    more: Partial<CardDetail> = {},
    fields: PodCard['fields'] = {},
    changes: object = {}
  ) {
    const lane = at.lane === undefined ? 3 : at.lane
    const v = view(127, { stage: at.stage, lane, ...seen })
    const one = story(127, at.status, 'Monthly recap per unit')
    served = {
      ...detail,
      card: { ...card, id: 127, ref: 127, stage: at.stage, lane, fields },
      view: v,
      gates: {},
      ...more,
    }
    onGet = (url) => {
      if (url === '/userstories') return [one]
      if (url === '/resolver') return { project: 7, us: 127 }
      if (url === '/userstories/by_ref') return one
      if (url.endsWith('/changes')) return changes
      if (!aiDown && url === '/pods/projects/7/board')
        return { ...board, cards: { 127: v } }
    }
    return open('/p/demo/kanban?ref=127')
  }

  it('asks the card itself when it is moved before the board has loaded', async () => {
    const screen = await sheetOf(
      { stage: 'intake', status: 1, lane: null },
      {},
      { gates: detail.gates }
    )
    const answer = onGet
    onGet = (url) =>
      url === '/pods/projects/7/board' ? new Promise(() => {}) : answer(url)
    client.removeQueries({ queryKey: ['pod', 'board'] })
    await screen.getByRole('button', { name: /^Status/ }).click()
    await screen.getByRole('menuitem', { name: 'Shaping' }).click()
    await expect
      .element(screen.getByRole('dialog', { name: 'G0 Bet' }))
      .toBeVisible()
    expect(sent).toEqual([])
  })

  it('just moves once Kemudi AI has gone, whatever the board said before', async () => {
    const screen = await sheetOf(
      { stage: 'shaping', status: 2 },
      { passed: ['g0'] }
    )
    await expect.element(screen.getByRole('dialog')).toBeVisible()
    aiDown = true
    await client.refetchQueries({ queryKey: ['pod', 'board'] })
    await screen.getByRole('button', { name: /^Status/ }).click()
    await screen.getByRole('menuitem', { name: 'Ready' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({
      method: 'PATCH',
      url: '/kemudi-flow/cards/127',
      body: { stage: 'ready', from_stage: 'shaping' },
    })
  })

  it('records our own work without a client, and a fixed date without Kemudi AI', async () => {
    const screen = await open()
    await screen.getByRole('button', { name: 'New request' }).click()
    const dialog = screen.getByRole('dialog', { name: 'New request' })
    await dialog.getByRole('radio', { name: 'Our own work' }).click()
    await expect
      .element(dialog.getByText(/Goes to Intake as Intangible work/))
      .toBeVisible()
    await dialog.getByLabelText('Title').fill('Clean up the skills folder')
    await dialog.getByRole('button', { name: 'Record request' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({
      url: '/kemudi-flow/cards',
      body: {
        subject: 'Clean up the skills folder',
        fields: { service_class: 'Intangible' },
      },
    })

    await screen.getByRole('button', { name: 'New request' }).click()
    await dialog
      .getByLabelText("Title, in the client's words")
      .fill('Demo for the tender')
    await dialog.getByLabelText('The request, as written').fill('Before 25 Feb')
    await dialog.getByLabelText('Requested by').fill('Laras')
    await dialog
      .getByLabelText('or paste a link')
      .fill('https://mail.example/1')
    await dialog.getByLabelText('Fixed date').fill('2027-02-26')
    vi.mocked(api.post).mockRejectedValueOnce(refusal(502, 'Bad gateway'))
    await dialog.getByRole('button', { name: 'Record request' }).click()
    await dialog
      .getByRole('button', { name: 'Record it without Kemudi AI' })
      .click()
    await expect.poll(() => sent.length).toBe(2)
    expect(sent[1]).toMatchObject({
      url: '/kemudi-flow/cards',
      body: {
        due_date: '2027-02-26',
        fields: { service_class: 'Fixed date', requested_by: 'Laras' },
      },
    })
  })

  const g3 = () =>
    sheetOf(
      { stage: 'live', status: 7 },
      {
        passed: ['g0', 'g1', 'g2'],
        signoff: 'approved',
        gate: { gate: 'g3', ready: 1, of: 3, missing: [] },
      },
      {
        gates: {
          g3: [
            item('result', { kind: 'result' }),
            item('lesson', { kind: 'result' }),
            item('client_evidence', { ok: true, kind: 'tick' }),
          ],
        },
      },
      { outcome: 'Recap', outcome_to: '1 day' }
    )

  it('reads the dots of an amount, and takes a date digit by digit', async () => {
    const screen = await g3()
    await screen.getByRole('button', { name: 'Record G3' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G3 Outcome review' })
    await dialog.getByRole('radio', { name: 'Achieved', exact: true }).click()
    await dialog.getByLabelText('Result').fill('1 day')
    await dialog.getByLabelText('One written change').fill('none')
    const spend = dialog.getByLabelText('AI spend (Rp)')
    await spend.click()
    await userEvent.keyboard('310.000')
    await expect.element(spend).toHaveValue('310,000')
    // Behind the comma, the second Backspace takes the digit before it.
    await userEvent.keyboard('{ArrowLeft}{ArrowLeft}{ArrowLeft}')
    await userEvent.keyboard('{Backspace}{Backspace}')
    await expect.element(spend).toHaveValue('31,000')
    await userEvent.keyboard('0')
    await expect.element(spend).toHaveValue('310,000')
    const record = dialog.getByRole('button', { name: 'Record G3' })
    const date = dialog.getByLabelText('Decided on')
    ;(date.element() as HTMLElement).focus()
    await userEvent.keyboard('0') // not a date yet: nothing is put back
    await expect.element(record).toBeDisabled()
    await userEvent.keyboard('5052026') // 05-05, in any order of the parts
    await expect.element(date).toHaveValue('2026-05-05')
    await record.click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0].body).toMatchObject({
      decided_at: '2026-05-05T12:00:00',
      result: { ai_spend: 310000 },
    })
  })

  it('keeps what is typed when a refresh fails', async () => {
    const screen = await g3()
    await screen.getByRole('button', { name: 'Record G3' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G3 Outcome review' })
    await dialog.getByLabelText('Result').fill('Recap takes one day now')
    aiDown = true
    onGet = () => undefined
    await client.refetchQueries({ queryKey: ['pod', 'card'] })
    await expect
      .element(dialog.getByLabelText('Result'))
      .toHaveValue('Recap takes one day now')
  })

  it('sends the size of a split also when it stays the same', async () => {
    const screen = await sheetOf(
      { stage: 'building', status: 4 },
      {
        passed: ['g0', 'g1'],
        signoff: 'approved',
        signals: [{ code: 'appetite_spent', level: 'red', used: 6, total: 5 }],
      },
      {},
      { appetite: 'S' }
    )
    await screen.getByRole('button', { name: 'Decide at G0' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G0 Bet' })
    await dialog.getByRole('radio', { name: 'Split' }).click()
    await dialog.getByLabelText('New bet for the rest').fill('Excel export')
    await dialog.getByRole('button', { name: 'Record G0' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0].body).toMatchObject({
      outcome: 'split',
      fields: { appetite: 'S' },
    })
  })

  it('asks for the permission as soon as the data is confidential, and names what is missing', async () => {
    const ok = { ok: true, kind: 'tick', why: '' } as const
    const screen = await sheetOf(
      { stage: 'shaping', status: 2 },
      {
        passed: ['g0'],
        gate: { gate: 'g1', ready: 2, of: 3, missing: ['data_class'] },
      },
      { gates: { g1: [item('data_class'), item('spec', ok)] } }
    )
    await screen.getByRole('button', { name: 'Record G1' }).click()
    const dialog = screen.getByRole('dialog', { name: 'G1 Direction lock' })
    const line = dialog.getByRole('checkbox', {
      name: "Client's permission for its data",
    })
    await dialog.getByRole('radio', { name: 'Internal' }).click()
    expect(line.elements()).toHaveLength(0)
    await dialog.getByRole('radio', { name: 'Client-confidential' }).click()
    await expect.element(line).toBeVisible()
    await dialog.getByRole('radio', { name: 'Internal' }).click()
    gateAnswer = () => {
      throw refusal(422, {
        detail: { code: 'missing', message: 'x', items: [{ key: 'tests' }] },
      })
    }
    await dialog.getByRole('button', { name: 'Record G1' }).click()
    await expect
      .element(dialog.getByRole('alert'))
      .toHaveTextContent(/Still missing: Acceptance tests written by people/)
  })

  it('offers the release only while there is something to release', async () => {
    const screen = await sheetOf(
      { stage: 'reviewed', status: 8 },
      { passed: ['g0', 'g1', 'g2', 'g3'], signoff: 'approved' }
    )
    const sheet = screen.getByRole('dialog')
    await expect.element(sheet.getByText('Contract label')).toBeVisible()
    expect(
      sheet.getByRole('button', { name: 'Record release' }).elements()
    ).toHaveLength(0)
  })

  it('reads the signals again after a change in the sheet', async () => {
    const screen = await sheetOf(
      { stage: 'building', status: 4 },
      { passed: ['g0', 'g1'], signoff: 'approved' }
    )
    await expect.element(screen.getByRole('dialog')).toBeVisible()
    const reads = () =>
      vi
        .mocked(api.get)
        .mock.calls.filter(([url]) => url === '/pods/projects/7/cards/127')
        .length
    const before = reads()
    refreshLists(client)
    await expect.poll(reads).toBeGreaterThan(before)
  })

  /* ---------- change requests ---------- */

  const change = (more: Partial<Change> = {}): Change => ({
    id: 1,
    number: 1,
    code: 'CR-001',
    title: 'Excel',
    story_id: 127,
    story_ref: 127,
    state: 'recorded',
    state_since: '2027-01-11T03:00:00Z',
    due: '2027-01-13',
    late: false,
    schedule_effect: '',
    scope_in: '',
    scope_out: '',
    am_position: {},
    decisions: [],
    addendum: {},
    versions: 0,
    money: true,
    estimate: {},
    ...more,
  })
  async function crOf(ch: Change, terms: object = {}) {
    const screen = await sheetOf(
      { stage: 'intake', status: 1, lane: null },
      { change: { number: 1, state: ch.state } },
      { change: ch },
      {},
      {
        changes: [ch],
        money: true,
        terms,
        lines: ['spec', 'review', 'uat'],
        buffer: { 1: 10, 2: 20, 3: 30 },
        rates: { PD: 1_500_000 },
      }
    )
    vi.spyOn(api, 'request').mockImplementation(async (c) => {
      sent.push({ method: c.method!, url: c.url!, body: c.data })
      return { data: ch }
    })
    return screen
  }

  it('keeps every line of an estimate after a first draft', async () => {
    const screen = await crOf(
      change({
        state: 'estimating',
        estimate: {
          lines: [{ key: 'spec', role: 'PD', days: 3, rate: 1_500_000 }],
        },
      }),
      { type: 'man_month' }
    )
    const sheet = screen.getByRole('dialog')
    for (const line of ['Discovery and spec', 'UAT and BAST'])
      await expect.element(sheet.getByLabelText(`${line}: Days`)).toBeVisible()
    const rate = sheet.getByLabelText('UAT and BAST: Rate (Rp)')
    await rate.fill('2.000.000')
    await expect.element(rate).toHaveValue('2,000,000')
    await sheet.getByLabelText('UAT and BAST: Days').fill('0.5')
    // Person-months are paid as worked: no buffer on 4.5 + 1 million.
    await expect.element(sheet.getByText(/Rp\s*5,500,000/)).toBeVisible()
    await sheet.getByRole('button', { name: 'Save draft' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0].body).toMatchObject({
      lines: [
        { key: 'spec', days: 3, rate: 1_500_000 },
        { key: 'uat', days: 0.5, rate: 2_000_000 },
      ],
    })
  })

  it('has a way back from an offer', async () => {
    const screen = await crOf(change({ state: 'signing', versions: 1 }))
    const sheet = screen.getByRole('dialog')
    await sheet.getByRole('button', { name: 'Withdraw the CR' }).click()
    await sheet.getByLabelText('Reason').fill('The client changed its mind')
    await sheet.getByRole('button', { name: 'Withdraw the CR' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({
      url: '/pods/projects/7/cards/127/change/withdraw',
      body: { note: 'The client changed its mind' },
    })
  })

  it('orders a request next to one of its own lane', async () => {
    // #120 passed G0 and waits for its pod, so it has the pod's lane already.
    const waits = { ...story(120, 1, 'Waits for Pod A'), swimlane: 31 }
    const first = { ...story(131, 1, 'Excel'), kanban_order: 200 }
    const last = { ...story(132, 1, 'PDF'), kanban_order: 300 }
    onGet = (url) => (url === '/userstories' ? [waits, first, last] : undefined)
    const screen = await open()
    const handle = screen.getByRole('button', { name: /^#132/ })
    await expect.element(handle).toBeVisible()
    const step = async (key: string) => {
      await userEvent.keyboard(key)
      await new Promise((r) => setTimeout(r, 350))
    }
    ;(handle.element() as HTMLElement).focus()
    for (const key of [' ', '{ArrowUp}', ' ']) await step(key)
    await expect.poll(() => sent.length).toBe(1)
    const body = sent[0].body as Record<string, unknown>
    expect(body.bulk_userstories).toEqual([132])
    expect([body.after_userstory_id, body.before_userstory_id]).toEqual([
      undefined,
      131,
    ])
  })
})
