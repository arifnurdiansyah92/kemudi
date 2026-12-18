import { useState } from 'react'
import { Loader2, Plus, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { podErrorText, useSaveCluster } from '@/lib/pod/queries'
import type { Cluster, Person } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { Field, TextField } from '@/features/pod/form'
import { selectClass } from '@/features/pod/form-utils'

const ROLES = ['delivery_manager', 'tech_anchor', 'apprentice'] as const
const LIMITS = [
  ['limit_shaping', 'Shaping'],
  ['limit_build', 'Building + review'],
] as const

export function PersonSelect({
  label,
  hint,
  value,
  people,
  onChange,
  disabled,
}: {
  label: string
  hint?: string
  value: number | null
  people: Person[]
  onChange: (id: number | null) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('flow')
  return (
    <Field label={label} hint={hint}>
      {(id) => (
        <select
          id={id}
          value={value ?? ''}
          disabled={disabled}
          className={selectClass}
          onChange={(e) => onChange(Number(e.target.value) || null)}
        >
          <option value=''>{t('people.nobody')}</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
    </Field>
  )
}

type PodDraft = {
  id?: number
  name: string
  pd_business: number | null
  pd_technical: number | null
  limit_shaping: number
  limit_build: number
}

const NEW_POD = (n: number): PodDraft => ({
  name: `Pod ${String.fromCharCode(65 + n)}`,
  pd_business: null,
  pd_technical: null,
  limit_shaping: 1,
  limit_build: 1,
})

/** A cluster's people and pods. The roles decide who may record which gate,
 * so they follow the pod and not Taiga's admin flag. */
export function ClusterEditor({
  cluster,
  people,
  onSaved,
  onCancel,
}: {
  cluster?: Cluster
  people: Person[]
  onSaved?: (cluster: Cluster) => void
  onCancel?: () => void
}) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const save = useSaveCluster()
  const [name, setName] = useState(cluster?.name ?? 'Cluster 1')
  const [roles, setRoles] = useState({
    delivery_manager: cluster?.delivery_manager?.id ?? null,
    tech_anchor: cluster?.tech_anchor?.id ?? null,
    apprentice: cluster?.apprentice?.id ?? null,
  })
  const [enforce, setEnforce] = useState(cluster?.enforce ?? true)
  const [pods, setPods] = useState<PodDraft[]>(
    cluster
      ? cluster.pods.map((p) => ({
          id: p.id,
          name: p.name,
          pd_business: p.pd_business?.id ?? null,
          pd_technical: p.pd_technical?.id ?? null,
          limit_shaping: p.limit_shaping,
          limit_build: p.limit_build,
        }))
      : [NEW_POD(0), NEW_POD(1), NEW_POD(2)]
  )
  const set = (i: number, patch: Partial<PodDraft>) =>
    setPods(pods.map((p, n) => (n === i ? { ...p, ...patch } : p)))
  // Somebody who left the projects still shows by name.
  const known = new Map(people.map((p) => [p.id, p]))
  for (const p of [
    cluster?.delivery_manager,
    cluster?.tech_anchor,
    cluster?.apprentice,
    ...(cluster?.pods.flatMap((x) => [x.pd_business, x.pd_technical]) ?? []),
  ])
    if (p && !known.has(p.id)) known.set(p.id, p)
  const options = [...known.values()]

  return (
    <form
      className='grid gap-5'
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(
          { ...(cluster && { id: cluster.id }), name, ...roles, enforce, pods },
          {
            onSuccess: (data) => {
              toast.success(t('common:status.saved'))
              onSaved?.(data)
            },
          }
        )
      }}
    >
      <div className='grid gap-4 sm:grid-cols-2'>
        <TextField label={t('people.name')} value={name} onChange={setName} />
        {ROLES.map((role) => (
          <PersonSelect
            key={role}
            label={t(`pod:role.${role}`)}
            hint={t(`people.hint.${role}`)}
            value={roles[role]}
            people={options}
            onChange={(id) => setRoles({ ...roles, [role]: id })}
          />
        ))}
      </div>
      <fieldset className='grid gap-3'>
        <legend className='mb-2 text-sm font-medium'>{t('people.pods')}</legend>
        {pods.map((p, i) => (
          <div
            key={p.id ?? `new-${i}`}
            className='grid items-end gap-3 rounded-md border p-3 sm:grid-cols-[8rem_1fr_1fr_auto]'
          >
            <TextField
              label={t('people.podName')}
              value={p.name}
              maxLength={100}
              onChange={(v) => set(i, { name: v })}
            />
            <PersonSelect
              label={t('pod:role.pd_business')}
              value={p.pd_business}
              people={options}
              onChange={(id) => set(i, { pd_business: id })}
            />
            <PersonSelect
              label={t('pod:role.pd_technical')}
              value={p.pd_technical}
              people={options}
              onChange={(id) => set(i, { pd_technical: id })}
            />
            <Button
              type='button'
              variant='ghost'
              size='icon'
              aria-label={`${t('common:actions.remove')}: ${p.name}`}
              disabled={pods.length === 1}
              onClick={() => setPods(pods.filter((_, n) => n !== i))}
            >
              <X />
            </Button>
            <details className='text-sm sm:col-span-4'>
              <summary className='cursor-pointer text-xs text-muted-foreground'>
                {t('people.limits', {
                  shaping: p.limit_shaping,
                  build: p.limit_build,
                })}
              </summary>
              <div className='mt-2 flex flex-wrap gap-4'>
                {LIMITS.map(([k, name]) => (
                  <label key={k} className='grid gap-1 text-xs'>
                    {name}
                    <Input
                      type='number'
                      min={1}
                      max={9}
                      value={p[k]}
                      className='h-8 w-20'
                      onChange={(e) =>
                        set(i, { [k]: Number(e.target.value) || 1 })
                      }
                    />
                  </label>
                ))}
              </div>
            </details>
          </div>
        ))}
        <Button
          type='button'
          variant='outline'
          size='sm'
          className='w-fit'
          onClick={() => setPods([...pods, NEW_POD(pods.length)])}
        >
          <Plus /> {t('people.addPod')}
        </Button>
      </fieldset>
      <label className='flex items-start gap-3 text-sm'>
        <Switch checked={enforce} onCheckedChange={setEnforce} />
        <span>
          {t('people.enforce')}
          <span className='block text-xs text-muted-foreground'>
            {t('people.enforceHint')}
          </span>
        </span>
      </label>
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      <div className='flex gap-2'>
        <Button type='submit' disabled={save.isPending || !name.trim()}>
          {save.isPending && <Loader2 className='animate-spin' />}
          {cluster ? t('common:actions.save') : t('people.create')}
        </Button>
        {onCancel && (
          <Button type='button' variant='ghost' onClick={onCancel}>
            {t('common:actions.cancel')}
          </Button>
        )}
      </div>
    </form>
  )
}
