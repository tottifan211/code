"""Offline mocked unit tests for SerpApi Google Flights client, strict <=960m/<=1-stop validation, and hard credit cap."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
import unittest
import urllib.parse

from src.config import load_config
from src.planner import build_scan_plan
from src.serpapi_client import (
    CreditBudget,
    CreditBudgetExceededError,
    SerpApiFlightsClient,
    parse_and_validate_leg,
)

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"


def _make_flight_entry(
    price: int,
    total_duration: int,
    segments: list[dict[str, Any]],
    layovers: list[dict[str, Any]] | None = None,
    departure_token: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "price": price,
        "total_duration": total_duration,
        "flights": segments,
    }
    if layovers:
        entry["layovers"] = layovers
    if departure_token:
        entry["departure_token"] = departure_token
    return entry


def _seg(airline: str, fn: str, dep: str, arr: str, dep_t: str, arr_t: str, dur: int) -> dict[str, Any]:
    return {
        "airline": airline,
        "flight_number": fn,
        "departure_airport": {"id": dep, "time": dep_t},
        "arrival_airport": {"id": arr, "time": arr_t},
        "duration": dur,
    }


class TestSerpApiValidationAndBudget(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(CONFIG_PATH)
        self.plan = build_scan_plan(self.config, reference_date=date(2027, 1, 5))
        self.sample_item = self.plan.items[0]

    def test_strict_leg_duration_and_stop_limits(self) -> None:
        # Exactly 960 min and 1 stop -> VALID
        ok_entry = _make_flight_entry(
            price=2100,
            total_duration=960,
            segments=[
                _seg("Singapore Airlines", "SQ224", "PER", "SIN", "06:40", "12:00", 320),
                _seg("Singapore Airlines", "SQ830", "SIN", "PVG", "15:10", "20:40", 330),
            ],
            layovers=[{"id": "SIN", "duration": 310}],
            departure_token="tok_ok",
        )
        parsed = parse_and_validate_leg(ok_entry, max_stops=1, max_leg_duration_minutes=960)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.price, 2100)
        self.assertEqual(parsed.leg.duration_minutes, 960)
        self.assertEqual(parsed.leg.stops, 1)
        self.assertEqual(parsed.leg.layover_airports, ("SIN",))

        # 961 min (1 minute over 16h) -> REJECTED
        too_long = dict(ok_entry, total_duration=961)
        self.assertIsNone(parse_and_validate_leg(too_long, max_stops=1, max_leg_duration_minutes=960))

        # 2 stops (3 segments) even if under 960 min -> REJECTED
        two_stops = _make_flight_entry(
            price=1800,
            total_duration=880,
            segments=[
                _seg("Carrier", "XX1", "PER", "KUL", "06:00", "11:00", 300),
                _seg("Carrier", "XX2", "KUL", "HKG", "12:00", "16:00", 240),
                _seg("Carrier", "XX3", "HKG", "PVG", "17:00", "19:30", 150),
            ],
            layovers=[{"id": "KUL", "duration": 60}, {"id": "HKG", "duration": 60}],
            departure_token="tok_2stops",
        )
        self.assertIsNone(parse_and_validate_leg(two_stops, max_stops=1, max_leg_duration_minutes=960))

    def test_outbound_and_return_both_validated_and_params_checked(self) -> None:
        recorded_urls: list[str] = []

        def fake_transport(url: str, timeout: int) -> dict[str, Any]:
            recorded_urls.append(url)
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            if "departure_token" not in qs:
                # Outbound response: includes an invalid >16h cheaper flight and a valid 1-stop flight
                return {
                    "search_metadata": {
                        "google_flights_url": "https://www.google.com/travel/flights?out=1"
                    },
                    "price_insights": {
                        "price_level": "low",
                        "typical_price_range": [2400, 3200],
                    },
                    "best_flights": [
                        # Cheap but 17h (1020 min) -> MUST be ignored
                        _make_flight_entry(
                            price=1650,
                            total_duration=1020,
                            segments=[
                                _seg("CheapAir", "CA1", "PER", "KUL", "01:00", "06:30", 330),
                                _seg("CheapAir", "CA2", "KUL", "PVG", "12:30", "18:00", 330),
                            ],
                            layovers=[{"id": "KUL", "duration": 360}],
                            departure_token="tok_too_long",
                        ),
                        # Valid 12h20m (740 min) 1 stop -> SHOULD be selected
                        _make_flight_entry(
                            price=2280,
                            total_duration=740,
                            segments=[
                                _seg("Cathay Pacific", "CX170", "PER", "HKG", "23:55", "07:45", 470),
                                _seg("Cathay Pacific", "CX368", "HKG", "PVG", "09:30", "12:15", 165),
                            ],
                            layovers=[{"id": "HKG", "duration": 105}],
                            departure_token="tok_cx_valid",
                        ),
                    ],
                }
            # Return response for tok_cx_valid: includes a cheaper >16h return and a valid 13h return
            self.assertEqual(qs["departure_token"][0], "tok_cx_valid")
            return {
                "search_metadata": {
                    "google_flights_url": "https://www.google.com/travel/flights?verified=cx"
                },
                "best_flights": [
                    # Cheaper return but 975 min -> MUST be rejected!
                    _make_flight_entry(
                        price=2250,
                        total_duration=975,
                        segments=[
                            _seg("Cathay Pacific", "CX365", "PVG", "HKG", "09:00", "11:45", 165),
                            _seg("Cathay Pacific", "CX171", "HKG", "PER", "17:45", "01:15", 450),
                        ],
                        layovers=[{"id": "HKG", "duration": 360}],
                    ),
                    # Valid return 780 min (13h) -> MUST be chosen!
                    _make_flight_entry(
                        price=2350,
                        total_duration=780,
                        segments=[
                            _seg("Cathay Pacific", "CX367", "PVG", "HKG", "12:15", "15:00", 165),
                            _seg("Cathay Pacific", "CX171", "HKG", "PER", "17:45", "01:15", 450),
                        ],
                        layovers=[{"id": "HKG", "duration": 165}],
                    ),
                ],
            }

        client = SerpApiFlightsClient(api_key="test_key_offline", config=self.config, transport=fake_transport)
        outcome = client.scan_item(self.sample_item)

        self.assertEqual(outcome.status, "ok")
        self.assertEqual(outcome.credits_used, 2)
        self.assertEqual(client.budget.used, 2)
        self.assertIsNotNone(outcome.best_itinerary)
        assert outcome.best_itinerary is not None

        itin = outcome.best_itinerary
        self.assertTrue(itin.return_verified)
        self.assertEqual(itin.total_price_aud, 2350)
        self.assertEqual(itin.outbound_leg.duration_minutes, 740)
        self.assertIsNotNone(itin.return_leg)
        assert itin.return_leg is not None
        self.assertEqual(itin.return_leg.duration_minutes, 780)
        self.assertEqual(itin.google_flights_url, "https://www.google.com/travel/flights?verified=cx")
        self.assertEqual(itin.price_level, "low")
        self.assertEqual((itin.typical_low_aud, itin.typical_high_aud), (2400, 3200))

        # Check exact SerpApi query parameters on outbound request
        out_qs = urllib.parse.parse_qs(urllib.parse.urlparse(recorded_urls[0]).query)
        self.assertEqual(out_qs["engine"][0], "google_flights")
        self.assertEqual(out_qs["departure_id"][0], "PER")
        self.assertEqual(out_qs["arrival_id"][0], "PVG")
        self.assertEqual(out_qs["type"][0], "1")
        self.assertEqual(out_qs["travel_class"][0], "1")
        self.assertEqual(out_qs["stops"][0], "2")
        self.assertEqual(out_qs["max_duration"][0], "960")
        self.assertEqual(out_qs["currency"][0], "AUD")
        self.assertEqual(out_qs["adults"][0], "1")
        self.assertEqual(out_qs["children"][0], "1")

    def test_rejects_when_all_return_legs_exceed_16_hours(self) -> None:
        def fake_transport(url: str, timeout: int) -> dict[str, Any]:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            if "departure_token" not in qs:
                return {
                    "best_flights": [
                        _make_flight_entry(
                            price=2000,
                            total_duration=720,
                            segments=[_seg("China Eastern", "MU716", "PER", "PVG", "22:00", "08:00", 600)],
                            departure_token="tok_mu",
                        )
                    ]
                }
            # Return leg is 17h (1020m) -> invalid!
            return {
                "best_flights": [
                    _make_flight_entry(
                        price=2000,
                        total_duration=1020,
                        segments=[
                            _seg("China Eastern", "MU1", "PVG", "CAN", "08:00", "10:30", 150),
                            _seg("China Eastern", "MU2", "CAN", "PER", "17:30", "01:00", 450),
                        ],
                        layovers=[{"id": "CAN", "duration": 420}],
                    )
                ]
            }

        client = SerpApiFlightsClient(api_key="test_key_offline", config=self.config, transport=fake_transport)
        outcome = client.scan_item(self.sample_item)
        self.assertEqual(outcome.status, "no_valid_return")
        self.assertIsNone(outcome.best_itinerary)
        self.assertEqual(outcome.credits_used, 2)

    def test_hard_credit_cap_never_exceeded(self) -> None:
        calls = 0

        def fake_transport(url: str, timeout: int) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return {
                "best_flights": [
                    _make_flight_entry(
                        price=2100,
                        total_duration=700,
                        segments=[_seg("SQ", "SQ224", "PER", "PVG", "06:00", "17:40", 700)],
                        departure_token="tok_any",
                    )
                ]
            }

        # Cap at 3 credits while plan has 6 items (would otherwise want 12 credits)
        budget = CreditBudget(max_credits=3)
        client = SerpApiFlightsClient(
            api_key="test_key_offline",
            config=self.config,
            budget=budget,
            transport=fake_transport,
        )
        outcomes = [client.scan_item(item) for item in self.plan.items]

        self.assertEqual(calls, 3)
        self.assertEqual(budget.used, 3)
        self.assertEqual(outcomes[0].status, "ok")  # 2 credits used
        self.assertEqual(outcomes[1].status, "budget_exhausted")  # 1 outbound credit used, return blocked
        self.assertEqual(outcomes[2].status, "budget_exhausted")  # 0 credits used

        with self.assertRaises(CreditBudgetExceededError):
            budget.consume(1)


if __name__ == "__main__":
    unittest.main()
