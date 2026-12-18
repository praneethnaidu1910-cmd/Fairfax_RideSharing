import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PostRide } from './PostRide'

function renderPostRide() {
  const queryClient = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <PostRide />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

async function fillRequiredBasics(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/your name/i), 'Priya')
  await user.type(screen.getByLabelText(/contact/i), 'priya@example.com')
}

async function lookUpLocation(
  user: ReturnType<typeof userEvent.setup>,
  testId: 'origin' | 'destination',
  place: string,
) {
  const field = screen.getByTestId(testId)
  const input = within(field).getByRole('textbox')
  await user.type(input, place)
  await user.click(within(field).getByRole('button', { name: /find location/i }))
  await within(field).findByText('✓ Located')
}

describe('PostRide', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/geocode')) {
        if (url.includes('nowhere')) {
          return Promise.resolve(jsonResponse({ detail: 'no match for that place' }, 404))
        }
        return Promise.resolve(jsonResponse({ lat: 38.85, lng: -77.3 }))
      }
      if (url.includes('/requests')) {
        return Promise.resolve(
          jsonResponse(
            {
              id: 'req-123',
              rider_id: 'Priya',
              origin_area: 'Fairfax area',
              destination_area: 'Reston area',
              schedule: { earliest_departure: '2026-12-20T08:00:00', latest_departure: '2026-12-20T09:00:00' },
              seats_needed: 1,
              status: 'open',
              posted_at: '2026-12-18T00:00:00',
            },
            201,
          ),
        )
      }
      return Promise.reject(new Error(`unexpected fetch to ${url}`))
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('requires the name, contact and both locations before continuing', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await user.click(screen.getByRole('button', { name: /continue to review/i }))

    expect(await screen.findByText(/enter your name/i)).toBeInTheDocument()
    expect(screen.getByText(/enter a phone number, email or whatsapp handle/i)).toBeInTheDocument()
    expect(screen.getByText(/enter a pickup location/i)).toBeInTheDocument()
    expect(screen.getByText(/enter a destination/i)).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('requires a successful lookup, not just typed text, before continuing', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await user.type(screen.getByLabelText(/pickup location/i), 'Fairfax Corner')
    await user.type(screen.getByLabelText(/destination/i), 'Reston Town Center')
    await user.type(screen.getByLabelText(/earliest you can leave/i), '2026-12-20T08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '2026-12-20T09:00')

    await user.click(screen.getByRole('button', { name: /continue to review/i }))

    expect(await screen.findAllByText(/look up this place before continuing/i)).toHaveLength(2)
  })

  it('shows a clear error when a place can\u2019t be found', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await user.type(screen.getByLabelText(/pickup location/i), 'nowhere special')
    await user.click(
      within(screen.getByLabelText(/pickup location/i).closest('div')!).getByRole('button', {
        name: /find location/i,
      }),
    )

    expect(await screen.findByText(/no match for that place/i)).toBeInTheDocument()
  })

  it('posts a one-off ride and shows the areas others will see', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await lookUpLocation(user, 'origin', 'Fairfax Corner')
    await lookUpLocation(user, 'destination', 'Reston Town Center')
    await user.type(screen.getByLabelText(/earliest you can leave/i), '2026-12-20T08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '2026-12-20T09:00')

    await user.click(screen.getByRole('button', { name: /continue to review/i }))

    expect(await screen.findByText(/step 2 of 2/i)).toBeInTheDocument()
    expect(screen.getByText('Fairfax Corner')).toBeInTheDocument()
    expect(screen.getByText('Reston Town Center')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /post this ride/i }))

    expect(await screen.findByText(/your ride request is posted/i)).toBeInTheDocument()
    expect(screen.getByText('Fairfax area')).toBeInTheDocument()
    expect(screen.getByText('Reston area')).toBeInTheDocument()
    expect(screen.getByText('req-123')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /see your request's status/i })).toHaveAttribute(
      'href',
      '/mine/req-123',
    )

    const requestsCall = fetchMock.mock.calls.find((call) =>
      String(call[0]).includes('/requests'),
    )
    expect(requestsCall).toBeDefined()
    const body: unknown = JSON.parse((requestsCall![1] as RequestInit).body as string)
    expect(body).toMatchObject({
      rider_id: 'Priya',
      contact: 'priya@example.com',
      origin: { lat: 38.85, lng: -77.3 },
      destination: { lat: 38.85, lng: -77.3 },
      schedule: {
        earliest_departure: '2026-12-20T08:00',
        latest_departure: '2026-12-20T09:00',
      },
      seats_needed: 1,
    })
  })

  it('requires at least one weekday for a recurring commute', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await lookUpLocation(user, 'origin', 'Fairfax Corner')
    await lookUpLocation(user, 'destination', 'Reston Town Center')
    await user.click(screen.getByRole('radio', { name: /recurring commute/i }))
    await user.type(screen.getByLabelText(/earliest you can leave/i), '08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '09:00')

    await user.click(screen.getByRole('button', { name: /continue to review/i }))

    expect(await screen.findByText(/pick at least one day/i)).toBeInTheDocument()
  })

  it('posts a recurring commute with the picked weekdays', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await lookUpLocation(user, 'origin', 'Fairfax Corner')
    await lookUpLocation(user, 'destination', 'Reston Town Center')
    await user.click(screen.getByRole('radio', { name: /recurring commute/i }))
    await user.click(screen.getByRole('checkbox', { name: 'Monday' }))
    await user.click(screen.getByRole('checkbox', { name: 'Wednesday' }))
    await user.type(screen.getByLabelText(/earliest you can leave/i), '08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '09:00')

    await user.click(screen.getByRole('button', { name: /continue to review/i }))
    expect(await screen.findByText(/monday, wednesday/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /post this ride/i }))
    await screen.findByText(/your ride request is posted/i)

    const requestsCall = fetchMock.mock.calls.find((call) =>
      String(call[0]).includes('/requests'),
    )
    const body: unknown = JSON.parse((requestsCall![1] as RequestInit).body as string)
    expect(body).toMatchObject({
      schedule: {
        weekdays: [0, 2],
        earliest_departure_time: '08:00',
        latest_departure_time: '09:00',
      },
    })
  })

  it('shows a plain-language error if posting fails, without losing the entered data', async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/geocode')) {
        return Promise.resolve(jsonResponse({ lat: 38.85, lng: -77.3 }))
      }
      return Promise.resolve(jsonResponse({ detail: 'seats_needed must be at least 1' }, 422))
    })

    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await lookUpLocation(user, 'origin', 'Fairfax Corner')
    await lookUpLocation(user, 'destination', 'Reston Town Center')
    await user.type(screen.getByLabelText(/earliest you can leave/i), '2026-12-20T08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '2026-12-20T09:00')
    await user.click(screen.getByRole('button', { name: /continue to review/i }))
    await user.click(screen.getByRole('button', { name: /post this ride/i }))

    expect(await screen.findByText(/seats_needed must be at least 1/i)).toBeInTheDocument()
    // Still on the review step with the entered data intact, not reset.
    expect(screen.getByText('Fairfax Corner')).toBeInTheDocument()
  })

  it('lets a rider edit their answers before posting', async () => {
    const user = userEvent.setup()
    renderPostRide()

    await fillRequiredBasics(user)
    await lookUpLocation(user, 'origin', 'Fairfax Corner')
    await lookUpLocation(user, 'destination', 'Reston Town Center')
    await user.type(screen.getByLabelText(/earliest you can leave/i), '2026-12-20T08:00')
    await user.type(screen.getByLabelText(/latest you can leave/i), '2026-12-20T09:00')
    await user.click(screen.getByRole('button', { name: /continue to review/i }))

    await user.click(screen.getByRole('button', { name: /^edit$/i }))

    expect(await screen.findByText(/step 1 of 2/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/your name/i)).toHaveValue('Priya')

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter((call) => String(call[0]).includes('/requests'))).toHaveLength(0)
    })
  })
})
