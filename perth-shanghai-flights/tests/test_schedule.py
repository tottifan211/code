"""Unit tests for Australia/Perth timezone and first-Tuesday-of-month gate."""

from __future__ import annotations

from datetime import date, datetime, timezone
import unittest

from src.schedule import (
    first_tuesday_of_month,
    is_first_tuesday_of_month,
    today_in_timezone,
)


class TestScheduleGate(unittest.TestCase):
    def test_first_tuesday_dates_2027(self) -> None:
        self.assertEqual(first_tuesday_of_month(2027, 1), date(2027, 1, 5))
        self.assertEqual(first_tuesday_of_month(2027, 2), date(2027, 2, 2))
        self.assertEqual(first_tuesday_of_month(2027, 6), date(2027, 6, 1))

        self.assertTrue(is_first_tuesday_of_month(date(2027, 1, 5)))
        self.assertFalse(is_first_tuesday_of_month(date(2027, 1, 4)))  # Monday
        self.assertFalse(is_first_tuesday_of_month(date(2027, 1, 6)))  # Wednesday
        self.assertFalse(is_first_tuesday_of_month(date(2027, 1, 12)))  # Second Tuesday

    def test_cron_utc_0100_maps_to_perth_0900_awst(self) -> None:
        # 2027-01-05 01:00 UTC == 2027-01-05 09:00 AWST (Tuesday, 1st Tuesday of Jan 2027)
        utc_tue = datetime(2027, 1, 5, 1, 0, tzinfo=timezone.utc)
        self.assertEqual(today_in_timezone("Australia/Perth", now_utc=utc_tue), date(2027, 1, 5))
        self.assertTrue(is_first_tuesday_of_month(tz_name="Australia/Perth", now_utc=utc_tue))

        # 2027-01-04 17:00 UTC == 2027-01-05 01:00 AWST (already Tuesday in Perth!)
        utc_mon_evening = datetime(2027, 1, 4, 17, 0, tzinfo=timezone.utc)
        self.assertEqual(today_in_timezone("Australia/Perth", now_utc=utc_mon_evening), date(2027, 1, 5))
        self.assertTrue(is_first_tuesday_of_month(tz_name="Australia/Perth", now_utc=utc_mon_evening))

        # 2027-01-06 01:00 UTC == 2027-01-06 09:00 AWST (Wednesday -> must be False)
        utc_wed = datetime(2027, 1, 6, 1, 0, tzinfo=timezone.utc)
        self.assertFalse(is_first_tuesday_of_month(tz_name="Australia/Perth", now_utc=utc_wed))


if __name__ == "__main__":
    unittest.main()
