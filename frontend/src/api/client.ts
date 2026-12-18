import type { Location, RideRequestCreate, RideRequestListItem, RideRequestPublic } from './types'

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
