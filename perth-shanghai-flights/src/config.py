"""TOML configuration loader and strict validator using Python 3.12 stdlib tomllib."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import tomllib

from .models import (
    AppConfig,
    EmailConfig,
    HolidayWindow,
    RouteConfig,
    ScanConfig,
    TravelerGroup,
)

HARD_MAX_LEG_MINUTES = 960
HARD_MAX_STOPS = 1


class ConfigError(ValueError):
    """Raised when config.toml is missing required fields or violates constraints."""


def load_config(config_path: str | Path) -> AppConfig:
    path = Path(config_path).expanduser().resolve()
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")

    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    route_raw = raw.get("route", {})
    scan_raw = raw.get("scan", {})
    email_raw = raw.get("email", {})
    groups_raw = raw.get("traveler_groups", [])
    holidays_raw = raw.get("holidays", [])

    route = RouteConfig(
        origin=str(route_raw.get("origin", "PER")).upper().strip(),
        destination=str(route_raw.get("destination", "PVG")).upper().strip(),
        currency=str(route_raw.get("currency", "AUD")).upper().strip(),
        cabin=str(route_raw.get("cabin", "economy")).lower().strip(),
        max_stops=int(route_raw.get("max_stops", 1)),
        max_leg_duration_minutes=int(route_raw.get("max_leg_duration_minutes", 960)),
    )
    if len(route.origin) != 3 or len(route.destination) != 3:
        raise ConfigError("Route origin and destination must be 3-letter IATA airport codes.")
    if route.max_leg_duration_minutes <= 0 or route.max_leg_duration_minutes > HARD_MAX_LEG_MINUTES:
        raise ConfigError(
            f"route.max_leg_duration_minutes must be between 1 and {HARD_MAX_LEG_MINUTES} (16h)."
        )
    if route.max_stops < 0 or route.max_stops > HARD_MAX_STOPS:
        raise ConfigError(f"route.max_stops must be between 0 and {HARD_MAX_STOPS}.")

    scan = ScanConfig(
        provider=str(scan_raw.get("provider", "serpapi")).lower().strip(),
        verify_return_leg=bool(scan_raw.get("verify_return_leg", True)),
        verify_top_k=int(scan_raw.get("verify_top_k", 1)),
        min_advance_days=int(scan_raw.get("min_advance_days", 30)),
        max_advance_days=int(scan_raw.get("max_advance_days", 330)),
        max_credits_per_run=int(scan_raw.get("max_credits_per_run", 20)),
        dates_per_holiday=int(scan_raw.get("dates_per_holiday", 1)),
        return_buffer_days=int(scan_raw.get("return_buffer_days", 1)),
        timezone=str(scan_raw.get("timezone", "Australia/Perth")),
        gl=str(scan_raw.get("gl", "au")).lower().strip(),
        hl=str(scan_raw.get("hl", "en")).lower().strip(),
        deep_search=bool(scan_raw.get("deep_search", False)),
        request_timeout_seconds=int(scan_raw.get("request_timeout_seconds", 30)),
        database_path=str(scan_raw.get("database_path", "data/flights.db")),
    )
    if scan.max_credits_per_run <= 0:
        raise ConfigError("scan.max_credits_per_run must be positive.")
    if scan.verify_top_k < 1:
        raise ConfigError("scan.verify_top_k must be >= 1.")
    if scan.min_advance_days < 0 or scan.max_advance_days < scan.min_advance_days:
        raise ConfigError("scan.max_advance_days must be >= scan.min_advance_days >= 0.")

    email = EmailConfig(
        subject_prefix=str(email_raw.get("subject_prefix", "[PER-PVG 机票月报]")),
    )

    if not groups_raw:
        raise ConfigError("At least one [[traveler_groups]] entry is required.")

    traveler_groups: list[TravelerGroup] = []
    seen_group_ids: set[str] = set()
    for item in groups_raw:
        gid = str(item["id"]).strip()
        if not gid or gid in seen_group_ids:
            raise ConfigError(f"Duplicate or empty traveler group id: {gid!r}")
        seen_group_ids.add(gid)

        min_nights = int(item["min_stay_nights"])
        max_nights = int(item["max_stay_nights"])
        pref_nights = int(item.get("preferred_stay_nights", max_nights))
        if min_nights <= 0 or max_nights < min_nights:
            raise ConfigError(f"Invalid stay nights range for group {gid}.")
        if not (min_nights <= pref_nights <= max_nights):
            raise ConfigError(f"preferred_stay_nights must be within [min_stay_nights, max_stay_nights] for {gid}.")

        adults = int(item.get("adults", 1))
        children = int(item.get("children", 0))
        if adults < 1 or children < 0:
            raise ConfigError(f"Invalid passenger counts for group {gid}.")

        traveler_groups.append(
            TravelerGroup(
                id=gid,
                label=str(item.get("label", gid)),
                adults=adults,
                children=children,
                depart_offset_days=int(item.get("depart_offset_days", 0)),
                min_stay_nights=min_nights,
                max_stay_nights=max_nights,
                preferred_stay_nights=pref_nights,
                dates_per_holiday=int(item.get("dates_per_holiday", scan.dates_per_holiday)),
            )
        )

    if not holidays_raw:
        raise ConfigError("At least one [[holidays]] entry is required.")

    holidays: list[HolidayWindow] = []
    seen_holiday_ids: set[str] = set()
    for item in holidays_raw:
        hid = str(item["id"]).strip()
        if not hid or hid in seen_holiday_ids:
            raise ConfigError(f"Duplicate or empty holiday id: {hid!r}")
        seen_holiday_ids.add(hid)

        start = date.fromisoformat(str(item["start_date"]))
        end = date.fromisoformat(str(item["end_date"]))
        if end <= start:
            raise ConfigError(f"Holiday {hid} end_date must be after start_date.")

        holidays.append(
            HolidayWindow(
                id=hid,
                name=str(item.get("name", hid)),
                season=str(item.get("season", "")),
                year=int(item.get("year", start.year)),
                start_date=start,
                end_date=end,
                allow_early_depart=bool(item.get("allow_early_depart", True)),
            )
        )

    holidays.sort(key=lambda h: h.start_date)

    return AppConfig(
        route=route,
        scan=scan,
        email=email,
        traveler_groups=tuple(traveler_groups),
        holidays=tuple(holidays),
        base_dir=str(path.parent),
    )


def resolve_database_path(config: AppConfig, override: str | Path | None = None) -> Path:
    if override is not None:
        return Path(override).expanduser().resolve()
    db_path = Path(config.scan.database_path)
    if db_path.is_absolute():
        return db_path
    return (Path(config.base_dir) / db_path).resolve()
