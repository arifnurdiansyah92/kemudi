import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Copy } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { fetchText, podErrorText } from '@/lib/pod/queries'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'

export type MessageKind =
  | 'received'
  | 'cr_noted'
  | 'clarification'
  | 'g1'
  | 'uat'
  | 'remind'
  | 'cr_offer'
  | 'live'
  | 'incident'

/** A draft to the client. Kemudi sends nothing: a person copies it, changes
 * it if they like, and sends it from their own mail or chat. */
export function ClientMessage({
  projectId,
  storyId,
  kind,
}: {
  projectId: number
  storyId: number
  kind: MessageKind
}) {
  const { t } = useTranslation('pod')
  const draft = useQuery({
    queryKey: ['pod', 'message', projectId, storyId, kind],
    // The date in it is today's.
    gcTime: 0,
    queryFn: () => fetchText(projectId, storyId, `message/${kind}`),
  })
  const [edited, setEdited] = useState<string | null>(null)
  const text = edited ?? draft.data ?? ''

  if (draft.isError)
    return (
      <p role='alert' className='text-sm text-destructive'>
        {podErrorText(draft.error)}
      </p>
    )
  if (!draft.data) return <Skeleton className='h-28 w-full' />
  return (
    <div className='grid gap-2'>
      <Textarea
        value={text}
        aria-label={t('message.label')}
        rows={5}
        className='field-sizing-content max-h-72'
        onChange={(e) => setEdited(e.target.value)}
      />
      <div className='flex flex-wrap items-center gap-3'>
        <Button
          type='button'
          variant='outline'
          size='sm'
          onClick={async () => {
            await navigator.clipboard.writeText(text)
            toast.success(t('copied'))
          }}
        >
          <Copy /> {t('message.copy')}
        </Button>
        <span className='text-xs text-muted-foreground'>
          {t('message.notSent')}
        </span>
      </div>
    </div>
  )
}
