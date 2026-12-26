"""Maps and travel-time estimation adapters with deterministic Haversine simulation."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings

logger = logging.getLogger("twiggy.integrations.maps")

DEFAULT_SIMULATED_TRAVEL_MINUTES = 15
SIMULATED_TRAVEL_SPEED_KMH = 20.0
SIMULATED_PICKUP_BUFFER_MINUTES = 5
MIN_SIMULATED_TRAVEL_MINUTES = 5

# Documented city-centre fallback coordinates for the 6 official Twiggy cities
CITY_CENTER_COORDINATES: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "pune": (18.5204, 73.8567),
    "chennai": (13.0827, 80.2707),
}


def haversine_distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 coordinates."""
    earth_radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_km * c


def estimate_simulated_travel_from_coords(
    origin_lat: float | None,
    origin_lng: float | None,
    *,
    city: str | None = None,
    dest_lat: float | None = None,
    dest_lng: float | None = None,
) -> TravelEstimate:
    """Deterministically estimate travel time using Haversine distance or fallback.

    Uses actual destination coordinates when both `dest_lat` and `dest_lng` are provided;
    otherwise falls back to `CITY_CENTER_COORDINATES[city]`. If origin or destination
    coordinates are unavailable, falls back to `DEFAULT_SIMULATED_TRAVEL_MINUTES` (15 min).
    """
    if origin_lat is None or origin_lng is None:
        return TravelEstimate(
            travel_minutes=DEFAULT_SIMULATED_TRAVEL_MINUTES,
            distance_meters=None,
            source="simulated",
        )

    target_coords: tuple[float, float] | None = None
    if dest_lat is not None and dest_lng is not None:
        target_coords = (float(dest_lat), float(dest_lng))
    elif city:
        target_coords = CITY_CENTER_COORDINATES.get(city.strip().lower())

    if target_coords is None:
        return TravelEstimate(
            travel_minutes=DEFAULT_SIMULATED_TRAVEL_MINUTES,
            distance_meters=None,
            source="simulated",
        )

    distance_km = haversine_distance_km(
        float(origin_lat), float(origin_lng), target_coords[0], target_coords[1]
    )
    distance_meters = max(0, round(distance_km * 1000))
    travel_minutes = max(
        MIN_SIMULATED_TRAVEL_MINUTES,
        round((distance_km / SIMULATED_TRAVEL_SPEED_KMH) * 60.0)
        + SIMULATED_PICKUP_BUFFER_MINUTES,
    )
    return TravelEstimate(
        travel_minutes=travel_minutes,
        distance_meters=distance_meters,
        source="simulated",
    )


@dataclass(frozen=True)
class TravelEstimate:
    travel_minutes: int
    distance_meters: int | None
    source: str  # "google_maps" | "simulated"


class MapsProvider(Protocol):
    def estimate_travel(self, *, origin: str, destination: str) -> TravelEstimate: ...


class SimulatedMapsProvider:
    """Deterministic fallback provider used when no live Maps API key is configured."""

    def __init__(self, *, default_minutes: int = DEFAULT_SIMULATED_TRAVEL_MINUTES) -> None:
        self.default_minutes = max(1, int(default_minutes))

    def estimate_travel(self, *, origin: str, destination: str) -> TravelEstimate:
        return TravelEstimate(
            travel_minutes=self.default_minutes,
            distance_meters=None,
            source="simulated",
        )


class GoogleMapsDistanceProvider:
    """Google Maps Distance Matrix adapter with timeout and safe simulation fallback."""

    ENDPOINT = "https://maps.googleapis.com/maps/api/distancematrix/json"

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float = 5.0,
        fallback: MapsProvider | None = None,
    ) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.fallback = fallback or SimulatedMapsProvider()

    def estimate_travel(self, *, origin: str, destination: str) -> TravelEstimate:
        if not self.api_key or not origin.strip() or not destination.strip():
            return self.fallback.estimate_travel(origin=origin, destination=destination)

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(
                    self.ENDPOINT,
                    params={
                        "origins": origin,
                        "destinations": destination,
                        "mode": "driving",
                        "key": self.api_key,
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            element = data["rows"][0]["elements"][0]
            if element.get("status") != "OK":
                logger.warning("Google Maps element status=%s; falling back", element.get("status"))
                return self.fallback.estimate_travel(origin=origin, destination=destination)

            duration_sec = int(element["duration"]["value"])
            distance_m = int(element["distance"]["value"])
            travel_minutes = max(1, round(duration_sec / 60))
            return TravelEstimate(
                travel_minutes=travel_minutes,
                distance_meters=distance_m,
                source="google_maps",
            )
        except Exception as exc:
            logger.warning(
                "Google Maps request failed (%s); using simulated ETA", type(exc).__name__
            )
            return self.fallback.estimate_travel(origin=origin, destination=destination)


def get_maps_provider() -> MapsProvider:
    """Return configured MapsProvider, defaulting safely to SimulatedMapsProvider."""
    settings = get_settings()
    if settings.maps_provider.lower() == "google_maps" and settings.maps_api_key.strip():
        return GoogleMapsDistanceProvider(
            api_key=settings.maps_api_key.strip(),
            timeout_seconds=settings.maps_timeout_seconds,
        )
    return SimulatedMapsProvider()
