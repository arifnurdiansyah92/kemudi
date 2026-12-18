import { useCallback } from 'react'
import { AxiosError } from 'axios'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query'
import i18n from '@/i18n'
import { toast } from 'sonner'
import { api } from '@/lib/taiga/client'
import type { Id } from '@/lib/taiga/types'
import type {
  Board,
  BetFields,
  CardDetail,
  ChangesOverview,
  Change,
  ClusterSettings,
  ClusterWithProjects,
  ContractSide,
  Lane,
  Load,
  Now,
  PodCard,
  PodConfig,
  PodOff,
  PodSettings,
  Scorecard,
  SetupPlan,
  Stage,
} from './types'

const FLOW = '/kemudi-flow'
const ai = { baseURL: import.meta.env.VITE_KEMUDI_AI_URL ?? '/api/kemudi' }

/* ---------- errors ---------- */

export type PodError = {
  status: number
  code: string
  message: string
  data: Record<string, unknown>
}

/** Both services' refusals, as one shape: a code the app can translate and
 * the server's own sentence for everything it cannot. */
export function podError(error: unknown): PodError {
  const none = { status: 0, code: '', message: '', data: {} }
  if (!(error instanceof AxiosError)) return none
  const status = error.response?.status ?? 0
  const body = error.response?.data as Record<string, unknown> | undefined
  // FastAPI wraps its answer in `detail`; kemudi-back does not.
  const detail = (body?.detail ?? body) as unknown
  if (typeof detail === 'string')
    return { ...none, status, message: detail, data: {} }
  if (!detail || typeof detail !== 'object' || Array.isArray(detail))
    return { ...none, status }
  const d = detail as Record<string, unknown>
  const first = Object.entries(d).find(
    ([k, v]) => !k.startsWith('_') && typeof v === 'string' && k !== 'code'
  )
  return {
    status,
    code: typeof d.code === 'string' ? d.code : '',
    message: String(d.message ?? d._error_message ?? first?.[1] ?? ''),
    data: d,
  }
}

/** Whether the orchestrator is the one that does not answer. */
export const isDown = (error: unknown) =>
  [0, 502, 503, 504].includes(podError(error).status)

/** What a refusal says is still missing, in the reader's words. */
function missingItems(e: PodError): string {
  const items = Array.isArray(e.data.items) ? e.data.items : []
  return items
    .map(({ key }: { key: string }) => {
      const known = ['item', 'cr', 'field'].find((part) =>
        i18n.exists(`pod:${part}.${key}`)
      )
      return known ? i18n.t(`pod:${known}.${key}` as 'pod:item.spec') : key
    })
    .join(', ')
}

export function podErrorText(error: unknown): string {
  const e = podError(error)
  if (isDown(error)) return i18n.t('pod:errors.down')
  const key = `pod:errors.${e.code}`
  if (e.code && i18n.exists(key)) {
    const text = i18n.t(key as 'pod:errors.down')
    const items = missingItems(e)
    return items ? `${text} ${i18n.t('pod:gate.missing', { items })}` : text
  }
  return e.message || i18n.t('shell:toast.notSaved')
}

export const failed = (error: unknown) => toast.error(podErrorText(error))

/** For a mutation whose form or button says itself why it failed: without a
 * handler of its own, main.tsx adds "something went wrong" on top. */
const shown = () => {}

/* ---------- keys ---------- */

const keys = {
  config: (project: Id) => ['pod', 'config', project] as const,
  cards: (project: Id) => ['pod', 'cards', project] as const,
  board: (project: Id) => ['pod', 'board', project] as const,
  card: (project: Id, story: Id) => ['pod', 'card', project, story] as const,
  contract: (project: Id) => ['pod', 'contract', project] as const,
  changes: (project: Id) => ['pod', 'changes', project] as const,
  load: (cluster: Id) => ['pod', 'load', cluster] as const,
  clusters: ['pod', 'clusters'] as const,
  now: (cluster: Id) => ['pod', 'now', cluster] as const,
  scorecard: (cluster: Id) => ['pod', 'scorecard', cluster] as const,
  settings: (cluster: Id) => ['pod', 'cluster-settings', cluster] as const,
}

/** After any change to a card: the board, the sheet and the lists. */
function refresh(qc: QueryClient, project: Id) {
  for (const key of ['cards', 'board', 'card', 'changes', 'load', 'now'])
    qc.invalidateQueries({ queryKey: ['pod', key] })
  qc.invalidateQueries({ queryKey: ['stories', project] })
  qc.invalidateQueries({ queryKey: ['item', project] })
  qc.invalidateQueries({ queryKey: ['history'] })
}

/* ---------- a project ---------- */

/** The project's pod setup; `enabled: false` for every other project (also
 * when the server has no pod workflow at all). */
export function usePodConfig(project: Id | undefined) {
  return useQuery({
    queryKey: keys.config(project ?? 0),
    enabled: !!project,
    staleTime: 60_000,
    queryFn: async (): Promise<PodConfig | PodOff> => {
      try {
        return (await api.get(`${FLOW}/projects/${project}`)).data
      } catch (error) {
        if (podError(error).status === 404) return { enabled: false }
        throw error
      }
    },
  })
}

/** Fields and history of every card, straight from the board's own service. */
export function usePodCards(project: Id, enabled: boolean) {
  return useQuery({
    queryKey: keys.cards(project),
    enabled,
    queryFn: async () =>
      (
        await api.get<{ cards: PodCard[]; load: Load }>(
          `${FLOW}/projects/${project}/cards`
        )
      ).data,
  })
}

/** What needs somebody: clock, gates, signals. Refreshed every minute, because
 * a day passes without anybody touching a card. */
export function usePodBoard(project: Id, enabled: boolean) {
  return useQuery({
    queryKey: keys.board(project),
    enabled,
    retry: false,
    refetchInterval: 60_000,
    queryFn: async () =>
      (await api.get<Board>(`/pods/projects/${project}/board`, ai)).data,
  })
}

const fetchCard = async (project: Id, story: Id, timeout?: number) =>
  (
    await api.get<CardDetail>(`/pods/projects/${project}/cards/${story}`, {
      ...ai,
      timeout,
    })
  ).data

export function usePodCard(project: Id, story: Id, enabled = true) {
  return useQuery({
    queryKey: keys.card(project, story),
    enabled,
    retry: false,
    queryFn: () => fetchCard(project, story),
  })
}

/** One card's part of the board, for a move that cannot wait for the board
 * (it is still loading, or leaves the card out because it is archived). Null
 * when Kemudi AI does not answer, or not soon: the card is in somebody's
 * hand. */
export function useLookUp(project: Id) {
  const qc = useQueryClient()
  return useCallback(
    async (story: Id) => {
      try {
        const detail = await qc.fetchQuery({
          queryKey: keys.card(project, story),
          queryFn: () => fetchCard(project, story, 5000),
          retry: false,
        })
        return detail.view
      } catch {
        return null
      }
    },
    [qc, project]
  )
}

/** Bet fields without the orchestrator. */
export function usePodCardFields(story: Id, enabled: boolean) {
  return useQuery({
    queryKey: ['pod', 'cards', 'one', story],
    enabled,
    queryFn: async () =>
      (await api.get<PodCard>(`${FLOW}/cards/${story}`)).data,
  })
}

/* ---------- changing a card ---------- */

type CardChange = {
  story: Id
  from_stage?: Stage | null
  stage?: Stage
  lane?: Lane
  fields?: BetFields
  tags_add?: string[]
  tags_remove?: string[]
  comment?: string
  kemudi_override?: string
}

/** Column, lane, fields and comment in one request. */
export function useChangeCard(project: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async ({ story, ...body }: CardChange) =>
      (await api.patch<PodCard>(`${FLOW}/cards/${story}`, body)).data,
    onSettled: () => refresh(qc, project),
  })
}

/** A POST or PUT on one card that answers with the whole card. */
function useCardAction<Body>(
  project: Id,
  request: (body: Body) => Promise<{ data: CardDetail }>
) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (body: Body) => (await request(body)).data,
    onSuccess: (detail) =>
      qc.setQueryData(keys.card(project, detail.card.id), detail),
    onSettled: () => refresh(qc, project),
  })
}

const card = (project: Id, story: Id) =>
  `/pods/projects/${project}/cards/${story}`

export function useGate(project: Id, story: Id) {
  return useCardAction(project, (body: Record<string, unknown>) =>
    api.post(`${card(project, story)}/gate`, body, ai)
  )
}

export function useRelease(project: Id) {
  return useCardAction(project, (story: Id) =>
    api.post(`${card(project, story)}/release`, {}, ai)
  )
}

export function useSetLabel(project: Id, story: Id) {
  return useCardAction(
    project,
    (body: {
      label: string
      clause: string
      reason: string
      client_reason: string
    }) => api.put(`${card(project, story)}/label`, body, ai)
  )
}

export function useAsk(project: Id, story: Id) {
  return useCardAction(project, (body: Record<string, unknown>) =>
    api.post(`${card(project, story)}/asks`, body, ai)
  )
}

export function useRemind(project: Id) {
  return useCardAction(project, (b: { ask: Id; escalate?: boolean }) =>
    api.post(
      `/pods/projects/${project}/asks/${b.ask}/remind`,
      { escalate: !!b.escalate },
      ai
    )
  )
}

export function useCloseNotes(project: Id) {
  return useCardAction(project, (b: { ask: Id; note: string }) =>
    api.post(
      `/pods/projects/${project}/asks/${b.ask}/notes-closed`,
      { note: b.note },
      ai
    )
  )
}

function form(data: unknown, files: File[]) {
  const body = new FormData()
  body.append('data', JSON.stringify(data))
  for (const f of files) body.append('files', f)
  return body
}
const multipart = {
  ...ai,
  headers: { 'Content-Type': 'multipart/form-data' },
}

export function useAnswer(project: Id) {
  return useCardAction(
    project,
    (b: { ask: Id; data: Record<string, unknown>; files: File[] }) =>
      api.post(
        `/pods/projects/${project}/asks/${b.ask}/answer`,
        form(b.data, b.files),
        multipart
      )
  )
}

export function useNewRequest(project: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: { data: Record<string, unknown>; files: File[] }) =>
      (
        await api.post<{ card: PodCard; queued: boolean }>(
          `/pods/projects/${project}/requests`,
          form(b.data, b.files),
          multipart
        )
      ).data,
    onSettled: () => refresh(qc, project),
  })
}

/** A card in Intake without Kemudi AI: the form's fallback. */
export function useCreateCard(project: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: {
      subject: string
      description?: string
      stage?: Stage
      lane?: Lane
      fields?: BetFields
      tags?: string[]
      due_date?: string | null
    }) => (await api.post<PodCard>(`${FLOW}/cards`, { project, ...b })).data,
    onSettled: () => refresh(qc, project),
  })
}

export function useTick(project: Id, story: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: {
      gate: string
      item: string
      done: boolean
      evidence: string
    }) =>
      (
        await api.put(
          `${card(project, story)}/checks/${b.gate}/${b.item}`,
          { done: b.done, evidence: b.evidence },
          ai
        )
      ).data,
    onSettled: () => refresh(qc, project),
  })
}

export function useProgress(project: Id, story: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: { passed: number; total: number }) =>
      (await api.post(`${card(project, story)}/progress`, b, ai)).data,
    onSettled: () => refresh(qc, project),
  })
}

export function useWarn(project: Id, story: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (note: string) =>
      (await api.post(`${card(project, story)}/warn`, { note }, ai)).data,
    onSettled: () => refresh(qc, project),
  })
}

/* ---------- texts to copy ---------- */

export async function fetchText(project: Id, story: Id, path: string) {
  return (
    await api.get<{ text: string }>(`${card(project, story)}/${path}`, ai)
  ).data.text
}

/** Copies a text the server fills in (bet card, message to the client). */
export function useCopyText(project: Id, story: Id) {
  return useMutation({
    mutationFn: async (path: string) => {
      const text = await fetchText(project, story, path)
      await navigator.clipboard.writeText(text)
      return text
    },
    onSuccess: () => toast.success(i18n.t('pod:copied')),
    onError: failed,
  })
}

/* ---------- the contract side and change requests ---------- */

export function useContractSide(project: Id, enabled = true) {
  return useQuery({
    queryKey: keys.contract(project),
    enabled,
    retry: false,
    queryFn: async () =>
      (await api.get<ContractSide>(`/pods/projects/${project}/contract`, ai))
        .data,
  })
}

export function useSaveContractSide(project: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (body: Record<string, unknown>) =>
      (
        await api.put<ContractSide>(
          `/pods/projects/${project}/contract`,
          body,
          ai
        )
      ).data,
    onSuccess: (data) => qc.setQueryData(keys.contract(project), data),
    onSettled: () => refresh(qc, project),
  })
}

export function useChanges(project: Id, enabled = true) {
  return useQuery({
    queryKey: keys.changes(project),
    enabled,
    retry: false,
    queryFn: async () =>
      (await api.get<ChangesOverview>(`/pods/projects/${project}/changes`, ai))
        .data,
  })
}

/** One step of a change request: estimate, position, decision, reopen,
 * withdraw. */
export function useChangeStep(project: Id, story: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: {
      step: 'estimate' | 'position' | 'decision' | 'reopen' | 'withdraw'
      body: Record<string, unknown>
    }) =>
      (
        await api.request<Change>({
          ...ai,
          method: b.step === 'estimate' ? 'PUT' : 'POST',
          url: `${card(project, story)}/change/${b.step}`,
          data: b.body,
        })
      ).data,
    onSettled: () => refresh(qc, project),
  })
}

async function download(url: string, name: string) {
  const { data } = await api.get<Blob>(url, { ...ai, responseType: 'blob' })
  const href = URL.createObjectURL(data)
  const a = document.createElement('a')
  a.href = href
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(href), 10_000)
}

export function useDownload() {
  return useMutation({
    mutationFn: ({ url, name }: { url: string; name: string }) =>
      download(url, name),
    onError: async (error) => {
      // A refusal arrives as a blob too, since the request asked for one.
      const e = error as AxiosError
      if (e.response?.data instanceof Blob)
        try {
          e.response.data = JSON.parse(await e.response.data.text())
        } catch {
          // Not JSON: the generic message will do.
        }
      failed(e)
    },
  })
}
export const annexUrl = (project: Id, story: Id) =>
  `${card(project, story)}/change/annex`
export const evidenceUrl = (project: Id, sha: string, name: string) =>
  `/pods/projects/${project}/evidence/${sha}?name=${encodeURIComponent(name)}`

/* ---------- clusters ---------- */

export function useClusters() {
  return useQuery({
    queryKey: keys.clusters,
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await api.get<ClusterWithProjects[]>(`${FLOW}/clusters`)).data
      } catch (error) {
        if (podError(error).status === 404) return []
        throw error
      }
    },
  })
}

export function useLoad(cluster: Id | undefined) {
  return useQuery({
    queryKey: keys.load(cluster ?? 0),
    enabled: !!cluster,
    refetchInterval: 60_000,
    queryFn: async () =>
      (await api.get<Load>(`${FLOW}/clusters/${cluster}/load`)).data,
  })
}

export function useSaveCluster() {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async ({
      id,
      ...body
    }: { id?: Id } & Record<string, unknown>) =>
      (
        await (id
          ? api.put<ClusterWithProjects>(`${FLOW}/clusters/${id}`, body)
          : api.post<ClusterWithProjects>(`${FLOW}/clusters`, body))
      ).data,
    onSettled: () => qc.invalidateQueries({ queryKey: ['pod'] }),
  })
}

export function useNow(cluster: Id | undefined) {
  return useQuery({
    queryKey: keys.now(cluster ?? 0),
    enabled: !!cluster,
    retry: false,
    refetchInterval: 60_000,
    queryFn: async () =>
      (await api.get<Now>(`/pods/clusters/${cluster}/now`, ai)).data,
  })
}

export function useScorecard(cluster: Id | undefined) {
  return useQuery({
    queryKey: keys.scorecard(cluster ?? 0),
    enabled: !!cluster,
    retry: false,
    queryFn: async () =>
      (await api.get<Scorecard>(`/pods/clusters/${cluster}/scorecard`, ai))
        .data,
  })
}

export function useClusterAction(cluster: Id) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (b: {
      method: 'POST' | 'PUT'
      path: string
      body: Record<string, unknown>
    }) =>
      (
        await api.request({
          ...ai,
          method: b.method,
          url: `/pods/clusters/${cluster}/${b.path}`,
          data: b.body,
        })
      ).data,
    onSettled: () => {
      qc.invalidateQueries({ queryKey: keys.scorecard(cluster) })
      qc.invalidateQueries({ queryKey: ['pod', 'snapshots', cluster] })
      qc.invalidateQueries({ queryKey: keys.settings(cluster) })
      qc.invalidateQueries({ queryKey: keys.now(cluster) })
      qc.invalidateQueries({ queryKey: ['pod', 'board'] })
    },
  })
}

type Snapshot = {
  id: Id
  label: string
  by: string
  at: string
  /** Whether the reader may open every project in it. */
  may_open: boolean
}

export function useSnapshots(cluster: Id | undefined) {
  return useQuery({
    queryKey: ['pod', 'snapshots', cluster ?? 0],
    enabled: !!cluster,
    retry: false,
    queryFn: async () =>
      (
        await api.get<{ snapshots: Snapshot[] }>(
          `/pods/clusters/${cluster}/snapshots`,
          ai
        )
      ).data.snapshots,
  })
}

export function useSnapshot(cluster: Id, id: Id | null) {
  return useQuery({
    queryKey: ['pod', 'snapshots', cluster, id],
    enabled: id !== null,
    staleTime: Infinity,
    queryFn: async () =>
      (
        await api.get<Snapshot & { data: Scorecard }>(
          `/pods/clusters/${cluster}/snapshots/${id}`,
          ai
        )
      ).data,
  })
}

export function useClusterSettings(cluster: Id | undefined) {
  return useQuery({
    queryKey: keys.settings(cluster ?? 0),
    enabled: !!cluster,
    retry: false,
    queryFn: async () =>
      (await api.get<ClusterSettings>(`/pods/clusters/${cluster}/settings`, ai))
        .data,
  })
}

export async function fetchHandover(cluster: Id, pod: Id, lang: 'id' | 'en') {
  return (
    await api.get<{
      text: string
      project_id: Id | null
      story_id: Id | null
    }>(`/pods/clusters/${cluster}/handover/${pod}`, {
      ...ai,
      params: { lang },
    })
  ).data
}

/* ---------- setup ---------- */

export type SetupInput = {
  cluster: Id
  pods: Id[]
  kind: 'client' | 'internal'
  account_manager: Id | null
  settings: PodSettings
  mapping: Record<string, Stage | ''>
  open_cards_pod: Id | null
  apply: boolean
}

/** Everything a project's pages read changes with its setup. */
function refreshProject(qc: QueryClient, slug: string) {
  qc.invalidateQueries({ queryKey: ['pod'] })
  qc.invalidateQueries({ queryKey: ['project', slug] })
  qc.invalidateQueries({ queryKey: ['swimlanes'] })
  qc.invalidateQueries({ queryKey: ['stories'] })
}

export function useSetup(project: { id: Id; slug: string }) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (body: SetupInput) =>
      (await api.post<SetupPlan>(`${FLOW}/projects/${project.id}/setup`, body))
        .data,
    onSuccess: (plan) => {
      if (plan.applied) refreshProject(qc, project.slug)
    },
  })
}

export function useSavePodProject(project: { id: Id; slug: string }) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async (body: Record<string, unknown>) =>
      (await api.put<PodConfig>(`${FLOW}/projects/${project.id}`, body)).data,
    onSettled: () => refreshProject(qc, project.slug),
  })
}

export function useTurnOff(project: { id: Id; slug: string }) {
  const qc = useQueryClient()
  return useMutation({
    onError: shown,
    mutationFn: async ({ undo }: { undo: boolean }) =>
      undo
        ? (
            await api.post<{
              kept: { kind: string; name: string; cards: number }[]
            }>(`${FLOW}/projects/${project.id}/undo`)
          ).data.kept
        : (await api.delete(`${FLOW}/projects/${project.id}`), []),
    onSettled: () => refreshProject(qc, project.slug),
  })
}
