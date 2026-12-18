import { Link } from '@tanstack/react-router'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { podErrorText, useChanges } from '@/lib/pod/queries'
import type { ChangesOverview } from '@/lib/pod/types'
import type { Project } from '@/lib/taiga/types'
import { cn } from '@/lib/utils'
import { Skeleton } from '@/components/ui/skeleton'
import { Dot } from '@/features/pod/signals'

/** Every change request of a pod project, and how much of the contract they
 * change. Each one is worked on in its card. */
export function ChangesTab({ project }: { project: Project }) {
  const { t } = useTranslation(['contract', 'pod'])
  const format = useFormat()
  const list = useChanges(project.id)
  if (list.isPending) return <Skeleton className='h-40' />
  if (list.isError)
    return (
      <p role='alert' className='text-sm text-destructive'>
        {podErrorText(list.error)}
      </p>
    )
  const { changes, money } = list.data
  if (!changes.length)
    return (
      <p className='rounded-lg border border-dashed px-4 py-3 text-sm text-muted-foreground'>
        {t('changes.empty')}
      </p>
    )
  return (
    <div className='grid gap-4'>
      {money && <Share data={list.data} />}
      <div className='overflow-x-auto rounded-lg border bg-card'>
        <table className='w-full min-w-xl text-sm'>
          <thead>
            <tr className='border-b text-xs text-muted-foreground'>
              <th className='px-4 py-2 text-start font-medium'>
                {t('changes.cr')}
              </th>
              <th className='px-4 py-2 text-start font-medium'>
                {t('changes.state')}
              </th>
              <th className='px-4 py-2 text-start font-medium'>
                {t('changes.due')}
              </th>
              {money && (
                <th className='px-4 py-2 text-end font-medium'>
                  {t('changes.value')}
                </th>
              )}
            </tr>
          </thead>
          <tbody className='divide-y'>
            {changes.map((c) => (
              <tr key={c.id}>
                <td className='px-4 py-2'>
                  <Link
                    to='/p/$slug/contract'
                    params={{ slug: project.slug }}
                    search={{ ref: c.story_ref }}
                    className='underline-offset-4 hover:underline'
                  >
                    <span className='text-muted-foreground tabular-nums'>
                      {c.code}
                    </span>{' '}
                    {c.title}
                  </Link>
                </td>
                <td className='px-4 py-2'>{t(`pod:cr.state.${c.state}`)}</td>
                <td className='px-4 py-2 tabular-nums'>
                  {c.due ? (
                    <span className='inline-flex items-center gap-1.5'>
                      {c.late && <Dot level='red' />}
                      <span className={cn(c.late && 'font-medium')}>
                        {format.date(c.due, 'dayMonth')}
                      </span>
                    </span>
                  ) : (
                    <span className='text-muted-foreground'>-</span>
                  )}
                </td>
                {money && (
                  <td className='px-4 py-2 text-end tabular-nums'>
                    {c.amount_idr ? format.rupiah(c.amount_idr) : '-'}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/** The sum against the contract: past 10% the PMO decides. */
function Share({ data }: { data: ChangesOverview }) {
  const { t } = useTranslation('contract')
  return (
    <div className='grid gap-1 text-sm'>
      <ShareLine
        kind='agreed'
        amount={data.agreed_idr}
        share={data.share}
        limit={data.cap}
      />
      <ShareLine
        kind='free'
        amount={data.free_idr}
        share={data.free_share}
        limit={data.free_warning}
      />
      {data.terms.value_idr == null && (
        <p className='text-muted-foreground'>{t('changes.noValue')}</p>
      )}
    </div>
  )
}

function ShareLine({
  kind,
  amount,
  share,
  limit,
}: {
  kind: 'agreed' | 'free'
  amount: number | undefined
  share: number | null | undefined
  limit: number | undefined
}) {
  const { t } = useTranslation('contract')
  const format = useFormat()
  if (!amount) return null
  const over = share != null && limit != null && share > limit
  const percent = format.number(share ?? 0, {
    style: 'percent',
    maximumFractionDigits: 1,
  })
  return (
    <p className='flex items-baseline gap-2'>
      {over && <Dot level='red' className='relative top-px' />}
      <span>
        {t(`changes.${kind}`, { amount: format.rupiah(amount) })}
        {share != null && `, ${t('changes.share', { share: percent })}`}
        {over && `. ${t(`changes.over.${kind}`)}`}
      </span>
    </p>
  )
}
