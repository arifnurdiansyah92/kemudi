import { z } from 'zod'
import { createFileRoute } from '@tanstack/react-router'
import { FlowPage } from '@/features/flow'
import { FLOW_TABS } from '@/features/flow/tabs'

const searchSchema = z.object({
  cluster: z.coerce.number().int().positive().optional().catch(undefined),
  tab: z.enum(FLOW_TABS).optional().catch(undefined),
})

export const Route = createFileRoute('/_authenticated/flow')({
  validateSearch: searchSchema,
  component: FlowPage,
})
