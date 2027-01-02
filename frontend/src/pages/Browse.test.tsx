import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Browse } from './Browse'
import type { RideRequestListItem } from '../api/types'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderBrowse() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <Browse />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const oneOff: RideRequestListItem = {
  rider_id: 'Priya',
  origin_area: 'Fairfax area',
  destination_area: 'Reston area',
  schedule: { earliest_departure: '2026-12-21T08:00:00', latest_departure: '2026-12-21T09:00:00' },
  seats_needed: 1,
  status: 'open',
  posted_at: '2026-12-18T00:00:00',
}

const recurring: RideRequestListItem = {
  rider_id: 'Sam',
  origin_area: 'Herndon area',
  destination_area: 'Tysons area',
  schedule: { weekdays: [0, 2, 4], earliest_departure_time: '07:30', latest_departure_time: '08:30' },
  seats_needed: 3,
  status: 'open',
  posted_at: '2026-12-17T00:00:00',
}

describe('Browse', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows a loading state before the list arrives', () => {
    fetchMock.mockReturnValue(new Promise(() => {}))
    renderBrowse()
    expect(screen.getByRole('status')).toHaveTextContent(/loading/i)
  })

  it('shows an empty state with a link to post when there are no open requests', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))
    renderBrowse()
    expect(await screen.findByText(/no open requests yet/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /post one/i })).toHaveAttribute('href', '/post')
  })

  it('shows an error state with a retry button on a failed fetch', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'couldn\'t load open requests -- try again' }, 503))
    renderBrowse()
    expect(await screen.findByRole('alert')).toHaveTextContent(/couldn't load open requests/i)
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
  })

  it('renders each open request as a card with area, direction, time window, seats and status', async () => {
    fetchMock.mockResolvedValue(jsonResponse([oneOff, recurring]))
    renderBrowse()

    expect(await screen.findByText(/fairfax area.*reston area/i)).toBeInTheDocument()
    expect(screen.getByText(/herndon area.*tysons area/i)).toBeInTheDocument()
    expect(screen.getByText(/priya/i)).toBeInTheDocument()
    expect(screen.getByText(/3 seats/i)).toBeInTheDocument()
    expect(screen.getByText(/mon, wed, fri/i)).toBeInTheDocument()
    expect(screen.getAllByText('open')).toHaveLength(2)
  })

  it('filters by area', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValue(jsonResponse([oneOff, recurring]))
    renderBrowse()
    await screen.findByText(/priya/i)

    await user.type(screen.getByLabelText(/area/i), 'herndon')

    expect(screen.queryByText(/priya/i)).not.toBeInTheDocument()
    expect(screen.getByText(/sam/i)).toBeInTheDocument()
  })

  it('filters by seats', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValue(jsonResponse([oneOff, recurring]))
    renderBrowse()
    await screen.findByText(/priya/i)

    await user.selectOptions(screen.getByLabelText(/seats/i), '1')

    expect(screen.getByText(/priya/i)).toBeInTheDocument()
    expect(screen.queryByText(/sam/i)).not.toBeInTheDocument()
  })

  it('says so when filters leave nothing', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValue(jsonResponse([oneOff]))
    renderBrowse()
    await screen.findByText(/priya/i)

    await user.type(screen.getByLabelText(/area/i), 'nowhere near this')

    await waitFor(() => {
      expect(screen.getByText(/no open requests match these filters/i)).toBeInTheDocument()
    })
  })
})
