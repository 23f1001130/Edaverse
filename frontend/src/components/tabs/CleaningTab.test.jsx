import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'

const suggestions = [
  { id: 'trim::city', column: 'city', issue: 'Leading/trailing whitespace', action: 'trim_whitespace', label: 'Trim whitespace in "city"', detail: 'x', severity: 'low' },
  { id: 'merge_variants::plan', column: 'plan', issue: '2 values spelled several ways', action: 'merge_variants', label: 'Merge spelling variants in "plan"', detail: 'x', severity: 'medium', preselected: true },
  { id: 'standardize_dates::signup', column: 'signup', issue: '2 date formats in one column', action: 'standardize_dates', label: 'Standardize "signup" to YYYY-MM-DD', detail: 'x', severity: 'medium', preselected: false },
  { id: 'drop_duplicate_ids::customer_id', column: 'customer_id', issue: '2 repeated IDs', action: 'drop_duplicate_ids', label: 'Keep the first row for each "customer_id"', detail: 'x', severity: 'medium', preselected: false },
]

vi.mock('../../services/api.js', () => ({
  apiFetch: vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ suggestions, has_backup: false }) })),
  getAuthHeaders: vi.fn(() => Promise.resolve({})),
  downloadFile: vi.fn(),
}))

const { default: CleaningTab } = await import('./CleaningTab.jsx')

describe('CleaningTab universal checks', () => {
  it('leaves judgment fixes unticked and marks them as the user\'s call', async () => {
    render(<CleaningTab data={{ id: 'dataset-1', filename: 'messy.csv', schema: [], shape: { rows: 120, columns: 6 } }} onDataUpdate={() => {}} />)

    const dates = await screen.findByRole('checkbox', { name: /date formats/ })
    expect(dates).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /repeated IDs/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /spelled several ways/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /whitespace/ })).toBeChecked()

    expect(screen.getAllByText('Your call')).toHaveLength(2)
    expect(screen.getByText('2 / 4 selected')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply 2 fixes' })).toBeInTheDocument()
  })
})
