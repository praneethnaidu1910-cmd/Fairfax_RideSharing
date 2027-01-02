import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { Query } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { ApiError, cancelRideRequest, getMyRequestStatus, matchesSocketUrl } from '../api/client'
import type { MatchGroup, MyRequestStatus, Schedule } from '../api/types'
import { NotFound } from './NotFound'
import styles from './MyRequest.module.css'

// Mirrors app/static/live.js's own STATUS_POLL_INTERVAL_MS -- the fallback
// that catches a cancel/expiry/match this page's own tab didn't have an
// open WebSocket connection to witness live (see useMatchSocket below).
const STATUS_POLL_INTERVAL_MS = 5000

// Capped exponential backoff for the /matches WebSocket's own reconnect --
// nothing in app/static/live.js does this (it opens the socket once and
// never reconnects), but BUILD_PLAN's Phase 1 spec asks for it explicitly:
// a dropped connection (network blip, laptop sleep, a backgrounded tab)
// shouldn't silently stop delivering a match that could happen any minute.
const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000, 15000]

type ConnectionState = 'connecting' | 'open' | 'reconnecting'

/** Once a request's status can never change again, there's no more reason
 * to keep polling or holding a WebSocket open for it: cancel_request() only
 * ever cancels an OPEN request, an expired one-off window never un-expires,
 * and a matched request with its reveal already in hand has nothing left
 * to wait for. */
function isSettled(status: MyRequestStatus | undefined): boolean {
  if (!status) return false
  if (status.status === 'cancelled' || status.status === 'expired') return true
  return status.status === 'matched' && status.reveal !== null
}

/** Opens a WebSocket to /matches, registers this page's own request id the
 * moment it connects, and reconnects with backoff on any drop -- until
 * `enabled` goes false (the request settled, or this page unmounted).
 * Returns only a connection state for the "connection lost, retrying"
 * banner; the match itself is reported through `onMatch`, not state here,
 * so a message arriving between renders is never silently dropped. */
function useMatchSocket(
  requestId: string,
  enabled: boolean,
  onMatch: (match: MatchGroup) => void,
): ConnectionState {
  const [connectionState, setConnectionState] = useState<ConnectionState>('connecting')
  const onMatchRef = useRef(onMatch)
  useEffect(() => {
    onMatchRef.current = onMatch
  }, [onMatch])

  useEffect(() => {
    if (!enabled) {
      return
    }
    let stopped = false
    let socket: WebSocket | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let attempt = 0

    function connect() {
      if (stopped) {
        return
      }
      setConnectionState(attempt === 0 ? 'connecting' : 'reconnecting')
      socket = new WebSocket(matchesSocketUrl())

      socket.addEventListener('open', () => {
        attempt = 0
        setConnectionState('open')
        socket?.send(JSON.stringify({ request_id: requestId }))
      })

      socket.addEventListener('message', (event: MessageEvent<string>) => {
        const match = JSON.parse(event.data) as MatchGroup
        if (match.request_ids.includes(requestId)) {
          onMatchRef.current(match)
        }
      })

      // A real disconnect always reaches here (a normal close, a dropped
      // connection, or the 'error' event browsers fire right before it) --
      // no separate 'error' handler needed just to notice the drop.
      socket.addEventListener('close', () => {
        socket = null
        if (stopped) {
          return
        }
        const delay = RECONNECT_DELAYS_MS[Math.min(attempt, RECONNECT_DELAYS_MS.length - 1)]
        attempt += 1
        setConnectionState('reconnecting')
        reconnectTimer = setTimeout(connect, delay)
      })
    }

    connect()

    return () => {
      stopped = true
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer)
      }
      socket?.close()
    }
  }, [requestId, enabled])

  return connectionState
}

function formatSchedule(schedule: Schedule): string {
  if ('weekdays' in schedule) {
    const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const
    const days = schedule.weekdays.map((day) => DAY_NAMES[day] ?? day).join(', ')
    return `Recurring: ${days}, ${schedule.earliest_departure_time} - ${schedule.latest_departure_time}`
  }
  return `${schedule.earliest_departure} - ${schedule.latest_departure}`
}

export function MyRequest() {
  const { id } = useParams<{ id: string }>()
  const queryClient = useQueryClient()
  const [confirmingCancel, setConfirmingCancel] = useState(false)

  const { data, isPending, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['my-request-status', id],
    queryFn: ({ signal }) => getMyRequestStatus(id ?? '', signal),
    enabled: id !== undefined,
    refetchInterval: (query: Query<MyRequestStatus>) =>
      isSettled(query.state.data) ? false : STATUS_POLL_INTERVAL_MS,
  })

  const connectionState = useMatchSocket(id ?? '', id !== undefined && !isSettled(data), () => {
    void queryClient.invalidateQueries({ queryKey: ['my-request-status', id] })
  })

  const cancelMutation = useMutation({
    mutationFn: () => cancelRideRequest(id ?? ''),
    onSuccess: () => {
      setConfirmingCancel(false)
      void queryClient.invalidateQueries({ queryKey: ['my-request-status', id] })
    },
  })

  if (id === undefined) {
    return <NotFound />
  }

  return (
    <div className={styles.page}>
      <h1>Your ride request</h1>

      {connectionState === 'reconnecting' ? (
        <p className={styles.banner} role="status">
          Connection lost -- retrying…
        </p>
      ) : null}

      {isPending ? (
        <p role="status">Loading your request…</p>
      ) : isError ? (
        <div role="alert" className={styles.error}>
          <p>{error instanceof ApiError ? error.message : "Couldn't load your request -- try again."}</p>
          <button type="button" onClick={() => void refetch()} disabled={isFetching}>
            {isFetching ? 'Retrying…' : 'Try again'}
          </button>
        </div>
      ) : (
        <div aria-live="polite">
          {data.status === 'open' ? (
            <p>Waiting for a match… this page updates itself, no need to reload.</p>
          ) : data.status === 'cancelled' ? (
            <p>You cancelled this request -- it won't be matched.</p>
          ) : data.status === 'expired' ? (
            <p>This request's window has passed -- it won't be matched.</p>
          ) : data.status === 'matched' && data.reveal ? (
            <div className={styles.reveal}>
              <p>
                Matched! Your ride partner, <strong>{data.reveal.rider_id}</strong>:
              </p>
              <dl className={styles.summary}>
                <dt>Contact</dt>
                <dd>{data.reveal.contact}</dd>
                <dt>Pickup</dt>
                <dd>
                  {data.reveal.origin.lat}, {data.reveal.origin.lng}
                </dd>
                <dt>Dropoff</dt>
                <dd>
                  {data.reveal.destination.lat}, {data.reveal.destination.lng}
                </dd>
                <dt>Schedule</dt>
                <dd>{formatSchedule(data.reveal.schedule)}</dd>
              </dl>
              <p className={styles.reportLink}>
                <Link to={`/report/${data.reveal.id}?reporter=${id}`} className={styles.secondaryAction}>
                  Report a problem with this match
                </Link>
              </p>
            </div>
          ) : (
            <p>You've been matched -- reload this page to see your ride partner's details.</p>
          )}
        </div>
      )}

      {!isPending && !isError && data.status === 'open' ? (
        <div className={styles.cancelArea}>
          {cancelMutation.error ? (
            <p className={styles.error} role="alert">
              {cancelMutation.error instanceof ApiError
                ? cancelMutation.error.message
                : "Couldn't cancel this request -- try again."}
            </p>
          ) : null}
          {confirmingCancel ? (
            <div className={styles.confirmRow} role="alert">
              <p>Cancel this request? You can't undo this.</p>
              <button
                type="button"
                className={styles.dangerAction}
                onClick={() => cancelMutation.mutate()}
                disabled={cancelMutation.isPending}
              >
                {cancelMutation.isPending ? 'Cancelling…' : 'Yes, cancel'}
              </button>
              <button
                type="button"
                className={styles.secondaryAction}
                onClick={() => setConfirmingCancel(false)}
                disabled={cancelMutation.isPending}
              >
                No, keep it
              </button>
            </div>
          ) : (
            <button
              type="button"
              className={styles.secondaryAction}
              onClick={() => setConfirmingCancel(true)}
            >
              Cancel this request
            </button>
          )}
        </div>
      ) : null}
    </div>
  )
}
