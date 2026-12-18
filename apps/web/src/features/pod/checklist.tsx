import { useState } from 'react'
import { useFormat } from '@/i18n/format'
import { useTranslation } from 'react-i18next'
import { failed, useTick } from '@/lib/pod/queries'
import type { Gate, GateItem, Rights } from '@/lib/pod/types'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Dot } from './signals'

/** A tick alone says nothing here: a link or a line has to show it. */
const NEEDS_EVIDENCE = new Set([
  'spec',
  'tests',
  'design_note',
  'test_plan',
  'ci',
  'review',
  'rollback',
  'release_notes',
  'client_evidence',
  'data_permission',
])

/**
 * What a gate asks for. Lines somebody has to show (a spec, green CI) are
 * ticked here with their evidence; the others follow from the bet card, the
 * contract label or the client's answer.
 */
export function Checklist({
  projectId,
  storyId,
  gate,
  items,
  rights,
  hide,
}: {
  projectId: number
  storyId: number
  gate: Gate
  items: GateItem[]
  rights: Rights
  /** Items the surrounding form already asks for. */
  hide?: (item: GateItem) => boolean
}) {
  const shown = items.filter((i) => !hide?.(i))
  if (!shown.length) return null
  return (
    <ul className='divide-y rounded-md border bg-card'>
      {shown.map((item) =>
        item.kind === 'tick' ? (
          <TickRow
            // The server's evidence is the starting text; a new answer resets it.
            key={`${item.key}:${item.at}`}
            projectId={projectId}
            storyId={storyId}
            gate={gate}
            item={item}
            may={item.anchor ? rights.anchor : rights.tick}
            standIn={item.anchor && rights.stand_in}
          />
        ) : (
          <DerivedRow key={item.key} item={item} />
        )
      )}
    </ul>
  )
}

function DerivedRow({ item }: { item: GateItem }) {
  const { t } = useTranslation('pod')
  return (
    <li className='flex items-baseline gap-2 px-3 py-2 text-sm'>
      <Dot
        level={item.ok ? 'ok' : item.blocking ? 'amber' : 'none'}
        className='relative top-px'
      />
      <span className='min-w-0 flex-1'>
        {t(`item.${item.key}` as 'item.spec')}
      </span>
      {!item.ok && (
        <span className='text-xs text-muted-foreground'>
          {t(`why.${item.why || 'missing'}` as 'why.missing')}
        </span>
      )}
    </li>
  )
}

function TickRow({
  projectId,
  storyId,
  gate,
  item,
  may,
  standIn,
}: {
  projectId: number
  storyId: number
  gate: Gate
  item: GateItem
  may: boolean
  /** The Delivery Manager ticks for a Tech Anchor who is away, with a name. */
  standIn: boolean
}) {
  const { t } = useTranslation('pod')
  const format = useFormat()
  const tick = useTick(projectId, storyId)
  const [evidence, setEvidence] = useState(item.evidence)
  const needs = standIn || NEEDS_EVIDENCE.has(item.key)
  const name = t(`item.${item.key}` as 'item.spec')
  const save = (done: boolean) =>
    tick.mutate(
      { gate, item: item.key, done, evidence: evidence.trim() },
      { onError: failed }
    )
  const link = /^https?:\/\//.test(item.evidence)

  return (
    <li className='grid gap-1.5 px-3 py-2 text-sm'>
      <div className='flex items-center gap-2'>
        <Checkbox
          checked={item.ok}
          disabled={!may || tick.isPending}
          aria-label={name}
          title={
            !item.ok && needs && !evidence.trim()
              ? t('check.needsEvidence')
              : undefined
          }
          onCheckedChange={(v) => save(v === true)}
        />
        <span className='min-w-0 flex-1'>{name}</span>
        {!item.blocking && !item.ok && (
          <span className='text-xs text-muted-foreground'>
            {t('check.optional')}
          </span>
        )}
        {item.ok && (
          <span className='text-xs text-muted-foreground'>
            {item.by}
            {item.at && `, ${format.date(item.at, 'dayMonth')}`}
          </span>
        )}
      </div>
      {item.ok ? (
        item.evidence &&
        (link ? (
          <a
            href={item.evidence}
            target='_blank'
            rel='noreferrer'
            className='ms-6 truncate text-xs text-primary underline-offset-4 hover:underline'
          >
            {item.evidence}
          </a>
        ) : (
          <p className='ms-6 text-xs text-muted-foreground'>{item.evidence}</p>
        ))
      ) : may && needs ? (
        <form
          className='ms-6'
          onSubmit={(e) => {
            e.preventDefault()
            if (evidence.trim()) save(true)
          }}
        >
          <Input
            value={evidence}
            onChange={(e) => setEvidence(e.target.value)}
            onBlur={(e) => {
              // Going to another window to copy the rest is not leaving.
              if (document.activeElement === e.target) return
              if (evidence.trim() && evidence !== item.evidence) save(true)
            }}
            placeholder={
              standIn
                ? t('check.standIn')
                : t(`evidence.${item.key}` as 'evidence.spec')
            }
            aria-label={t('check.evidenceFor', { item: name })}
            className='h-8'
            maxLength={2000}
          />
        </form>
      ) : null}
    </li>
  )
}
