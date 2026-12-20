import { expect, test } from '@playwright/test'
import { isolatedOrigin, isolationSalt, mockGeocode, postOneOffRide } from './helpers'

// A base point inside the Virginia viewbox backend/app/geocoding.py's real
// Nominatim call is restricted to -- not that this spec ever calls it for
// real, but keeping fixtures plausible-looking is cheap and avoids a
// confusing coordinate if anyone reads a screenshot later.
const BASE_ORIGIN = { lat: 38.8462, lng: -77.3064 } // Fairfax
const BASE_DESTINATION = { lat: 38.95, lng: -77.3587 } // Reston

function futureWindow(hoursFromNow: number, windowHours: number) {
  const earliest = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000)
  const latest = new Date(earliest.getTime() + windowHours * 60 * 60 * 1000)
  const toLocal = (d: Date) => d.toISOString().slice(0, 16)
  return { earliest: toLocal(earliest), latest: toLocal(latest) }
}

test('posting a ride shows the coarse area, then the same request appears in Browse', async ({
  page,
}, testInfo) => {
  const salt = isolationSalt(testInfo.parallelIndex)
  const origin = isolatedOrigin(BASE_ORIGIN, salt)
  const destination = isolatedOrigin(BASE_DESTINATION, salt)
  const riderName = `E2E Poster ${testInfo.project.name} ${testInfo.workerIndex} ${Date.now()}`
  const { earliest, latest } = futureWindow(48, 2)

  await mockGeocode(page, {
    'Fairfax County Pkwy park and ride': origin,
    'Reston Town Center': destination,
  })

  const requestId = await postOneOffRide(page, {
    name: riderName,
    contact: 'rider@example.com',
    originQuery: 'Fairfax County Pkwy park and ride',
    destinationQuery: 'Reston Town Center',
    earliestDeparture: earliest,
    latestDeparture: latest,
    seats: 2,
  })
  expect(requestId).toMatch(/^[0-9a-f-]{36}$/)

  // Privacy rule from SCOPE.md, bound into the UI: the success screen shows
  // only the coarse area the backend computed -- an H3 cell id
  // (Location.coarse_cell(), backend/app/schemas.py), never the exact
  // coordinates just typed/looked up above.
  await expect(page.getByText('Everyone else will see it as', { exact: false })).toBeVisible()
  await expect(page.getByText(origin.lat.toString())).toHaveCount(0)
  await expect(page.getByText(destination.lat.toString())).toHaveCount(0)

  await page.goto('/browse')
  const cardHeader = page.getByText(riderName).locator('..')
  await expect(cardHeader).toBeVisible()
  await expect(cardHeader).toContainText('2 seats')
  await expect(cardHeader).toContainText('open')
})
