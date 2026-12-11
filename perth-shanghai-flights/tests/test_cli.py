"""End-to-end offline CLI tests verifying 0-credit guards, mocked scan, and email_only mode."""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Any
import unittest
import urllib.parse

from src.cli import main

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"


def _fake_serpapi_transport(url: str, timeout: int) -> dict[str, Any]:
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    if "departure_token" not in qs:
        return {
            "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights?step=out"},
            "best_flights": [
                {
                    "price": 2300,
                    "total_duration": 730,
                    "departure_token": "tok_cli_1",
                    "flights": [
                        {
                            "airline": "Singapore Airlines",
                            "flight_number": "SQ224",
                            "departure_airport": {"id": "PER", "time": "06:40"},
                            "arrival_airport": {"id": "SIN", "time": "12:00"},
                            "duration": 320,
                        },
                        {
                            "airline": "Singapore Airlines",
                            "flight_number": "SQ830",
                            "departure_airport": {"id": "SIN", "time": "13:30"},
                            "arrival_airport": {"id": "PVG", "time": "18:50"},
                            "duration": 320,
                        },
                    ],
                    "layovers": [{"id": "SIN", "duration": 90}],
                }
            ],
        }
    return {
        "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights?step=ret"},
        "best_flights": [
            {
                "price": 2360,
                "total_duration": 760,
                "flights": [
                    {
                        "airline": "Singapore Airlines",
                        "flight_number": "SQ827",
                        "departure_airport": {"id": "PVG", "time": "08:20"},
                        "arrival_airport": {"id": "SIN", "time": "13:45"},
                        "duration": 325,
                    },
                    {
                        "airline": "Singapore Airlines",
                        "flight_number": "SQ215",
                        "departure_airport": {"id": "SIN", "time": "15:35"},
                        "arrival_airport": {"id": "PER", "time": "21:00"},
                        "duration": 325,
                    },
                ],
                "layovers": [{"id": "SIN", "duration": 110}],
            }
        ],
    }


class TestCliEndToEnd(unittest.TestCase):
    def test_only_first_tuesday_exits_with_zero_credits_on_non_tuesday(self) -> None:
        calls = 0
        emails_sent = 0

        def counting_transport(url: str, timeout: int) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return _fake_serpapi_transport(url, timeout)

        def fake_sender(**kwargs):
            nonlocal emails_sent
            emails_sent += 1

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "flights.db"
            # 2027-01-06 is Wednesday -> must exit 0 with 0 calls even using shorthand without 'scan'
            rc = main(
                argv=[
                    "--only-first-tuesday",
                    "--email",
                    "--config",
                    str(CONFIG_PATH),
                    "--db",
                    str(db_path),
                    "--date",
                    "2027-01-06",
                ],
                transport=counting_transport,
                env={},
                smtp_sender=fake_sender,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(calls, 0)
            self.assertEqual(emails_sent, 0)
            self.assertFalse(db_path.exists())

    def test_first_tuesday_scan_then_email_only(self) -> None:
        calls = 0
        sent: list[dict[str, Any]] = []

        def counting_transport(url: str, timeout: int) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return _fake_serpapi_transport(url, timeout)

        def fake_sender(**kwargs):
            sent.append(kwargs)

        fake_env = {
            "SERPAPI_API_KEY": "offline_dummy_key",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "bot@example.com",
            "SMTP_PASSWORD": "app-password",
            "EMAIL_FROM": "bot@example.com",
            "EMAIL_TO": "family@example.com",
        }

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "flights.db"
            html_out = Path(tmp) / "report.html"

            # 1) Plan mode consumes 0 credits
            rc_plan = main(
                argv=["plan", "--config", str(CONFIG_PATH), "--date", "2027-01-05"],
                transport=counting_transport,
                env=fake_env,
                smtp_sender=fake_sender,
            )
            self.assertEqual(rc_plan, 0)
            self.assertEqual(calls, 0)

            # 2) First Tuesday (2027-01-05) scan + email -> 3 holidays x 2 groups x 2 calls = 12 credits
            rc_scan = main(
                argv=[
                    "scan",
                    "--only-first-tuesday",
                    "--email",
                    "--config",
                    str(CONFIG_PATH),
                    "--db",
                    str(db_path),
                    "--date",
                    "2027-01-05",
                    "--out-html",
                    str(html_out),
                ],
                transport=counting_transport,
                env=fake_env,
                smtp_sender=fake_sender,
            )
            self.assertEqual(rc_scan, 0)
            self.assertEqual(calls, 12)
            self.assertEqual(len(sent), 1)
            self.assertTrue(db_path.exists())
            self.assertTrue(html_out.exists())
            self.assertIn("A$4,720", sent[0]["html_body"])  # 2360 * 2 = 4720 family total

            # 3) email_only sends report from SQLite with 0 additional SerpApi calls
            rc_email = main(
                argv=[
                    "email_only",
                    "--config",
                    str(CONFIG_PATH),
                    "--db",
                    str(db_path),
                ],
                transport=counting_transport,
                env=fake_env,
                smtp_sender=fake_sender,
            )
            self.assertEqual(rc_email, 0)
            self.assertEqual(calls, 12)  # Still 12 -> 0 extra credits
            self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
