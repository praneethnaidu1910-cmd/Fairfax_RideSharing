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
