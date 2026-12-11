"""SQLite persistence and monthly price-delta queries using Python stdlib sqlite3."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from .models import AppConfig, ScanOutcome

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at_utc TEXT NOT NULL,
    run_date_perth TEXT NOT NULL,
    run_month_perth TEXT NOT NULL,
    trigger_source TEXT NOT NULL DEFAULT 'cli',
    credits_used INTEGER NOT NULL DEFAULT 0,
    max_credits INTEGER NOT NULL DEFAULT 20,
    planned_items INTEGER NOT NULL DEFAULT 0,
    succeeded_items INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running',
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS flight_quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    holiday_id TEXT NOT NULL,
    holiday_name TEXT NOT NULL,
    group_id TEXT NOT NULL,
    group_label TEXT NOT NULL,
    adults INTEGER NOT NULL,
    children INTEGER NOT NULL,
    outbound_date TEXT NOT NULL,
    return_date TEXT NOT NULL,
    stay_nights INTEGER NOT NULL,
    currency TEXT NOT NULL,
    total_price_aud INTEGER,
    per_person_aud REAL,
    outbound_duration_min INTEGER,
    outbound_stops INTEGER,
    outbound_airlines TEXT,
    outbound_summary TEXT,
    outbound_json TEXT,
    return_duration_min INTEGER,
    return_stops INTEGER,
    return_airlines TEXT,
    return_summary TEXT,
    return_json TEXT,
    return_verified INTEGER NOT NULL DEFAULT 0,
    google_flights_url TEXT NOT NULL DEFAULT '',
    price_level TEXT,
    typical_low_aud INTEGER,
    typical_high_aud INTEGER,
    credits_used INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_flight_quotes_run_id ON flight_quotes(run_id);
CREATE INDEX IF NOT EXISTS idx_flight_quotes_holiday_group ON flight_quotes(holiday_id, group_id, run_id);
"""


class FlightStorage:
    """Manages SQLite storage for monthly scans and historical trend comparison."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def create_run(
        self,
        run_date_perth: str,
        trigger_source: str,
        max_credits: int,
        planned_items: int,
        run_at_utc: str | None = None,
    ) -> int:
        ts = run_at_utc or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        run_month = run_date_perth[:7]
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scan_runs (
                    run_at_utc, run_date_perth, run_month_perth,
                    trigger_source, credits_used, max_credits,
                    planned_items, succeeded_items, status, notes
                ) VALUES (?, ?, ?, ?, 0, ?, ?, 0, 'running', '')
                """,
                (ts, run_date_perth, run_month, trigger_source, max_credits, planned_items),
            )
            return int(cur.lastrowid)

    def save_outcome(self, run_id: int, outcome: ScanOutcome, currency: str = "AUD") -> int:
        item = outcome.plan_item
        itin = outcome.best_itinerary
        if itin is not None:
            out_leg = itin.outbound_leg
            ret_leg = itin.return_leg
            params = (
                run_id,
                itin.holiday_id,
                itin.holiday_name,
                itin.group_id,
                itin.group_label,
                itin.adults,
                itin.children,
                itin.outbound_date,
                itin.return_date,
                itin.stay_nights,
                itin.currency,
                itin.total_price_aud,
                itin.per_person_aud,
                out_leg.duration_minutes,
                out_leg.stops,
                " / ".join(dict.fromkeys(out_leg.airlines)),
                out_leg.summary_text,
                json.dumps(out_leg.to_dict(), ensure_ascii=False),
                ret_leg.duration_minutes if ret_leg else None,
                ret_leg.stops if ret_leg else None,
                " / ".join(dict.fromkeys(ret_leg.airlines)) if ret_leg else None,
                ret_leg.summary_text if ret_leg else None,
                json.dumps(ret_leg.to_dict(), ensure_ascii=False) if ret_leg else None,
                1 if itin.return_verified else 0,
                itin.google_flights_url,
                itin.price_level,
                itin.typical_low_aud,
                itin.typical_high_aud,
                outcome.credits_used,
                outcome.status,
                outcome.message or itin.note,
            )
        else:
            params = (
                run_id,
                item.holiday.id,
                item.holiday.name,
                item.group.id,
                item.group.label,
                item.group.adults,
                item.group.children,
                item.outbound_date.isoformat(),
                item.return_date.isoformat(),
                item.stay_nights,
                currency,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                outcome.google_flights_url,
                None,
                None,
                None,
                outcome.credits_used,
                outcome.status,
                outcome.message,
            )

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO flight_quotes (
                    run_id, holiday_id, holiday_name, group_id, group_label,
                    adults, children, outbound_date, return_date, stay_nights,
                    currency, total_price_aud, per_person_aud,
                    outbound_duration_min, outbound_stops, outbound_airlines,
                    outbound_summary, outbound_json,
                    return_duration_min, return_stops, return_airlines,
                    return_summary, return_json,
                    return_verified, google_flights_url,
                    price_level, typical_low_aud, typical_high_aud,
                    credits_used, status, message
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?, ?
                )
                """,
                params,
            )
            return int(cur.lastrowid)

    def finalize_run(
        self,
        run_id: int,
        credits_used: int,
        succeeded_items: int,
        status: str,
        notes: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE scan_runs
                SET credits_used = ?, succeeded_items = ?, status = ?, notes = ?
                WHERE id = ?
                """,
                (credits_used, succeeded_items, status, notes, run_id),
            )

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def get_latest_run(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def get_previous_run(self, before_run_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scan_runs WHERE id < ? ORDER BY id DESC LIMIT 1",
                (before_run_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_runs(self, limit: int = 24) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scan_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_run_quotes(self, run_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM flight_quotes WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            results: list[dict[str, Any]] = []
            for row in rows:
                d = dict(row)
                d["outbound_detail"] = json.loads(d["outbound_json"]) if d.get("outbound_json") else None
                d["return_detail"] = json.loads(d["return_json"]) if d.get("return_json") else None
                results.append(d)
            return results

    def build_report_data(
        self,
        config: AppConfig,
        run_id: int | None = None,
    ) -> dict[str, Any]:
        """Assemble latest scan summary, family totals, per-group best offers, and MoM deltas."""
        latest_run = self.get_run(run_id) if run_id is not None else self.get_latest_run()
        if latest_run is None:
            return {
                "has_data": False,
                "latest_run": None,
                "previous_run": None,
                "holidays": [],
                "history": [],
                "route": {
                    "origin": config.route.origin,
                    "destination": config.route.destination,
                    "currency": config.route.currency,
                    "max_stops": config.route.max_stops,
                    "max_leg_duration_minutes": config.route.max_leg_duration_minutes,
                },
            }

        prev_run = self.get_previous_run(int(latest_run["id"]))
        latest_quotes = self.get_run_quotes(int(latest_run["id"]))
        prev_quotes = self.get_run_quotes(int(prev_run["id"])) if prev_run else []

        prev_by_key: dict[tuple[str, str], dict[str, Any]] = {
            (q["holiday_id"], q["group_id"]): q for q in prev_quotes
        }

        holiday_order = {h.id: idx for idx, h in enumerate(config.holidays)}
        group_order = {g.id: idx for idx, g in enumerate(config.traveler_groups)}
        expected_group_ids = [g.id for g in config.traveler_groups]

        grouped: dict[str, list[dict[str, Any]]] = {}
        for q in latest_quotes:
            grouped.setdefault(q["holiday_id"], []).append(q)

        holiday_cards: list[dict[str, Any]] = []
        for hid in sorted(grouped.keys(), key=lambda k: holiday_order.get(k, 999)):
            quotes = sorted(grouped[hid], key=lambda q: group_order.get(q["group_id"], 999))
            h_meta = config.holiday_by_id(hid)
            holiday_name = h_meta.name if h_meta else quotes[0]["holiday_name"]
            window_str = (
                f"{h_meta.start_date.isoformat()} ~ {h_meta.end_date.isoformat()}"
                if h_meta
                else ""
            )

            enriched_groups: list[dict[str, Any]] = []
            current_prices: dict[str, int] = {}
            previous_prices: dict[str, int] = {}

            for q in quotes:
                prev_q = prev_by_key.get((hid, q["group_id"]))
                cur_price = q["total_price_aud"]
                prev_price = prev_q["total_price_aud"] if prev_q else None

                delta_aud: int | None = None
                delta_pct: float | None = None
                if cur_price is not None and prev_price is not None and prev_price > 0:
                    delta_aud = int(cur_price) - int(prev_price)
                    delta_pct = round((delta_aud / prev_price) * 100.0, 1)

                if cur_price is not None and q["status"] == "ok":
                    current_prices[q["group_id"]] = int(cur_price)
                if prev_price is not None and prev_q and prev_q["status"] == "ok":
                    previous_prices[q["group_id"]] = int(prev_price)

                enriched = dict(q)
                enriched["previous_price_aud"] = prev_price
                enriched["delta_aud"] = delta_aud
                enriched["delta_pct"] = delta_pct
                enriched_groups.append(enriched)

            has_all_groups = all(gid in current_prices for gid in expected_group_ids)
            family_total_aud: int | None = (
                sum(current_prices[gid] for gid in expected_group_ids) if has_all_groups else None
            )

            prev_has_all = all(gid in previous_prices for gid in expected_group_ids)
            prev_family_total_aud: int | None = (
                sum(previous_prices[gid] for gid in expected_group_ids) if prev_has_all else None
            )

            family_delta_aud: int | None = None
            family_delta_pct: float | None = None
            if (
                family_total_aud is not None
                and prev_family_total_aud is not None
                and prev_family_total_aud > 0
            ):
                family_delta_aud = family_total_aud - prev_family_total_aud
                family_delta_pct = round((family_delta_aud / prev_family_total_aud) * 100.0, 1)

            holiday_cards.append(
                {
                    "holiday_id": hid,
                    "holiday_name": holiday_name,
                    "window": window_str,
                    "allow_early_depart": h_meta.allow_early_depart if h_meta else True,
                    "family_total_aud": family_total_aud,
                    "previous_family_total_aud": prev_family_total_aud,
                    "family_delta_aud": family_delta_aud,
                    "family_delta_pct": family_delta_pct,
                    "groups": enriched_groups,
                }
            )

        return {
            "has_data": True,
            "latest_run": latest_run,
            "previous_run": prev_run,
            "holidays": holiday_cards,
            "history": self.get_family_price_history(config),
            "route": {
                "origin": config.route.origin,
                "destination": config.route.destination,
                "currency": config.route.currency,
                "max_stops": config.route.max_stops,
                "max_leg_duration_minutes": config.route.max_leg_duration_minutes,
            },
        }

    def get_family_price_history(self, config: AppConfig, limit_runs: int = 24) -> list[dict[str, Any]]:
        """Return chronological family total history per holiday across recorded runs."""
        expected_group_ids = [g.id for g in config.traveler_groups]
        with self._connect() as conn:
            runs = conn.execute(
                "SELECT id, run_date_perth, run_month_perth, credits_used FROM scan_runs ORDER BY id ASC LIMIT ?",
                (limit_runs,),
            ).fetchall()

            history: list[dict[str, Any]] = []
            for run in runs:
                quotes = conn.execute(
                    """
                    SELECT holiday_id, holiday_name, group_id, total_price_aud, status
                    FROM flight_quotes
                    WHERE run_id = ?
                    """,
                    (run["id"],),
                ).fetchall()

                by_holiday: dict[str, dict[str, int]] = {}
                names: dict[str, str] = {}
                for q in quotes:
                    names[q["holiday_id"]] = q["holiday_name"]
                    if q["status"] == "ok" and q["total_price_aud"] is not None:
                        by_holiday.setdefault(q["holiday_id"], {})[q["group_id"]] = int(q["total_price_aud"])

                for hid, group_prices in by_holiday.items():
                    if all(gid in group_prices for gid in expected_group_ids):
                        history.append(
                            {
                                "run_id": int(run["id"]),
                                "run_date_perth": run["run_date_perth"],
                                "run_month_perth": run["run_month_perth"],
                                "holiday_id": hid,
                                "holiday_name": names.get(hid, hid),
                                "family_total_aud": sum(group_prices[gid] for gid in expected_group_ids),
                                "group_prices": group_prices,
                            }
                        )
            return history
