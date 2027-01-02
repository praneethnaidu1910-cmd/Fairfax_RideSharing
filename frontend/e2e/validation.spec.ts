import { expect, test } from '@playwright/test'

// docs/BUILD_PLAN.md's Phase 1 Playwright scenarios explicitly ask for "the
// validation errors," alongside post/browse/match/cancel. No backend calls
// happen here at all -- an empty submit never reaches fetch -- so this is
// the one spec in this suite that needs neither the real backend nor a
// geocode mock.
test('posting the form empty shows a plain-language error for every required field', async ({
  page,
}) => {
  await page.goto('/post')
  await page.getByRole('button', { name: 'Continue to review' }).click()

  // Each error is a plain <p role="alert">, not a labelled alert -- ARIA's
  // alert role takes its name from an explicit aria-label, never from its
  // own text content, so these are asserted by text, not accessible name.
  await expect(page.getByText('Enter your name.', { exact: true })).toBeVisible()
  await expect(
    page.getByText('Enter a phone number, email or WhatsApp handle.', { exact: true }),
  ).toBeVisible()
  await expect(page.getByText('Enter a pickup location.', { exact: true })).toBeVisible()
  await expect(page.getByText('Enter a destination.', { exact: true })).toBeVisible()
  await expect(page.getByText('Enter the earliest you can leave.', { exact: true })).toBeVisible()
  await expect(page.getByText('Enter the latest you can leave.', { exact: true })).toBeVisible()

  // Still on step 1 -- nothing was posted.
  await expect(page.getByText('Step 1 of 2: Trip details')).toBeVisible()
})

test('typing into a field clears its own empty-submit error', async ({ page }) => {
  await page.goto('/post')
  await page.getByRole('button', { name: 'Continue to review' }).click()
  await expect(page.getByText('Enter your name.', { exact: true })).toBeVisible()

  await page.getByLabel('Your name').fill('Riley')
  await expect(page.getByText('Enter your name.', { exact: true })).toHaveCount(0)
})
