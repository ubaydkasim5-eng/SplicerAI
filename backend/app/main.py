"""Splicer.ai HTTP API (Module A: input normalization & search controller)."""
import unicodedata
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
from .data.airports import AIRPORTS, load_world_airports
from .fx import FxRates
from .models import (
    SellerCheck,
    SellerCheckRequest,
    AirportOut,
    CheckoutRequest,
    CheckoutResult,
    CheckoutStatus,
    SearchRequest,
    SearchResponse,
    TripEmailRequest,
    TripOutcomeRequest,
    TripRatingRequest,
    TripStepRequest,
    TripView,
    WatchRequest,
    WatchView,
    UnlockRequest,
    UnlockResult,
    QuickFares,
    FareGrid,
)
from .providers.flights import (DuffelFlightProvider, FlightProvider, IgnavFlightProvider, MockFlightProvider,
                               ProviderUnavailable)
from .providers.hints import TravelpayoutsHints
from .ontime import HistoricalOnTimeProvider
from .providers.services import (
    DefaultOnTimeProvider,
    MockInsuranceProvider,
    MockOnTimeProvider,
    MockPaymentGateway,
    StripePaymentGateway,
)
from .store import FareMemory, LocalStore, PredictionLog, RouteMap, Telemetry
from .transfer import TransferData
from .trips import ObservedTransfers, TripError, TripLog
from .wins import SpliceWins
from .alerts import AlertError, FareHistory, WatchList
from .notify import Notifier
from . import stopover
from .weather import NoForecast, NWSForecast, OpenMeteoForecast
from .unlock import UnlockService, UnlockValidationError
from .visa import VisaChecker
from .waypoints import InMemoryWaypointRepository, MockRouteGraph, PostGISWaypointRepository, UnknownAirport


def pick_flight_provider(settings: Settings) -> FlightProvider:
    ttl = dict(offer_ttl_seconds=settings.offer_ttl_seconds, cache_ttl_seconds=settings.price_cache_ttl_seconds)
    choice = settings.flight_provider
    if choice == "auto":
        choice = "duffel" if settings.duffel_api_token else "ignav" if settings.ignav_api_key else "mock"
    if choice == "duffel":
        if not settings.duffel_api_token:
            raise RuntimeError("SPLICER_FLIGHT_PROVIDER=duffel needs DUFFEL_API_TOKEN")
        return DuffelFlightProvider(settings.duffel_api_token, **ttl)
    if choice == "ignav":
        if not settings.ignav_api_key:
            raise RuntimeError("SPLICER_FLIGHT_PROVIDER=ignav needs IGNAV_API_KEY")
        return IgnavFlightProvider(settings.ignav_api_key, **ttl)
    return MockFlightProvider(**ttl)


def pick_forecast(settings: Settings):
    """Weather forecasts for connection airports: off unless configured."""
    if settings.weather_forecast == "nws":
        return NWSForecast()
    if settings.weather_forecast == "open-meteo" and settings.open_meteo_api_key:
        return OpenMeteoForecast(settings.open_meteo_api_key)
    return NoForecast()


def build_services(settings: Settings) -> dict:
    """Pick real adapters where credentials exist, mocks everywhere else."""
    flights = pick_flight_provider(settings)
    live = flights.name != "mock"

    store = LocalStore(settings.store_path)
    fx = FxRates()
    if live and settings.fx_live:
        fx.refresh()
    fare_memory = FareMemory(store, fx)
    route_map = RouteMap(store)
    telemetry = Telemetry(store)
    predictions = PredictionLog(store)
    trips = TripLog(store, credit_cents=int(round(settings.checkin_credit_usd * 100)))
    observed = ObservedTransfers(store)
    wins = SpliceWins(store)
    if live:
        flights.observer = fare_memory.record   # every live price becomes fare memory

    # The mock inventory is built around the 78 curated airports; live data gets the world list.
    use_world = settings.airports == "world" or (settings.airports == "auto" and live)
    airports = load_world_airports() if use_world else dict(AIRPORTS)
    if settings.database_url:
        waypoints = PostGISWaypointRepository(settings)
    else:
        waypoints = InMemoryWaypointRepository(settings, airports=airports, graph=route_map if live else MockRouteGraph())

    payments = (
        StripePaymentGateway(settings.stripe_secret_key) if settings.stripe_secret_key else MockPaymentGateway()
    )
    insurance = MockInsuranceProvider()
    on_time = HistoricalOnTimeProvider(airports=airports) if live else MockOnTimeProvider()
    if live:
        on_time.table.load()     # ~1 s: keep it off the first search
    queue = BookingQueue(settings.booking_workers, settings.booking_timeout_seconds, settings.booking_max_attempts)
    engine = SplicerEngine(
        settings, waypoints, flights, on_time, insurance,
        fare_memory=fare_memory if live else None, route_map=route_map if live else None,
        fx=fx, visa=VisaChecker(), telemetry=telemetry,
        hints=TravelpayoutsHints(settings.travelpayouts_token, settings.travelpayouts_marker)
        if settings.travelpayouts_token and live else None,
        forecast=pick_forecast(settings) if live else NoForecast(),
        predictions=predictions,
        transfers=TransferData(observed=observed),
        wins=wins if live else None,
    )

    def country(iata: str):
        try:
            return waypoints.get_airport(iata).country
        except (KeyError, UnknownAirport):
            return None

    return {
        "flights": flights,
        "waypoints": waypoints,
        "payments": payments,
        "queue": queue,
        "store": store,
        "fare_memory": fare_memory,
        "route_map": route_map,
        "telemetry": telemetry,
        "fx": fx,
        "engine": engine,
        "checkout": CheckoutService(settings, flights, payments, insurance, queue, on_time, waypoints,
                                    engine.transfers, engine.weather, engine._condition),
        "unlock": UnlockService(settings, flights, payments, telemetry, predictions, trips, country),
        "predictions": predictions,
        "trips": trips,
        "observed": observed,
        "wins": wins,
        "notifier": Notifier(store, settings.resend_api_key, settings.email_from),
        "watches": WatchList(store, settings.alert_max_watches_per_email),
        "history": FareHistory(store),
        "stopover_facts": stopover.load_facts(),
        "visa": VisaChecker(),
        "country": country,
        "live": live,
        "settings": settings,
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
        resp = await svc["engine"].search(req)
        if svc.get("live"):
            try:
                svc["history"].record(resp, "search")   # every live search teaches us when splices appear
            except Exception:
                pass
        return resp
    except UnknownAirport as e:
        raise HTTPException(status_code=422, detail=f"Unknown airport code: {e.args[0]}")
    except ProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=f"Live prices are unavailable: {e.args[0]}")


@app.get("/health")
async def health(svc: dict = Depends(services)):
    return {
        "status": "ok",
        "inventory": svc["flights"].name,
        "waypoints": svc["waypoints"].source,
        "payments": svc["payments"].name,
        "fx": svc["fx"].source,
        "fare_memory_observations": svc["fare_memory"].size(),
        "service_fee_usd": get_settings().service_fee_usd,
    }


def _fold(text: str) -> str:
    """Lower-case and strip accents, so "sao paulo" finds "São Paulo"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _match_rank(a, needle: str) -> Optional[int]:
    """0 exact code, 1 city starts with, 2 code starts with, 3 name starts with,
    4 a word in city/name starts with, 5 contains anywhere; None = no match."""
    code, city, name = a.iata.lower(), _fold(a.city), _fold(a.name)
    if code == needle:
        return 0
    if city.startswith(needle):
        return 1
    if code.startswith(needle):
        return 2
    if name.startswith(needle):
        return 3
    words = (city + " " + name).replace("-", " ").replace("/", " ").split()
    if any(w.startswith(needle) for w in words):
        return 4
    keywords = _fold(a.keywords)
    if any(w.strip().startswith(needle) for w in keywords.split(",")):
        return 4
    if needle in city or needle in name or needle in keywords:
        return 5
    return None


@app.get("/api/airports", response_model=List[AirportOut])
async def airports(
    q: Optional[str] = Query(None, max_length=40),
    limit: Optional[int] = Query(None, ge=1, le=100),
    svc: dict = Depends(services),
):
    """Every airport, or the best matches for `q`: code, then city, then name,
    with airports that have scheduled flights and more traffic first."""
    items = svc["waypoints"].all_airports()
    needle = _fold(q.strip()) if q else ""
    if not needle:
        ordered = sorted(items, key=lambda a: a.iata)
    else:
        scored = [(r, a) for a in items if (r := _match_rank(a, needle)) is not None]
        scored.sort(key=lambda t: (t[0], not t[1].scheduled, -t[1].pax_m, t[1].city, t[1].iata))
        ordered = [a for _, a in scored]
    return [airport_out(a) for a in (ordered[:limit] if limit else ordered)]


@app.post("/api/search", response_model=SearchResponse)
async def search_post(req: SearchRequest, svc: dict = Depends(services)):
    return await _run_search(req, svc)


@app.post("/api/grid", response_model=FareGrid)
async def fare_grid(req: SearchRequest, svc: dict = Depends(services)):
    """Regular fares for nearby dates (flexible-dates grid). A handful of requests, not a search per cell."""
    try:
        return await svc["engine"].fare_grid(req)
    except UnknownAirport as e:
        raise HTTPException(status_code=422, detail=f"Unknown airport code: {e.args[0]}")
    except ProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=f"Live prices are unavailable: {e.args[0]}")


@app.post("/api/regular", response_model=QuickFares)
async def regular_fares(req: SearchRequest, svc: dict = Depends(services)):
    """The regular fares only: shown while the full split search is still running."""
    try:
        return await svc["engine"].regular_fares(req)
    except UnknownAirport as e:
        raise HTTPException(status_code=422, detail=f"Unknown airport code: {e.args[0]}")
    except ProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=f"Live prices are unavailable: {e.args[0]}")


@app.post("/api/sellers", response_model=List[SellerCheck])
async def seller_prices(req: SellerCheckRequest, svc: dict = Depends(services)):
    """Every seller's price for up to four tickets, asked only when someone is about to book."""
    from . import sellers
    return await sellers.check(svc["flights"], req.offer_ids, svc["fx"])


@app.get("/api/search", response_model=SearchResponse)
async def search_get(
    origin: str,
    destination: str,
    departure_date: date,
    return_date: Optional[date] = None,
    stopover_mode: bool = False,
    passengers: int = 1,
    nationality: Optional[str] = None,
    checked_bag: bool = False,
    nearby: bool = False,
    stop: Optional[str] = Query(None, description="any, or stop lengths: 0 same day, 1 next day, 2, 3; e.g. 1,2"),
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
            nationality=nationality,
            checked_bag=checked_bag,
            nearby=nearby,
            stop_nights=stop,
        )
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=[
            {"loc": list(err["loc"]), "msg": err["msg"]} for err in e.errors()
        ])
    return await _run_search(req, svc)


@app.post("/api/checkout", response_model=CheckoutResult)
async def checkout(req: CheckoutRequest, svc: dict = Depends(services)):
    try:
        result = await svc["checkout"].execute(req)
    except CheckoutValidationError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if result.status == CheckoutStatus.confirmed:
        svc["telemetry"].funnel("booking", result.payment_reference)
    return result


@app.post("/api/unlock", response_model=UnlockResult)
async def unlock(req: UnlockRequest, svc: dict = Depends(services)):
    """Launch lever: pay the flat fee, get booking links for each ticket."""
    try:
        return await svc["unlock"].execute(req)
    except UnlockValidationError as e:
        raise HTTPException(status_code=409, detail=str(e))


def _trip_view(trip_id: str, svc: dict) -> dict:
    t = svc["trips"].get(trip_id)
    try:
        hub = svc["waypoints"].get_airport(t["hub"])
        t["stopover"] = stopover.build(
            t, hub, svc["country"](t["destination"]), svc["visa"],
            svc["trips"].verified_stops(t["hub"], t.get("nationality")), svc["stopover_facts"],
            affiliate_id=svc["settings"].hotel_affiliate_id)
    except (KeyError, UnknownAirport, ValueError):
        t["stopover"] = None
    return t


@app.get("/api/trips/{trip_id}", response_model=TripView)
async def trip(trip_id: str, svc: dict = Depends(services)):
    """The traveller's trip page: stopover kit, flight-change alerts, check-ins, the outcome question."""
    try:
        return _trip_view(trip_id, svc)
    except TripError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/trips/{trip_id}/rating", response_model=TripView)
async def trip_rating(trip_id: str, req: TripRatingRequest, svc: dict = Depends(services)):
    """How the stop felt (1-5): ground truth for the convenience score."""
    try:
        svc["trips"].rate_stop(trip_id, req.rating)
        return _trip_view(trip_id, svc)
    except TripError as e:
        raise HTTPException(status_code=404 if "not found" in str(e) else 422, detail=str(e))


@app.post("/api/trips/{trip_id}/email", response_model=TripView)
async def trip_email(trip_id: str, req: TripEmailRequest, svc: dict = Depends(services)):
    """Where to send flight-change warnings for this trip."""
    try:
        svc["trips"].set_email(trip_id, req.email)
        return _trip_view(trip_id, svc)
    except TripError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/watches", response_model=WatchView)
async def add_watch(req: WatchRequest, svc: dict = Depends(services)):
    """Price alert: email me when a splice on this route and date saves at least min_saving."""
    for code in (req.origin, req.destination):
        try:
            svc["waypoints"].get_airport(code.upper())
        except (KeyError, UnknownAirport):
            raise HTTPException(status_code=422, detail=f"Unknown airport code: {code}")
    try:
        return svc["watches"].add(req.email, req.origin, req.destination, req.departure_date, req.min_saving,
                                  req.passengers, req.checked_bag, req.nationality)
    except AlertError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.get("/api/watches/{watch_id}", response_model=WatchView)
async def get_watch(watch_id: str, svc: dict = Depends(services)):
    try:
        return svc["watches"].get(watch_id)
    except AlertError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/watches/{watch_id}/stop", response_model=WatchView)
async def stop_watch(watch_id: str, svc: dict = Depends(services)):
    try:
        return svc["watches"].stop(watch_id)
    except AlertError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/fare-history")
async def fare_history(origin: str = Query(..., min_length=3, max_length=3),
                       destination: str = Query(..., min_length=3, max_length=3), svc: dict = Depends(services)):
    """How often, and how far ahead, splices beat the regular fare on a route."""
    return svc["history"].stats(origin, destination)


@app.post("/api/trips/{trip_id}/steps", response_model=TripView)
async def trip_step(trip_id: str, req: TripStepRequest, svc: dict = Depends(services)):
    """Record a transfer step ("landed", "passport_done", ...) at the time of the tap."""
    try:
        svc["trips"].record_step(trip_id, req.step)
    except TripError as e:
        raise HTTPException(status_code=404 if "not found" in str(e) else 409, detail=str(e))
    svc["observed"].invalidate()
    return _trip_view(trip_id, svc)


@app.post("/api/trips/{trip_id}/outcome", response_model=TripView)
async def trip_outcome(trip_id: str, req: TripOutcomeRequest, svc: dict = Depends(services)):
    """The traveller's own answer to "did you make it?". Always wins over inferred outcomes."""
    try:
        svc["trips"].report_outcome(trip_id, req.outcome, req.detail, predictions=svc["predictions"])
        return _trip_view(trip_id, svc)
    except TripError as e:
        raise HTTPException(status_code=404 if "not found" in str(e) else 422, detail=str(e))


@app.get("/api/track-record")
async def track_record(svc: dict = Depends(services)):
    """How the risk grades have held up: predicted vs actual completion, by grade."""
    return {
        "by_grade": svc["predictions"].calibration(),
        **svc["trips"].summary(),
        "route_memory_rows": svc["wins"].size(),
    }


@app.get("/api/metrics")
async def metrics(days: int = Query(30, ge=1, le=365), svc: dict = Depends(services)):
    """Unit economics: searches per conversion, paid requests per search, estimated Duffel excess fees."""
    out = svc["telemetry"].summary(days)
    out["fare_memory_observations"] = svc["fare_memory"].size()
    out["risk_calibration"] = svc["predictions"].calibration()   # predicted vs actual, by grade
    return out
