/** Small form parts the pod dialogs share. */
import { useId, useLayoutEffect, useRef, useState } from 'react'
import { useFormat } from '@/i18n/format'
import { FileText, Plus, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { selectClass, today } from './form-utils'

export function Field({
  label,
  hint,
  error,
  children,
  className,
}: {
  label: React.ReactNode
  hint?: React.ReactNode
  error?: string | null
  /** Receives the id the label points at. */
  children: (id: string) => React.ReactNode
  className?: string
}) {
  const id = useId()
  return (
    <div className={cn('grid content-start gap-1.5', className)}>
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {error ? (
        <p role='alert' className='text-xs text-destructive'>
          {error}
        </p>
      ) : (
        hint && <p className='text-xs text-muted-foreground'>{hint}</p>
      )}
    </div>
  )
}

/** Beside a button that is off: what is still empty. */
export function Missing({ items }: { items: (string | false)[] }) {
  const { t } = useTranslation('pod')
  const left = items.filter(Boolean)
  if (!left.length) return null
  return (
    <p className='me-auto text-xs text-muted-foreground'>
      {t('gate.missing', { items: left.join(', ') })}
    </p>
  )
}

/** One of a few choices, all visible: one click, no menu. */
export function Choice<V extends string>({
  label,
  hideLabel,
  value,
  options,
  onChange,
  disabled,
  className,
}: {
  label: string
  hideLabel?: boolean
  value: V | ''
  options: { value: V; label: React.ReactNode; hint?: string }[]
  onChange: (v: V) => void
  disabled?: boolean
  className?: string
}) {
  const id = useId()
  const hint = options.find((o) => o.value === value)?.hint
  return (
    <div className={cn('grid gap-1.5', className)}>
      <span
        id={id}
        className={cn('text-sm font-medium', hideLabel && 'sr-only')}
      >
        {label}
      </span>
      <div
        role='radiogroup'
        aria-labelledby={id}
        className='flex flex-wrap gap-1.5'
      >
        {options.map((o, i) => {
          const checked = o.value === value
          return (
            <button
              key={o.value}
              type='button'
              role='radio'
              aria-checked={checked}
              // One tab stop for the group; the arrows move inside it.
              tabIndex={checked || (!value && i === 0) ? 0 : -1}
              disabled={disabled}
              onClick={() => onChange(o.value)}
              onKeyDown={(e) => {
                const step = {
                  ArrowRight: 1,
                  ArrowDown: 1,
                  ArrowLeft: -1,
                  ArrowUp: -1,
                }[e.key]
                if (!step) return
                e.preventDefault()
                const next =
                  options[(i + step + options.length) % options.length]
                onChange(next.value)
                const group = e.currentTarget.parentElement
                const at = options.indexOf(next)
                ;(group?.children[at] as HTMLElement | undefined)?.focus()
              }}
              className={cn(
                'min-h-8 rounded-md border px-2.5 py-1 text-start text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-60',
                checked
                  ? 'border-primary bg-primary text-primary-foreground'
                  : 'bg-background hover:bg-accent'
              )}
            >
              {o.label}
            </button>
          )
        })}
      </div>
      {hint && <p className='text-xs text-muted-foreground'>{hint}</p>}
    </div>
  )
}

export function TextField({
  label,
  hint,
  error,
  value,
  onChange,
  multiline,
  placeholder,
  type,
  className,
  disabled,
  list,
  maxLength,
  whole,
}: {
  label: React.ReactNode
  hint?: React.ReactNode
  error?: string | null
  value: string
  onChange: (v: string) => void
  multiline?: boolean
  placeholder?: string
  type?: string
  className?: string
  disabled?: boolean
  /** Suggestions: the person may still type something else. */
  list?: string[]
  maxLength?: number
  /** A number field for things that are counted. Others take 3.8 as well: the
   * browser refuses to send a form with a fraction it was not told about. */
  whole?: boolean
}) {
  return (
    <Field label={label} hint={hint} error={error} className={className}>
      {(id) =>
        multiline ? (
          <Textarea
            id={id}
            value={value}
            rows={2}
            disabled={disabled}
            placeholder={placeholder}
            maxLength={maxLength ?? 4000}
            aria-invalid={!!error || undefined}
            className='field-sizing-content max-h-60 min-h-16'
            onChange={(e) => onChange(e.target.value)}
          />
        ) : (
          <>
            <Input
              id={id}
              type={type}
              step={type === 'number' && !whole ? 'any' : undefined}
              value={value}
              disabled={disabled}
              placeholder={placeholder}
              maxLength={maxLength ?? 500}
              list={list?.length ? `${id}-list` : undefined}
              aria-invalid={!!error || undefined}
              onChange={(e) => onChange(e.target.value)}
            />
            {!!list?.length && (
              <datalist id={`${id}-list`}>
                {list.map((x) => (
                  <option key={x} value={x} />
                ))}
              </datalist>
            )}
          </>
        )
      }
    </Field>
  )
}

/**
 * A day. Empty while somebody types one ("0" of 05 is no date yet), so the
 * form lists it as missing instead of putting today back under the cursor.
 */
export function DateField({
  label,
  value,
  onChange,
  min,
  max = today(),
  className,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  min?: string
  max?: string
  className?: string
}) {
  return (
    <Field label={label} className={className}>
      {(id) => (
        <input
          id={id}
          type='date'
          value={value}
          min={min}
          max={max}
          onChange={(e) => onChange(e.target.value)}
          className={selectClass}
        />
      )}
    </Field>
  )
}

const digits = (s: string) => s.replace(/\D/g, '').replace(/^0+(?=\d)/, '')

/**
 * Rupiah, digits only and grouped while typing. A number field reads the dot
 * of "310.000" as a decimal point and keeps 310.
 */
export function AmountInput({
  value,
  onChange,
  ...props
}: Omit<
  React.ComponentProps<typeof Input>,
  'value' | 'onChange' | 'type' | 'inputMode'
> & {
  /** Digits, or empty. */
  value: string
  onChange: (digits: string) => void
}) {
  const format = useFormat()
  const ref = useRef<HTMLInputElement>(null)
  // How many digits stand right of the cursor: grouping moves the rest.
  const [tail, setTail] = useState<number | null>(null)
  const shown = value ? format.number(Number(value)) : ''
  useLayoutEffect(() => {
    const input = ref.current
    if (tail === null || !input) return
    let at = input.value.length
    for (let left = tail; left > 0 && at > 0; at--)
      if (/\d/.test(input.value[at - 1])) left--
    // Beside a digit, not a separator: Backspace takes the digit out.
    while (at > 0 && /\D/.test(input.value[at - 1])) at--
    input.setSelectionRange(at, at)
    setTail(null)
  }, [tail, shown])
  return (
    <Input
      {...props}
      ref={ref}
      type='text'
      inputMode='numeric'
      autoComplete='off'
      value={shown}
      onChange={(e) => {
        const { value: raw, selectionEnd } = e.target
        setTail(digits(`1${raw.slice(selectionEnd ?? raw.length)}`).length - 1)
        onChange(digits(raw).slice(0, 15))
      }}
      onPaste={(e) => {
        // "Rp 2.000.000.000,00": the last two are cents, not more zeros.
        const text = e.clipboardData.getData('text').trim()
        if (!/\d[.,]\d{1,2}$/.test(text)) return
        e.preventDefault()
        onChange(digits(text.replace(/[.,]\d{1,2}$/, '')).slice(0, 15))
      }}
    />
  )
}

export function AmountField({
  label,
  hint,
  value,
  onChange,
  className,
}: {
  label: string
  hint?: string
  value: string
  onChange: (digits: string) => void
  className?: string
}) {
  return (
    <Field label={label} hint={hint} className={className}>
      {(id) => <AmountInput id={id} value={value} onChange={onChange} />}
    </Field>
  )
}

const LINK = /^https?:\/\/\S+$/

/** Files (any type: a photo of a chat counts) and links, as proof. */
export function ProofInput({
  label,
  hint,
  files,
  links,
  onFiles,
  onLinks,
  error,
}: {
  label: string
  hint?: string
  files: File[]
  links: string[]
  onFiles: (f: File[]) => void
  onLinks: (l: string[]) => void
  error?: string | null
}) {
  const { t } = useTranslation(['pod', 'common'])
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const [link, setLink] = useState('')
  const [left, setLeft] = useState(false)
  const [dragging, setDragging] = useState(false)
  // A link counts from the moment it is one. Enter makes it a row, for the
  // next one; leaving the field must not, or the form moves under the click
  // on its button.
  const typed = link.trim()
  const rows = links.filter((l) => l !== typed)
  const type = (v: string) => {
    const next = v.trim()
    setLink(v)
    setLeft(false)
    onLinks(LINK.test(next) ? [...rows, next] : rows)
  }
  const bad = left && !!typed && !LINK.test(typed)
  return (
    <div
      role='group'
      aria-labelledby={id}
      className={cn('grid gap-2', dragging && 'rounded-md ring-2 ring-ring')}
      onDragOver={(e) => {
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault()
        setDragging(false)
        onFiles([...files, ...e.dataTransfer.files])
      }}
      onPaste={(e) => {
        // A screenshot of a chat is usually on the clipboard.
        if (e.clipboardData.files.length) {
          e.preventDefault()
          onFiles([...files, ...e.clipboardData.files])
        }
      }}
    >
      <span id={id} className='text-sm font-medium'>
        {label}
      </span>
      {(files.length > 0 || rows.length > 0) && (
        <ul className='divide-y rounded-md border bg-card text-sm'>
          {files.map((f, i) => (
            <Row
              key={`${f.name}-${i}`}
              name={f.name}
              onRemove={() => onFiles(files.filter((_, n) => n !== i))}
            />
          ))}
          {rows.map((l) => (
            <Row
              key={l}
              name={l}
              onRemove={() => onLinks(links.filter((x) => x !== l))}
            />
          ))}
        </ul>
      )}
      <div className='flex flex-wrap items-center gap-2'>
        <Button
          type='button'
          variant='outline'
          size='sm'
          onClick={() => input.current?.click()}
        >
          <Plus /> {t('proof.addFile')}
        </Button>
        <input
          ref={input}
          type='file'
          multiple
          hidden
          data-testid='proof-files'
          onChange={(e) => {
            onFiles([...files, ...(e.target.files ?? [])])
            e.target.value = ''
          }}
        />
        <Input
          value={link}
          placeholder={t('proof.link')}
          aria-label={t('proof.link')}
          className='h-8 min-w-40 flex-1'
          aria-invalid={bad || undefined}
          onChange={(e) => type(e.target.value)}
          onBlur={() => setLeft(true)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return
            e.preventDefault()
            setLeft(true)
            if (LINK.test(typed)) setLink('')
          }}
        />
      </div>
      {error || bad ? (
        <p role='alert' className='text-xs text-destructive'>
          {error || t('proof.notLink')}
        </p>
      ) : (
        hint && <p className='text-xs text-muted-foreground'>{hint}</p>
      )}
    </div>
  )
}

function Row({ name, onRemove }: { name: string; onRemove: () => void }) {
  const { t } = useTranslation('common')
  return (
    <li className='flex items-center gap-2 px-3 py-1.5'>
      <FileText
        aria-hidden='true'
        className='size-4 shrink-0 text-muted-foreground'
      />
      <span className='min-w-0 flex-1 truncate'>{name}</span>
      <Button
        type='button'
        variant='ghost'
        size='icon'
        className='size-7'
        aria-label={`${t('actions.remove')}: ${name}`}
        onClick={onRemove}
      >
        <X />
      </Button>
    </li>
  )
}
