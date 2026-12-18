import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useFormat } from '@/i18n/format'
import { Loader2, Plus, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  failed,
  podErrorText,
  useClusters,
  useContractSide,
  usePodConfig,
  useSaveContractSide,
  useSavePodProject,
  useSetup,
  useTurnOff,
  type SetupInput,
} from '@/lib/pod/queries'
import {
  STAGE_NAME,
  STAGES,
  type ContractSide,
  type Person,
  type PodConfig,
  type SetupPlan,
  type Signatory,
  type Stage,
} from '@/lib/pod/types'
import type { Project } from '@/lib/taiga/types'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { ClusterEditor, PersonSelect } from '@/features/flow/cluster-editor'
import { AmountField, Choice, Field, TextField } from '@/features/pod/form'
import { selectClass } from '@/features/pod/form-utils'
import { Dot } from '@/features/pod/signals'
import { useProject } from '@/features/project/use-project'
import { StatusDot } from '@/features/story/parts'
import { SettingsSection } from './layout'

/** Project settings → Pod workflow: turn it on with a preview, then its
 * health, the contract side and the way back. */
export function PodWorkflowSettings() {
  const project = useProject()
  const config = usePodConfig(project.id)
  const [again, setAgain] = useState(false)
  if (!config.data)
    return config.isError ? (
      <p role='alert' className='text-sm text-destructive'>
        {podErrorText(config.error)}
      </p>
    ) : (
      <Skeleton className='h-64 w-full' />
    )
  const on = config.data.enabled ? config.data : null
  return (
    <div className='grid gap-6'>
      {!on || again ? (
        <Setup
          project={project}
          config={on}
          onDone={() => setAgain(false)}
          onCancel={on ? () => setAgain(false) : undefined}
        />
      ) : (
        <>
          <Health
            project={project}
            config={on}
            onAgain={() => setAgain(true)}
          />
          <ProjectPart project={project} config={on} />
          <Contract projectId={project.id} internal={on.kind === 'internal'} />
          <TurnOff project={project} />
        </>
      )}
    </div>
  )
}

const people = (project: Project): Person[] =>
  project.members
    .filter((m) => m.is_active)
    .map((m) => ({ id: m.id, username: m.username, name: m.full_name_display }))

/* ---------- setup ---------- */

function Setup({
  project,
  config,
  onDone,
  onCancel,
}: {
  project: Project
  config: PodConfig | null
  onDone: () => void
  onCancel?: () => void
}) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const clusters = useClusters()
  const list = (clusters.data ?? []).filter((c) => c.may_edit)
  const setup = useSetup(project)
  const [picked, setPicked] = useState<number | 'new' | null>(
    config?.cluster.id ?? null
  )
  const choice = picked ?? (list.length ? list[0].id : 'new')
  const cluster = list.find((c) => c.id === choice)
  const [off, setOff] = useState<Set<number>>(new Set())
  const [kind, setKind] = useState<'client' | 'internal'>(
    config?.kind ?? 'client'
  )
  const [client, setClient] = useState(config?.settings.client_name ?? '')
  const [sla, setSla] = useState(String(config?.settings.sla_days ?? 3))
  const [am, setAm] = useState<number | null>(
    config?.account_manager?.id ?? null
  )
  const [lang, setLang] = useState<'id' | 'en'>(config?.settings.lang ?? 'id')
  const [mapping, setMapping] = useState<Record<string, Stage | ''>>({})
  const [openPod, setOpenPod] = useState<number | null>(null)
  const [plan, setPlan] = useState<SetupPlan | null>(null)

  const pods = (cluster?.pods ?? []).filter((p) => !off.has(p.id))
  const input: SetupInput | null = cluster
    ? {
        cluster: cluster.id,
        pods: pods.map((p) => p.id),
        kind,
        account_manager: am,
        settings: {
          client_name: kind === 'client' ? client : '',
          sla_days: Number(sla) || 3,
          lang,
        },
        mapping,
        open_cards_pod: openPod,
        apply: false,
      }
    : null
  const change = <T,>(set: (v: T) => void) => {
    return (v: T) => {
      set(v)
      setPlan(null)
    }
  }

  if (clusters.isPending) return <Skeleton className='h-64 w-full' />
  return (
    <>
      <SettingsSection title={t('setup.title')} description={t('setup.intro')}>
        <div className='grid gap-5'>
          {list.length > 0 && (
            <Choice<string>
              label={t('setup.cluster')}
              value={String(choice)}
              onChange={change((v: string) =>
                setPicked(v === 'new' ? 'new' : Number(v))
              )}
              options={[
                ...list.map((c) => ({ value: String(c.id), label: c.name })),
                { value: 'new', label: t('setup.newCluster') },
              ]}
            />
          )}
          {choice === 'new' && (
            <ClusterEditor
              people={people(project)}
              onSaved={(c) => setPicked(c.id)}
            />
          )}
          {cluster && cluster.pods.length > 1 && (
            <fieldset className='grid gap-2 text-sm'>
              <legend className='mb-1 font-medium'>{t('setup.pods')}</legend>
              {cluster.pods.map((p) => (
                <label key={p.id} className='flex items-center gap-2'>
                  <Checkbox
                    checked={!off.has(p.id)}
                    onCheckedChange={(v) => {
                      const next = new Set(off)
                      if (v === true) next.delete(p.id)
                      else next.add(p.id)
                      change(setOff)(next)
                    }}
                  />
                  {p.name}
                  <span className='text-xs text-muted-foreground'>
                    {[p.pd_business?.name, p.pd_technical?.name]
                      .filter(Boolean)
                      .join(' + ')}
                  </span>
                </label>
              ))}
            </fieldset>
          )}
        </div>
      </SettingsSection>

      {cluster && (
        <SettingsSection title={t('setup.project')}>
          <div className='grid gap-5'>
            <Choice
              label={t('setup.kind')}
              value={kind}
              onChange={change(setKind)}
              options={(['client', 'internal'] as const).map((k) => ({
                value: k,
                label: t(`setup.kinds.${k}`),
                hint: t(`setup.kindHint.${k}`),
              }))}
            />
            <div className='grid gap-4 sm:grid-cols-2'>
              {kind === 'client' && (
                <TextField
                  label={t('setup.client')}
                  value={client}
                  onChange={change(setClient)}
                />
              )}
              <TextField
                label={t('setup.sla')}
                hint={t('setup.slaHint')}
                type='number'
                value={sla}
                onChange={change(setSla)}
              />
              {kind === 'client' && (
                <PersonSelect
                  label={t('pod:role.account_manager')}
                  hint={t('setup.amHint')}
                  value={am}
                  people={people(project)}
                  onChange={change(setAm)}
                />
              )}
              <LangSelect value={lang} onChange={change(setLang)} />
            </div>
          </div>
        </SettingsSection>
      )}

      {cluster && (
        <SettingsSection
          title={t('setup.columns')}
          description={t('setup.columnsHint')}
        >
          <ul className='divide-y rounded-md border text-sm'>
            {project.us_statuses.map((s) => (
              <li
                key={s.id}
                className='flex flex-wrap items-center gap-3 px-3 py-2'
              >
                <StatusDot color={s.color} />
                <span className='min-w-32 flex-1'>{s.name}</span>
                <select
                  value={mapping[s.id] ?? 'auto'}
                  aria-label={t('setup.becomes', { name: s.name })}
                  className={cn(selectClass, 'h-8 w-auto')}
                  onChange={(e) => {
                    const v = e.target.value
                    const next = { ...mapping }
                    if (v === 'auto') delete next[s.id]
                    else next[s.id] = v as Stage
                    change(setMapping)(next)
                  }}
                >
                  <option value='auto'>{t('setup.auto')}</option>
                  {STAGES.map((stage) => (
                    <option key={stage} value={stage}>
                      {STAGE_NAME[stage]}
                    </option>
                  ))}
                </select>
              </li>
            ))}
          </ul>
          {pods.length > 0 && (
            <div className='mt-4 max-w-sm'>
              <Field
                label={t('setup.openCards')}
                hint={t('setup.openCardsHint')}
              >
                {(id) => (
                  <select
                    id={id}
                    value={openPod ?? ''}
                    className={selectClass}
                    onChange={(e) =>
                      change(setOpenPod)(Number(e.target.value) || null)
                    }
                  >
                    <option value=''>{t('setup.leaveCards')}</option>
                    {pods.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
            </div>
          )}
        </SettingsSection>
      )}

      {input && (
        <SettingsSection
          title={t('setup.preview')}
          description={t('setup.previewHint')}
        >
          {setup.isError && (
            <p role='alert' className='mb-3 text-sm text-destructive'>
              {podErrorText(setup.error)}
            </p>
          )}
          {plan && <Plan plan={plan} />}
          <div className='mt-4 flex flex-wrap gap-2'>
            <Button
              variant={plan ? 'outline' : 'default'}
              disabled={setup.isPending || !pods.length}
              onClick={() => setup.mutate(input, { onSuccess: setPlan })}
            >
              {setup.isPending && <Loader2 className='animate-spin' />}
              {t('setup.show')}
            </Button>
            {plan && (
              <Button
                disabled={setup.isPending || plan.problems.length > 0}
                onClick={() =>
                  setup.mutate(
                    { ...input, apply: true },
                    {
                      onSuccess: (done) => {
                        if (!done.applied) return setPlan(done)
                        toast.success(t('setup.done'))
                        onDone()
                      },
                    }
                  )
                }
              >
                {config ? t('setup.applyAgain') : t('setup.apply')}
              </Button>
            )}
            {onCancel && (
              <Button variant='ghost' onClick={onCancel}>
                {t('common:actions.cancel')}
              </Button>
            )}
          </div>
        </SettingsSection>
      )}
    </>
  )
}

function LangSelect({
  value,
  onChange,
}: {
  value: 'id' | 'en'
  onChange: (v: 'id' | 'en') => void
}) {
  const { t } = useTranslation(['flow', 'common'])
  return (
    <Field label={t('setup.lang')} hint={t('setup.langHint')}>
      {(id) => (
        <select
          id={id}
          value={value}
          className={selectClass}
          onChange={(e) => onChange(e.target.value as 'id' | 'en')}
        >
          <option value='id'>{t('common:language.id')}</option>
          <option value='en'>{t('common:language.en')}</option>
        </select>
      )}
    </Field>
  )
}

/** What setup will do, from a trial run that was rolled back. */
function Plan({ plan }: { plan: SetupPlan }) {
  const { t } = useTranslation('flow')
  const renamed = plan.columns.filter((c) => c.action === 'rename')
  const merged = plan.columns.filter((c) => c.action === 'merge')
  const added = plan.columns.filter((c) => c.action === 'create')
  const lanes = plan.lanes.filter((l) => l.action === 'create')
  const fields = plan.fields.filter((f) => f.action !== 'keep')
  const hidden = plan.modules.filter((m) => !m.to)
  const rows: [string, React.ReactNode][] = []
  if (renamed.length)
    rows.push([
      t('plan.renames'),
      renamed
        .map((c) =>
          t('plan.rename', { was: c.was, name: c.name, count: c.cards })
        )
        .join('; '),
    ])
  if (merged.length)
    rows.push([
      t('plan.merges'),
      merged
        .map((c) =>
          t('plan.merge', { was: c.was, name: c.name, count: c.cards })
        )
        .join('; '),
    ])
  if (added.length)
    rows.push([t('plan.addsColumns'), added.map((c) => c.name).join(', ')])
  if (lanes.length)
    rows.push([t('plan.addsLanes'), lanes.map((l) => l.name).join(', ')])
  if (fields.length)
    rows.push([
      t('plan.addsFields', { count: fields.length }),
      fields.map((f) => f.name).join(', '),
    ])
  if (hidden.length) rows.push([t('plan.hides'), t('plan.hidesBacklog')])
  if (plan.reopened || plan.closed)
    rows.push([
      t('plan.finish'),
      [
        plan.reopened && t('plan.reopens', { count: plan.reopened }),
        plan.closed && t('plan.closes', { count: plan.closed }),
      ]
        .filter(Boolean)
        .join('; '),
    ])
  if (plan.cards_to_pod)
    rows.push([
      t('plan.moves'),
      t('plan.movesCards', { count: plan.cards_to_pod }),
    ])
  return (
    <div className='grid gap-4 text-sm'>
      {plan.problems.map((p) => (
        <p
          key={`${p.code}-${p.status ?? p.name ?? ''}`}
          role='alert'
          className='flex items-baseline gap-2'
        >
          <Dot level='red' className='relative top-px' />
          {t(`plan.problem.${p.code}`, {
            name: p.name,
            count: p.cards,
            refs: (p.refs ?? []).map((r) => `#${r}`).join(', '),
          })}
        </p>
      ))}
      {rows.length ? (
        <dl className='grid gap-2 sm:grid-cols-[10rem_1fr]'>
          {rows.map(([k, v]) => (
            <div key={k} className='contents'>
              <dt className='text-muted-foreground'>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p>{t('plan.nothing')}</p>
      )}
      <p className='text-xs text-muted-foreground'>{t('plan.keeps')}</p>
    </div>
  )
}

/* ---------- once it is on ---------- */

function Health({
  project,
  config,
  onAgain,
}: {
  project: Project
  config: PodConfig
  onAgain: () => void
}) {
  const { t } = useTranslation('flow')
  const format = useFormat()
  const h = config.health
  const problems = [
    ...h.missing_columns.map((name) => t('health.missingColumn', { name })),
    ...h.renamed_columns.map((c) => t('health.renamed', c)),
    ...(h.missing_lanes.length ? [t('health.missingLanes')] : []),
    ...(config.cluster.delivery_manager ? [] : [t('health.noDm')]),
    ...(config.cluster.tech_anchor ? [] : [t('health.noAnchor')]),
  ]
  const git = [
    [t('health.commits'), h.last_commit_at],
    [t('health.pulls'), h.last_pull_at],
  ] as const
  return (
    <SettingsSection
      title={t('health.title')}
      description={t('health.on', { cluster: config.cluster.name })}
    >
      <div className='grid gap-4 text-sm'>
        {problems.length > 0 ? (
          <ul className='grid gap-1.5'>
            {problems.map((p) => (
              <li key={p} className='flex items-baseline gap-2'>
                <Dot level='amber' className='relative top-px' />
                {p}
              </li>
            ))}
          </ul>
        ) : (
          <p className='flex items-baseline gap-2'>
            <Dot level='ok' className='relative top-px' />
            {t('health.fine')}
          </p>
        )}
        <dl className='grid gap-x-4 gap-y-1 sm:grid-cols-[14rem_1fr]'>
          {git.map(([label, at]) => (
            <div key={label} className='contents'>
              <dt className='text-muted-foreground'>{label}</dt>
              <dd>{at ? format.timeAgo(at) : t('health.never')}</dd>
            </div>
          ))}
        </dl>
        {!h.last_commit_at && (
          <p className='text-muted-foreground'>
            {t('health.connectGit')}{' '}
            <Link
              to='/p/$slug/settings/integrations'
              params={{ slug: project.slug }}
              className='font-medium text-foreground underline-offset-4 hover:underline'
            >
              {t('health.integrations')}
            </Link>
          </p>
        )}
        <div className='flex flex-wrap gap-2'>
          <Button size='sm' variant='outline' asChild>
            <Link
              to='/flow'
              search={{ cluster: config.cluster.id, tab: 'settings' }}
            >
              {t('health.people')}
            </Link>
          </Button>
          <Button size='sm' variant='outline' onClick={onAgain}>
            {t('health.again')}
          </Button>
        </div>
      </div>
    </SettingsSection>
  )
}

function ProjectPart({
  project,
  config,
}: {
  project: Project
  config: PodConfig
}) {
  const { t } = useTranslation(['flow', 'pod', 'common'])
  const save = useSavePodProject(project)
  const [kind, setKind] = useState(config.kind)
  const [client, setClient] = useState(config.settings.client_name ?? '')
  const [sla, setSla] = useState(String(config.settings.sla_days ?? 3))
  const [lang, setLang] = useState(config.settings.lang ?? 'id')
  const [am, setAm] = useState(config.account_manager?.id ?? null)
  return (
    <SettingsSection title={t('setup.project')}>
      <form
        className='grid gap-5'
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(
            {
              kind,
              account_manager: am,
              settings: {
                client_name: client,
                sla_days: Number(sla) || 3,
                lang,
              },
            },
            {
              onSuccess: () => toast.success(t('common:status.saved')),
              onError: failed,
            }
          )
        }}
      >
        <Choice
          label={t('setup.kind')}
          value={kind}
          onChange={setKind}
          options={(['client', 'internal'] as const).map((k) => ({
            value: k,
            label: t(`setup.kinds.${k}`),
            hint: t(`setup.kindHint.${k}`),
          }))}
        />
        <div className='grid gap-4 sm:grid-cols-2'>
          {kind === 'client' && (
            <TextField
              label={t('setup.client')}
              value={client}
              onChange={setClient}
            />
          )}
          <TextField
            label={t('setup.sla')}
            hint={t('setup.slaHint')}
            type='number'
            whole
            value={sla}
            onChange={setSla}
          />
          {kind === 'client' && (
            <PersonSelect
              label={t('pod:role.account_manager')}
              hint={t('setup.amHint')}
              value={am}
              people={people(project)}
              onChange={setAm}
            />
          )}
          <LangSelect value={lang} onChange={setLang} />
        </div>
        <Button type='submit' className='w-fit' disabled={save.isPending}>
          {t('common:actions.save')}
        </Button>
      </form>
    </SettingsSection>
  )
}

/* ---------- the contract side ---------- */

function Contract({
  projectId,
  internal,
}: {
  projectId: number
  internal: boolean
}) {
  const { t } = useTranslation('flow')
  const side = useContractSide(projectId)
  if (!side.data)
    return side.isError ? (
      <SettingsSection title={t('contract.title')}>
        <p role='alert' className='text-sm text-muted-foreground'>
          {podErrorText(side.error)}
        </p>
      </SettingsSection>
    ) : (
      <Skeleton className='h-40 w-full' />
    )
  if (internal) return null
  return (
    <ContractForm
      key={JSON.stringify(side.data)}
      projectId={projectId}
      side={side.data}
    />
  )
}

const SIGNER_FIELDS = ['name', 'position', 'email'] as const
const MAY = ['g1', 'uat', 'cr', 'bast'] as const

function ContractForm({
  projectId,
  side,
}: {
  projectId: number
  side: ContractSide
}) {
  const { t } = useTranslation(['flow', 'common'])
  const save = useSaveContractSide(projectId)
  const [signers, setSigners] = useState<Signatory[]>(
    side.signatories.length
      ? side.signatories
      : [{ name: '', position: '', email: '', may: ['g1', 'uat'] }]
  )
  const [terms, setTerms] = useState(side.terms)
  const [ai, setAi] = useState(side.ai_permission)
  const set = (i: number, patch: Partial<Signatory>) =>
    setSigners(signers.map((s, n) => (n === i ? { ...s, ...patch } : s)))
  return (
    <SettingsSection
      title={t('contract.title')}
      description={t('contract.intro')}
    >
      <form
        className='grid gap-7'
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(
            {
              signatories: signers.filter((s) => s.name.trim()),
              terms: {
                ...terms,
                value_idr: terms.value_idr ? Number(terms.value_idr) : null,
              },
              ai_permission: {
                allowed: ai.allowed,
                signer: ai.signer ?? '',
                date: ai.date ?? '',
                evidence: ai.evidence ?? '',
              },
            },
            { onSuccess: () => toast.success(t('common:status.saved')) }
          )
        }}
      >
        <fieldset className='grid gap-3'>
          <legend className='mb-1 text-sm font-medium'>
            {t('contract.signers')}
          </legend>
          <p className='text-xs text-muted-foreground'>
            {t('contract.signersHint')}
          </p>
          {signers.map((s, i) => (
            <div key={i} className='grid gap-2 rounded-md border p-3'>
              <div className='grid gap-2 sm:grid-cols-[1fr_1fr_1fr_auto]'>
                {SIGNER_FIELDS.map((k) => (
                  <Input
                    key={k}
                    value={s[k]}
                    type={k === 'email' ? 'email' : 'text'}
                    placeholder={t(`contract.${k}`)}
                    aria-label={`${t(`contract.${k}`)} ${i + 1}`}
                    onChange={(e) => set(i, { [k]: e.target.value })}
                  />
                ))}
                <Button
                  type='button'
                  variant='ghost'
                  size='icon'
                  aria-label={`${t('common:actions.remove')} ${s.name || i + 1}`}
                  onClick={() => setSigners(signers.filter((_, n) => n !== i))}
                >
                  <X />
                </Button>
              </div>
              <div className='flex flex-wrap gap-x-4 gap-y-1 text-sm'>
                {MAY.map((m) => (
                  <label key={m} className='flex items-center gap-2'>
                    <Checkbox
                      checked={s.may.includes(m)}
                      onCheckedChange={(v) =>
                        set(i, {
                          may:
                            v === true
                              ? [...s.may, m]
                              : s.may.filter((x) => x !== m),
                        })
                      }
                    />
                    {t(`contract.may.${m}`)}
                  </label>
                ))}
              </div>
            </div>
          ))}
          <Button
            type='button'
            size='sm'
            variant='outline'
            className='w-fit'
            onClick={() =>
              setSigners([
                ...signers,
                { name: '', position: '', email: '', may: ['g1', 'uat'] },
              ])
            }
          >
            <Plus /> {t('contract.addSigner')}
          </Button>
        </fieldset>

        <div className='grid gap-5'>
          <Choice<'lumpsum' | 'man_month' | 'mixed'>
            label={t('contract.type')}
            value={terms.type ?? ''}
            onChange={(type) => setTerms({ ...terms, type })}
            options={(['lumpsum', 'man_month', 'mixed'] as const).map((v) => ({
              value: v,
              label: t(`contract.types.${v}`),
            }))}
          />
          <Choice<'government' | 'bumn' | 'private'>
            label={t('contract.buyer')}
            value={terms.buyer ?? ''}
            onChange={(buyer) => setTerms({ ...terms, buyer })}
            options={(['government', 'bumn', 'private'] as const).map((v) => ({
              value: v,
              label: t(`contract.buyers.${v}`),
              hint: t(`contract.buyerHint.${v}`),
            }))}
          />
          <div className='grid gap-4 sm:grid-cols-2'>
            <AmountField
              label={t('contract.value')}
              hint={t('contract.valueHint')}
              value={terms.value_idr ? String(terms.value_idr) : ''}
              onChange={(v) =>
                setTerms({ ...terms, value_idr: v ? Number(v) : null })
              }
            />
            <TextField
              label={t('contract.ourName')}
              value={terms.our_name ?? ''}
              onChange={(our_name) => setTerms({ ...terms, our_name })}
            />
          </div>
        </div>

        <fieldset className='grid gap-3'>
          <legend className='mb-1 text-sm font-medium'>
            {t('contract.ai')}
          </legend>
          <p className='text-xs text-muted-foreground'>
            {t('contract.aiHint')}
          </p>
          <label className='flex items-center gap-2 text-sm'>
            <Checkbox
              checked={ai.allowed}
              onCheckedChange={(v) => setAi({ ...ai, allowed: v === true })}
            />
            {t('contract.aiAllowed')}
          </label>
          {ai.allowed && (
            <div className='grid gap-4 sm:grid-cols-3'>
              <TextField
                label={t('contract.aiSigner')}
                value={ai.signer ?? ''}
                onChange={(signer) => setAi({ ...ai, signer })}
              />
              <TextField
                label={t('contract.aiDate')}
                type='date'
                value={ai.date ?? ''}
                onChange={(date) => setAi({ ...ai, date })}
              />
              <TextField
                label={t('contract.aiEvidence')}
                value={ai.evidence ?? ''}
                onChange={(evidence) => setAi({ ...ai, evidence })}
              />
            </div>
          )}
        </fieldset>
        {save.isError && (
          <p role='alert' className='text-sm text-destructive'>
            {podErrorText(save.error)}
          </p>
        )}
        <Button
          type='submit'
          className='w-fit'
          disabled={save.isPending || !side.may_edit}
        >
          {t('common:actions.save')}
        </Button>
      </form>
    </SettingsSection>
  )
}

function TurnOff({ project }: { project: Project }) {
  const { t } = useTranslation('flow')
  const off = useTurnOff(project)
  const [asking, setAsking] = useState<'off' | 'undo' | null>(null)
  return (
    <SettingsSection danger title={t('off.title')} description={t('off.intro')}>
      <div className='flex flex-wrap gap-2'>
        <Button variant='outline' onClick={() => setAsking('off')}>
          {t('off.off')}
        </Button>
        <Button variant='outline' onClick={() => setAsking('undo')}>
          {t('off.undo')}
        </Button>
      </div>
      <ConfirmDialog
        open={!!asking}
        onOpenChange={(o) => !o && setAsking(null)}
        title={asking === 'undo' ? t('off.undo') : t('off.off')}
        desc={asking === 'undo' ? t('off.undoBody') : t('off.offBody')}
        confirmText={asking === 'undo' ? t('off.undo') : t('off.off')}
        destructive
        isLoading={off.isPending}
        handleConfirm={() =>
          off.mutate(
            { undo: asking === 'undo' },
            {
              onSuccess: (kept) => {
                setAsking(null)
                toast.success(
                  kept.length
                    ? t('off.kept', {
                        items: kept.map((k) => k.name).join(', '),
                      })
                    : t('off.done')
                )
              },
              onError: failed,
            }
          )
        }
      />
    </SettingsSection>
  )
}
