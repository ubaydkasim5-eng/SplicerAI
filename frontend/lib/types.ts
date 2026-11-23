export type RiskLevel = "low" | "medium" | "high";
export type SpliceMode = "express" | "stopover";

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
  checked_bags?: number | null;
  /** Airports where this ticket connects, in order. */
  via?: string[];
  /** Every airline on the ticket, in flight order. */
  carriers?: Carrier[];
  /** Every flight on the ticket, in order. Empty when the source didn't say. */
  segments?: Segment[];
  /** Checked bag requested: reported_included | estimated | unknown. */
  bag_pricing?: "reported_included" | "estimated" | "unknown" | null;
  /** false: the source could not confirm this price. */
  price_verified?: boolean | null;
  /** When the source last saw this price (UTC). */
  observed_at?: string | null;
}

export interface Segment {
  flight_number: string;
  carrier_code: string;
  origin: string;
  destination: string;
  departs_at: string;
  arrives_at: string;
  departs_local: string;
  arrives_local: string;
  duration_minutes: number;
}

export interface Carrier {
  code: string;
  name: string;
}

export type VisaStatus = "ok" | "action" | "blocked" | "unknown";

export interface VisaCheck {
  status: VisaStatus;
  requirement: string | null;
  note: string;
}

export interface RiskAssessment {
  level: RiskLevel;
  score: number;
  buffer_minutes: number;
  on_time_rate: number;
  reasons: string[];
  /** Real-history chance of missing the connection (US flights only), 0..1. */
  miss_chance?: number | null;
  /** What that chance is based on, e.g. "AA1248 DFW-JFK, 1,180 flights, Sep 2025 to Aug 2026". */
  history?: string | null;
  /** Whole-trip grade, A (safest) to D. Shown instead of percentages. */
  grade?: "A" | "B" | "C" | "D" | null;
  /** Chance the whole trip works, 0..1. Kept for calibration; not displayed. */
  completion_chance?: number | null;
  /** Typical minutes the self-transfer takes. */
  transfer_minutes?: number | null;
  transfer_steps?: TransferStep[];
  /** Later ticket-2 flights within 24 h, if ticket 2 is missed. */
  recovery_options?: number | null;
  /** Weather or season note for the connection day. */
  weather?: string | null;
  /** What travellers see: safety out of 10, its colour and words (backend app/scores.py). */
  safety: number;
  safety_tone: Tone;
  safety_label: string;
}

/** Colour band for a 0-10 rating: green best, red worst. */
export type Tone = "green" | "lime" | "amber" | "red";

export interface TransferStep {
  label: string;
  minutes: number;
  slow_minutes: number;
}

export interface Itinerary {
  id: string;
  mode: SpliceMode;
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
  stop_nights: number;
  stop_label: string;
  service_fee: number;
  savings_after_fee: number;
  fx_converted: boolean;
  visa: VisaCheck | null;
  notices: string[];
  /** Return searches: savings above are whole-trip figures. */
  trip: TripContext | null;
  convenience?: ConvenienceScore | null;
  /** How this split gets its price: "Leaves from Dallas Love Field (DAL)", "Positioning flight to…". */
  tricks?: string[];
  /** Real saving after the risk, hassle and extra time are priced in (backend app/value.py). */
  value?: ValueBreakdown | null;
}

export interface ValueBreakdown {
  saving: number;
  risk_cost: number;
  hassle_cost: number;
  time_cost: number;
  real_saving: number;
  /** Ticket price plus risk and hassle costs: what "Best overall" ranks by, with time. */
  effective_price: number;
}

/** How much hassle a splice adds vs the regular ticket (backend app/convenience.py). */
export interface ConvenienceScore {
  score: number;
  label: "Easy" | "Manageable" | "Tiring" | "Hard";
  extra_minutes: number;
  saving_per_extra_hour: number | null;
  factors: { label: string; points: number }[];
  model: string;
  /** Out of 10, and its colour band. */
  ease: number;
  ease_tone: Tone;
  /** A same-day split with the night spent in the airport. */
  airport_night?: boolean;
  time_points?: number;
}

export interface TripContext {
  baseline: number;
  baseline_kind: "round_trip" | "one_ways";
  other_direction: number;
  other_kind: "one_way" | "split";
  other_fee: number;
  total: number;
}

export interface TripFare {
  id: string;
  price: number;
  currency: string;
  outbound: FlightOffer;
  inbound: FlightOffer;
  source: string;
}

export interface TripSummary {
  currency: string;
  round_trip: TripFare | null;
  one_ways_total: number | null;
  baseline: number | null;
  baseline_kind: "round_trip" | "one_ways" | null;
  best_total: number | null;
  best_outbound: "one_way" | "split" | null;
  best_inbound: "one_way" | "split" | null;
  savings: number;
  fees: number;
  best_split_total: number | null;
  fee_per_split: number;
  best_round_trip_split: number | null;
  verdict: "split" | "round_trip_split" | "round_trip" | "one_ways" | "no_fares";
  message: string;
  hidden_not_cheaper: number;
  links: BookingLink[];
}

export interface Waypoint {
  airport: Airport;
  cross_track_km: number;
  weekly_frequency: number | null;
  detour_ratio: number;
  traffic_score: number;
  selected_by: "fare_memory" | "route_map" | "corridor" | "hub" | "exploration";
  estimated_total_usd: number | null;
  priced: boolean;
}

export interface DirectionResult {
  origin: Airport;
  destination: Airport;
  date: string;
  distance_km: number;
  baseline: FlightOffer | null;
  /** Where to buy the regular ticket. */
  baseline_links: BookingLink[];
  /** Other regular tickets from the same search: nonstop, fastest, next cheapest. */
  alternatives: RegularOption[];
  waypoints_considered: Waypoint[];
  combinations_evaluated: number;
  itineraries: Itinerary[];
  stop_options: StopOption[];
  provider_requests: number;
  hidden_by_visa: number;
}

export interface RegularOption {
  tag: string;
  flight: FlightOffer;
}

export interface StopOption {
  nights: number;
  label: string;
  count: number;
  best_savings: number;
  best_spliced_price: number;
  currency: string;
}

/** The regular fares only, fetched first. */
export interface QuickFares {
  outbound: FlightOffer | null;
  inbound: FlightOffer | null;
  round_trip: TripFare | null;
}

export interface SearchResponse {
  outbound: DirectionResult;
  inbound: DirectionResult | null;
  trip: TripSummary | null;
  round_trip_splits: RoundTripSplice[];
  price_hints: PriceHint[];
  meta: {
    prices_checked_at?: string | null;
    inventory_source: string;
    waypoint_source: string;
    on_time_source: string;
    generated_at: string;
    fx_source: string;
    fare_memory_observations: number;
    search_id: string | null;
  };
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

/** A cached fare seen on another site that beats our live price: a lead, not bookable. */
export interface PriceHint {
  route: string;
  label: string;
  price: number;
  currency: string;
  live_price: number | null;
  airline: string | null;
  departs_on: string | null;
  returns_on: string | null;
  source: string;
  url: string | null;
}

export interface SearchParams {
  origin: string;
  destination: string;
  departure_date: string;
  return_date?: string;
  stopover_mode: boolean;
  passengers: number;
  nationality?: string;
  /** Stop lengths to search: 0 same day, 1 next day. Omitted = both. */
  stop_nights?: number[];
  /** Price every ticket with one checked bag per traveller. */
  checked_bag?: boolean;
  /** Flexible dates: show a grid of regular fares for +/- this many days. */
  flex_days?: number;
  /** Also fly from / to other airports in each end's metro area. */
  nearby?: boolean;
}

export interface SellerOffer {
  name: string;
  kind: "airline" | "third_party" | string;
  price: number | null;
  currency: string;
  url: string;
  /** The link opens these exact flights (not a results page). */
  exact: boolean;
  fare_name?: string | null;
}

export interface SellerCheck {
  offer_id: string;
  search_price: number | null;
  currency: string;
  sellers: SellerOffer[];
  cheapest: SellerOffer | null;
  saving: number;
  expired: boolean;
  message?: string | null;
}

export interface GridCell {
  departure_date: string;
  return_date: string | null;
  price: number | null;
  currency: string;
}

export interface FareGrid {
  departure_dates: string[];
  return_dates: string[];
  cells: GridCell[];
  cheapest: GridCell | null;
  requests: number;
}

export interface BookingLink {
  provider_name: string;
  url: string;
  provider_type: string | null;
}

export interface UnlockResult {
  status: "unlocked" | "payment_declined";
  fee_charged: number;
  currency: string;
  payment_reference: string | null;
  legs: { offer: FlightOffer; links: BookingLink[] }[];
  message: string;
  warnings: string[];
  /** Private id for the trip check-in page, /trip/<id>. */
  trip_id?: string | null;
}

export type TripStepName = "landed" | "passport_done" | "bags_done" | "at_departures" | "through_security";
export type TripOutcome =
  | "completed"
  | "missed_connection"
  | "ticket1_cancelled"
  | "ticket2_cancelled"
  | "entry_refused"
  | "other";

export interface TripAlert {
  at: number;
  severity: "broken" | "tight" | "changed";
  kind: string;
  message: string;
  options: string[];
}

export interface StopoverKit {
  kind: "same_day" | "overnight_airport" | "next_day";
  hub: string;
  city: string;
  nights: number;
  free_minutes: number;
  entry: { status: string; note: string; verified?: string };
  timeline: { label: string; at: string; note?: string }[];
  hotel: { advice: string; nights: number; search_url: string } | null;
  bags: string | null;
  facts: Record<string, string> | null;
  checklist: string[];
}

export interface WatchView {
  id: string;
  origin: string;
  destination: string;
  depart_on: string;
  min_saving: number;
  active: boolean;
  checks: number;
  alerts_sent: number;
  last_saving: number | null;
}

export interface TripLeg {
  id: string;
  origin: string;
  destination: string;
  flight_number: string;
  carrier_code: string;
  carrier_name: string;
  departs_at: string;
  arrives_at: string;
  departs_local: string;
  arrives_local: string;
}

export interface TripView {
  id: string;
  origin: string;
  hub: string;
  destination: string;
  legs: TripLeg[];
  checked_bag: boolean;
  grade: string | null;
  transfer_minutes: number | null;
  steps: { step: TripStepName; label: string; at: number | null }[];
  credit: number;
  credit_available: number;
  credit_needs_steps: number;
  outcome: TripOutcome | null;
  outcome_source: string | null;
  ask_outcome: boolean;
  nationality: string | null;
  international: boolean;
  has_email: boolean;
  stop_rating: number | null;
  alerts: TripAlert[];
  stopover: StopoverKit | null;
}

/** Two regular round trips: home ⇄ hub, and hub ⇄ destination inside it. */
export interface RoundTripSplice {
  id: string;
  hub: Airport;
  to_hub: TripFare;
  hub_to_destination: TripFare;
  total: number;
  currency: string;
  baseline: number;
  baseline_kind: "round_trip" | "one_ways";
  savings: number;
  savings_pct: number;
  outbound_layover_minutes: number;
  outbound_stop_label: string;
  return_layover_minutes: number;
  return_stop_label: string;
  mct_minutes: number;
  risk: RiskAssessment;
  /** Empty = exactly the dates asked for. */
  date_changes: string[];
  to_hub_links: BookingLink[];
  hub_to_destination_links: BookingLink[];
  notices: string[];
}
