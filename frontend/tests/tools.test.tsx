import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'

let pages: string[] = []
vi.mock('../src/components/session', () => ({ useMe: () => ({ pages, actions: [] }) }))
import { APPS, clean, Shortcuts, standard } from '../src/components/tools'

const every = APPS.map(a => a[0]), show = () => render(<MemoryRouter><Shortcuts /></MemoryRouter>), names = () => screen.getAllByRole('link').map(l => [...l.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(''))
beforeEach(() => { pages = every })

test('twelve tools, six of them pinned in the agreed order', () => {
  show(); expect(APPS).toHaveLength(12); expect(names()).toEqual(['Best Plant', 'Orders', 'Compare Plants', 'Inventory', 'Root Cause Analysis', 'Automations'])
})
test('All tools shows the other six', async () => {
  show(); await userEvent.click(screen.getByRole('button', { name: 'All Tools' })); expect(names()).toHaveLength(12)
})
test('a person never sees a tool they may not open, also not from an old choice', () => {
  pages = ['/rankings', '/root-cause']; expect(standard(pages)).toEqual(['/rankings', '/root-cause']); expect(clean(['/profit', '/rankings', '/rankings', '/gone'], pages)).toEqual(['/rankings'])
})
test('shortcuts can be removed, moved, kept and restored', async () => {
  const u = userEvent.setup(), { unmount } = show()
  await u.click(screen.getByRole('button', { name: 'All Tools' })); await u.click(screen.getByRole('button', { name: 'Edit Shortcuts' }))
  await u.click(screen.getByRole('button', { name: 'Remove from Home: Best Plant' })); await u.click(screen.getByRole('button', { name: 'Compare Plants: ←' }))
  unmount(); show(); expect(names().slice(0, 5)).toEqual(['Compare Plants', 'Orders', 'Inventory', 'Root Cause Analysis', 'Automations'])
  await u.click(screen.getByRole('button', { name: 'All Tools' })); await u.click(screen.getByRole('button', { name: 'Edit Shortcuts' })); await u.click(screen.getByRole('button', { name: 'Restore the Original Six' }))
  expect(localStorage.getItem('gmi_pins')).toBeNull(); expect(names()[0]).toBe('Best Plant')
})
