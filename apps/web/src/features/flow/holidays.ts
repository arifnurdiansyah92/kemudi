/** "2027-03-10 Idul Fitri", one a line: easy to paste a decree into. */
export const toText = (h: Record<string, string>) =>
  Object.entries(h)
    .sort()
    .map(([d, n]) => `${d} ${n}`)
    .join('\n')

export function parseHolidays(text: string): {
  days: Record<string, string>
  bad: string | null
} {
  const days: Record<string, string> = {}
  for (const line of text.split('\n')) {
    const row = line.trim()
    if (!row) continue
    const m = /^(\d{4}-\d{2}-\d{2})\s*(.*)$/.exec(row)
    if (!m || Number.isNaN(Date.parse(m[1]))) return { days, bad: row }
    days[m[1]] = m[2]
  }
  return { days, bad: null }
}
