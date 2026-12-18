export const FLOW_TABS = ['now', 'review', 'settings'] as const
export type FlowTab = (typeof FLOW_TABS)[number]
