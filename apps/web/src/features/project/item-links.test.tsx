import { QueryClient } from '@tanstack/react-query'
import { createMemoryHistory, createRouter } from '@tanstack/react-router'
import { routeTree } from '@/routeTree.gen'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth-store'
import { api } from '@/lib/taiga/client'
import type { AuthUser } from '@/lib/taiga/types'

/**
 * Links to a card (home, bell, profile, timeline, emails) point at the
 * backlog with `?ref=`. The card must still open when the project has that
 * module off and the route sends the reader on to another page.
 */
const modules = { backlog: true, kanban: true, issues: true, epics: true }

async function landing(path: string) {
  const router = createRouter({
    routeTree,
    context: { queryClient: new QueryClient() },
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  await router.load()
  const { pathname, search } = router.state.location
  return { pathname, search }
}

describe('links to a card', () => {
  beforeEach(() => {
    Object.assign(modules, {
      backlog: true,
      kanban: true,
      issues: true,
      epics: true,
    })
    useAuthStore
      .getState()
      .setSession({ token: 't', refresh: 'r', user: { id: 1 } as AuthUser })
    vi.spyOn(api, 'get').mockImplementation(async (url: string) => {
      if (url === '/projects/by_slug')
        return {
          data: {
            id: 7,
            slug: 'demo',
            name: 'Demo',
            is_backlog_activated: modules.backlog,
            is_kanban_activated: modules.kanban,
            is_issues_activated: modules.issues,
            is_epics_activated: modules.epics,
          },
        }
      return { data: [] }
    })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    useAuthStore.getState().reset()
  })

  it('keeps the card open when the backlog is off', async () => {
    modules.backlog = false
    expect(await landing('/p/demo/backlog?ref=12')).toEqual({
      pathname: '/p/demo/kanban',
      search: { ref: 12 },
    })
  })

  it('keeps the card open from the project root and from a Taiga link', async () => {
    modules.backlog = false
    expect(await landing('/p/demo?ref=12')).toEqual({
      pathname: '/p/demo/kanban',
      search: { ref: 12 },
    })
    expect(await landing('/project/demo/us/14')).toEqual({
      pathname: '/p/demo/kanban',
      search: { ref: 14 },
    })
  })

  it('keeps the card open when kanban, issues or epics are off', async () => {
    modules.kanban = false
    expect(await landing('/p/demo/kanban?ref=3')).toEqual({
      pathname: '/p/demo/backlog',
      search: { ref: 3 },
    })
    modules.issues = false
    modules.epics = false
    expect((await landing('/p/demo/issues?ref=4')).search).toEqual({ ref: 4 })
    expect((await landing('/p/demo/epics?ref=5')).search).toEqual({ ref: 5 })
  })
})
