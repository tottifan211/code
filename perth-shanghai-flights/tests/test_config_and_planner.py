"""Unit tests for config.toml validation and WA school holiday core date planner."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import tempfile
import unittest

from src.config import ConfigError, load_config
from src.planner import build_scan_plan, compute_core_dates

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"


class TestConfigAndPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(CONFIG_PATH)

    def test_route_and_scan_defaults(self) -> None:
        self.assertEqual(self.config.route.origin, "PER")
        self.assertEqual(self.config.route.destination, "PVG")
        self.assertEqual(self.config.route.currency, "AUD")
        self.assertEqual(self.config.route.cabin, "economy")
        self.assertEqual(self.config.route.max_stops, 1)
        self.assertEqual(self.config.route.max_leg_duration_minutes, 960)
        self.assertEqual(self.config.route.travel_class_code, 1)
        self.assertEqual(self.config.route.serpapi_stops_code, 2)

        self.assertEqual(self.config.scan.provider, "serpapi")
        self.assertTrue(self.config.scan.verify_return_leg)
        self.assertEqual(self.config.scan.verify_top_k, 1)
        self.assertEqual(self.config.scan.min_advance_days, 30)
        self.assertEqual(self.config.scan.max_credits_per_run, 20)
        self.assertEqual(self.config.scan.timezone, "Australia/Perth")

    def test_traveler_groups_match_requirements(self) -> None:
        self.assertEqual(len(self.config.traveler_groups), 2)
        mom = self.config.group_by_id("mom_and_6yo")
        dad = self.config.group_by_id("dad_and_11yo")
        self.assertIsNotNone(mom)
        self.assertIsNotNone(dad)
        assert mom is not None and dad is not None

        self.assertEqual((mom.adults, mom.children), (1, 1))
        self.assertEqual(mom.depart_offset_days, -7)
        self.assertEqual((mom.min_stay_nights, mom.max_stay_nights), (18, 21))

        self.assertEqual((dad.adults, dad.children), (1, 1))
        self.assertEqual(dad.depart_offset_days, -1)
        self.assertEqual((dad.min_stay_nights, dad.max_stay_nights), (10, 14))

    def test_wa_2027_2028_holidays_and_summer_no_early_depart(self) -> None:
        ids = [h.id for h in self.config.holidays]
        self.assertEqual(
            ids,
            [
                "summer_2027",
                "autumn_2027",
                "winter_2027",
                "spring_2027",
                "summer_2028",
                "autumn_2028",
                "winter_2028",
                "spring_2028",
            ],
        )

        summer_2027 = self.config.holiday_by_id("summer_2027")
        summer_2028 = self.config.holiday_by_id("summer_2028")
        assert summer_2027 is not None and summer_2028 is not None
        self.assertFalse(summer_2027.allow_early_depart)
        self.assertFalse(summer_2028.allow_early_depart)
        self.assertEqual((summer_2027.start_date, summer_2027.end_date), (date(2027, 1, 3), date(2027, 1, 31)))
        self.assertEqual((summer_2028.start_date, summer_2028.end_date), (date(2028, 1, 3), date(2028, 2, 1)))

        mom = self.config.group_by_id("mom_and_6yo")
        dad = self.config.group_by_id("dad_and_11yo")
        assert mom is not None and dad is not None

        # Neither group may depart before Jan 3 for Summer holidays (avoid Christmas)
        for summer in (summer_2027, summer_2028):
            mom_out, mom_ret, mom_nights = compute_core_dates(summer, mom)
            dad_out, dad_ret, dad_nights = compute_core_dates(summer, dad)
            self.assertEqual(mom_out, summer.start_date)
            self.assertEqual(dad_out, summer.start_date)
            self.assertTrue(18 <= mom_nights <= 21)
            self.assertTrue(10 <= dad_nights <= 14)
            self.assertLessEqual(mom_ret, summer.end_date)
            self.assertLessEqual(dad_ret, summer.end_date)

    def test_regular_holidays_early_depart_and_stay_bounds(self) -> None:
        mom = self.config.group_by_id("mom_and_6yo")
        dad = self.config.group_by_id("dad_and_11yo")
        assert mom is not None and dad is not None

        autumn_2027 = self.config.holiday_by_id("autumn_2027")
        assert autumn_2027 is not None
        self.assertTrue(autumn_2027.allow_early_depart)

        mom_out, mom_ret, mom_nights = compute_core_dates(autumn_2027, mom)
        dad_out, dad_ret, dad_nights = compute_core_dates(autumn_2027, dad)

        self.assertEqual(mom_out, date(2027, 4, 3))  # 2027-04-10 - 7 days
        self.assertEqual(dad_out, date(2027, 4, 9))  # 2027-04-10 - 1 day
        self.assertEqual(mom_nights, 20)
        self.assertEqual(dad_nights, 14)
        self.assertEqual(mom_ret, date(2027, 4, 23))
        self.assertEqual(dad_ret, date(2027, 4, 23))  # Whole family can return together!

    def test_monthly_scan_plan_credit_range_is_12_to_16(self) -> None:
        # Jan 2027 first Tuesday: Autumn/Winter/Spring 2027 (3 holidays x 2 groups x 2 credits = 12)
        jan_plan = build_scan_plan(self.config, reference_date=date(2027, 1, 5))
        self.assertEqual(len(jan_plan.items), 6)
        self.assertEqual(jan_plan.estimated_max_credits, 12)
        self.assertFalse(jan_plan.exceeds_budget)

        # Mar 2027 first Tuesday: Autumn/Winter/Spring 2027 + Summer 2028 (4 holidays x 2 x 2 = 16)
        mar_plan = build_scan_plan(self.config, reference_date=date(2027, 3, 2))
        self.assertEqual(len(mar_plan.items), 8)
        self.assertEqual(mar_plan.estimated_max_credits, 16)
        self.assertFalse(mar_plan.exceeds_budget)

    def test_config_rejects_excessive_duration_or_stops(self) -> None:
        raw = CONFIG_PATH.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            bad_dur = Path(tmp) / "bad_dur.toml"
            bad_dur.write_text(
                raw.replace("max_leg_duration_minutes = 960", "max_leg_duration_minutes = 1020"),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(bad_dur)

            bad_stops = Path(tmp) / "bad_stops.toml"
            bad_stops.write_text(
                raw.replace("max_stops = 1", "max_stops = 2"),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(bad_stops)


if __name__ == "__main__":
    unittest.main()
