export type RiskLevel = "low" | "medium" | "high";

export interface Airport {
  iata: string;
  name: string;
  city: string;
  country: string;
  lat: number;
  lon: number;
}

export interface FlightOffer {
  id: string;
  origin: string;
  destination: string;
  carrier_code: string;
  carrier_name: string;
  flight_number: string;
  departs_at: string;
  arrives_at: string;
  departs_local: string;
  arrives_local: string;
  duration_minutes: number;
  stops: number;
  price: number;
  currency: string;
  source: string;
}

export interface RiskAssessment {
  level: RiskLevel;
  score: number;
  buffer_minutes: number;
  on_time_rate: number;
  reasons: string[];
}

export interface Itinerary {
  id: string;
  waypoint: Airport;
  legs: FlightOffer[];
  layover_minutes: number;
  mct_minutes: number;
  total_duration_minutes: number;
  risk: RiskAssessment;
  direct_price: number;
  spliced_price: number;
  net_savings: number;
  savings_pct: number;
  protection_quote: { amount: number; currency: string } | null;
  currency: string;
}

export interface Waypoint {
  airport: Airport;
  cross_track_km: number;
  detour_ratio: number;
  traffic_score: number;
}

export interface DirectionResult {
  origin: Airport;
  destination: Airport;
  date: string;
  distance_km: number;
  baseline: FlightOffer | null;
  waypoints_considered: Waypoint[];
  combinations_evaluated: number;
  itineraries: Itinerary[];
}

export interface SearchResponse {
  outbound: DirectionResult;
  inbound: DirectionResult | null;
  meta: { inventory_source: string; waypoint_source: string; on_time_source: string; generated_at: string };
}

export interface BookingRecord {
  offer_id: string;
  status: string;
  order_id: string | null;
  booking_reference: string | null;
  error: string | null;
}

export interface CheckoutResult {
  status: "confirmed" | "rolled_back" | "rollback_incomplete" | "payment_declined";
  bookings: BookingRecord[];
  amount_charged: number;
  currency: string;
  payment_reference: string | null;
  protection_policy_id: string | null;
  warnings: string[];
  message: string;
}

export interface SearchParams {
  origin: string;
  destination: string;
  departure_date: string;
  return_date?: string;
  stopover_mode: boolean;
  passengers: number;
}
