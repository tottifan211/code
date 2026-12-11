"""Core domain models for Perth <-> Shanghai flight monitoring."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class RouteConfig:
    origin: str
    destination: str
    currency: str
    cabin: str
    max_stops: int
    max_leg_duration_minutes: int

    @property
    def travel_class_code(self) -> int:
        mapping = {
            "economy": 1,
            "premium_economy": 2,
            "business": 3,
            "first": 4,
        }
        return mapping.get(self.cabin.lower(), 1)

    @property
    def serpapi_stops_code(self) -> int:
        # SerpApi Google Flights stops: 0=any, 1=nonstop, 2=1 stop or fewer, 3=2 stops or fewer
        if self.max_stops <= 0:
            return 1
        if self.max_stops == 1:
            return 2
        if self.max_stops == 2:
            return 3
        return 0


@dataclass(frozen=True)
class ScanConfig:
    provider: str
    verify_return_leg: bool
    verify_top_k: int
    min_advance_days: int
    max_advance_days: int
    max_credits_per_run: int
    dates_per_holiday: int
    return_buffer_days: int
    timezone: str
    gl: str
    hl: str
    deep_search: bool
    request_timeout_seconds: int
    database_path: str


@dataclass(frozen=True)
class EmailConfig:
    subject_prefix: str


@dataclass(frozen=True)
class TravelerGroup:
    id: str
    label: str
    adults: int
    children: int
    depart_offset_days: int
    min_stay_nights: int
    max_stay_nights: int
    preferred_stay_nights: int
    dates_per_holiday: int = 1

    @property
    def total_passengers(self) -> int:
        return self.adults + self.children


@dataclass(frozen=True)
class HolidayWindow:
    id: str
    name: str
    season: str
    year: int
    start_date: date
    end_date: date
    allow_early_depart: bool = True


@dataclass(frozen=True)
class AppConfig:
    route: RouteConfig
    scan: ScanConfig
    email: EmailConfig
    traveler_groups: tuple[TravelerGroup, ...]
    holidays: tuple[HolidayWindow, ...]
    base_dir: str

    def holiday_by_id(self, holiday_id: str) -> HolidayWindow | None:
        for h in self.holidays:
            if h.id == holiday_id:
                return h
        return None

    def group_by_id(self, group_id: str) -> TravelerGroup | None:
        for g in self.traveler_groups:
            if g.id == group_id:
                return g
        return None


@dataclass(frozen=True)
class ScanPlanItem:
    holiday: HolidayWindow
    group: TravelerGroup
    outbound_date: date
    return_date: date
    stay_nights: int
    advance_days: int
    estimated_max_credits: int


@dataclass(frozen=True)
class SkippedHolidayItem:
    holiday: HolidayWindow
    group: TravelerGroup
    outbound_date: date
    return_date: date
    advance_days: int
    reason: str


@dataclass(frozen=True)
class ScanPlan:
    reference_date: date
    items: tuple[ScanPlanItem, ...]
    skipped: tuple[SkippedHolidayItem, ...]
    estimated_min_credits: int
    estimated_max_credits: int
    max_credits_per_run: int

    @property
    def exceeds_budget(self) -> bool:
        return self.estimated_max_credits > self.max_credits_per_run


@dataclass(frozen=True)
class FlightSegment:
    airline: str
    flight_number: str
    departure_airport: str
    arrival_airport: str
    departure_time: str
    arrival_time: str
    duration_minutes: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FlightLeg:
    duration_minutes: int
    stops: int
    airlines: tuple[str, ...]
    flight_numbers: tuple[str, ...]
    departure_airport: str
    arrival_airport: str
    departure_time: str
    arrival_time: str
    layover_airports: tuple[str, ...] = ()
    layover_durations_minutes: tuple[int, ...] = ()
    segments: tuple[FlightSegment, ...] = ()

    @property
    def summary_text(self) -> str:
        airline_str = " / ".join(dict.fromkeys(self.airlines)) if self.airlines else "Unknown"
        stop_str = "直飞" if self.stops == 0 else f"{self.stops}次中转"
        if self.layover_airports:
            stop_str += f"({','.join(self.layover_airports)})"
        hours, mins = divmod(self.duration_minutes, 60)
        return f"{airline_str} · {hours}h{mins:02d}m · {stop_str}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["airlines"] = list(self.airlines)
        data["flight_numbers"] = list(self.flight_numbers)
        data["layover_airports"] = list(self.layover_airports)
        data["layover_durations_minutes"] = list(self.layover_durations_minutes)
        data["segments"] = [seg.to_dict() for seg in self.segments]
        return data


@dataclass(frozen=True)
class VerifiedItinerary:
    holiday_id: str
    holiday_name: str
    group_id: str
    group_label: str
    adults: int
    children: int
    outbound_date: str
    return_date: str
    stay_nights: int
    currency: str
    total_price_aud: int
    outbound_leg: FlightLeg
    return_leg: FlightLeg | None
    return_verified: bool
    google_flights_url: str
    price_level: str | None = None
    typical_low_aud: int | None = None
    typical_high_aud: int | None = None
    status: str = "ok"
    note: str = ""
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def per_person_aud(self) -> float:
        pax = max(1, self.adults + self.children)
        return round(self.total_price_aud / pax, 2)


@dataclass
class ScanOutcome:
    plan_item: ScanPlanItem
    best_itinerary: VerifiedItinerary | None
    credits_used: int
    status: str  # "ok", "no_valid_outbound", "no_valid_return", "budget_exhausted", "error"
    message: str = ""
    google_flights_url: str = ""
