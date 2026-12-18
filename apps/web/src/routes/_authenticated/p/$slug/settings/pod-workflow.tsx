import { createFileRoute } from '@tanstack/react-router'
import { PodWorkflowSettings } from '@/features/project-settings/pod-workflow'

export const Route = createFileRoute(
  '/_authenticated/p/$slug/settings/pod-workflow'
)({
  component: PodWorkflowSettings,
})
