-- Splicer.ai PostgreSQL + PostGIS schema.
-- Apply with:  psql "$DATABASE_URL" -f db/schema.sql   then   python -m db.seed | psql "$DATABASE_URL"

CREATE EXTENSION IF NOT EXISTS postgis;

-- Airport nodes
CREATE TABLE IF NOT EXISTS airports (
    iata     CHAR(3) PRIMARY KEY,
    name     TEXT    NOT NULL,
    city     TEXT    NOT NULL,
    country  CHAR(2) NOT NULL,
    geom     geometry(Point, 4326) NOT NULL,
    geog     geography(Point, 4326) GENERATED ALWAYS AS (geom::geography) STORED,
    tz       TEXT    NOT NULL,
    pax_m    REAL    NOT NULL DEFAULT 0          -- annual passengers (millions): waypoint traffic weight
);
CREATE INDEX IF NOT EXISTS airports_geom_gix ON airports USING GIST (geom);
CREATE INDEX IF NOT EXISTS airports_geog_gix ON airports USING GIST (geog);

-- Flight edges: one row per (origin, destination, carrier) with observed frequency.
CREATE TABLE IF NOT EXISTS flight_edges (
    origin            CHAR(3) NOT NULL REFERENCES airports(iata),
    destination       CHAR(3) NOT NULL REFERENCES airports(iata),
    carrier_code      VARCHAR(3) NOT NULL,
    weekly_frequency  INTEGER NOT NULL DEFAULT 0,
    on_time_rate      REAL,                       -- 0..1, from OAG / Cirium
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (origin, destination, carrier_code),
    CHECK (origin <> destination)
);
CREATE INDEX IF NOT EXISTS flight_edges_dest_idx ON flight_edges (destination);

-- Cached pricing: offers returned by the inventory provider, keyed by query.
CREATE TABLE IF NOT EXISTS price_cache (
    origin          CHAR(3) NOT NULL,
    destination     CHAR(3) NOT NULL,
    departure_date  DATE    NOT NULL,
    passengers      SMALLINT NOT NULL DEFAULT 1,
    max_connections SMALLINT NOT NULL DEFAULT 0,
    offers          JSONB   NOT NULL,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (origin, destination, departure_date, passengers, max_connections)
);
CREATE INDEX IF NOT EXISTS price_cache_expiry_idx ON price_cache (expires_at);

-- Checkout audit trail (one row per saga, one row per airline order).
CREATE TABLE IF NOT EXISTS checkouts (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key  TEXT UNIQUE,
    status           TEXT NOT NULL,               -- confirmed | rolled_back | rollback_incomplete | payment_declined
    amount_cents     INTEGER NOT NULL DEFAULT 0,
    currency         CHAR(3) NOT NULL,
    payment_ref      TEXT,
    policy_id        TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS checkout_orders (
    checkout_id        UUID NOT NULL REFERENCES checkouts(id) ON DELETE CASCADE,
    leg_index          SMALLINT NOT NULL,
    offer_id           TEXT NOT NULL,
    order_id           TEXT,
    booking_reference  TEXT,
    status             TEXT NOT NULL,             -- confirmed | failed | cancelled | cancel_failed
    error              TEXT,
    PRIMARY KEY (checkout_id, leg_index)
);
