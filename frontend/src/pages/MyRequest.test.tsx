import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MyRequest } from './MyRequest'
import type { MyRequestStatus } from '../api/types'

// A minimal, controllable stand-in for the real WebSocket -- jsdom doesn't
// implement one, and even if it did, this page needs to drive open/message/
// close by hand to exercise registration and reconnect.
class MockWebSocket {
  static instances: MockWebSocket[] = []
  url: string
  sent: string[] = []
  private listeners: Record<string, Array<(event: unknown) => void>> = {}

  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }

  addEventListener(type: string, listener: (event: unknown) => void) {
    ;(this.listeners[type] ??= []).push(listener)
  }

  send(data: string) {
    this.sent.push(data)
  }

  close() {
    this.dispatch('close', {})
  }

  triggerOpen() {
    this.dispatch('open', {})
  }

  triggerMessage(body: unknown) {
    this.dispatch('message', { data: JSON.stringify(body) })
  }

  triggerClose() {
    this.dispatch('close', {})
  }

  private dispatch(type: string, event: unknown) {
    for (const listener of this.listeners[type] ?? []) {
      listener(event)
    }
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderMyRequest(id = 'req-1') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/mine/${id}`]}>
        <Routes>
          <Route path="/mine/:id" element={<MyRequest />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const waitingStatus: MyRequestStatus = { status: 'open', reveal: null }
const matchedStatus: MyRequestStatus = {
  status: 'matched',
  reveal: {
    id: 'req-2',
    rider_id: 'Sam',
    origin: { lat: 38.85, lng: -77.3 },
    destination: { lat: 38.9, lng: -77.6 },
    schedule: { earliest_departure: '2026-12-21T08:00:00', latest_departure: '2026-12-21T09:00:00' },
    seats_needed: 1,
    contact: 'sam@example.com',
    status: 'matched',
  },
}

describe('MyRequest', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    MockWebSocket.instances = []
    vi.stubGlobal('WebSocket', MockWebSocket)
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows a loading state before the first status arrives', () => {
    fetchMock.mockReturnValue(new Promise(() => {}))
    renderMyRequest()
    expect(screen.getByRole('status')).toHaveTextContent(/loading your request/i)
  })

  it('shows an error state with a retry button on a failed status fetch', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: "couldn't load your request -- try again" }, 503))
    renderMyRequest()
    expect(await screen.findByRole('alert')).toHaveTextContent(/couldn't load your request/i)
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
  })

  it('shows the waiting message and registers this request id on the socket', async () => {
    fetchMock.mockResolvedValue(jsonResponse(waitingStatus))
    renderMyRequest('req-1')

    expect(await screen.findByText(/waiting for a match/i)).toBeInTheDocument()
    expect(MockWebSocket.instances).toHaveLength(1)

    MockWebSocket.instances[0]?.triggerOpen()
    expect(MockWebSocket.instances[0]?.sent).toEqual([JSON.stringify({ request_id: 'req-1' })])
  })

  it('refetches and reveals the match once a MatchGroup naming this id arrives', async () => {
    let status = waitingStatus
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/mine')) {
        return Promise.resolve(jsonResponse(status))
      }
      return Promise.reject(new Error(`unexpected fetch in this test: ${url} ${init?.method ?? 'GET'}`))
    })
    renderMyRequest('req-1')
    await screen.findByText(/waiting for a match/i)

    status = matchedStatus
    MockWebSocket.instances[0]?.triggerMessage({ request_ids: ['req-1', 'req-2'], score: 0.9, reason: 'ok' })

    expect(await screen.findByText(/matched! your ride partner/i)).toBeInTheDocument()
    expect(screen.getByText('Sam')).toBeInTheDocument()
    expect(screen.getByText('sam@example.com')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /report a problem with this match/i })).toHaveAttribute(
      'href',
      '/report/req-2?reporter=req-1',
    )
  })

  it('ignores a MatchGroup that does not name this request', async () => {
    fetchMock.mockResolvedValue(jsonResponse(waitingStatus))
    renderMyRequest('req-1')
    await screen.findByText(/waiting for a match/i)
    const callsBefore = fetchMock.mock.calls.length

    MockWebSocket.instances[0]?.triggerMessage({ request_ids: ['req-9', 'req-8'], score: 0.5, reason: 'ok' })

    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(fetchMock.mock.calls.length).toBe(callsBefore)
    expect(screen.getByText(/waiting for a match/i)).toBeInTheDocument()
  })

  it('shows a cancelled message', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'cancelled', reveal: null }))
    renderMyRequest()
    expect(await screen.findByText(/you cancelled this request/i)).toBeInTheDocument()
  })

  it('shows an expired message', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'expired', reveal: null }))
    renderMyRequest()
    expect(await screen.findByText(/window has passed/i)).toBeInTheDocument()
  })

  it('shows a "connection lost, retrying" banner when the socket drops', async () => {
    fetchMock.mockResolvedValue(jsonResponse(waitingStatus))
    renderMyRequest()
    await screen.findByText(/waiting for a match/i)

    MockWebSocket.instances[0]?.triggerOpen()
    expect(screen.queryByText(/connection lost/i)).not.toBeInTheDocument()

    MockWebSocket.instances[0]?.triggerClose()
    expect(await screen.findByText(/connection lost -- retrying/i)).toBeInTheDocument()
  })

  it('cancels an open request after confirming', async () => {
    const user = userEvent.setup()
    let status = waitingStatus
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (init?.method === 'POST' && url.includes('/cancel')) {
        status = { status: 'cancelled', reveal: null }
        return Promise.resolve(jsonResponse({ id: 'req-1', status: 'cancelled' }))
      }
      if (url.includes('/mine')) {
        return Promise.resolve(jsonResponse(status))
      }
      return Promise.reject(new Error(`unexpected fetch in this test: ${url}`))
    })
    renderMyRequest('req-1')
    await screen.findByText(/waiting for a match/i)

    await user.click(screen.getByRole('button', { name: /^cancel this request$/i }))
    expect(screen.getByText(/can't undo this/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /yes, cancel/i }))

    expect(await screen.findByText(/you cancelled this request/i)).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /cancel this request/i })).not.toBeInTheDocument()
    })
  })

  it('backs out of the cancel confirmation without cancelling', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValue(jsonResponse(waitingStatus))
    renderMyRequest()
    await screen.findByText(/waiting for a match/i)

    await user.click(screen.getByRole('button', { name: /^cancel this request$/i }))
    await user.click(screen.getByRole('button', { name: /no, keep it/i }))

    expect(screen.queryByText(/can't undo this/i)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^cancel this request$/i })).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toBe(
      false,
    )
  })
})
