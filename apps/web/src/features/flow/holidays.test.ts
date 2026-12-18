import { expect, it } from 'vitest'
import { parseHolidays, toText } from './holidays'

it('reads a pasted holiday list and names the line it cannot read', () => {
  const text = '2027-03-10 Idul Fitri\n\n 2027-01-01 Tahun Baru '
  const { days, bad } = parseHolidays(text)
  expect(bad).toBeNull()
  expect(days).toEqual({
    '2027-03-10': 'Idul Fitri',
    '2027-01-01': 'Tahun Baru',
  })
  expect(toText(days)).toBe('2027-01-01 Tahun Baru\n2027-03-10 Idul Fitri')
  expect(parseHolidays('10 Maret 2027 Idul Fitri').bad).toBe(
    '10 Maret 2027 Idul Fitri'
  )
  expect(parseHolidays('2027-13-40 x').bad).toBe('2027-13-40 x')
})
