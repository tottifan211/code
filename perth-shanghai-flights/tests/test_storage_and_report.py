"""Unit tests for SQLite persistence, monthly price deltas, Chinese HTML report, and mocked SMTP mailer."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import tempfile
import unittest

from src.config import load_config
from src.mailer import MailerConfigError, SmtpSettings, send_html_email
from src.models import FlightLeg, FlightSegment, ScanOutcome, VerifiedItinerary
from src.planner import build_scan_plan
from src.report import build_email_subject, render_html_email, render_text_summary
from src.storage import FlightStorage

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"


def _make_leg(airline: str, dur: int, stops: int, dep: str, arr: str) -> FlightLeg:
    return FlightLeg(
        duration_minutes=dur,
        stops=stops,
        airlines=(airline,),
        flight_numbers=(f"{airline[:2].upper()}101",),
        departure_airport=dep,
        arrival_airport=arr,
        departure_time="08:00",
        arrival_time="20:00",
        layover_airports=("SIN",) if stops == 1 else (),
        layover_durations_minutes=(120,) if stops == 1 else (),
        segments=(
            FlightSegment(
                airline=airline,
                flight_number=f"{airline[:2].upper()}101",
                departure_airport=dep,
                arrival_airport=arr,
                departure_time="08:00",
                arrival_time="20:00",
                duration_minutes=dur,
            ),
        ),
    )


class _FakeSMTP:
    sent_messages: list[tuple[str, int, str, object]] = []

    def __init__(self, host: str, port: int, timeout: int = 30, context=None) -> None:
        self.host = host
        self.port = port
        self.started_tls = False
        self.logged_in = False

    def __enter__(self) -> "_FakeSMTP":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def ehlo(self) -> None:
        return None

    def starttls(self, context=None) -> None:
        self.started_tls = True

    def login(self, user: str, password: str) -> None:
        self.logged_in = True

    def send_message(self, msg) -> None:
        self.__class__.sent_messages.append((self.host, self.port, "tls" if self.started_tls else "ssl", msg))


class TestStorageReportAndMailer(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(CONFIG_PATH)
        self.plan = build_scan_plan(self.config, reference_date=date(2027, 1, 5), holiday_ids={"autumn_2027"})

    def _save_run_with_prices(
        self,
        storage: FlightStorage,
        run_date: str,
        mom_price: int,
        dad_price: int,
    ) -> int:
        run_id = storage.create_run(
            run_date_perth=run_date,
            trigger_source="test",
            max_credits=20,
            planned_items=len(self.plan.items),
        )
        for item in self.plan.items:
            price = mom_price if item.group.id == "mom_and_6yo" else dad_price
            itin = VerifiedItinerary(
                holiday_id=item.holiday.id,
                holiday_name=item.holiday.name,
                group_id=item.group.id,
                group_label=item.group.label,
                adults=item.group.adults,
                children=item.group.children,
                outbound_date=item.outbound_date.isoformat(),
                return_date=item.return_date.isoformat(),
                stay_nights=item.stay_nights,
                currency="AUD",
                total_price_aud=price,
                outbound_leg=_make_leg("Singapore Airlines", 750, 1, "PER", "PVG"),
                return_leg=_make_leg("Singapore Airlines", 780, 1, "PVG", "PER"),
                return_verified=True,
                google_flights_url=f"https://www.google.com/travel/flights?group={item.group.id}",
                price_level="low",
                typical_low_aud=2300,
                typical_high_aud=3100,
            )
            storage.save_outcome(
                run_id,
                ScanOutcome(
                    plan_item=item,
                    best_itinerary=itin,
                    credits_used=2,
                    status="ok",
                    google_flights_url=itin.google_flights_url,
                ),
            )
        storage.finalize_run(run_id, credits_used=4, succeeded_items=2, status="completed")
        return run_id

    def test_monthly_comparison_and_chinese_html_email(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = FlightStorage(Path(tmp) / "flights.db")
            self._save_run_with_prices(storage, "2027-01-05", mom_price=2600, dad_price=2800)  # Family = 5400
            run2 = self._save_run_with_prices(storage, "2027-02-02", mom_price=2400, dad_price=2500)  # Family = 4900

            report = storage.build_report_data(self.config, run_id=run2)
            self.assertTrue(report["has_data"])
            self.assertEqual(len(report["holidays"]), 1)

            card = report["holidays"][0]
            self.assertEqual(card["family_total_aud"], 4900)
            self.assertEqual(card["previous_family_total_aud"], 5400)
            self.assertEqual(card["family_delta_aud"], -500)
            self.assertEqual(card["family_delta_pct"], -9.3)
            self.assertEqual(len(report["history"]), 2)

            subject = build_email_subject(report, self.config)
            self.assertIn("A$4,900", subject)
            self.assertIn("降A$500", subject)

            text = render_text_summary(report, self.config)
            self.assertIn("2027 Autumn 秋假", text)
            self.assertIn("A$4,900", text)
            self.assertIn("https://www.google.com/travel/flights?group=mom_and_6yo", text)

            html = render_html_email(report, self.config)
            self.assertIn("西澳公校假期往返机票月报", html)
            self.assertIn("A$4,900", html)
            self.assertIn("▼ -A$500", html)
            self.assertIn("妈妈 + 6岁娃", html)
            self.assertIn("爸爸 + 11岁娃", html)
            self.assertIn("双程已校验 ≤16h", html)
            self.assertIn("https://www.google.com/travel/flights?group=dad_and_11yo", html)

    def test_mailer_starttls_and_ssl_and_missing_env(self) -> None:
        with self.assertRaises(MailerConfigError):
            SmtpSettings.from_env(env={})

        _FakeSMTP.sent_messages.clear()
        settings_tls = SmtpSettings.from_env(
            env={
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "587",
                "SMTP_USER": "bot@example.com",
                "SMTP_PASSWORD": "secret",
                "EMAIL_FROM": "bot@example.com",
                "EMAIL_TO": "mom@example.com, dad@example.com",
            }
        )
        msg = send_html_email(
            settings=settings_tls,
            subject="测试主题",
            text_body="纯文本内容",
            html_body="<h1>中文 HTML</h1>",
            smtp_class=_FakeSMTP,
        )
        self.assertEqual(len(_FakeSMTP.sent_messages), 1)
        self.assertEqual(_FakeSMTP.sent_messages[0][2], "tls")
        self.assertEqual(msg["To"], "mom@example.com, dad@example.com")

        settings_ssl = SmtpSettings.from_env(
            env={
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "465",
                "SMTP_USER": "bot@example.com",
                "SMTP_PASSWORD": "secret",
                "EMAIL_FROM": "bot@example.com",
                "EMAIL_TO": "family@example.com",
            }
        )
        send_html_email(
            settings=settings_ssl,
            subject="SSL 测试",
            text_body="文本",
            html_body="<p>HTML</p>",
            smtp_ssl_class=_FakeSMTP,
        )
        self.assertEqual(len(_FakeSMTP.sent_messages), 2)
        self.assertEqual(_FakeSMTP.sent_messages[1][2], "ssl")

    def test_mailer_infers_host_port_from_minimal_secrets(self) -> None:
        # Mirrors GitHub Secrets setup with only SMTP_USER, SMTP_PASSWORD, EMAIL_TO
        gmail = SmtpSettings.from_env(
            env={
                "SMTP_HOST": "",
                "SMTP_PORT": "",
                "SMTP_USER": "tottifan211@gmail.com",
                "SMTP_PASSWORD": "app-password",
                "EMAIL_FROM": "",
                "EMAIL_TO": "family@gmail.com",
            }
        )
        self.assertEqual(gmail.host, "smtp.gmail.com")
        self.assertEqual(gmail.port, 587)
        self.assertEqual(gmail.email_from, "tottifan211@gmail.com")

        qq = SmtpSettings.from_env(
            env={
                "SMTP_USER": "user@qq.com",
                "SMTP_PASSWORD": "auth-code",
                "EMAIL_TO": "family@qq.com",
            }
        )
        self.assertEqual(qq.host, "smtp.qq.com")
        self.assertEqual(qq.port, 465)
        self.assertEqual(qq.email_from, "user@qq.com")


if __name__ == "__main__":
    unittest.main()
