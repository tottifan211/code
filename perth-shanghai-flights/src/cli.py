"""Zero-dependency CLI for Perth (PER) <-> Shanghai (PVG) WA school holiday flight monitoring."""

from __future__ import annotations

import argparse
from datetime import date, datetime
import logging
import os
from pathlib import Path
import sys
from typing import Sequence

from .config import load_config, resolve_database_path
from .mailer import MailerConfigError, SmtpSettings, send_html_email
from .models import AppConfig
from .planner import build_scan_plan
from .report import (
    build_email_subject,
    format_scan_plan,
    render_html_email,
    render_text_summary,
)
from .schedule import is_first_tuesday_of_month, today_in_timezone
from .serpapi_client import CreditBudget, SerpApiFlightsClient, TransportFn
from .storage import FlightStorage

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"
KNOWN_SUBCOMMANDS = {"plan", "scan", "report", "email", "email_only", "dashboard"}

logger = logging.getLogger(__name__)


def _parse_reference_date(date_str: str | None, tz_name: str) -> date:
    if date_str:
        return date.fromisoformat(date_str)
    return today_in_timezone(tz_name=tz_name)


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to config.toml (default: perth-shanghai-flights/config.toml)",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional override path for SQLite database (default from config.toml)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Override Perth reference date (YYYY-MM-DD) for testing or backfilling",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="monitor.py",
        description="Perth (PER) <-> Shanghai (PVG) 西澳公校假期往返机票监控 CLI (Python 3.12 stdlib)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # plan (0 credits)
    p_plan = sub.add_parser("plan", help="预览本次扫描计划与预计额度消耗 (0 额度)")
    _add_common_args(p_plan)
    p_plan.add_argument("--holiday", action="append", help="仅过滤指定 holiday id（可多次传入）")
    p_plan.add_argument("--group", action="append", help="仅过滤指定 traveler group id（可多次传入）")

    # scan
    p_scan = sub.add_parser("scan", help="执行 SerpApi 实时扫描并写入 SQLite，可选发送中文 HTML 邮件")
    _add_common_args(p_scan)
    p_scan.add_argument(
        "--only-first-tuesday",
        action="store_true",
        help="仅当 Australia/Perth 为当月第 1 个周二时才执行扫描，否则 0 额度安全退出",
    )
    p_scan.add_argument(
        "--email",
        action="store_true",
        help="扫描完成后通过 SMTP 发送中文 HTML 报告邮件",
    )
    p_scan.add_argument(
        "--trigger",
        default="cli",
        help="触发来源标记（如 cron / workflow_dispatch / cli）",
    )
    p_scan.add_argument("--holiday", action="append", help="仅扫描指定 holiday id")
    p_scan.add_argument("--group", action="append", help="仅扫描指定 traveler group id")
    p_scan.add_argument("--out-html", default=None, help="可选：将中文 HTML 报告另存为本地文件")

    # report (0 credits)
    p_report = sub.add_parser("report", help="基于 data/flights.db 输出最新中文摘要/HTML 报告 (0 额度)")
    _add_common_args(p_report)
    p_report.add_argument("--run-id", type=int, default=None, help="指定历史 run_id（默认最新）")
    p_report.add_argument("--out-html", default=None, help="可选：将中文 HTML 报告写入指定路径")

    # email / email_only (0 credits)
    for alias in ("email", "email_only"):
        p_email = sub.add_parser(alias, help="直接基于 data/flights.db 发送最新中文 HTML 报告邮件 (0 额度)")
        _add_common_args(p_email)
        p_email.add_argument("--run-id", type=int, default=None, help="指定历史 run_id（默认最新）")
        p_email.add_argument("--out-html", default=None, help="可选：同时将中文 HTML 报告写入指定路径")
        p_email.add_argument(
            "--allow-empty",
            action="store_true",
            help="当数据库尚无历史扫描记录时仍发送提示邮件",
        )

    # dashboard (optional FastAPI)
    p_dash = sub.add_parser("dashboard", help="启动可选本地 FastAPI Dashboard")
    _add_common_args(p_dash)
    p_dash.add_argument("--host", default="127.0.0.1", help="监听地址 (默认 127.0.0.1)")
    p_dash.add_argument("--port", type=int, default=8000, help="监听端口 (默认 8000)")

    return parser


def _normalize_argv(argv: Sequence[str]) -> list[str]:
    args = list(argv)
    if not args:
        return ["plan"]
    if args[0] in ("-h", "--help"):
        return args
    if args[0] not in KNOWN_SUBCOMMANDS:
        # Support shorthand: `python3 monitor.py --only-first-tuesday --email` -> `scan ...`
        return ["scan", *args]
    return args


def _write_optional_html(out_html: str | None, html_content: str) -> None:
    if not out_html:
        return
    path = Path(out_html).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_content, encoding="utf-8")
    print(f"HTML 报告已写入: {path}")


def _send_report_email(
    report_data: dict,
    config: AppConfig,
    env: dict[str, str] | None = None,
    smtp_sender=send_html_email,
) -> None:
    settings = SmtpSettings.from_env(env=env)
    subject = build_email_subject(report_data, config)
    text_body = render_text_summary(report_data, config)
    html_body = render_html_email(report_data, config)
    smtp_sender(settings=settings, subject=subject, text_body=text_body, html_body=html_body)
    print(f"中文 HTML 报告邮件已发送至: {', '.join(settings.email_to)} | 主题: {subject}")


def execute_scan(
    config: AppConfig,
    db_path: Path,
    ref_date: date,
    trigger: str = "cli",
    holiday_ids: set[str] | None = None,
    group_ids: set[str] | None = None,
    send_email: bool = False,
    out_html: str | None = None,
    api_key: str | None = None,
    transport: TransportFn | None = None,
    env: dict[str, str] | None = None,
    smtp_sender=send_html_email,
    run_at_utc: str | None = None,
) -> int:
    plan = build_scan_plan(
        config=config,
        reference_date=ref_date,
        holiday_ids=holiday_ids,
        group_ids=group_ids,
    )
    print(format_scan_plan(plan, config))

    if not plan.items:
        print("没有符合提前窗口条件的待扫描假期，本次 0 额度退出。")
        return 0

    src_env = env if env is not None else os.environ
    resolved_key = api_key if api_key is not None else (src_env.get("SERPAPI_API_KEY") or "").strip()
    if not resolved_key:
        print("错误：缺少环境变量 SERPAPI_API_KEY，无法执行实时扫描。", file=sys.stderr)
        return 2

    budget = CreditBudget(max_credits=config.scan.max_credits_per_run)
    client = SerpApiFlightsClient(
        api_key=resolved_key,
        config=config,
        budget=budget,
        transport=transport,
    )
    storage = FlightStorage(db_path)

    run_id = storage.create_run(
        run_date_perth=ref_date.isoformat(),
        trigger_source=trigger,
        max_credits=config.scan.max_credits_per_run,
        planned_items=len(plan.items),
        run_at_utc=run_at_utc,
    )

    succeeded = 0
    budget_exhausted = False
    error_count = 0

    for item in plan.items:
        outcome = client.scan_item(item)
        storage.save_outcome(run_id=run_id, outcome=outcome, currency=config.route.currency)

        if outcome.status == "ok":
            succeeded += 1
        elif outcome.status == "budget_exhausted":
            budget_exhausted = True
        elif outcome.status == "error":
            error_count += 1

        price_txt = (
            f"A${outcome.best_itinerary.total_price_aud:,}"
            if outcome.best_itinerary is not None
            else outcome.status
        )
        print(
            f"[{outcome.status.upper()}] {item.holiday.id} / {item.group.id} "
            f"({item.outbound_date} -> {item.return_date}): {price_txt} "
            f"| credits +{outcome.credits_used} (total {budget.used}/{budget.max_credits})"
        )

    if budget_exhausted:
        final_status = "partial_budget"
        notes = f"达到硬上限 {budget.max_credits} credits，部分查询已停止。"
    elif error_count == len(plan.items):
        final_status = "failed"
        notes = "全部查询均发生错误。"
    else:
        final_status = "completed"
        notes = f"成功 {succeeded}/{len(plan.items)}，耗时与中转均已按约束校验。"

    storage.finalize_run(
        run_id=run_id,
        credits_used=budget.used,
        succeeded_items=succeeded,
        status=final_status,
        notes=notes,
    )

    report_data = storage.build_report_data(config=config, run_id=run_id)
    print()
    print(render_text_summary(report_data, config))

    html_content = render_html_email(report_data, config)
    _write_optional_html(out_html, html_content)

    if send_email:
        try:
            _send_report_email(report_data=report_data, config=config, env=src_env, smtp_sender=smtp_sender)
        except MailerConfigError as exc:
            print(f"邮件配置错误：{exc}", file=sys.stderr)
            return 3

    return 0


def main(
    argv: Sequence[str] | None = None,
    transport: TransportFn | None = None,
    env: dict[str, str] | None = None,
    smtp_sender=send_html_email,
) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = build_parser()
    normalized = _normalize_argv(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(normalized)

    config = load_config(args.config)
    db_path = resolve_database_path(config, args.db)
    ref_date = _parse_reference_date(args.date, tz_name=config.scan.timezone)

    if args.command == "plan":
        plan = build_scan_plan(
            config=config,
            reference_date=ref_date,
            holiday_ids=set(args.holiday) if args.holiday else None,
            group_ids=set(args.group) if args.group else None,
        )
        print(format_scan_plan(plan, config))
        return 0

    if args.command == "scan":
        if args.only_first_tuesday:
            if not is_first_tuesday_of_month(target_date=ref_date, tz_name=config.scan.timezone):
                print(
                    f"[跳过] 珀斯日期 {ref_date.isoformat()} ({ref_date.strftime('%A')}) "
                    "不是当月第 1 个周二，0 额度安全退出。"
                )
                return 0
            print(f"[通过] 珀斯日期 {ref_date.isoformat()} 为当月第 1 个周二，开始执行月度巡检。")

        return execute_scan(
            config=config,
            db_path=db_path,
            ref_date=ref_date,
            trigger=args.trigger,
            holiday_ids=set(args.holiday) if args.holiday else None,
            group_ids=set(args.group) if args.group else None,
            send_email=bool(args.email),
            out_html=args.out_html,
            transport=transport,
            env=env,
            smtp_sender=smtp_sender,
        )

    if args.command == "report":
        storage = FlightStorage(db_path)
        report_data = storage.build_report_data(config=config, run_id=args.run_id)
        print(render_text_summary(report_data, config))
        if args.out_html:
            _write_optional_html(args.out_html, render_html_email(report_data, config))
        return 0

    if args.command in ("email", "email_only"):
        storage = FlightStorage(db_path)
        report_data = storage.build_report_data(config=config, run_id=args.run_id)
        if not report_data.get("has_data") and not args.allow_empty:
            print("数据库尚无历史扫描记录，未发送空邮件（可传 --allow-empty 强制发送，或先执行 scan）。")
            return 0
        if args.out_html:
            _write_optional_html(args.out_html, render_html_email(report_data, config))
        try:
            _send_report_email(report_data=report_data, config=config, env=env, smtp_sender=smtp_sender)
        except MailerConfigError as exc:
            print(f"邮件配置错误：{exc}", file=sys.stderr)
            return 3
        return 0

    if args.command == "dashboard":
        from .dashboard import run_dashboard

        return run_dashboard(
            config_path=args.config,
            db_path=db_path,
            host=args.host,
            port=args.port,
        )

    parser.error(f"Unknown command: {args.command}")
    return 2
