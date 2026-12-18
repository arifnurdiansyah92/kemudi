import type { useTranslation } from 'react-i18next'
import type { PodError } from '@/lib/pod/queries'
import type { PodConfig } from '@/lib/pod/types'

type Held = { ref: number; project?: string }

/** Why the pod cannot pull, with the cards in the way by name. */
export function conflictText(
  t: ReturnType<typeof useTranslation<['pod', 'common']>>['t'],
  error: PodError,
  config: PodConfig,
  pod: number | null
): string {
  if (error.code !== 'wip' && error.code !== 'expedite')
    return error.message || t('errors.moved')
  const cards = (error.data.cards as Held[] | undefined) ?? []
  const hidden = Number(error.data.hidden ?? 0)
  const names = cards.map((c) =>
    c.project
      ? t('conflict.card', { ref: c.ref, project: c.project })
      : `#${c.ref}`
  )
  if (hidden) names.push(t('conflict.hidden', { count: hidden }))
  const limit = Number(error.data.limit ?? 1)
  if (error.code === 'expedite')
    return t('conflict.expedite', { limit, cards: names.join(', ') })
  const id = (error.data.pod as number | null | undefined) ?? pod
  return t('conflict.wip', {
    pod: config.cluster.pods.find((p) => p.id === id)?.name ?? 'Pod',
    limit,
    cards: names.join(', '),
  })
}
