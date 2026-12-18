import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { routeTree } from '@/routeTree.gen'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render } from 'vitest-browser-react'
import { useAuthStore } from '@/stores/auth-store'
import { METRICS, type Brief, type Now, type Stage } from '@/lib/pod/types'
import { api } from '@/lib/taiga/client'
import type { AuthUser } from '@/lib/taiga/types'

const rani = { id: 1, username: 'rani', name: 'Rani Wulandari' }
const pod = {
  id: 1,
  name: 'Pod A',
  order: 1,
  pd_business: { id: 2, username: 'sari', name: 'Sari Puspita' },
  pd_technical: { id: 3, username: 'dimas', name: 'Dimas Prakoso' },
  wip_shaping: 1,
  wip_build: 1,
}
const brief = (ref: number, subject: string, stage: Stage): Brief => ({
  project: { id: 7, slug: 'simpeg', name: 'SIMPEG' },
  pod: { id: 1, name: 'Pod A' },
  id: ref,
  ref,
  subject,
  stage,
  kind: 'bet',
  clock: null,
  due_date: null,
  fields: {},
})
const part = (count: number) => ({ count, limit: 1, cards: [], hidden: 0 })
const now = {
  cluster: {
    id: 5,
    name: 'Cluster 1',
    delivery_manager: rani,
    tech_anchor: null,
    pods: [pod],
    may_edit: true,
  },
  projects: [],
  today: '2027-01-20',
  load: {
    pods: [
      {
        pod: 1,
        shaping: part(1),
        build: part(0),
        ready: part(0),
        client: part(0),
        small: part(0),
      },
    ],
    expedite: part(0),
  },
  decisions: [
    {
      card: brief(3, 'Export to Excel', 'building'),
      code: 'appetite_spent',
      level: 'red',
      role: 'delivery_manager',
      person: rani,
    },
    {
      card: brief(4, 'Retirement notice', 'shaping'),
      code: 'client_late',
      level: 'red',
      role: 'account_manager',
      person: null,
      day: 5,
      sla: 3,
    },
    {
      card: brief(5, 'E-signature', 'intake'),
      code: 'cr_decide',
      level: '',
      role: 'delivery_manager',
      person: rani,
      cr: 1,
    },
  ],
  watch: [
    {
      card: brief(6, 'Attendance recap', 'shaping'),
      code: 'age',
      level: 'amber',
      days: 7,
      limit: 5,
      stage: 'shaping',
    },
  ],
  review: [],
  waiting: [],
  next_review: '2027-01-25',
} as unknown as Now

const settings = {
  calendar: {
    tz: 'Asia/Jakarta',
    start: '09:00',
    end: '17:00',
    holidays: { '2027-01-01': 'New Year' },
  },
  limits: { intake: 5, shaping: 5, ready: 5, review_hours: 8 },
  default_limits: {},
  period: null,
  may_edit: true,
}
const metric = { value: null, n: 0, unit: 'days', status: 'none', why: '' }
const scorecard = {
  cluster: { id: 5, name: 'Cluster 1' },
  period: { start: '2027-01-04', end: '2027-02-12', week: 3, stated: null },
  metrics: Object.fromEntries(METRICS.map((m) => [m, { ...metric }])),
  extra: {
    sle: { n: 0, days: null, all: false },
    throughput: [],
    ai_spend: { n: 0, median: null, total: 0 },
    where: [],
  },
  rule: {
    says: 'unknown',
    stops: [],
    conditions: { lead_better: null, no_stop: null, two_pods: null },
  },
  typed: [],
  targets: [],
  projects: [],
  may_edit: true,
}
let client: QueryClient
let sent: unknown[] = []

async function open(path: string) {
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

describe('the Flow page', () => {
  beforeEach(() => {
    useAuthStore
      .getState()
      .setSession({ token: 't', refresh: 'r', user: { id: 1 } as AuthUser })
    vi.spyOn(api, 'get').mockImplementation(async (url: string) => {
      if (url === '/kemudi-flow/clusters')
        return { data: [{ ...now.cluster, projects: [] }] }
      if (url === '/pods/clusters/5/now') return { data: now }
      if (url === '/pods/clusters/5/settings') return { data: settings }
      if (url === '/pods/clusters/5/scorecard') return { data: scorecard }
      if (url === '/pods/clusters/5/snapshots')
        return {
          data: {
            snapshots: [
              {
                id: 1,
                label: 'Mid-pilot',
                by: '',
                at: now.today,
                may_open: false,
              },
            ],
          },
        }
      return { data: [] }
    })
    sent = []
    vi.spyOn(api, 'request').mockImplementation(async (c) => {
      sent.push(c.data)
      return { data: {} }
    })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    useAuthStore.getState().reset()
  })

  it('says what has to be decided, by whom, and which pod may pull', async () => {
    const screen = await open('/flow')
    for (const text of [
      'Appetite spent, back to G0',
      'Client is late: day 5 of 3',
      'CR-001 waits for our decision',
    ])
      await expect.element(screen.getByText(text)).toBeVisible()
    // The Delivery Manager by name; a role nobody holds by its name.
    await expect
      .element(screen.getByText('Rani Wulandari').first())
      .toBeVisible()
    await expect.element(screen.getByText('Account Manager')).toBeVisible()
    await screen.getByText('1 signal the pods act on themselves').click()
    await expect
      .element(screen.getByText('Day 7 in Shaping, limit 5'))
      .toBeVisible()
    await expect.element(screen.getByText('1/1')).toBeVisible()
  })

  it('does not empty a half-filled form when the settings are read again', async () => {
    const screen = await open('/flow?cluster=5&tab=settings')
    const holidays = screen.getByLabelText(
      'Public holidays and collective leave'
    )
    await holidays.fill('2027-12-31 Office closed')
    await client.refetchQueries({ queryKey: ['pod', 'cluster-settings'] })
    await expect.element(holidays).toHaveValue('2027-12-31 Office closed')
  })

  it('takes an average with a fraction', async () => {
    const screen = await open('/flow?cluster=5&tab=review')
    await screen
      .getByRole('button', { name: 'Baseline and typed numbers' })
      .click()
    const dialog = screen.getByRole('dialog')
    await dialog.getByLabelText('Value').fill('3.8')
    await dialog.getByRole('button', { name: 'Add' }).click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({ metric: 'pulse', value: 3.8 })
  })

  it('shows but does not open numbers with projects of others', async () => {
    const screen = await open('/flow?cluster=5&tab=review')
    const kept = screen.getByRole('option', { name: /Mid-pilot/ })
    await expect.element(kept).toBeDisabled()
    await expect.element(kept).toHaveTextContent(/has other projects/)
  })
})
