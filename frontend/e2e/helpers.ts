import type { Page } from '@playwright/test'

export interface Location {
  lat: number
  lng: number
}

/** Stands in for the real GET /geocode -> Nominatim call, which this
 * sandbox's own network policy blocks outright (see
 * backend/app/geocoding.py's own docstring -- the backend's own test suite
 * mocks the same HTTP call for the same reason). Maps an exact place-name
 * string to a location; anything else 404s the same way a real unrecognized
 * place would, so a typo in a test is caught here instead of silently
 * "working" against the wrong place. */
export async function mockGeocode(page: Page, places: Record<string, Location>): Promise<void> {
  await page.route('**/geocode?*', async (route) => {
    const url = new URL(route.request().url())
    const query = url.searchParams.get('q') ?? ''
    const location = places[query]
    if (location) {
      await route.fulfill({ status: 200, json: location })
    } else {
      await route.fulfill({ status: 404, json: { detail: `no match for "${query}"` } })
    }
  })
}

export interface OneOffRideDetails {
  name: string
  contact: string
  originQuery: string
  destinationQuery: string
  /** "YYYY-MM-DDTHH:mm", local datetime-local format. */
  earliestDeparture: string
  latestDeparture: string
  seats?: number
}

/** Drives Post a ride's full two-step flow for a one-off trip (the schedule
 * kind docs/BUILD_PLAN.md's own matching example and this suite's match
 * test both use) and returns the posted request's id, read off the success
 * screen's "My request" link -- the one place that id is ever shown. Assumes
 * `mockGeocode` has already been called with both place names used here. */
export async function postOneOffRide(page: Page, details: OneOffRideDetails): Promise<string> {
  await page.goto('/post')
  await page.getByLabel('Your name').fill(details.name)
  await page.getByLabel(/^Contact/).fill(details.contact)

  await page.getByTestId('origin').getByLabel('Pickup location').fill(details.originQuery)
  await page.getByTestId('origin').getByRole('button', { name: 'Find location' }).click()
  await page.getByTestId('origin').getByText('Located').waitFor()

  await page.getByTestId('destination').getByLabel('Destination').fill(details.destinationQuery)
  await page.getByTestId('destination').getByRole('button', { name: 'Find location' }).click()
  await page.getByTestId('destination').getByText('Located').waitFor()

  await page.getByLabel('Earliest you can leave').fill(details.earliestDeparture)
  await page.getByLabel('Latest you can leave').fill(details.latestDeparture)

  if (details.seats !== undefined) {
    await page.getByLabel('Seats needed').fill(String(details.seats))
  }

  await page.getByRole('button', { name: 'Continue to review' }).click()
  await page.getByRole('button', { name: 'Post this ride' }).click()

  const link = page.getByRole('link', { name: "See your request's status" })
  await link.waitFor()
  const href = await link.getAttribute('href')
  if (!href) {
    throw new Error('success screen rendered without a /mine/<id> link')
  }
  return href.replace('/mine/', '')
}

/** Spreads a salt pseudo-randomly into [0, 1) -- Math.random() would do the
 * same job but isn't reproducible from a single logged salt if a run ever
 * needs re-creating by hand. */
function hashToUnit(n: number): number {
  const x = Math.sin(n) * 10000
  return x - Math.floor(x)
}

/** An offset so this test run never lands in the same (or a neighboring,
 * see docs/MATCHING_ALGORITHM.md's bucketing step) H3 cell as another
 * worker running the same spec right now, *or* as a leftover open request
 * a previous run of this same spec left behind -- this suite has no
 * per-run database reset (there's no Phase 2 Compose stack yet to tear one
 * down and recreate), so leftover rows really do accumulate. A first
 * version of this offset moved both lat and lng by the *same* amount, which
 * only ever placed a point somewhere on one fixed line -- cheap to collide
 * with a handful of earlier runs' points on that same line. Hashing the
 * salt twice (lat and lng independently) spreads points across a real 2D
 * area instead, so collision chance stays negligible run over run. The ~4
 * degree range (lat and lng each) is about 270 miles -- vastly past the
 * 5-mile "close enough to share a pickup" radius the spatial-fit score
 * actually uses, which is the only thing that matters here. */
export function isolatedOrigin(base: Location, salt: number): Location {
  return {
    lat: base.lat + hashToUnit(salt) * 4,
    lng: base.lng + hashToUnit(salt + 1) * 4,
  }
}

/** A salt for isolatedOrigin, unique per test invocation (not just per
 * worker) -- see that function's own comment for why both parts matter. */
export function isolationSalt(parallelIndex: number): number {
  return Date.now() + parallelIndex * 104729
}
