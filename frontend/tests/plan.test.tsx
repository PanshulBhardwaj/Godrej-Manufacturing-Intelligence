import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { Feasible, Limits, PlanDetail } from '../src/components/plan'
import { ASKS } from '../src/pages/Scenarios'
import { shortDays } from '../src/pages/Setup'
import { PLACES } from '../src/prefs'

const show = (x: any) => render(<MemoryRouter>{x}</MemoryRouter>)

describe('feasibility', () => {
  it('says each of the five answers in words, not only in colour', () => {
    for (const [status, label] of [['verified', 'Verified feasible'], ['conditional', 'Conditional'], ['partial', 'Partially verified'], ['infeasible', 'Infeasible'], ['unavailable', 'Calculation unavailable']]) {
      const { unmount } = show(<Feasible f={{ status, label, text: 'Because.' }} />); expect(screen.getByText(label)).toBeTruthy(); expect(screen.getByText('Because.')).toBeTruthy(); unmount()
    }
  })
  it('shows nothing for an older plan that was never checked this way', () => { const { container } = show(<Feasible f={undefined} />); expect(container.textContent).toBe('') })
})

describe('plan details', () => {
  const row = { plant_id: 1, plant: 'A Plant', units: 900, gross_units: 1000, starts_at: '2028-01-03T06:00:00', ends_at: '2028-01-04T10:00:00', changeover_minutes: 30, overtime_hours: 0, recipe: { version: 'v2' },
    schedule: [{ line_id: 1, line: 'L1', start: '2028-01-03T06:00:00', end: '2028-01-03T06:30:00', kind: 'changeover', units: 0 }, { line_id: 1, line: 'L1', start: '2028-01-03T06:30:00', end: '2028-01-03T14:00:00', kind: 'make', units: 1000 }], materials: [{ material_id: 1, material: 'Powder', unit: 'kg', needed: 500, usable: 700, confirmed_incoming: 0 }] }
  it('states made and good units, the changeover and the recipe', () => { const { container } = show(<PlanDetail rows={[row]} />); expect(container.textContent).toContain('1,000 units are made for 900 good ones'); expect(container.textContent).toContain('30 minutes'); expect(container.textContent).toContain('recipe v2') })
  it('is empty when nothing is set up', () => { const { container } = show(<PlanDetail rows={[{ plant_id: 1, plant: 'A', units: 1 }]} />); expect(container.textContent).toBe('') })
  it('names the limit and where spare material is', async () => { const { container } = show(<Limits options={[{ plant_id: 1, plant: 'A Plant', available_units: 10, holding: { text: 'There is not enough material in time.', short: [{ material_id: 1, material: 'Powder', unit: 'kg', elsewhere: [{ plant: 'B Plant', free: 40 }], substitutes: [], arrives_enough_on: null }] } }]} />); expect(container.textContent).toContain('free at B Plant (40 kg)'); await userEvent.click(screen.getByRole('button', { name: 'What this is' })); expect(screen.getByRole('note').textContent).toContain('decision for people') })
})

describe('forms', () => {
  it('knows what every kind of problem needs', () => { expect(Object.keys(ASKS)).toHaveLength(14); expect(ASKS.rush_order[0]).toContain('due_date') })
  it('writes days shortly', () => { expect(shortDays('Mon Tue Wed Thu Fri Sat')).toBe('Mon to Sat'); expect(shortDays('Mon Wed')).toBe('Mon, Wed') })
  it('lists each page once', () => { const p = PLACES.map(x => x[0]); expect(new Set(p).size).toBe(p.length); for (const x of ['/schedule', '/setup', '/evidence', '/what-if']) expect(p).toContain(x) })
})
