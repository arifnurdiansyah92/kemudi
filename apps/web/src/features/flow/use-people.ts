import { useQueries } from '@tanstack/react-query'
import type { Person } from '@/lib/pod/types'
import { api } from '@/lib/taiga/client'

type User = { id: number; full_name_display: string; username: string }

/** Everybody who could hold a role: the members of the cluster's projects. */
export function usePeople(projectIds: number[]): Person[] {
  const lists = useQueries({
    queries: projectIds.map((id) => ({
      queryKey: ['project-users', id],
      staleTime: 300_000,
      queryFn: async () =>
        (
          await api.get<User[]>('/users', {
            params: { project: id },
            headers: { 'x-disable-pagination': '1' },
          })
        ).data,
    })),
  })
  const all = new Map<number, Person>()
  for (const list of lists)
    for (const u of list.data ?? [])
      all.set(u.id, {
        id: u.id,
        username: u.username,
        name: u.full_name_display || u.username,
      })
  return [...all.values()].sort((a, b) => a.name.localeCompare(b.name))
}
