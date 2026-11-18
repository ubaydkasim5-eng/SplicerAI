# Splicer.ai

Flight routing and virtual-interlining engine. For a route A → B it finds busy airports along the
great-circle corridor, pairs two separate tickets (A → H, H → B) that leave enough time to connect,
scores the connection risk, and returns only the pairings that beat the regular single-ticket fare,
sorted by cash saved.

```
backend/   FastAPI routing + checkout engine (Python 3.9+)
frontend/  Next.js 15 (App Router, SSR) + Tailwind + shadcn/ui
```

## Run the backend

```bash
cd backend
pip install -r requirements.txt
python3 -m uvicorn app.main:app --reload --port 8000
```

With no environment variables it runs fully offline: simulated flight inventory (invented carriers,
deterministic prices) and an in-memory airport graph of 78 airports. Interactive docs: http://localhost:8000/docs

```bash
curl "localhost:8000/api/search?origin=JFK&destination=DEL&departure_date=2026-12-15"
python3 -m pytest -q
```

## Run the frontend

Requires Node.js 20+.

```bash
cd frontend
npm install
npm run dev        # http://localhost:3000, expects the backend on :8000
```

## API

| Method | Path | |
|---|---|---|
| GET/POST | `/api/search` | `origin`, `destination`, `departure_date`, optional `return_date`, `stopover_mode`, `passengers` |
| POST | `/api/checkout` | `leg_offer_ids[2]`, `passengers[]`, `payment_method`, `add_protection`, `idempotency_key` |
| GET | `/api/airports?q=` | airport lookup |
| GET | `/health` | which adapters are active |

## Modules

| Spec module | Code | Rule |
|---|---|---|
| A. Input & search controller | `app/main.py`, `app/models.py` | IATA normalised, dates validated, 422 on bad input |
| B. Corridor & waypoints | `app/geo.py`, `app/waypoints.py` | Bounding box around the sampled great circle → airports within the corridor half-width (25% of distance, 250–2500 km) and ≤ 1.40× detour. No fixed hub list: every airport competes on `traffic × e^(−extra detour ÷ 6%) × min(1, weekly flights on its thinner leg ÷ 21)`. When the route graph is known, an airport with no flights to either end is dropped |
| C. Temporal matching | `app/matching.py` | Leg 2 must depart after Leg 1 lands with layover ≥ MCT + 15 min, then fall in one of two windows, both evaluated on every search: **Same-Day Express** 4–8 h, or **Extended Stopover** 18–72 h. Layovers in between are dropped. Self-transfer MCT is 90/105/120 min by airport size, +30 min if a border is crossed |
| D. Risk badge | `app/risk.py` | `score = 60·min(1, buffer/120) + 40·on_time_rate`; ≥75 low, ≥50 medium, else high. Buffer < 30 min is always high; on-time < 65% is never low |
| E. Arbitrage | `app/arbitrage.py` | `S = C_dir − (Price(Leg 1) + Price(Leg 2))` in integer cents; `S ≤ 0` dropped; sorted by `S` descending; max 3 per waypoint and 20 overall per mode. Round trips splice each direction independently, so outbound and return can use different waypoints |
| F. Atomic checkout | `app/checkout.py` | Hold card → book both legs in parallel via worker queue → capture. Any failure cancels confirmed orders and voids the hold |

## Strategy features (Nov 2026)

| Strategy step | Code | What it does |
|---|---|---|
| Pass 1, cheap & wide | `app/planner.py` | Shortlists 20 split points (`SPLICER_PASS2_HUBS`) with **no paid searches**: fare-memory winners first (remembered O→H + H→D total, skipped if it can't beat the baseline), then route-map airports with flights at both ends, then the corridor prior. 4 slots are always kept for never-priced airports so memory keeps growing |
| Fare memory (the moat) | `app/store.py` `FareMemory` | Every live price is stored in SQLite (`SPLICER_STORE_PATH`, default `data/splicer.sqlite3`), normalised to USD per passenger. Seed it free with `scripts/seed_fare_memory.py` (Travelpayouts) |
| Route map | `app/store.py` `RouteMap`, `scripts/load_routes_airlabs.py` | Who flies where, from AirLabs + every nonstop Splicer has seen priced |
| Every airport is a candidate | `app/data/airports_world.csv`, `scripts/build_airports.py` | 3,245 airports with scheduled service (OurAirports) used automatically with live inventory; the traffic prior is log-scaled so big hubs don't crowd out small airports |
| Pass 2, paid & precise | `app/engine.py` | First legs to all finalists at once → drop any hub whose cheapest first leg already costs ≥ the baseline → second legs only for survivors, cheapest first, inside `SPLICER_MAX_REQUESTS_PER_DIRECTION` (80) |
| Stop lengths | `app/matching.py` `classify`, `stop` search param | Every splice is bucketed by hub-local calendar days: **Same day** (4–20 h, incl. an overnight airport wait up to 12 h), and **Next day** (≥ 12 h on the ground). Longer stops are off by default (`max_stop_nights` = 1): the hotel night usually eats the saving. All lengths are searched by default and shown cheapest-first with a chip per length; picking one length up front searches only those dates, so it costs fewer paid requests |
| Positioning / thin airports | `SPLICER_LEG_MAX_CONNECTIONS=1` | Each ticket may itself include one airline connection; baseline allows 2 stops (the real market fare) |
| Currencies | `app/fx.py` | Legs in other currencies are converted (ECB rates) instead of silently dropped |
| Booking links (optional fee) | `SPLICER_SERVICE_FEE_USD` (default 0, free), `POST /api/unlock`, `app/links.py` | Free by default. If a fee is set, splices that don't beat it are hidden and paying it unlocks booking links per ticket (exact Ignav links when available, otherwise Google Flights / Skyscanner search links) |
| Safety: visa | `app/visa.py` | Optional `nationality` on search; entry rule at the split point (passport-index dataset). Visa-required splits are hidden. A screen, not Timatic |
| Safety: baggage | `Itinerary.notices` | Re-check warning on every splice, flags a second ticket with no checked bag |
| Unit economics | `GET /api/metrics` | Searches, paid requests per search, unlocks/bookings, searches per conversion, revenue, estimated Duffel excess-search fees |
| Week 1 proof | `scripts/proof_of_savings.py` | Runs the strategy corridors over N dates, writes a CSV, prints hit rate / median / p75 savings and paid requests used |

```bash
cd backend
python -m scripts.proof_of_savings --dates 4                         # dry run on mock data
DUFFEL_API_TOKEN=duffel_live_... python -m scripts.proof_of_savings --dates 30 --every 3
```

Duffel **test** tokens return fake prices (Duffel Airways), so the proof must use a live token.
Searching costs nothing until you pass 1,500 searches per order, then $0.005 per search.

## Going live

Set these in the backend environment (see `backend/.env.example`):

| Variable | Effect | Status |
|---|---|---|
| `DUFFEL_API_TOKEN` | Live search, ordering and cancellation through Duffel | Adapter written, **not yet run against Duffel** |
| `DATABASE_URL` | Waypoint discovery runs in PostGIS (`db/schema.sql`, `python -m db.seed`); needs `psycopg[binary]` | Query written, **not yet run against Postgres** |
| `STRIPE_SECRET_KEY` | Card holds/captures through Stripe PaymentIntents | Adapter written, **not yet run against Stripe**; the frontend still needs Stripe Elements to collect a card |
| `IGNAV_API_KEY` | Live consumer fares + exact booking links (search-only); used when no Duffel token, or with `SPLICER_FLIGHT_PROVIDER=ignav` | Adapter written from the OpenAPI spec, **not yet run** |
| `AIRLABS_API_KEY` | Route map loader (`scripts/load_routes_airlabs.py`) | **Not yet run** |
| `TRAVELPAYOUTS_TOKEN` | Fare-memory seeding (`scripts/seed_fare_memory.py`) | **Not yet run** |

Still not real: on-time data (live inventory uses a flat 0.78 industry prior; mock uses invented
rates), missed-connection insurance (Cover Genius), 3–4 ticket network search, and card collection
in the UI (Stripe Elements). Fare memory, route map and telemetry persist in SQLite; checkout
idempotency keys are still in memory.
