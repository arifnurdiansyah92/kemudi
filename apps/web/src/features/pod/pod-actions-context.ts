import { createContext, useContext } from 'react'
import type { PodError } from '@/lib/pod/queries'
import type { AskKind, Gate, PodConfig } from '@/lib/pod/types'
import type { PodMove } from './moves'

export type OpenDialog =
  | {
      type: 'gate'
      story: number
      gate: Gate
      outcome?: string
      pod?: number | null
    }
  | { type: 'ask'; story: number; kind: AskKind }
  | { type: 'answer'; story: number; ask: number }
  | { type: 'request' }
  | { type: 'full'; move: PodMove; error: PodError }

type PodActions = {
  config: PodConfig
  open: (what: OpenDialog) => void
  /** Moves a card, or opens the form the move goes through. */
  move: (move: PodMove) => Promise<void>
  moving: boolean
}

export const PodActionsContext = createContext<PodActions | null>(null)

/** Null outside the pod workflow. */
export const usePodActions = () => useContext(PodActionsContext)
