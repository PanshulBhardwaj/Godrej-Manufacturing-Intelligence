import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, test, vi } from 'vitest'
import { Changes, Checks, DataAge, Duplicate, Effect } from '../src/components/decision'

test('old records are always mentioned, in words and not only in colour', async () => {
  const user = userEvent.setup(), { container, rerender } = render(<DataAge f={{ state: 'stale', to: '2026-09-30', days_old: 89, text: 'The newest production record is from 30 September 2026, 89 days ago.' }} />)
  expect(container.textContent).toMatch(/Records 89 Days Old/); await user.click(screen.getByRole('button')); expect(screen.getByRole('note').textContent).toMatch(/89 days ago/); expect(screen.getByRole('note').textContent).toMatch(/come from that time/)
  rerender(<DataAge short f={{ state: 'stale', to: '2026-09-30', days_old: 89, text: 'x' }} />)
  expect(container.textContent).toBe('Records 89 Days Old'); expect(screen.getByRole('note').textContent).toBe('Based on records up to 30 September 2026, 89 days old.')
})

test('a check that was not done is never shown as done', () => {
  render(<Checks items={[{ key: 'materials', label: 'Raw materials', status: 'not_verified', text: 'Raw material availability has not been verified.' }, { key: 'capacity', label: 'Free capacity', status: 'verified', text: 'x' }, { key: 'new', label: 'Something new', status: 'unheard of', text: 'y' }]} />)
  expect(screen.getAllByText('Not verified')).toHaveLength(2); expect(screen.getAllByText('Checked')).toHaveLength(1)
})

test('the reviewed plan and the plan now stand side by side', () => {
  render(<Changes items={[{ what: 'Delivery date', before: '7 February 2027', after: '9 February 2027', material: true }]} />)
  const row = screen.getByRole('row', { name: /Delivery date/ })
  expect(within(row).getAllByRole('cell').map(c => c.textContent)).toEqual(['7 February 2027', '9 February 2027'])
})
test('nothing is shown when nothing changed', () => { const { container } = render(<Changes items={[]} />); expect(container.innerHTML).toBe('') })

test('approving explains that it reserves capacity and does not start production', () => {
  render(<Effect plan="Malanpur 40,000" title="order 7" />)
  expect(screen.getByText(/reserves plant capacity: Malanpur 40,000/)).toBeTruthy(); expect(screen.getByText(/does not start production/)).toBeTruthy()
})

test('a separate order needs its own customer or reference', async () => {
  const go = vi.fn(), set = vi.fn(), found = { existing: [{ id: 12, status: 'proposed', note: null, created_at: '2026-12-28T10:00:00+00:00' }] }
  const show = (reference: string) => <MemoryRouter><Duplicate found={found} reference={reference} setReference={set} separate={go} close={() => undefined} /></MemoryRouter>
  const { rerender } = render(show(''))
  expect(screen.getByRole('link', { name: 'Open order 12' }).getAttribute('href')).toBe('/approvals?focus=order12')
  expect((screen.getByRole('button', { name: 'Save as a separate order' }) as HTMLButtonElement).disabled).toBe(true)
  rerender(show('Customer B')); await userEvent.click(screen.getByRole('button', { name: 'Save as a separate order' })); expect(go).toHaveBeenCalledOnce()
})
