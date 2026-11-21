"""Seller price check: the same flights, priced by every shop that sells them.

A search shows one price per ticket (Google-Flights-style first pass). Travel agencies
often sell the identical flights for less, so when someone is about to book, Splicer
asks for every seller's price, one paid request per ticket, only on demand.
"""
import asyncio
from typing import List

from .models import SellerCheck, SellerOffer
from .providers.flights import FlightProvider, OfferExpired, ProviderUnavailable


async def check(flights: FlightProvider, offer_ids: List[str], fx=None) -> List[SellerCheck]:
    return list(await asyncio.gather(*(check_one(flights, oid, fx) for oid in dict.fromkeys(offer_ids))))


async def check_one(flights: FlightProvider, offer_id: str, fx=None) -> SellerCheck:
    try:
        offer, _ = flights.offers.get(offer_id)
    except OfferExpired:
        return SellerCheck(offer_id=offer_id, expired=True,
                           message="These prices are over 30 minutes old. Search again to check sellers.")
    cur = offer.currency
    out = SellerCheck(offer_id=offer_id, search_price=offer.price_cents / 100, currency=cur)
    try:
        rows = await flights.seller_prices(offer_id)
    except ProviderUnavailable as e:
        out.message = f"Seller prices are unavailable: {e}"
        return out
    except OfferExpired:
        out.expired = True
        return out
    sellers: List[SellerOffer] = []
    for r in rows:
        if r.price is not None and r.currency != cur:
            cents = fx.convert_cents(int(round(r.price * 100)), r.currency, cur) if fx else None
            r = r.model_copy(update={"price": None if cents is None else cents / 100, "currency": cur})
        sellers.append(r)
    sellers.sort(key=lambda r: (r.price is None, r.price or 0, r.kind != "airline", r.name))
    out.sellers = sellers
    priced = [r for r in sellers if r.price is not None]
    if priced:
        out.cheapest = priced[0]
        out.saving = max(0.0, round(out.search_price - priced[0].price, 2))
    elif not sellers:
        out.message = "No seller prices came back for this ticket; use the search links instead."
    return out
