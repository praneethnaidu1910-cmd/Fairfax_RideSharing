import type {
  AbuseReportCreate,
  Location,
  MyRequestStatus,
  RideRequestCreate,
  RideRequestListItem,
  RideRequestPublic,
} from './types'

// Empty by default: in dev, Vite's own server.proxy (vite.config.ts) forwards
// these same relative paths to the backend, so no origin needs hardcoding
// here. Phase 2 (containers) will have nginx do the same in front of the
// built app. Only set VITE_API_BASE_URL if the backend ever lives on a
// different origin than whatever serves this build.
const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? ''

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/** Pydantic's 422 detail is a list of {msg, ...}; a plain HTTPException's
 * detail (404/409/503) is just a string. Either way, pull out something a
 * rider can actually read instead of showing them raw JSON. */
function extractErrorMessage(body: unknown): string | undefined {
  if (body === null || typeof body !== 'object' || !('detail' in body)) {
    return undefined
  }
  const detail = (body as { detail: unknown }).detail
  if (typeof detail === 'string') {
    return detail
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first: unknown = detail[0]
    if (first !== null && typeof first === 'object' && 'msg' in first) {
      return String((first as { msg: unknown }).msg)
    }
  }
  return undefined
}

async function parseErrorResponse(
  response: Response,
  fallbackMessage: string,
): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null)
  return new ApiError(extractErrorMessage(body) ?? fallbackMessage, response.status)
}

/** GET /geocode -- turns a free-text place name into coordinates. Throws
 * ApiError on a 404 ("no match for that place") or a 503 (the geocoding
 * service itself is down); never guesses a location. */
export async function geocodePlace(query: string, signal?: AbortSignal): Promise<Location> {
  const response = await fetch(`${API_BASE_URL}/geocode?${new URLSearchParams({ q: query })}`, {
    signal,
  })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't look up that place -- try again")
  }
  return (await response.json()) as Location
}

/** GET /requests -- the open-requests list anyone can browse. Coarse
 * fields only, no id (see RideRequestListItem's own comment in types.ts
 * for why that omission is load-bearing). */
export async function listOpenRequests(signal?: AbortSignal): Promise<RideRequestListItem[]> {
  const response = await fetch(`${API_BASE_URL}/requests`, { signal })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't load open requests -- try again")
  }
  return (await response.json()) as RideRequestListItem[]
}

/** POST /requests -- posts a new ride request. */
export async function createRideRequest(
  payload: RideRequestCreate,
  signal?: AbortSignal,
): Promise<RideRequestPublic> {
  const response = await fetch(`${API_BASE_URL}/requests`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't post your ride -- try again")
  }
  return (await response.json()) as RideRequestPublic
}

/** GET /requests/{id}/mine -- the owner's own privileged status + reveal
 * read (never the coarse/public GET /requests/{id} shape; see
 * MyRequestStatus's own comment in types.ts for why a separate read is
 * needed at all). */
export async function getMyRequestStatus(
  requestId: string,
  signal?: AbortSignal,
): Promise<MyRequestStatus> {
  const response = await fetch(`${API_BASE_URL}/requests/${requestId}/mine`, { signal })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't load your request -- try again")
  }
  return (await response.json()) as MyRequestStatus
}

/** POST /requests/{id}/cancel -- withdraws an OPEN request. 409s (surfaced
 * as an ApiError) if it's already matched, expired or cancelled. */
export async function cancelRideRequest(
  requestId: string,
  signal?: AbortSignal,
): Promise<RideRequestPublic> {
  const response = await fetch(`${API_BASE_URL}/requests/${requestId}/cancel`, {
    method: 'POST',
    signal,
  })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't cancel this request -- try again")
  }
  return (await response.json()) as RideRequestPublic
}

/** POST /requests/{id}/report -- flags a problem with a specific request.
 * Durably stored server-side, never surfaced back in any response (the
 * backend has no matching GET), so the only feedback this gives a rider is
 * whether the write itself succeeded. */
export async function reportRideRequest(
  requestId: string,
  payload: AbuseReportCreate,
  signal?: AbortSignal,
): Promise<{ status: string }> {
  const response = await fetch(`${API_BASE_URL}/requests/${requestId}/report`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
  if (!response.ok) {
    throw await parseErrorResponse(response, "couldn't send your report -- try again")
  }
  return (await response.json()) as { status: string }
}

/** The WebSocket URL for /matches, same-origin as whatever's serving this
 * page -- relative, like every other call in this file, so Vite's dev
 * proxy (vite.config.ts, `ws: true`) and Phase 2's nginx both just work
 * with no separate env var. Exported as a function (not a constant) so
 * tests can see it's called with the right value without needing a real
 * `window.location`. */
export function matchesSocketUrl(): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${API_BASE_URL}/matches`
}
