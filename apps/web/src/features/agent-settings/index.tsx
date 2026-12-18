import { useFormat } from '@/i18n/format'
import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  agentError,
  settingsBody,
  useAgentJobs,
  useAgentSettings,
  useForgetHostKey,
  useMachineCheck,
  useMachineKey,
  useRepos,
  useRoles,
  useSaveAgentSettings,
  type AgentSettings,
  type AgentSettingsIn,
} from '@/lib/kemudi-ai/agent'
import { usePodConfig } from '@/lib/pod/queries'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { SettingsSection } from '@/features/project-settings/layout'
import { useProject } from '@/features/project/use-project'
import { BotAccessNotice, LastError } from './bot-access'
import { EnvVarsCard } from './env-vars'
import { Jobs } from './jobs'
import { ProjectLlmSection } from './llm-connection'
import { Machine } from './machine'
import { DeployCommand, MergePolicy, QaModeControl } from './merge-policy'
import { AgentNotes } from './notes'
import { Repos } from './repos'
import { Roles } from './roles'
import { RunbookCard } from './runbook'
import { UsageBudgetCard } from './usage-budget'

/** Project settings → Agent: how Awak works on this project. */
export function AgentSettingsPage() {
  const { t } = useTranslation('agent')
  const project = useProject()
  const slug = project.slug
  const canEdit = project.i_am_admin
  const settings = useAgentSettings(slug)
  const repos = useRepos(slug)
  const roles = useRoles(slug)
  const jobs = useAgentJobs(slug)
  const pod = usePodConfig(project.id)

  if (settings.isPending)
    return (
      <div className='grid gap-6'>
        <Skeleton className='h-28 w-full' />
        <Skeleton className='h-64 w-full' />
      </div>
    )
  if (settings.isError)
    return (
      <p role='alert' className='text-sm text-destructive'>
        {t('unavailable')}
      </p>
    )

  // One branch is named; with several repos each merges into its own.
  const branches = [...new Set((repos.data ?? []).map((r) => r.default_branch))]
  const branch = branches.length === 1 ? branches[0] : t('merge.anyBranch')

  return (
    <div className='grid gap-6'>
      <SettingsBlocks
        slug={slug}
        settings={settings.data}
        canEdit={canEdit}
        branch={branch}
        onPod={!!pod.data?.enabled}
      />
      <SettingsSection
        title={t('repos.title')}
        description={t('repos.description')}
      >
        {repos.isPending ? (
          <Skeleton className='h-24 w-full' />
        ) : (
          <Repos slug={slug} repos={repos.data ?? []} canEdit={canEdit} />
        )}
      </SettingsSection>
      <SettingsSection
        title={t('runbook.title')}
        description={t('runbook.description')}
      >
        <RunbookCard
          slug={slug}
          canEdit={canEdit}
          qaMode={settings.data.qa_mode}
        />
      </SettingsSection>
      <SettingsSection
        title={t('env.title')}
        description={t('env.description')}
      >
        <EnvVarsCard slug={slug} canEdit={canEdit} />
      </SettingsSection>
      <SettingsSection
        title={t('roles.title')}
        description={t('roles.description')}
      >
        {roles.isPending ? (
          <Skeleton className='h-24 w-full' />
        ) : (
          <Roles
            slug={slug}
            roles={roles.data?.roles ?? []}
            repos={repos.data ?? []}
            canEdit={canEdit}
          />
        )}
      </SettingsSection>
      <SettingsSection
        title={t('notes.title')}
        description={t('notes.description')}
      >
        <AgentNotes slug={slug} canEdit={canEdit} />
      </SettingsSection>
      <SettingsSection
        title={t('jobs.title')}
        description={t('jobs.description')}
      >
        {jobs.isPending ? (
          <Skeleton className='h-24 w-full' />
        ) : (
          <Jobs slug={slug} jobs={jobs.data ?? []} />
        )}
      </SettingsSection>
    </div>
  )
}

const POD_RULES = ['needs', 'limits', 'merge'] as const

/** Status, merge policy, model connection and machine. */
function SettingsBlocks({
  slug,
  settings,
  canEdit,
  branch,
  onPod,
}: {
  slug: string
  settings: AgentSettings
  canEdit: boolean
  branch: string
  /** On the pod workflow: other columns, and a person merges. */
  onPod: boolean
}) {
  const { t } = useTranslation('agent')
  const f = useFormat()
  const save = useSaveAgentSettings(slug)
  const machineKey = useMachineKey(slug)
  const check = useMachineCheck(slug)
  const forget = useForgetHostKey(slug)

  const put = (patch: Partial<AgentSettingsIn>, message: string) =>
    save.mutate(
      { ...settingsBody(settings), ...patch },
      { onSuccess: () => toast.success(message) }
    )

  return (
    <>
      <SettingsSection
        title={t('status.title')}
        description={t(onPod ? 'pod.description' : 'status.description')}
      >
        <div className='grid gap-4'>
          {onPod && (
            <ul className='grid list-disc gap-1 ps-5 text-sm text-muted-foreground'>
              {POD_RULES.map((k) => (
                <li key={k}>{t(`pod.${k}`)}</li>
              ))}
            </ul>
          )}
          <div className='flex flex-wrap items-center justify-between gap-x-6 gap-y-2'>
            <div className='flex items-center gap-3'>
              <Switch
                id='agent-enabled'
                checked={settings.enabled}
                disabled={!canEdit || save.isPending}
                onCheckedChange={(enabled) =>
                  put(
                    { enabled },
                    enabled ? t('status.turnedOn') : t('status.turnedOff')
                  )
                }
              />
              <Label htmlFor='agent-enabled' className='font-medium'>
                {t('status.label')}
              </Label>
              <span className='text-sm text-muted-foreground'>
                {settings.enabled ? t('status.on') : t('status.off')}
              </span>
              {save.isPending && (
                <Loader2 className='size-3.5 animate-spin text-muted-foreground' />
              )}
            </div>
            {settings.updated_by && settings.updated_at && (
              <p className='text-xs text-muted-foreground'>
                {t('lastChange', {
                  who: settings.updated_by,
                  when: f.date(settings.updated_at, 'dateTime'),
                })}
              </p>
            )}
          </div>
          <BotAccessNotice slug={slug} settings={settings} canEdit={canEdit} />
          <LastError settings={settings} />
        </div>
      </SettingsSection>

      <SettingsSection
        title={t(onPod ? 'pod.checks' : 'merge.title')}
        description={onPod ? undefined : t('merge.description', { branch })}
      >
        <div className='grid gap-6'>
          <QaModeControl
            value={settings.qa_mode}
            mergeMode={settings.merge_mode}
            canEdit={canEdit}
            pending={
              save.isPending && save.variables?.qa_mode !== settings.qa_mode
            }
            error={
              save.isError && save.variables?.qa_mode !== settings.qa_mode
                ? agentError(save.error)
                : null
            }
            onChange={(qa_mode) => put({ qa_mode }, t('merge.qa.saved'))}
          />
          {/* On the pod workflow a person merges the pull request. */}
          {!onPod && (
            <MergePolicy
              value={settings.merge_mode}
              qaMode={settings.qa_mode}
              branch={branch}
              canEdit={canEdit}
              pending={
                save.isPending &&
                save.variables?.merge_mode !== settings.merge_mode
              }
              onChange={(merge_mode) => put({ merge_mode }, t('merge.saved'))}
            />
          )}
          {!onPod && (
            <DeployCommand
              key={settings.deploy_command ?? ''}
              value={settings.deploy_command}
              isSet={settings.deploy_command_set}
              executor={settings.executor}
              host={settings.ssh_host}
              user={settings.ssh_user}
              canEdit={canEdit}
              pending={save.isPending}
              onSave={(deploy_command) =>
                put({ deploy_command }, t('merge.deploy.saved'))
              }
            />
          )}
        </div>
      </SettingsSection>

      <SettingsSection
        title={t('llm.title')}
        description={t('llm.description')}
      >
        <ProjectLlmSection slug={slug} canEdit={canEdit} />
      </SettingsSection>

      <SettingsSection
        title={t('usage.title')}
        description={t('usage.description')}
      >
        <UsageBudgetCard slug={slug} canEdit={canEdit} />
      </SettingsSection>

      <SettingsSection
        title={t('machine.title')}
        description={t('machine.description')}
      >
        <Machine
          key={`${settings.executor}-${settings.ssh_host}-${settings.ssh_port}-${settings.ssh_user}`}
          settings={settings}
          canEdit={canEdit}
          pending={{
            save: save.isPending,
            key: machineKey.isPending,
            check: check.isPending,
            forget: forget.isPending,
          }}
          onSave={(patch) => put(patch, t('machine.saved'))}
          onGenerateKey={() =>
            machineKey.mutate(undefined, {
              onSuccess: () => toast.success(t('key.generated')),
            })
          }
          onCheck={() => check.mutate()}
          onForgetHostKey={() =>
            forget.mutate(undefined, {
              onSuccess: () => toast.success(t('machine.hostKey.forgotten')),
            })
          }
        />
      </SettingsSection>
    </>
  )
}
