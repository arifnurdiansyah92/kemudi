import { getRouteApi } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { podErrorText, useClusters } from '@/lib/pod/queries'
import { cn } from '@/lib/utils'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { AppHeader } from '@/components/layout/app-header'
import { Main } from '@/components/layout/main'
import { selectClass } from '@/features/pod/form-utils'
import { ClusterSettingsTab } from './cluster-settings'
import { NowTab } from './now'
import { ReviewTab } from './review'
import { FLOW_TABS, type FlowTab } from './tabs'

const route = getRouteApi('/_authenticated/flow')

/** Every project of a cluster at once: what needs a decision today, the
 * monthly review with the pilot's numbers, and the cluster's agreements. */
export function FlowPage() {
  const { t } = useTranslation('flow')
  const search = route.useSearch()
  const navigate = route.useNavigate()
  const clusters = useClusters()
  const list = clusters.data ?? []
  const cluster = list.find((c) => c.id === search.cluster) ?? list[0]
  const tab: FlowTab = search.tab ?? 'now'

  return (
    <>
      <AppHeader crumbs={[{ label: t('title') }]} />
      <Main width='table'>
        <div className='flex flex-wrap items-center justify-between gap-3'>
          <h1 className='text-2xl font-semibold tracking-tight'>
            {t('title')}
            {cluster && (
              <span className='font-normal text-muted-foreground'>
                {' '}
                {cluster.name}
              </span>
            )}
          </h1>
          {list.length > 1 && (
            <select
              value={cluster?.id}
              aria-label={t('cluster')}
              className={cn(selectClass, 'w-auto')}
              onChange={(e) =>
                navigate({
                  search: (s) => ({ ...s, cluster: Number(e.target.value) }),
                })
              }
            >
              {list.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          )}
        </div>
        {clusters.isPending ? (
          <Skeleton className='mt-6 h-64 w-full' />
        ) : clusters.isError ? (
          <p role='alert' className='mt-6 text-sm text-destructive'>
            {podErrorText(clusters.error)}
          </p>
        ) : !cluster ? (
          <div className='mt-6 rounded-lg border border-dashed p-10 text-center'>
            <p className='font-medium'>{t('none.title')}</p>
            <p className='mx-auto mt-1 max-w-md text-sm text-muted-foreground'>
              {t('none.body')}
            </p>
          </div>
        ) : (
          <Tabs
            value={tab}
            onValueChange={(v) =>
              navigate({ search: (s) => ({ ...s, tab: v as FlowTab }) })
            }
            className='mt-4'
          >
            <TabsList>
              {FLOW_TABS.map((key) => (
                <TabsTrigger key={key} value={key}>
                  {t(`tabs.${key}`)}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value='now' className='mt-6'>
              <NowTab key={cluster.id} clusterId={cluster.id} />
            </TabsContent>
            <TabsContent value='review' className='mt-6'>
              <ReviewTab key={cluster.id} clusterId={cluster.id} />
            </TabsContent>
            <TabsContent value='settings' className='mt-6'>
              <ClusterSettingsTab key={cluster.id} cluster={cluster} />
            </TabsContent>
          </Tabs>
        )}
      </Main>
    </>
  )
}
