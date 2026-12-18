import { describe, expect, it } from 'vitest'
import type { CardView, Gate, Stage } from '@/lib/pod/types'
import { stepFor } from './moves'

const card = (passed: string, more: Partial<CardView> = {}) =>
  ({
    kind: 'bet',
    passed: passed.split(' ').filter(Boolean) as Gate[],
    ask: null,
    ...more,
  }) as CardView
const ask = (kind: 'g1' | 'uat') =>
  ({ ask: { id: 9, kind, asked_at: '', due: '' } }) as Partial<CardView>
const signed = { signoff: 'approved' } as const

describe('what moving a card means', () => {
  it.each<[string, CardView, Stage, Stage, unknown]>([
    ['a pull is G0', card(''), 'intake', 'shaping', { do: 'gate', gate: 'g0' }],
    [
      'a jump starts at the first gate',
      card(''),
      'intake',
      'building',
      { do: 'gate', gate: 'g0' },
    ],
    [
      'a passed bet that waited just moves',
      card('g0'),
      'intake',
      'shaping',
      { do: 'move' },
    ],
    [
      'out of Shaping is G1',
      card('g0'),
      'shaping',
      'ready',
      { do: 'gate', gate: 'g1' },
    ],
    [
      'after G1 the client signs',
      card('g0 g1', ask('g1')),
      'shaping',
      'ready',
      { do: 'answer', ask: 9 },
    ],
    [
      'building needs no form',
      card('g0 g1', signed),
      'ready',
      'building',
      { do: 'move' },
    ],
    [
      'nobody asked the client under G1 yet',
      card('g0 g1'),
      'shaping',
      'ready',
      { do: 'ask', kind: 'g1' },
    ],
    [
      'they approved with notes that are still open',
      card('g0 g1', { signoff: 'notes_open' }),
      'shaping',
      'ready',
      { do: 'notes' },
    ],
    [
      'a card that got to Ready unsigned is not built',
      card('g0 g1', { ...ask('g1'), signoff: 'open' }),
      'ready',
      'building',
      { do: 'answer', ask: 9 },
    ],
    [
      'to the client is the UAT',
      card('g0 g1', signed),
      'review',
      'client',
      { do: 'ask', kind: 'uat' },
    ],
    [
      'back from the client is their answer',
      card('g0 g1', ask('uat')),
      'client',
      'building',
      { do: 'answer', ask: 9 },
    ],
    [
      'to live is G2',
      card('g0 g1'),
      'client',
      'live',
      { do: 'gate', gate: 'g2' },
    ],
    [
      'to live after G2 is the release',
      card('g0 g1 g2'),
      'client',
      'live',
      { do: 'release' },
    ],
    [
      'to reviewed is G3',
      card('g0 g1 g2'),
      'live',
      'reviewed',
      { do: 'gate', gate: 'g3' },
    ],
    [
      'back to shaping reshapes it',
      card('g0 g1'),
      'building',
      'shaping',
      { do: 'gate', gate: 'g0', outcome: 'reshape' },
    ],
    [
      'review back to building is nothing new',
      card('g0 g1'),
      'review',
      'building',
      { do: 'move' },
    ],
    [
      'a request is rejected',
      card(''),
      'intake',
      'archived',
      { do: 'gate', gate: 'g0', outcome: 'reject' },
    ],
    [
      'a running bet is stopped',
      card('g0 g1'),
      'building',
      'archived',
      { do: 'gate', gate: 'g0', outcome: 'stop' },
    ],
    [
      'a finished bet is filed',
      card('g0 g1 g2 g3'),
      'reviewed',
      'archived',
      { do: 'move' },
    ],
    [
      'and taken out again',
      card('g0 g1 g2 g3'),
      'archived',
      'reviewed',
      { do: 'move' },
    ],
    [
      'a rejected request starts over',
      card(''),
      'archived',
      'building',
      { do: 'restart' },
    ],
    [
      'in Intake, where G0 decides',
      card(''),
      'archived',
      'intake',
      { do: 'move' },
    ],
  ])('%s', (_name, view, from, to, step) => {
    expect(stepFor(view, from, to)).toEqual(step)
  })

  it('asks nothing of incidents and small changes', () => {
    const incident = card('', { kind: 'expedite' })
    expect(stepFor(incident, 'intake', 'live')).toEqual({ do: 'move' })
  })

  it('moves freely while Kemudi AI does not answer', () => {
    expect(stepFor(undefined, 'intake', 'live')).toEqual({ do: 'move' })
  })
})
