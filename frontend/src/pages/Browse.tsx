import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ApiError, listOpenRequests } from '../api/client'
import type { RideRequestListItem } from '../api/types'
import styles from './Browse.module.css'

const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const

const SEAT_FILTERS = [
  { value: 'any', label: 'Any' },
  { value: '1', label: '1' },
  { value: '2', label: '2' },
  { value: '3', label: '3' },
  { value: '4+', label: '4+' },
] as const

function isRecurring(schedule: RideRequestListItem['schedule']): schedule is {
  weekdays: number[]
  earliest_departure_time: string
  latest_departure_time: string
} {
  return 'weekdays' in schedule
}

function formatSchedule(schedule: RideRequestListItem['schedule']): string {
  if (isRecurring(schedule)) {
    const days = schedule.weekdays.map((day) => DAY_NAMES[day] ?? day).join(', ')
    return `Recurring: ${days}, ${schedule.earliest_departure_time} - ${schedule.latest_departure_time}`
  }
  return `${schedule.earliest_departure} - ${schedule.latest_departure}`
}

/** The weekday(s) a request could actually depart on, 0=Mon..6=Sun -- used
 * only by this page's own day filter, never sent anywhere. A recurring
 * schedule can match several; a one-off has exactly one, read off its own
 * (already fuzzed, but fuzzing never crosses a day boundary -- see
 * backend/app/privacy.py's _shift_datetime clamping) earliest_departure. */
function scheduleWeekdays(schedule: RideRequestListItem['schedule']): number[] {
  if (isRecurring(schedule)) {
    return schedule.weekdays
  }
  // JS getDay() is 0=Sun..6=Sat; this page's own day filter uses 0=Mon..6=Sun
  // (same as the backend's RecurringSchedule.weekdays) for one filter to mean
  // the same day regardless of which kind of request it matches.
  const jsDay = new Date(schedule.earliest_departure).getDay()
  return [(jsDay + 6) % 7]
}

function matchesSeatFilter(seatsNeeded: number, filter: string): boolean {
  if (filter === 'any') return true
  if (filter === '4+') return seatsNeeded >= 4
  return seatsNeeded === Number(filter)
}

function statusClass(status: string): string {
  if (status === 'matched') return styles.statusMatched ?? ''
  if (status === 'expired' || status === 'cancelled') return styles.statusExpired ?? ''
  return styles.statusOpen ?? ''
}

export function Browse() {
  const [areaFilter, setAreaFilter] = useState('')
  const [dayFilter, setDayFilter] = useState('any')
  const [seatsFilter, setSeatsFilter] = useState('any')

  const { data, isPending, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['open-requests'],
    queryFn: ({ signal }) => listOpenRequests(signal),
  })

  const filtered = useMemo(() => {
    if (!data) return []
    const area = areaFilter.trim().toLowerCase()
    return data.filter((request) => {
      if (area) {
        const haystack = `${request.origin_area} ${request.destination_area}`.toLowerCase()
        if (!haystack.includes(area)) return false
      }
      if (dayFilter !== 'any' && !scheduleWeekdays(request.schedule).includes(Number(dayFilter))) {
        return false
      }
      if (!matchesSeatFilter(request.seats_needed, seatsFilter)) return false
      return true
    })
  }, [data, areaFilter, dayFilter, seatsFilter])

  return (
    <div className={styles.page}>
      <h1>Open ride requests</h1>

      <form className={styles.filters} aria-label="Filter requests" onSubmit={(event) => event.preventDefault()}>
        <div className={styles.filterField}>
          <label htmlFor="areaFilter">Area</label>
          <input
            id="areaFilter"
            type="text"
            placeholder="e.g. Reston"
            value={areaFilter}
            onChange={(event) => setAreaFilter(event.target.value)}
          />
        </div>
        <div className={styles.filterField}>
          <label htmlFor="dayFilter">Day</label>
          <select id="dayFilter" value={dayFilter} onChange={(event) => setDayFilter(event.target.value)}>
            <option value="any">Any</option>
            {DAY_NAMES.map((name, index) => (
              <option key={name} value={index}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <div className={styles.filterField}>
          <label htmlFor="seatsFilter">Seats</label>
          <select id="seatsFilter" value={seatsFilter} onChange={(event) => setSeatsFilter(event.target.value)}>
            {SEAT_FILTERS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </form>

      {isPending ? (
        <p role="status">Loading open requests…</p>
      ) : isError ? (
        <div role="alert" className={styles.error}>
          <p>{error instanceof ApiError ? error.message : "Couldn't load open requests -- try again."}</p>
          <button type="button" onClick={() => void refetch()} disabled={isFetching}>
            {isFetching ? 'Retrying…' : 'Try again'}
          </button>
        </div>
      ) : !data || data.length === 0 ? (
        <p>
          No open requests yet -- <Link to="/post">post one</Link>.
        </p>
      ) : filtered.length === 0 ? (
        <p>No open requests match these filters.</p>
      ) : (
        <ul className={styles.list} aria-live="polite">
          {filtered.map((request, index) => (
            <li
              key={`${request.rider_id}-${request.posted_at}-${index}`}
              className={styles.card}
            >
              <div className={styles.cardHeader}>
                <span className={`${styles.status} ${statusClass(request.status)}`}>{request.status}</span>
                <span>
                  {request.rider_id} &middot; {request.seats_needed} seat
                  {request.seats_needed === 1 ? '' : 's'}
                </span>
              </div>
              <div className={styles.route}>
                {request.origin_area} &rarr; {request.destination_area}
              </div>
              <div className={styles.schedule}>{formatSchedule(request.schedule)}</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
