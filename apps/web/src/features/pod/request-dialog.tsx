import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  isDown,
  podErrorText,
  useCreateCard,
  useNewRequest,
} from '@/lib/pod/queries'
import { SOURCES, type PodConfig } from '@/lib/pod/types'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ClientMessage } from './client-message'
import {
  Choice,
  DateField,
  Field,
  Missing,
  ProofInput,
  TextField,
} from './form'
import { selectClass, today } from './form-utils'

type Kind = 'request' | 'incident' | 'own'

/**
 * A new card by hand, with the client's own words and the proof. It
 * lands in Intake; an incident goes straight to the Expedite lane,
 * and the pod's own work (skills, debt) needs no client.
 */
export function RequestDialog({
  config,
  onClose,
  onCreated,
}: {
  config: PodConfig
  onClose: () => void
  onCreated?: (ref: number) => void
}) {
  const { t } = useTranslation(['pod', 'common'])
  const project = config.project.id
  const client = config.kind === 'client'
  const create = useNewRequest(project)
  const plain = useCreateCard(project)
  const [kind, setKind] = useState<Kind>(client ? 'request' : 'own')
  const [subject, setSubject] = useState('')
  const [quote, setQuote] = useState('')
  const [source, setSource] = useState<string>('WhatsApp')
  const [received, setReceived] = useState(today())
  const [by, setBy] = useState('')
  const [position, setPosition] = useState('')
  const [related, setRelated] = useState('')
  const [due, setDue] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [links, setLinks] = useState<string[]>([])
  const [made, setMade] = useState<{ id: number; ref: number } | null>(null)

  const proofNeeded = kind === 'request' && client
  const missing = [
    subject.trim().length < 3 && t('request.subjectOwn'),
    proofNeeded && !quote.trim() && t('request.quote'),
    proofNeeded && !by.trim() && t('request.by'),
    kind !== 'own' && !received && t('request.received'),
    proofNeeded && !files.length && !links.length && t('request.proof'),
  ].filter((x): x is string => !!x)

  /** A card without the client's part: our own work, and the way out while
   * Kemudi AI is down. */
  const saveCard = () =>
    plain.mutate(
      {
        subject,
        description: kind === 'own' ? '' : quote,
        stage: 'intake',
        lane: kind === 'incident' ? 'expedite' : null,
        due_date: (kind === 'request' && due) || null,
        fields: {
          ...(kind !== 'own' && {
            source,
            received,
            requested_by: [by, position].filter(Boolean).join(', '),
          }),
          ...(kind === 'incident' && { service_class: 'Expedite' }),
          // On a client's project our own work is upkeep (skills, debt): no
          // contract clause covers it, so it is no bet either.
          ...(kind === 'own' && client && { service_class: 'Intangible' }),
          ...(kind === 'request' && due && { service_class: 'Fixed date' }),
        },
      },
      {
        onSuccess: (card) => {
          toast.success(
            t(kind === 'own' ? 'request.saved' : 'request.savedPlain', {
              ref: card.ref,
            })
          )
          onClose()
          if (kind !== 'own') onCreated?.(card.ref)
        },
      }
    )

  if (made)
    return (
      <Shell title={t('request.saved', { ref: made.ref })} onClose={onClose}>
        <p className='text-sm'>
          {t(kind === 'incident' ? 'request.tellIncident' : 'request.tell')}
        </p>
        <ClientMessage
          projectId={project}
          storyId={made.id}
          kind={kind === 'incident' ? 'incident' : 'received'}
        />
        <DialogFooter>
          <Button
            variant='outline'
            onClick={() => {
              onClose()
              onCreated?.(made.ref)
            }}
          >
            {t('request.open')}
          </Button>
          <Button onClick={onClose}>{t('common:actions.done')}</Button>
        </DialogFooter>
      </Shell>
    )

  return (
    <Shell title={t('request.title')} onClose={onClose}>
      <form
        className='grid gap-5'
        onSubmit={(e) => {
          e.preventDefault()
          if (kind === 'own') return saveCard()
          create.mutate(
            {
              files,
              data: {
                subject,
                quote,
                source,
                received_on: received,
                requested_by: by,
                position,
                related_ref: Number(related.replace('#', '')) || null,
                service_class:
                  kind === 'incident' ? 'Expedite' : due ? 'Fixed date' : '',
                due_date: due || null,
                links,
              },
            },
            {
              onSuccess: ({ card, queued }) => {
                if (queued) toast.warning(t('request.queued'))
                setMade({ id: card.id, ref: card.ref })
              },
            }
          )
        }}
      >
        <Choice
          label={t('request.kind')}
          value={kind}
          onChange={setKind}
          options={(client
            ? (['request', 'incident', 'own'] as const)
            : (['own', 'request', 'incident'] as const)
          ).map((k) => ({
            value: k,
            label: t(`request.kinds.${k}`),
            hint: t(
              `request.kindHint.${k === 'own' && client ? 'ownClient' : k}`
            ),
          }))}
        />
        <TextField
          label={
            kind === 'own' ? t('request.subjectOwn') : t('request.subject')
          }
          hint={kind === 'request' ? t('request.subjectHint') : undefined}
          value={subject}
          onChange={setSubject}
        />
        {kind !== 'own' && (
          <>
            <TextField
              label={
                kind === 'incident' ? t('request.symptoms') : t('request.quote')
              }
              hint={kind === 'request' ? t('request.quoteHint') : undefined}
              value={quote}
              multiline
              maxLength={8000}
              onChange={setQuote}
            />
            <div className='grid gap-4 sm:grid-cols-2'>
              <Field label={t('request.source')}>
                {(id) => (
                  <select
                    id={id}
                    value={source}
                    onChange={(e) => setSource(e.target.value)}
                    className={selectClass}
                  >
                    {SOURCES.map((s) => (
                      <option key={s} value={s}>
                        {t(`option.source.${s}`)}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <DateField
                label={t('request.received')}
                value={received}
                onChange={setReceived}
              />
              <TextField label={t('request.by')} value={by} onChange={setBy} />
              <TextField
                label={t('request.position')}
                value={position}
                onChange={setPosition}
              />
            </div>
            <ProofInput
              label={t('request.proof')}
              hint={t('request.proofHint')}
              files={files}
              links={links}
              onFiles={setFiles}
              onLinks={setLinks}
            />
          </>
        )}
        {kind === 'request' && (
          <div className='grid gap-4 sm:grid-cols-2'>
            <TextField
              label={t('request.related')}
              hint={t('request.relatedHint')}
              value={related}
              placeholder='123'
              onChange={setRelated}
            />
            <TextField
              label={t('request.due')}
              hint={t('request.dueHint')}
              type='date'
              value={due}
              onChange={setDue}
            />
          </div>
        )}
        {(create.isError || plain.isError) && (
          <div role='alert' className='grid gap-2 text-sm'>
            <p className='text-destructive'>
              {podErrorText(plain.error ?? create.error)}
            </p>
            {kind !== 'own' && create.isError && isDown(create.error) && (
              // Writing the request down must not wait for Kemudi AI.
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='w-fit'
                disabled={plain.isPending}
                onClick={saveCard}
              >
                {t('request.savePlain')}
              </Button>
            )}
          </div>
        )}
        <DialogFooter className='items-center'>
          <Missing items={missing} />
          <Button type='button' variant='outline' onClick={onClose}>
            {t('common:actions.cancel')}
          </Button>
          <Button
            type='submit'
            disabled={missing.length > 0 || create.isPending || plain.isPending}
          >
            {create.isPending && <Loader2 className='animate-spin' />}
            {t('request.save')}
          </Button>
        </DialogFooter>
      </form>
    </Shell>
  )
}

function Shell({
  title,
  onClose,
  children,
}: {
  title: string
  onClose: () => void
  children: React.ReactNode
}) {
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className='max-h-[92vh] overflow-y-auto sm:max-w-xl'>
        <DialogHeader className='text-start'>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className='sr-only'>{title}</DialogDescription>
        </DialogHeader>
        {children}
      </DialogContent>
    </Dialog>
  )
}
