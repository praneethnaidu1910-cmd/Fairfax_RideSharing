import { expect, test } from '@playwright/test'
import { isolatedOrigin, isolationSalt, mockGeocode, postOneOffRide } from './helpers'

// Identical for both riders within one test run (see isolatedOrigin's own
// comment for why that's still safe across workers/projects): same origin,
// same destination, same direction of travel, same departure window --
// the clearest possible compatibility score docs/MATCHING_ALGORITHM.md's
// spatial/directional/temporal scoring can produce, so this test is about
// the UI actually delivering and rendering a match, not about tuning the
// matcher's own thresholds (those are the backend's own test suite's job).
const BASE_ORIGIN = { lat: 38.95, lng: -77.49 } // Herndon-ish
const BASE_DESTINATION = { lat: 38.83, lng: -77.3 } // GMU-ish

function futureWindow(hoursFromNow: number, windowHours: number) {
  const earliest = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000)
  const latest = new Date(earliest.getTime() + windowHours * 60 * 60 * 1000)
  const toLocal = (d: Date) => d.toISOString().slice(0, 16)
  return { earliest: toLocal(earliest), latest: toLocal(latest) }
}

test('two riders going the same way at an overlapping time both see the match reveal', async ({
  browser,
}, testInfo) => {
  const salt = isolationSalt(testInfo.parallelIndex)
  const origin = isolatedOrigin(BASE_ORIGIN, salt)
  const destination = isolatedOrigin(BASE_DESTINATION, salt)
  const originQuery = 'Herndon Metro stand-in'
  const destinationQuery = 'GMU stand-in'
  const { earliest, latest } = futureWindow(96, 3)
  const tag = `${testInfo.project.name}-${testInfo.workerIndex}-${Date.now()}`
  const riderAName = `E2E Rider A ${tag}`
  const riderBName = `E2E Rider B ${tag}`

  // Two independent browser contexts -- not two tabs of one context -- so
  // each rider's /matches WebSocket connection and own page state are as
  // real-user-independent as this test can make them.
  const contextA = await browser.newContext()
  const contextB = await browser.newContext()
  const pageA = await contextA.newPage()
  const pageB = await contextB.newPage()

  try {
    await mockGeocode(pageA, { [originQuery]: origin, [destinationQuery]: destination })
    await mockGeocode(pageB, { [originQuery]: origin, [destinationQuery]: destination })

    const idA = await postOneOffRide(pageA, {
      name: riderAName,
      contact: 'rider-a@example.com',
      originQuery,
      destinationQuery,
      earliestDeparture: earliest,
      latestDeparture: latest,
    })
    const idB = await postOneOffRide(pageB, {
      name: riderBName,
      contact: 'rider-b@example.com',
      originQuery,
      destinationQuery,
      earliestDeparture: earliest,
      latestDeparture: latest,
    })

    await pageA.goto(`/mine/${idA}`)
    await pageB.goto(`/mine/${idB}`)

    // The live-matching pipeline (TASKS.md #5) runs in the background, and
    // each page both polls GET /requests/{id}/mine and listens on the
    // /matches WebSocket for it -- either path reveals the match, with no
    // manual reload, which is what's actually being tested here.
    await expect(pageA.getByText(`Matched! Your ride partner, ${riderBName}:`)).toBeVisible({
      timeout: 15_000,
    })
    await expect(pageB.getByText(`Matched! Your ride partner, ${riderAName}:`)).toBeVisible({
      timeout: 15_000,
    })

    // Each side's reveal shows the *other* rider's real contact -- the one
    // thing that's supposed to stay hidden until exactly this point.
    await expect(pageA.getByText('rider-b@example.com')).toBeVisible()
    await expect(pageB.getByText('rider-a@example.com')).toBeVisible()

    await expect(
      pageA.getByRole('link', { name: 'Report a problem with this match' }),
    ).toHaveAttribute('href', new RegExp(`^/report/${idB}\\?reporter=${idA}$`))
  } finally {
    await contextA.close()
    await contextB.close()
  }
})
