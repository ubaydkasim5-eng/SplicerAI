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
deterministic prices) and an in-memory airport graph of 79 airports. Interactive docs: http://localhost:8000/docs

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
| B. Corridor & waypoints | `app/geo.py`, `app/waypoints.py` | Bounding box around the sampled great circle → airports within the corridor half-width (25% of distance, 250–2500 km) and ≤ 1.40× detour, ranked by traffic ÷ detour³ |
| C. Temporal matching | `app/matching.py` | Leg 2 must depart after Leg 1 lands, with layover ≥ MCT + 15 min and ≤ 10 h (stopover mode: 8–72 h). Self-transfer MCT is 90/105/120 min by airport size, +30 min if a border is crossed |
| D. Risk badge | `app/risk.py` | `score = 60·min(1, buffer/120) + 40·on_time_rate`; ≥75 low, ≥50 medium, else high. Buffer < 30 min is always high; on-time < 65% is never low |
| E. Arbitrage | `app/arbitrage.py` | `S = C_dir − (Price(Leg 1) + Price(Leg 2))` in integer cents; `S ≤ 0` dropped; sorted by `S` descending, max 3 per waypoint |
| F. Atomic checkout | `app/checkout.py` | Hold card → book both legs in parallel via worker queue → capture. Any failure cancels confirmed orders and voids the hold |

## Going live

Set these in the backend environment (see `backend/.env.example`):

| Variable | Effect | Status |
|---|---|---|
| `DUFFEL_API_TOKEN` | Live search, ordering and cancellation through Duffel | Adapter written, **not yet run against Duffel** |
| `DATABASE_URL` | Waypoint discovery runs in PostGIS (`db/schema.sql`, `python -m db.seed`); needs `psycopg[binary]` | Query written, **not yet run against Postgres** |
| `STRIPE_SECRET_KEY` | Card holds/captures through Stripe PaymentIntents | Adapter written, **not yet run against Stripe**; the frontend still needs Stripe Elements to collect a card |

Still mock-only, behind interfaces in `app/providers/services.py`: historical on-time data
(OAG/Cirium) and missed-connection insurance (Cover Genius). The `price_cache`, `flight_edges` and
`checkouts` tables exist in the schema but the app currently caches prices and idempotency keys in
memory, so those reset on restart and are per-process.
