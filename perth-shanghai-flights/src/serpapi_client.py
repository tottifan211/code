"""Zero-dependency SerpApi Google Flights client with hard credit cap and strict leg validation."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from .models import (
    AppConfig,
    FlightLeg,
    FlightSegment,
    ScanOutcome,
    ScanPlanItem,
    VerifiedItinerary,
)

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"

logger = logging.getLogger(__name__)


class SerpApiError(RuntimeError):
    """Raised when SerpApi returns an HTTP, network, or payload error."""


class CreditBudgetExceededError(RuntimeError):
    """Raised when a scan attempts to exceed scan.max_credits_per_run."""


@dataclass
class CreditBudget:
    max_credits: int
    used: int = 0

    @property
    def remaining(self) -> int:
        return max(0, self.max_credits - self.used)

    def can_spend(self, amount: int = 1) -> bool:
        return (self.used + amount) <= self.max_credits

    def consume(self, amount: int = 1) -> None:
        if amount < 0:
            raise ValueError("Credit amount must be non-negative.")
        if self.used + amount > self.max_credits:
            raise CreditBudgetExceededError(
                f"SerpApi credit hard cap reached: {self.used}/{self.max_credits} used, "
                f"refusing to spend {amount} more."
            )
        self.used += amount


@dataclass(frozen=True)
class _ParsedCandidate:
    price: int
    leg: FlightLeg
    departure_token: str | None


def build_google_flights_url(
    origin: str,
    destination: str,
    outbound_date: str,
    return_date: str,
    currency: str = "AUD",
    gl: str = "au",
    hl: str = "en",
    adults: int = 1,
    children: int = 0,
) -> str:
    """Build a reliable Google Flights direct search URL as a fallback when SerpApi omits one."""
    pax_parts = [f"{adults} adult{'s' if adults != 1 else ''}"]
    if children > 0:
        pax_parts.append(f"{children} child{'ren' if children != 1 else ''}")
    query = (
        f"Flights from {origin} to {destination} on {outbound_date} "
        f"through {return_date} for {' and '.join(pax_parts)}"
    )
    params = urllib.parse.urlencode(
        {
            "q": query,
            "curr": currency,
            "hl": hl,
            "gl": gl,
        }
    )
    return f"https://www.google.com/travel/flights?{params}"


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("$", "").replace("A$", "")
        if cleaned.isdigit():
            return int(cleaned)
    return None


def parse_and_validate_leg(
    entry: dict[str, Any],
    max_stops: int,
    max_leg_duration_minutes: int,
) -> _ParsedCandidate | None:
    """Parse a SerpApi flight itinerary entry and strictly enforce <= max_stops and <= max_leg_duration."""
    raw_flights = entry.get("flights")
    if not isinstance(raw_flights, list) or not raw_flights:
        return None

    raw_layovers = entry.get("layovers") or []
    if not isinstance(raw_layovers, list):
        raw_layovers = []

    stops = max(len(raw_flights) - 1, len(raw_layovers))
    if stops > max_stops:
        return None

    segments: list[FlightSegment] = []
    airlines: list[str] = []
    flight_numbers: list[str] = []
    seg_duration_sum = 0

    for seg in raw_flights:
        if not isinstance(seg, dict):
            return None
        dep = seg.get("departure_airport") or {}
        arr = seg.get("arrival_airport") or {}
        seg_dur = _parse_int(seg.get("duration")) or 0
        seg_duration_sum += seg_dur

        airline = str(seg.get("airline") or "").strip()
        flight_no = str(seg.get("flight_number") or "").strip()
        if airline:
            airlines.append(airline)
        if flight_no:
            flight_numbers.append(flight_no)

        segments.append(
            FlightSegment(
                airline=airline,
                flight_number=flight_no,
                departure_airport=str(dep.get("id") or "").upper(),
                arrival_airport=str(arr.get("id") or "").upper(),
                departure_time=str(dep.get("time") or ""),
                arrival_time=str(arr.get("time") or ""),
                duration_minutes=seg_dur,
            )
        )

    layover_airports: list[str] = []
    layover_durations: list[int] = []
    layover_sum = 0
    for lay in raw_layovers:
        if not isinstance(lay, dict):
            continue
        code = str(lay.get("id") or lay.get("name") or "").upper().strip()
        if code:
            layover_airports.append(code)
        ldur = _parse_int(lay.get("duration")) or 0
        layover_durations.append(ldur)
        layover_sum += ldur

    total_duration = _parse_int(entry.get("total_duration"))
    if total_duration is None or total_duration <= 0:
        computed = seg_duration_sum + layover_sum
        if computed <= 0:
            return None
        total_duration = computed

    # Strict per-leg duration enforcement (<= 960 min / 16h)
    if total_duration > max_leg_duration_minutes:
        return None

    price = _parse_int(entry.get("price"))
    if price is None or price <= 0:
        return None

    leg = FlightLeg(
        duration_minutes=total_duration,
        stops=stops,
        airlines=tuple(airlines),
        flight_numbers=tuple(flight_numbers),
        departure_airport=segments[0].departure_airport,
        arrival_airport=segments[-1].arrival_airport,
        departure_time=segments[0].departure_time,
        arrival_time=segments[-1].arrival_time,
        layover_airports=tuple(layover_airports),
        layover_durations_minutes=tuple(layover_durations),
        segments=tuple(segments),
    )

    dep_token = entry.get("departure_token")
    token_str = str(dep_token).strip() if dep_token else None

    return _ParsedCandidate(price=price, leg=leg, departure_token=token_str)


def _extract_valid_candidates(
    payload: dict[str, Any],
    max_stops: int,
    max_leg_duration_minutes: int,
) -> list[_ParsedCandidate]:
    raw_items: list[dict[str, Any]] = []
    for key in ("best_flights", "other_flights"):
        items = payload.get(key)
        if isinstance(items, list):
            raw_items.extend(x for x in items if isinstance(x, dict))

    valid: list[_ParsedCandidate] = []
    for entry in raw_items:
        parsed = parse_and_validate_leg(
            entry=entry,
            max_stops=max_stops,
            max_leg_duration_minutes=max_leg_duration_minutes,
        )
        if parsed is not None:
            valid.append(parsed)

    valid.sort(key=lambda c: (c.price, c.leg.duration_minutes, c.leg.stops))
    return valid


def _default_http_get_json(url: str, timeout: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "perth-shanghai-flights-monitor/1.0 (python-stdlib)",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise SerpApiError(f"SerpApi HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise SerpApiError(f"SerpApi network error: {exc.reason}") from exc
    except TimeoutError as exc:
        raise SerpApiError("SerpApi request timed out.") from exc

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise SerpApiError(f"Invalid JSON returned by SerpApi: {exc}") from exc

    if not isinstance(payload, dict):
        raise SerpApiError("SerpApi returned non-object JSON response.")

    if "error" in payload and payload["error"]:
        raise SerpApiError(f"SerpApi API error: {payload['error']}")

    return payload


TransportFn = Callable[[str, int], dict[str, Any]]


class SerpApiFlightsClient:
    """SerpApi Google Flights client with hard per-run credit ceiling and both-leg validation."""

    def __init__(
        self,
        api_key: str,
        config: AppConfig,
        budget: CreditBudget | None = None,
        transport: TransportFn | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("SERPAPI_API_KEY is required for live SerpApi scans.")
        self._api_key = api_key.strip()
        self._config = config
        self.budget = budget if budget is not None else CreditBudget(max_credits=config.scan.max_credits_per_run)
        self._transport = transport if transport is not None else _default_http_get_json

    def _build_params(
        self,
        item: ScanPlanItem,
        departure_token: str | None = None,
    ) -> dict[str, str]:
        route = self._config.route
        scan = self._config.scan
        params: dict[str, str] = {
            "engine": "google_flights",
            "departure_id": route.origin,
            "arrival_id": route.destination,
            "outbound_date": item.outbound_date.isoformat(),
            "return_date": item.return_date.isoformat(),
            "type": "1",  # Round trip
            "travel_class": str(route.travel_class_code),
            "stops": str(route.serpapi_stops_code),
            "max_duration": str(route.max_leg_duration_minutes),
            "adults": str(item.group.adults),
            "currency": route.currency,
            "gl": scan.gl,
            "hl": scan.hl,
            "sort_by": "2",  # Sort by price ascending
            "api_key": self._api_key,
        }
        if item.group.children > 0:
            params["children"] = str(item.group.children)
        if scan.deep_search:
            params["deep_search"] = "true"
        if departure_token:
            params["departure_token"] = departure_token
        return params

    def _request(self, params: dict[str, str]) -> dict[str, Any]:
        # Strictly enforce hard credit cap BEFORE issuing any network request
        self.budget.consume(1)
        query = urllib.parse.urlencode(params)
        url = f"{SERPAPI_ENDPOINT}?{query}"
        return self._transport(url, self._config.scan.request_timeout_seconds)

    def scan_item(self, item: ScanPlanItem) -> ScanOutcome:
        route = self._config.route
        scan = self._config.scan
        credits_before = self.budget.used

        fallback_url = build_google_flights_url(
            origin=route.origin,
            destination=route.destination,
            outbound_date=item.outbound_date.isoformat(),
            return_date=item.return_date.isoformat(),
            currency=route.currency,
            gl=scan.gl,
            hl=scan.hl,
            adults=item.group.adults,
            children=item.group.children,
        )

        if not self.budget.can_spend(1):
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=0,
                status="budget_exhausted",
                message=f"已达单次运行硬上限 ({self.budget.max_credits} credits)，跳过剩余查询。",
                google_flights_url=fallback_url,
            )

        try:
            outbound_payload = self._request(self._build_params(item))
        except CreditBudgetExceededError as exc:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="budget_exhausted",
                message=str(exc),
                google_flights_url=fallback_url,
            )
        except SerpApiError as exc:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="error",
                message=str(exc),
                google_flights_url=fallback_url,
            )

        meta = outbound_payload.get("search_metadata") or {}
        outbound_url = str(meta.get("google_flights_url") or fallback_url)

        price_insights = outbound_payload.get("price_insights") or {}
        price_level = price_insights.get("price_level")
        typical_range = price_insights.get("typical_price_range") or []
        typical_low = _parse_int(typical_range[0]) if len(typical_range) >= 2 else None
        typical_high = _parse_int(typical_range[1]) if len(typical_range) >= 2 else None

        valid_outbounds = _extract_valid_candidates(
            payload=outbound_payload,
            max_stops=route.max_stops,
            max_leg_duration_minutes=route.max_leg_duration_minutes,
        )

        if not valid_outbounds:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="no_valid_outbound",
                message=(
                    f"未找到满足约束的去程航班 (<= {route.max_leg_duration_minutes}分钟 且 <= {route.max_stops}次中转)。"
                ),
                google_flights_url=outbound_url,
            )

        if not scan.verify_return_leg:
            best_out = valid_outbounds[0]
            itinerary = VerifiedItinerary(
                holiday_id=item.holiday.id,
                holiday_name=item.holiday.name,
                group_id=item.group.id,
                group_label=item.group.label,
                adults=item.group.adults,
                children=item.group.children,
                outbound_date=item.outbound_date.isoformat(),
                return_date=item.return_date.isoformat(),
                stay_nights=item.stay_nights,
                currency=route.currency,
                total_price_aud=best_out.price,
                outbound_leg=best_out.leg,
                return_leg=None,
                return_verified=False,
                google_flights_url=outbound_url,
                price_level=str(price_level) if price_level else None,
                typical_low_aud=typical_low,
                typical_high_aud=typical_high,
                status="ok",
                note="未开启回程校验 (verify_return_leg = false)",
            )
            return ScanOutcome(
                plan_item=item,
                best_itinerary=itinerary,
                credits_used=self.budget.used - credits_before,
                status="ok",
                google_flights_url=outbound_url,
            )

        # Verify return legs for up to verify_top_k cheapest qualifying outbound candidates
        candidates_to_verify = [c for c in valid_outbounds if c.departure_token][: scan.verify_top_k]
        if not candidates_to_verify:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="no_valid_return",
                message="符合条件的去程缺少 departure_token，无法校验回程耗时。",
                google_flights_url=outbound_url,
            )

        best_verified: VerifiedItinerary | None = None
        budget_hit_during_verify = False
        last_error_msg = ""

        for out_cand in candidates_to_verify:
            if not self.budget.can_spend(1):
                budget_hit_during_verify = True
                break

            try:
                return_payload = self._request(
                    self._build_params(item, departure_token=out_cand.departure_token)
                )
            except CreditBudgetExceededError:
                budget_hit_during_verify = True
                break
            except SerpApiError as exc:
                last_error_msg = str(exc)
                logger.warning("Return leg verification failed for %s/%s: %s", item.holiday.id, item.group.id, exc)
                continue

            ret_meta = return_payload.get("search_metadata") or {}
            best_url = str(ret_meta.get("google_flights_url") or outbound_url)

            valid_returns = _extract_valid_candidates(
                payload=return_payload,
                max_stops=route.max_stops,
                max_leg_duration_minutes=route.max_leg_duration_minutes,
            )
            if not valid_returns:
                continue

            best_ret = valid_returns[0]
            confirmed_price = best_ret.price or out_cand.price

            candidate_itinerary = VerifiedItinerary(
                holiday_id=item.holiday.id,
                holiday_name=item.holiday.name,
                group_id=item.group.id,
                group_label=item.group.label,
                adults=item.group.adults,
                children=item.group.children,
                outbound_date=item.outbound_date.isoformat(),
                return_date=item.return_date.isoformat(),
                stay_nights=item.stay_nights,
                currency=route.currency,
                total_price_aud=confirmed_price,
                outbound_leg=out_cand.leg,
                return_leg=best_ret.leg,
                return_verified=True,
                google_flights_url=best_url,
                price_level=str(price_level) if price_level else None,
                typical_low_aud=typical_low,
                typical_high_aud=typical_high,
                status="ok",
                note="去程与回程均已严格校验 (<=16h, <=1中转)",
            )

            if best_verified is None:
                best_verified = candidate_itinerary
            else:
                cur_total_dur = candidate_itinerary.outbound_leg.duration_minutes + (
                    candidate_itinerary.return_leg.duration_minutes if candidate_itinerary.return_leg else 0
                )
                prev_total_dur = best_verified.outbound_leg.duration_minutes + (
                    best_verified.return_leg.duration_minutes if best_verified.return_leg else 0
                )
                if (candidate_itinerary.total_price_aud, cur_total_dur) < (
                    best_verified.total_price_aud,
                    prev_total_dur,
                ):
                    best_verified = candidate_itinerary

        if best_verified is not None:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=best_verified,
                credits_used=self.budget.used - credits_before,
                status="ok",
                google_flights_url=best_verified.google_flights_url,
            )

        if budget_hit_during_verify:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="budget_exhausted",
                message=f"校验回程前触发单次额度上限 ({self.budget.max_credits} credits)。",
                google_flights_url=outbound_url,
            )

        if last_error_msg:
            return ScanOutcome(
                plan_item=item,
                best_itinerary=None,
                credits_used=self.budget.used - credits_before,
                status="error",
                message=f"回程查询失败: {last_error_msg}",
                google_flights_url=outbound_url,
            )

        return ScanOutcome(
            plan_item=item,
            best_itinerary=None,
            credits_used=self.budget.used - credits_before,
            status="no_valid_return",
            message=(
                f"前 {scan.verify_top_k} 个去程方案均无满足约束的回程航班 "
                f"(<= {route.max_leg_duration_minutes}分钟 且 <= {route.max_stops}次中转)。"
            ),
            google_flights_url=outbound_url,
        )
