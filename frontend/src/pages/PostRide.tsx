import { useId, useState } from 'react'
import type { ChangeEvent, KeyboardEvent } from 'react'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { z } from 'zod'
import { ApiError, createRideRequest, geocodePlace } from '../api/client'
import type { RideRequestCreate, RideRequestPublic, Schedule } from '../api/types'
import styles from './PostRide.module.css'

const WEEKDAYS = [
  { value: '0', label: 'Monday' },
  { value: '1', label: 'Tuesday' },
  { value: '2', label: 'Wednesday' },
  { value: '3', label: 'Thursday' },
  { value: '4', label: 'Friday' },
  { value: '5', label: 'Saturday' },
  { value: '6', label: 'Sunday' },
] as const

// This form's own cap, not the backend's -- app/schemas.py's MAX_SEATS_NEEDED
// is the INTEGER column's real limit, far past what a real carpool ever
// needs. 50 just keeps a typo (one extra zero) from sailing through.
const MAX_SEATS_PER_FORM = 50

const postRideSchema = z
  .object({
    riderId: z.string().trim().min(1, 'Enter your name.').max(500, 'That name is too long.'),
    contact: z
      .string()
      .trim()
      .min(1, 'Enter a phone number, email or WhatsApp handle.')
      .max(500, 'That contact info is too long.'),
    originQuery: z.string().trim().min(1, 'Enter a pickup location.'),
    originLat: z.number().optional(),
    originLng: z.number().optional(),
    destinationQuery: z.string().trim().min(1, 'Enter a destination.'),
    destinationLat: z.number().optional(),
    destinationLng: z.number().optional(),
    seatsNeeded: z
      .number({ error: 'Enter how many seats you need.' })
      .int('Seats needed must be a whole number.')
      .min(1, 'You need at least 1 seat.')
      .max(MAX_SEATS_PER_FORM, 'That is more seats than this form supports -- get in touch directly.'),
    scheduleType: z.enum(['one_off', 'recurring']),
    earliestDeparture: z.string(),
    latestDeparture: z.string(),
    weekdays: z.array(z.string()),
    earliestTime: z.string(),
    latestTime: z.string(),
  })
  .superRefine((values, ctx) => {
    if (values.originLat === undefined || values.originLng === undefined) {
      ctx.addIssue({
        code: 'custom',
        path: ['originQuery'],
        message: 'Look up this place before continuing.',
      })
    }
    if (values.destinationLat === undefined || values.destinationLng === undefined) {
      ctx.addIssue({
        code: 'custom',
        path: ['destinationQuery'],
        message: 'Look up this place before continuing.',
      })
    }
    if (values.scheduleType === 'one_off') {
      if (!values.earliestDeparture) {
        ctx.addIssue({
          code: 'custom',
          path: ['earliestDeparture'],
          message: 'Enter the earliest you can leave.',
        })
      }
      if (!values.latestDeparture) {
        ctx.addIssue({
          code: 'custom',
          path: ['latestDeparture'],
          message: 'Enter the latest you can leave.',
        })
      }
      if (
        values.earliestDeparture &&
        values.latestDeparture &&
        values.latestDeparture < values.earliestDeparture
      ) {
        ctx.addIssue({
          code: 'custom',
          path: ['latestDeparture'],
          message: 'Latest departure must not be before earliest departure.',
        })
      }
    } else {
      if (values.weekdays.length === 0) {
        ctx.addIssue({ code: 'custom', path: ['weekdays'], message: 'Pick at least one day.' })
      }
      if (!values.earliestTime) {
        ctx.addIssue({
          code: 'custom',
          path: ['earliestTime'],
          message: 'Enter the earliest time you can leave.',
        })
      }
      if (!values.latestTime) {
        ctx.addIssue({
          code: 'custom',
          path: ['latestTime'],
          message: 'Enter the latest time you can leave.',
        })
      }
      if (values.earliestTime && values.latestTime && values.latestTime < values.earliestTime) {
        ctx.addIssue({
          code: 'custom',
          path: ['latestTime'],
          message: 'Latest departure must not be before earliest departure.',
        })
      }
    }
  })

type FormValues = z.infer<typeof postRideSchema>

const defaultValues: FormValues = {
  riderId: '',
  contact: '',
  originQuery: '',
  originLat: undefined,
  originLng: undefined,
  destinationQuery: '',
  destinationLat: undefined,
  destinationLng: undefined,
  seatsNeeded: 1,
  scheduleType: 'one_off',
  earliestDeparture: '',
  latestDeparture: '',
  weekdays: [],
  earliestTime: '',
  latestTime: '',
}

function buildSchedule(values: FormValues): Schedule {
  if (values.scheduleType === 'one_off') {
    return {
      earliest_departure: values.earliestDeparture,
      latest_departure: values.latestDeparture,
    }
  }
  return {
    weekdays: values.weekdays.map(Number),
    earliest_departure_time: values.earliestTime,
    latest_departure_time: values.latestTime,
  }
}

function buildPayload(values: FormValues): RideRequestCreate {
  if (values.originLat === undefined || values.originLng === undefined) {
    throw new Error('origin was not looked up -- this should never be reachable past validation')
  }
  if (values.destinationLat === undefined || values.destinationLng === undefined) {
    throw new Error(
      'destination was not looked up -- this should never be reachable past validation',
    )
  }
  return {
    rider_id: values.riderId.trim(),
    origin: { lat: values.originLat, lng: values.originLng },
    destination: { lat: values.destinationLat, lng: values.destinationLng },
    schedule: buildSchedule(values),
    seats_needed: values.seatsNeeded,
    contact: values.contact.trim(),
  }
}

function formatWeekdays(values: readonly string[]): string {
  const labelByValue = new Map<string, string>(WEEKDAYS.map((day) => [day.value, day.label]))
  const orderByLabel = new Map<string, number>(WEEKDAYS.map((day, index) => [day.label, index]))
  return values
    .map((value) => labelByValue.get(value) ?? value)
    .sort((a, b) => (orderByLabel.get(a) ?? 0) - (orderByLabel.get(b) ?? 0))
    .join(', ')
}

/** A text field backed by a /geocode lookup: typing changes `*Query`, but
 * nothing is considered "located" (and the form won't validate past it)
 * until the lookup button -- or Enter -- actually resolves it to
 * coordinates. Editing the text after a successful lookup clears those
 * coordinates again, so a stale lookup can never be submitted silently. */
function LocationField({
  idPrefix,
  label,
  queryValue,
  isResolved,
  isLooking,
  error,
  lookupError,
  onQueryChange,
  onLookup,
}: {
  idPrefix: string
  label: string
  queryValue: string
  isResolved: boolean
  isLooking: boolean
  error: string | undefined
  lookupError: string | undefined
  onQueryChange: (value: string) => void
  onLookup: () => void
}) {
  const inputId = `${idPrefix}-input`
  const errorId = `${idPrefix}-error`
  const statusId = `${idPrefix}-status`
  const describedBy = [error ? errorId : null, lookupError || isResolved ? statusId : null]
    .filter(Boolean)
    .join(' ')

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter') {
      event.preventDefault()
      onLookup()
    }
  }

  return (
    <div className={styles.field} data-testid={idPrefix}>
      <label htmlFor={inputId}>{label}</label>
      <div className={styles.locationRow}>
        <input
          id={inputId}
          type="text"
          value={queryValue}
          onChange={(event: ChangeEvent<HTMLInputElement>) => onQueryChange(event.target.value)}
          onKeyDown={handleKeyDown}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
          placeholder="e.g. Fairfax Corner, GMU, Reston Town Center"
        />
        <button type="button" onClick={onLookup} disabled={isLooking || queryValue.trim() === ''}>
          {isLooking ? 'Looking up…' : 'Find location'}
        </button>
      </div>
      {error ? (
        <p id={errorId} className={styles.error} role="alert">
          {error}
        </p>
      ) : null}
      {lookupError ? (
        <p id={statusId} className={styles.error} role="alert">
          {lookupError}
        </p>
      ) : isResolved ? (
        <p id={statusId} className={styles.resolved}>
          ✓ Located
        </p>
      ) : null}
    </div>
  )
}

export function PostRide() {
  const [step, setStep] = useState<'details' | 'review' | 'success'>('details')
  const [submitted, setSubmitted] = useState<RideRequestPublic | null>(null)
  const scheduleTypeLegendId = useId()
  const weekdaysLegendId = useId()

  const {
    register,
    handleSubmit,
    watch,
    setValue,
    getValues,
    formState: { errors },
  } = useForm<FormValues>({
    resolver: zodResolver(postRideSchema),
    defaultValues,
    mode: 'onBlur',
  })

  const originLookup = useMutation({
    mutationFn: (query: string) => geocodePlace(query),
    onSuccess: (location) => {
      setValue('originLat', location.lat, { shouldValidate: true })
      setValue('originLng', location.lng, { shouldValidate: true })
    },
  })
  const destinationLookup = useMutation({
    mutationFn: (query: string) => geocodePlace(query),
    onSuccess: (location) => {
      setValue('destinationLat', location.lat, { shouldValidate: true })
      setValue('destinationLng', location.lng, { shouldValidate: true })
    },
  })
  const submitMutation = useMutation({
    mutationFn: (payload: RideRequestCreate) => createRideRequest(payload),
    onSuccess: (result) => {
      setSubmitted(result)
      setStep('success')
    },
  })

  const scheduleType = watch('scheduleType')
  const originQuery = watch('originQuery')
  const destinationQuery = watch('destinationQuery')
  const originLat = watch('originLat')
  const destinationLat = watch('destinationLat')

  function clearOriginLocation() {
    if (originLat !== undefined) {
      setValue('originLat', undefined)
      setValue('originLng', undefined)
    }
    originLookup.reset()
  }

  function clearDestinationLocation() {
    if (destinationLat !== undefined) {
      setValue('destinationLat', undefined)
      setValue('destinationLng', undefined)
    }
    destinationLookup.reset()
  }

  function lookupOrigin() {
    const query = getValues('originQuery').trim()
    if (query) {
      originLookup.mutate(query)
    }
  }

  function lookupDestination() {
    const query = getValues('destinationQuery').trim()
    if (query) {
      destinationLookup.mutate(query)
    }
  }

  function goToReview(_values: FormValues) {
    setStep('review')
  }

  function postRide(values: FormValues) {
    submitMutation.mutate(buildPayload(values))
  }

  if (step === 'success' && submitted) {
    return (
      <div className={styles.page} role="status">
        <h1>Your ride request is posted</h1>
        <p>
          Everyone else will see it as <strong>{submitted.origin_area}</strong> to{' '}
          <strong>{submitted.destination_area}</strong> &mdash; your exact pickup, drop-off and
          contact details stay hidden until someone matches with you.
        </p>
        <p>
          <Link to={`/mine/${submitted.id}`} className={styles.primaryAction}>
            See your request's status
          </Link>
        </p>
        <p className={styles.hint}>
          Bookmark that link or keep this id somewhere safe: <code>{submitted.id}</code> -- there's
          no way to look it up again otherwise.
        </p>
      </div>
    )
  }

  return (
    <div className={styles.page}>
      <h1>Post a ride</h1>
      <p className={styles.stepIndicator} aria-live="polite">
        {step === 'details' ? 'Step 1 of 2: Trip details' : 'Step 2 of 2: Review and post'}
      </p>

      {step === 'details' ? (
        <form onSubmit={handleSubmit(goToReview)} noValidate>
          <div className={styles.field}>
            <label htmlFor="riderId">Your name</label>
            <input id="riderId" type="text" {...register('riderId')} aria-invalid={errors.riderId ? true : undefined} />
            {errors.riderId ? (
              <p className={styles.error} role="alert">
                {errors.riderId.message}
              </p>
            ) : null}
          </div>

          <div className={styles.field}>
            <label htmlFor="contact">Contact (phone, email or WhatsApp)</label>
            <input
              id="contact"
              type="text"
              {...register('contact')}
              aria-invalid={errors.contact ? true : undefined}
            />
            <p className={styles.hint}>
              Only shown to the person you're matched with -- never anyone else.
            </p>
            {errors.contact ? (
              <p className={styles.error} role="alert">
                {errors.contact.message}
              </p>
            ) : null}
          </div>

          <LocationField
            idPrefix="origin"
            label="Pickup location"
            queryValue={originQuery}
            isResolved={originLat !== undefined}
            isLooking={originLookup.isPending}
            error={errors.originQuery?.message}
            lookupError={originLookup.error instanceof ApiError ? originLookup.error.message : undefined}
            onQueryChange={(value) => {
              setValue('originQuery', value, { shouldValidate: true })
              clearOriginLocation()
            }}
            onLookup={lookupOrigin}
          />

          <LocationField
            idPrefix="destination"
            label="Destination"
            queryValue={destinationQuery}
            isResolved={destinationLat !== undefined}
            isLooking={destinationLookup.isPending}
            error={errors.destinationQuery?.message}
            lookupError={
              destinationLookup.error instanceof ApiError ? destinationLookup.error.message : undefined
            }
            onQueryChange={(value) => {
              setValue('destinationQuery', value, { shouldValidate: true })
              clearDestinationLocation()
            }}
            onLookup={lookupDestination}
          />

          <fieldset className={styles.fieldset}>
            <legend id={scheduleTypeLegendId}>Is this a one-off trip or a recurring commute?</legend>
            <label className={styles.radioLabel}>
              <input type="radio" value="one_off" {...register('scheduleType')} /> One-off trip
            </label>
            <label className={styles.radioLabel}>
              <input type="radio" value="recurring" {...register('scheduleType')} /> Recurring commute
            </label>
          </fieldset>

          {scheduleType === 'one_off' ? (
            <div className={styles.timeRow}>
              <div className={styles.field}>
                <label htmlFor="earliestDeparture">Earliest you can leave</label>
                <input
                  id="earliestDeparture"
                  type="datetime-local"
                  {...register('earliestDeparture')}
                  aria-invalid={errors.earliestDeparture ? true : undefined}
                />
                {errors.earliestDeparture ? (
                  <p className={styles.error} role="alert">
                    {errors.earliestDeparture.message}
                  </p>
                ) : null}
              </div>
              <div className={styles.field}>
                <label htmlFor="latestDeparture">Latest you can leave</label>
                <input
                  id="latestDeparture"
                  type="datetime-local"
                  {...register('latestDeparture')}
                  aria-invalid={errors.latestDeparture ? true : undefined}
                />
                {errors.latestDeparture ? (
                  <p className={styles.error} role="alert">
                    {errors.latestDeparture.message}
                  </p>
                ) : null}
              </div>
            </div>
          ) : (
            <>
              <fieldset className={styles.fieldset}>
                <legend id={weekdaysLegendId}>Which days?</legend>
                <div className={styles.weekdayGrid}>
                  {WEEKDAYS.map((day) => (
                    <label key={day.value} className={styles.checkboxLabel}>
                      <input type="checkbox" value={day.value} {...register('weekdays')} /> {day.label}
                    </label>
                  ))}
                </div>
                {errors.weekdays ? (
                  <p className={styles.error} role="alert">
                    {errors.weekdays.message}
                  </p>
                ) : null}
              </fieldset>
              <div className={styles.timeRow}>
                <div className={styles.field}>
                  <label htmlFor="earliestTime">Earliest you can leave</label>
                  <input
                    id="earliestTime"
                    type="time"
                    {...register('earliestTime')}
                    aria-invalid={errors.earliestTime ? true : undefined}
                  />
                  {errors.earliestTime ? (
                    <p className={styles.error} role="alert">
                      {errors.earliestTime.message}
                    </p>
                  ) : null}
                </div>
                <div className={styles.field}>
                  <label htmlFor="latestTime">Latest you can leave</label>
                  <input
                    id="latestTime"
                    type="time"
                    {...register('latestTime')}
                    aria-invalid={errors.latestTime ? true : undefined}
                  />
                  {errors.latestTime ? (
                    <p className={styles.error} role="alert">
                      {errors.latestTime.message}
                    </p>
                  ) : null}
                </div>
              </div>
            </>
          )}

          <div className={styles.field}>
            <label htmlFor="seatsNeeded">Seats needed</label>
            <input
              id="seatsNeeded"
              type="number"
              min={1}
              max={MAX_SEATS_PER_FORM}
              {...register('seatsNeeded', { valueAsNumber: true })}
              aria-invalid={errors.seatsNeeded ? true : undefined}
            />
            {errors.seatsNeeded ? (
              <p className={styles.error} role="alert">
                {errors.seatsNeeded.message}
              </p>
            ) : null}
          </div>

          <button type="submit" className={styles.primaryAction}>
            Continue to review
          </button>
        </form>
      ) : (
        <div>
          <dl className={styles.summary}>
            <dt>Name</dt>
            <dd>{getValues('riderId')}</dd>
            <dt>Contact</dt>
            <dd>{getValues('contact')}</dd>
            <dt>Pickup</dt>
            <dd>{getValues('originQuery')}</dd>
            <dt>Destination</dt>
            <dd>{getValues('destinationQuery')}</dd>
            <dt>Schedule</dt>
            <dd>
              {getValues('scheduleType') === 'one_off'
                ? `One-off, between ${getValues('earliestDeparture')} and ${getValues('latestDeparture')}`
                : `Every ${formatWeekdays(getValues('weekdays'))}, between ${getValues('earliestTime')} and ${getValues('latestTime')}`}
            </dd>
            <dt>Seats needed</dt>
            <dd>{getValues('seatsNeeded')}</dd>
          </dl>

          {submitMutation.error ? (
            <p className={styles.error} role="alert">
              {submitMutation.error instanceof ApiError
                ? submitMutation.error.message
                : "Something went wrong posting your ride -- try again."}
            </p>
          ) : null}

          <div className={styles.reviewActions}>
            <button type="button" className={styles.secondaryAction} onClick={() => setStep('details')}>
              Edit
            </button>
            <button
              type="button"
              className={styles.primaryAction}
              onClick={handleSubmit(postRide)}
              disabled={submitMutation.isPending}
            >
              {submitMutation.isPending ? 'Posting…' : 'Post this ride'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
