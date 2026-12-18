/** A titled block of the item sheet. */
export function Part({
  title,
  aside,
  children,
}: {
  title: string
  aside?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className='border-t px-6 py-5 first:border-t-0'>
      <div className='mb-3 flex flex-wrap items-center gap-2'>
        <h3 className='text-sm font-semibold'>{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  )
}
