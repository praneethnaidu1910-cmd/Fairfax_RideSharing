// Mirrors backend/app/schemas.py -- kept deliberately minimal (only the
// shapes the frontend actually sends or reads), not a full generated client.

export interface Location {
  lat: number
  lng: number
}

export interface OneOffSchedule {
  earliest_departure: string
  latest_departure: string
}

export interface RecurringSchedule {
  weekdays: number[]
  earliest_departure_time: string
  latest_departure_time: string
}

export type Schedule = OneOffSchedule | RecurringSchedule

export interface RideRequestCreate {
  rider_id: string
  origin: Location
  destination: Location
  schedule: Schedule
  seats_needed: number
  contact: string
}

export interface RideRequestPublic {
  id: string
  rider_id: string
  origin_area: string
  destination_area: string
  schedule: Schedule
  seats_needed: number
  status: string
  posted_at: string
}

// GET /requests/{id}?viewer_request_id=... when the viewer is the matched
// counterpart -- the full, precise shape (mirrors backend/app/schemas.py's
// RideRequest), never handed out except to that one matched party.
export interface RideRequestReveal {
  id: string
  rider_id: string
  origin: Location
  destination: Location
  schedule: Schedule
  seats_needed: number
  contact: string
  status: string
}

// GET /requests/{id}/mine -- the owner's own privileged status read
// (backend/app/router.py's get_own_request_status(), the JSON equivalent of
// the Jinja /mine/{id} page). `reveal` is only ever non-null once `status`
// is "matched" -- it's the counterpart's own RideRequestReveal, recovered
// this way because the public GET /requests/{id} never exposes
// matched_with to anyone, including the request's own owner.
export interface MyRequestStatus {
  status: string
  reveal: RideRequestReveal | null
}

// The one message shape the /matches WebSocket ever sends (mirrors
// backend/app/schemas.py's MatchGroup) -- never the reveal itself, just
// "these two request ids matched," which is the client's cue to go fetch
// GET /requests/{id}/mine for the actual reveal.
export interface MatchGroup {
  request_ids: string[]
  score: number
  reason: string
}

// POST /requests/{id}/report body (mirrors backend/app/schemas.py's
// AbuseReportCreate). `reporter_request_id` is optional -- the same no-login
// "proof of involvement" as elsewhere, but it's fine to omit: someone
// reporting a request they only saw in Browse never had one to begin with.
export interface AbuseReportCreate {
  reason: string
  reporter_request_id?: string
}

// GET /requests' shape -- the open-requests list anyone can browse.
// Deliberately has no `id` (see backend/app/schemas.py's
// RideRequestListItem docstring: that used to be a real, exploitable
// privacy hole, not a defense-in-depth nicety) -- never add one here to
// "match" RideRequestPublic without reading why first.
export interface RideRequestListItem {
  rider_id: string
  origin_area: string
  destination_area: string
  schedule: Schedule
  seats_needed: number
  status: string
  posted_at: string
}
