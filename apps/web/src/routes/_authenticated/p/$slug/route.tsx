import { z } from 'zod'
import { createFileRoute } from '@tanstack/react-router'
import { projectQuery } from '@/lib/taiga/queries'
import { ProjectError } from '@/features/project/project-error'
import { ProjectPages } from '@/features/project/project-pages'

const searchSchema = z.object({
  /** Ref of the story, task, issue or epic open in the side sheet. */
  ref: z.coerce.number().int().positive().optional().catch(undefined),
})

export const Route = createFileRoute('/_authenticated/p/$slug')({
  validateSearch: searchSchema,
  loader: ({ context, params }) =>
    context.queryClient.ensureQueryData(projectQuery(params.slug)),
  errorComponent: ProjectError,
  component: ProjectPages,
})
