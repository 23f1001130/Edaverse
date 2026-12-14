/** @vitest-environment-options {"url": "https://edaverse.app/"} */
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi, beforeEach } from 'vitest'

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }))
vi.mock('../services/api.js', () => ({ apiFetch }))

const { default: AINarrative } = await import('./AINarrative.jsx')

const json = body => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body), text: () => Promise.resolve(JSON.stringify(body)) })

function mockStatus(status) {
  apiFetch.mockImplementation((url, opts) => {
    if (url.endsWith('/api/ai/status')) return json(status)
    if (url.endsWith('/insight')) return json({ insight: 'All good.', model: 'llama-3.3-70b-versatile', _body: opts.body })
    throw new Error(`unexpected ${url}`)
  })
}

const renderPanel = () => render(<AINarrative datasetId="d1" filename="d.csv" schema={[]} onClose={() => {}} />)

describe('AINarrative providers', () => {
  beforeEach(() => { apiFetch.mockReset() })

  it('defaults to free hosted AI and hides the unreachable local Ollama option', async () => {
    mockStatus({ running: false, hosted: { available: true, model: 'llama-3.3-70b-versatile', daily_limit: 15, remaining: 15 } })
    renderPanel()
    const hosted = await screen.findByRole('button', { name: 'edaverse AI' })
    expect(hosted.className).toContain('active')
    expect(screen.queryByRole('button', { name: 'Local (Ollama)' })).toBeNull()
    expect(screen.getByText(/15 of 15 requests left today/)).toBeTruthy()
    expect(screen.queryByPlaceholderText(/API key/)).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Generate insight report' }))
    await screen.findByText('All good.')
    const call = apiFetch.mock.calls.find(([url]) => url.endsWith('/insight'))
    expect(JSON.parse(call[1].body)).toEqual({ provider: 'hosted', model: null, api_key: null })
  })

  it('falls back to bring-your-own-key Groq when hosted AI is not configured', async () => {
    mockStatus({ running: false, hosted: { available: false } })
    renderPanel()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Groq' }).className).toContain('active'))
    expect(screen.queryByRole('button', { name: 'edaverse AI' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Local (Ollama)' })).toBeNull()
    expect(screen.getByPlaceholderText('Paste your Groq API key')).toBeTruthy()
  })

  it('tells the visitor when the free daily allowance is used up', async () => {
    mockStatus({ running: false, hosted: { available: true, model: 'm', daily_limit: 15, remaining: 0 } })
    renderPanel()
    expect(await screen.findByText(/used today's free requests/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Generate insight report' }).disabled).toBe(true)
  })
})
