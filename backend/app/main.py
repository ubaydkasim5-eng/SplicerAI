"""Splicer.ai HTTP API (Module A: input normalization & search controller)."""
from contextlib import asynccontextmanager
from datetime import date
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from .arbitrage import airport_out
from .checkout import BookingQueue, CheckoutService, CheckoutValidationError
from .config import Settings, get_settings
from .engine import SplicerEngine
from .models import AirportOut, CheckoutRequest, CheckoutResult, SearchRequest, SearchResponse
from .providers.flights import DuffelFlightProvider, MockFlightProvider
from .providers.services import (
    MockInsuranceProvider,
    MockOnTimeProvider,
    MockPaymentGateway,
    StripePaymentGateway,
)
from .waypoints import InMemoryWaypointRepository, PostGISWaypointRepository, UnknownAirport


def build_services(settings: Settings) -> dict:
    """Pick real adapters where credentials exist, mocks everywhere else."""
    ttl = dict(offer_ttl_seconds=settings.offer_ttl_seconds, cache_ttl_seconds=settings.price_cache_ttl_seconds)
    flights = (
        DuffelFlightProvider(settings.duffel_api_token, **ttl)
        if settings.duffel_api_token
        else MockFlightProvider(**ttl)
    )
    waypoints = (
        PostGISWaypointRepository(settings) if settings.database_url else InMemoryWaypointRepository(settings)
    )
    payments = (
        StripePaymentGateway(settings.stripe_secret_key) if settings.stripe_secret_key else MockPaymentGateway()
    )
    insurance = MockInsuranceProvider()
    on_time = MockOnTimeProvider()
    queue = BookingQueue(settings.booking_workers, settings.booking_timeout_seconds, settings.booking_max_attempts)
    return {
        "flights": flights,
        "waypoints": waypoints,
        "payments": payments,
        "queue": queue,
        "engine": SplicerEngine(settings, waypoints, flights, on_time, insurance),
        "checkout": CheckoutService(settings, flights, payments, insurance, queue, on_time, waypoints),
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    svc = build_services(settings)
    app.state.svc = svc
    await svc["queue"].start()
    yield
    await svc["queue"].stop()
    await svc["flights"].aclose()
    await svc["payments"].aclose()


app = FastAPI(title="Splicer.ai", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def services(request: Request) -> dict:
    return request.app.state.svc


async def _run_search(req: SearchRequest, svc: dict) -> SearchResponse:
    try:
        return await svc["engine"].search(req)
    except UnknownAirport as e:
        raise HTTPException(status_code=422, detail=f"Unknown airport code: {e.args[0]}")


@app.get("/health")
async def health(svc: dict = Depends(services)):
    return {
        "status": "ok",
        "inventory": svc["flights"].name,
        "waypoints": svc["waypoints"].source,
        "payments": svc["payments"].name,
    }


@app.get("/api/airports", response_model=List[AirportOut])
async def airports(q: Optional[str] = Query(None, max_length=40), svc: dict = Depends(services)):
    items = svc["waypoints"].all_airports()
    if q:
        needle = q.strip().lower()
        items = [
            a for a in items
            if needle in a.iata.lower() or needle in a.city.lower() or needle in a.name.lower()
        ]
    return [airport_out(a) for a in sorted(items, key=lambda a: a.iata)]


@app.post("/api/search", response_model=SearchResponse)
async def search_post(req: SearchRequest, svc: dict = Depends(services)):
    return await _run_search(req, svc)


@app.get("/api/search", response_model=SearchResponse)
async def search_get(
    origin: str,
    destination: str,
    departure_date: date,
    return_date: Optional[date] = None,
    stopover_mode: bool = False,
    passengers: int = 1,
    svc: dict = Depends(services),
):
    try:
        req = SearchRequest(
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            return_date=return_date,
            stopover_mode=stopover_mode,
            passengers=passengers,
        )
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=[
            {"loc": list(err["loc"]), "msg": err["msg"]} for err in e.errors()
        ])
    return await _run_search(req, svc)


@app.post("/api/checkout", response_model=CheckoutResult)
async def checkout(req: CheckoutRequest, svc: dict = Depends(services)):
    try:
        return await svc["checkout"].execute(req)
    except CheckoutValidationError as e:
        raise HTTPException(status_code=409, detail=str(e))
