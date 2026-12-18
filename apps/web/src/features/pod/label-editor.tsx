import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { podErrorText, useSetLabel } from '@/lib/pod/queries'
import type { CardDetail, Label } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import { Choice, TextField } from './form'

/**
 * The contract label: a person's decision, with the contract's own clause.
 * What the AI check says is next to it as a suggestion, never in it.
 */
export function LabelEditor({
  projectId,
  detail,
  onSaved,
  onCancel,
}: {
  projectId: number
  detail: CardDetail
  onSaved?: () => void
  onCancel?: () => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  const save = useSetLabel(projectId, detail.card.id)
  const now = detail.labels[0]
  const noContract =
    detail.internal || detail.card.fields.service_class === 'Intangible'
  const [label, setLabel] = useState<Label | ''>(
    // A request that came up after its bet's sign-off is new scope.
    now?.label ?? (detail.after_signoff ? 'cr_candidate' : '')
  )
  const [clause, setClause] = useState(now?.clause ?? '')
  const [reason, setReason] = useState('')
  const [clientReason, setClientReason] = useState(now?.client_reason ?? '')
  const options: Label[] = [
    'in_baseline',
    'cr_candidate',
    'needs_clarification',
    ...(noContract ? (['no_contract'] as const) : []),
  ]

  return (
    <form
      className='grid gap-3'
      onSubmit={(e) => {
        e.preventDefault()
        if (label)
          save.mutate(
            { label, clause, reason, client_reason: clientReason },
            { onSuccess: onSaved }
          )
      }}
    >
      <Choice
        label={t('label.title')}
        hideLabel
        value={label}
        onChange={setLabel}
        options={options.map((value) => ({
          value,
          label: t(`label.${value}`),
          hint: t(`label.hint.${value}`),
        }))}
      />
      {label && label !== 'no_contract' && (
        <TextField
          label={t('label.clause')}
          hint={
            label === 'cr_candidate'
              ? t('label.clauseHintCr')
              : t('label.clauseHint')
          }
          value={clause}
          maxLength={300}
          onChange={setClause}
        />
      )}
      {detail.after_signoff && label === 'in_baseline' && (
        <p className='text-xs text-muted-foreground'>
          {t('label.afterSignoff')}
        </p>
      )}
      {label && (
        <TextField
          label={t('label.reason')}
          hint={t('label.reasonHint')}
          value={reason}
          multiline
          onChange={setReason}
        />
      )}
      {label === 'cr_candidate' && (
        <TextField
          label={t('label.clientReason')}
          hint={t('label.clientReasonHint')}
          value={clientReason}
          multiline
          onChange={setClientReason}
        />
      )}
      {save.isError && (
        <p role='alert' className='text-sm text-destructive'>
          {podErrorText(save.error)}
        </p>
      )}
      <div className='flex flex-wrap gap-2'>
        <Button type='submit' size='sm' disabled={!label || save.isPending}>
          {save.isPending && <Loader2 className='animate-spin' />}
          {t('label.save')}
        </Button>
        {onCancel && (
          <Button type='button' size='sm' variant='ghost' onClick={onCancel}>
            {t('common:actions.cancel')}
          </Button>
        )}
      </div>
    </form>
  )
}
