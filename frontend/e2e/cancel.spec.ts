import { expect, test } from '@playwright/test'
import { isolatedOrigin, isolationSalt, mockGeocode, postOneOffRide } from './helpers'

// Far from post-and-browse.spec.ts's and match-and-reveal.spec.ts's own
// base points -- comfortably outside H3's bucketing neighborhood either
// way (docs/MATCHING_ALGORITHM.md) -- so this request never becomes an
// accidental match candidate for anyone else this suite posts concurrently.
const BASE_ORIGIN = { lat: 39.95, lng: -78.95 } // Winchester-ish
const BASE_DESTINATION = { lat: 39.85, lng: -78.5 }

function futureWindow(hoursFromNow: number, windowHours: number) {
  const earliest = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000)
  const latest = new Date(earliest.getTime() + windowHours * 60 * 60 * 1000)
  const toLocal = (d: Date) => d.toISOString().slice(0, 16)
  return { earliest: toLocal(earliest), latest: toLocal(latest) }
}

test('a rider can cancel their own open request, with a confirm step', async ({
  page,
}, testInfo) => {
  const salt = isolationSalt(testInfo.parallelIndex)
  const origin = isolatedOrigin(BASE_ORIGIN, salt)
  const destination = isolatedOrigin(BASE_DESTINATION, salt)
  const { earliest, latest } = futureWindow(72, 1)

  await mockGeocode(page, {
    'Winchester Amtrak-ish stand-in': origin,
    'Somewhere else entirely': destination,
  })

  const requestId = await postOneOffRide(page, {
    name: 'E2E Canceller',
    contact: 'canceller@example.com',
    originQuery: 'Winchester Amtrak-ish stand-in',
    destinationQuery: 'Somewhere else entirely',
    earliestDeparture: earliest,
    latestDeparture: latest,
  })

  await page.goto(`/mine/${requestId}`)
  await expect(page.getByText('Waiting for a match…', { exact: false })).toBeVisible()

  // "No, keep it" backs out without cancelling -- checked before the real
  // cancel, so a bug that always "confirms" regardless of which button was
  // clicked would still fail this test.
  await page.getByRole('button', { name: 'Cancel this request' }).click()
  await expect(page.getByText("Cancel this request? You can't undo this.")).toBeVisible()
  await page.getByRole('button', { name: 'No, keep it' }).click()
  await expect(page.getByText('Waiting for a match…', { exact: false })).toBeVisible()

  await page.getByRole('button', { name: 'Cancel this request' }).click()
  await page.getByRole('button', { name: 'Yes, cancel' }).click()

  await expect(page.getByText("You cancelled this request -- it won't be matched.")).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel this request' })).toHaveCount(0)
})
