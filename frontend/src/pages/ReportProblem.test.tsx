import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ReportProblem } from './ReportProblem'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderReportProblem(path = '/report/req-2?reporter=req-1') {
  const queryClient = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/report/:requestId" element={<ReportProblem />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ReportProblem', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('requires a non-blank reason before sending', async () => {
    const user = userEvent.setup()
    renderReportProblem()

    await user.click(screen.getByRole('button', { name: /send report/i }))

    expect(await screen.findByText(/describe what happened/i)).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('rejects a whitespace-only reason the same way', async () => {
    const user = userEvent.setup()
    renderReportProblem()

    await user.type(screen.getByLabelText(/what happened/i), '   ')
    await user.click(screen.getByRole('button', { name: /send report/i }))

    expect(await screen.findByText(/describe what happened/i)).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('sends the report with the reported id and reporter id, then confirms', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'received' }, 201))
    const user = userEvent.setup()
    renderReportProblem('/report/req-2?reporter=req-1')

    await user.type(screen.getByLabelText(/what happened/i), 'They never showed up.')
    await user.click(screen.getByRole('button', { name: /send report/i }))

    expect(await screen.findByRole('status')).toHaveTextContent(/report received/i)
    expect(screen.getByRole('link', { name: /back to your request/i })).toHaveAttribute(
      'href',
      '/mine/req-1',
    )

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/requests/req-2/report')
    expect(JSON.parse(init.body as string)).toEqual({
      reason: 'They never showed up.',
      reporter_request_id: 'req-1',
    })
  })

  it('omits reporter_request_id and links home when there is none', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'received' }, 201))
    const user = userEvent.setup()
    renderReportProblem('/report/req-2')

    await user.type(screen.getByLabelText(/what happened/i), 'Rude message in chat.')
    await user.click(screen.getByRole('button', { name: /send report/i }))

    expect(await screen.findByRole('link', { name: /back home/i })).toHaveAttribute('href', '/')

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(JSON.parse(init.body as string)).toEqual({ reason: 'Rude message in chat.' })
  })

  it('shows a plain-language error without losing what was typed', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'request not found' }, 404))
    const user = userEvent.setup()
    renderReportProblem('/report/req-404')

    await user.type(screen.getByLabelText(/what happened/i), 'Something is wrong.')
    await user.click(screen.getByRole('button', { name: /send report/i }))

    expect(await screen.findByText(/request not found/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/what happened/i)).toHaveValue('Something is wrong.')
  })
})
