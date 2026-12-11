"""Chinese HTML email report and terminal summary renderer (stdlib only)."""

from __future__ import annotations

from html import escape
from typing import Any

from .models import AppConfig, ScanPlan


def format_aud(amount: int | float | None) -> str:
    if amount is None:
        return "暂无"
    if isinstance(amount, float) and not amount.is_integer():
        return f"A${amount:,.2f}"
    return f"A${int(round(amount)):,}"


def format_duration(minutes: int | None) -> str:
    if minutes is None:
        return "-"
    hours, mins = divmod(int(minutes), 60)
    return f"{hours}h {mins:02d}m"


def format_delta_text(delta_aud: int | None, delta_pct: float | None) -> str:
    if delta_aud is None:
        return "首次记录"
    if delta_aud == 0:
        return "持平 (0%)"
    sign = "+" if delta_aud > 0 else "-"
    arrow = "▲" if delta_aud > 0 else "▼"
    pct_part = f" ({sign}{abs(delta_pct):.1f}%)" if delta_pct is not None else ""
    return f"{arrow} {sign}A${abs(delta_aud):,}{pct_part}"


def _delta_badge_html(delta_aud: int | None, delta_pct: float | None) -> str:
    text = escape(format_delta_text(delta_aud, delta_pct))
    if delta_aud is None:
        bg, fg = "#eef2f6", "#475569"
    elif delta_aud < 0:
        bg, fg = "#dcfce7", "#166534"  # Price drop -> green
    elif delta_aud > 0:
        bg, fg = "#fee2e2", "#991b1b"  # Price increase -> red
    else:
        bg, fg = "#f1f5f9", "#475569"
    return (
        f'<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
        f'font-size:12px;font-weight:600;background:{bg};color:{fg};">{text}</span>'
    )


def _price_level_zh(level: str | None) -> str:
    mapping = {
        "low": "偏低 (好价)",
        "typical": "正常区间",
        "high": "偏高",
    }
    if not level:
        return ""
    return mapping.get(level.lower(), level)


def build_email_subject(report_data: dict[str, Any], config: AppConfig) -> str:
    prefix = config.email.subject_prefix.strip()
    if not report_data.get("has_data"):
        return f"{prefix} 暂无扫描数据"

    run_date = report_data["latest_run"]["run_date_perth"]
    priced_holidays = [
        h for h in report_data.get("holidays", []) if h.get("family_total_aud") is not None
    ]
    if not priced_holidays:
        return f"{prefix} {run_date} · 暂未发现双程均 ≤16h 完整方案"

    cheapest = min(priced_holidays, key=lambda h: h["family_total_aud"])
    delta_str = ""
    if cheapest.get("family_delta_aud") is not None:
        d = cheapest["family_delta_aud"]
        if d < 0:
            delta_str = f" 降A${abs(d):,}"
        elif d > 0:
            delta_str = f" 涨A${abs(d):,}"
    return (
        f"{prefix} {run_date} · 全家最低 {format_aud(cheapest['family_total_aud'])}"
        f"{delta_str} ({cheapest['holiday_name']})"
    )


def format_scan_plan(plan: ScanPlan, config: AppConfig) -> str:
    """Format a 0-credit dry-run plan for terminal output."""
    lines = [
        "=" * 76,
        f"PER ⇄ PVG 扫描计划预览 (0 额度消耗) | 基准日期(珀斯): {plan.reference_date.isoformat()}",
        f"约束: 每程 <= {config.route.max_leg_duration_minutes} 分钟 (16h) | "
        f"最多 {config.route.max_stops} 次中转 | {config.route.cabin} | {config.route.currency}",
        f"校验策略: verify_return_leg={config.scan.verify_return_leg}, "
        f"verify_top_k={config.scan.verify_top_k}, "
        f"提前窗口={config.scan.min_advance_days}~{config.scan.max_advance_days} 天",
        f"预计消耗 SerpApi 额度: {plan.estimated_min_credits}~{plan.estimated_max_credits} 次 "
        f"(硬上限 max_credits_per_run={plan.max_credits_per_run})",
        "-" * 76,
    ]

    if not plan.items:
        lines.append("本次无可扫描窗口（均不在提前窗口范围内）。")
    else:
        lines.append(f"将扫描 {len(plan.items)} 组日期:")
        for idx, item in enumerate(plan.items, start=1):
            early_tag = "" if item.holiday.allow_early_depart else " [禁提前出发]"
            lines.append(
                f"  {idx:2d}. {item.holiday.name}{early_tag} | {item.group.id} "
                f"({item.group.adults}大{item.group.children}小): "
                f"{item.outbound_date.isoformat()} -> {item.return_date.isoformat()} "
                f"({item.stay_nights}晚, 距今{item.advance_days}天, 最多{item.estimated_max_credits}次调用)"
            )

    if plan.skipped:
        lines.append("-" * 76)
        lines.append(f"已跳过 {len(plan.skipped)} 组日期:")
        for s in plan.skipped:
            lines.append(
                f"  - {s.holiday.name} | {s.group.id}: "
                f"{s.outbound_date.isoformat()} -> {s.return_date.isoformat()} ({s.reason})"
            )

    if plan.exceeds_budget:
        lines.append("-" * 76)
        lines.append(
            f"[警告] 预计最大调用 ({plan.estimated_max_credits}) 超过硬上限 ({plan.max_credits_per_run})，"
            "实际扫描将在达到硬上限时自动中止。"
        )
    lines.append("=" * 76)
    return "\n".join(lines)


def render_text_summary(report_data: dict[str, Any], config: AppConfig) -> str:
    """Render plain-text Chinese summary (for terminal and multipart email fallback)."""
    if not report_data.get("has_data"):
        return "暂无历史扫描记录。请先运行 scan 模式获取实时机票报价。"

    run = report_data["latest_run"]
    prev = report_data.get("previous_run")
    lines = [
        f"珀斯 ({config.route.origin}) ⇄ 上海 ({config.route.destination}) 西澳公校假期机票月报",
        f"扫描日期 (珀斯): {run['run_date_perth']} | 本次消耗额度: {run['credits_used']}/{run['max_credits']} | "
        f"状态: {run['status']}",
        f"对比基准: {prev['run_date_perth'] if prev else '首次扫描（无上月对比）'}",
        f"硬性约束: 往返每程 <= {config.route.max_leg_duration_minutes}分钟(16h), "
        f"最多 {config.route.max_stops} 次中转, 经济舱, {config.route.currency}",
        "-" * 72,
    ]

    for h in report_data.get("holidays", []):
        fam_str = format_aud(h.get("family_total_aud"))
        fam_delta = format_delta_text(h.get("family_delta_aud"), h.get("family_delta_pct"))
        lines.append(f"\n【{h['holiday_name']}】({h['window']})")
        lines.append(f"  2大2小全家合计最低价: {fam_str} | 月度对比: {fam_delta}")

        for g in h.get("groups", []):
            g_delta = format_delta_text(g.get("delta_aud"), g.get("delta_pct"))
            lines.append(
                f"  - {g['group_label']} ({g['outbound_date']} -> {g['return_date']}, {g['stay_nights']}晚):"
            )
            if g["status"] == "ok" and g["total_price_aud"] is not None:
                lines.append(
                    f"      报价: {format_aud(g['total_price_aud'])} "
                    f"(人均 {format_aud(g['per_person_aud'])}) | {g_delta}"
                )
                lines.append(f"      去程: {g.get('outbound_summary') or '-'}")
                ret_txt = g.get("return_summary") or "未校验"
                ver_tag = "✓双程已校验" if g.get("return_verified") else "未校验回程"
                lines.append(f"      回程: {ret_txt} [{ver_tag}]")
            else:
                lines.append(f"      状态: {g['status']} ({g.get('message') or '无满足约束航班'})")
            if g.get("google_flights_url"):
                lines.append(f"      Google Flights: {g['google_flights_url']}")

    return "\n".join(lines)


def _render_leg_block(title: str, summary: str | None, detail: dict[str, Any] | None) -> str:
    if not summary:
        return (
            f'<div style="font-size:13px;color:#64748b;margin-top:4px;">'
            f'<strong>{escape(title)}：</strong>暂无数据</div>'
        )
    time_line = ""
    if detail:
        dep_t = detail.get("departure_time") or ""
        arr_t = detail.get("arrival_time") or ""
        dep_a = detail.get("departure_airport") or ""
        arr_a = detail.get("arrival_airport") or ""
        flights = " / ".join(detail.get("flight_numbers") or [])
        if dep_t or arr_t:
            time_line = (
                f'<div style="font-size:12px;color:#64748b;margin-top:2px;">'
                f'{escape(dep_a)} {escape(dep_t)} → {escape(arr_a)} {escape(arr_t)}'
                f'{(" · " + escape(flights)) if flights else ""}</div>'
            )
    return (
        f'<div style="font-size:13px;color:#1e293b;margin-top:6px;">'
        f'<strong>{escape(title)}：</strong>{escape(summary)}{time_line}</div>'
    )


def render_html_email(report_data: dict[str, Any], config: AppConfig) -> str:
    """Render a clean, responsive Chinese HTML email report."""
    route = config.route
    if not report_data.get("has_data"):
        return (
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'></head>"
            "<body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,PingFang SC,Microsoft YaHei,sans-serif;"
            "background:#f8fafc;padding:24px;color:#0f172a;'>"
            "<div style='max-width:720px;margin:0 auto;background:#ffffff;border-radius:12px;"
            "padding:24px;border:1px solid #e2e8f0;'>"
            "<h2 style='margin:0 0 12px;'>PER ⇄ PVG 西澳公校假期机票监控</h2>"
            "<p style='color:#475569;'>当前数据库中暂无历史扫描记录，请先运行 <code>scan</code> 任务获取实时机票报价。</p>"
            "</div></body></html>"
        )

    run = report_data["latest_run"]
    prev = report_data.get("previous_run")
    holidays = report_data.get("holidays", [])

    # Overview table rows
    summary_rows_html: list[str] = []
    for h in holidays:
        group_map = {g["group_id"]: g for g in h.get("groups", [])}
        mom = group_map.get("mom_and_6yo")
        dad = group_map.get("dad_and_11yo")
        mom_price = format_aud(mom["total_price_aud"]) if mom and mom["status"] == "ok" else "暂无"
        dad_price = format_aud(dad["total_price_aud"]) if dad and dad["status"] == "ok" else "暂无"

        summary_rows_html.append(
            "<tr>"
            f"<td style='padding:10px 12px;border-bottom:1px solid #e2e8f0;font-weight:600;color:#0f172a;'>"
            f"{escape(h['holiday_name'])}<br>"
            f"<span style='font-size:11px;font-weight:400;color:#64748b;'>{escape(h['window'])}</span></td>"
            f"<td style='padding:10px 12px;border-bottom:1px solid #e2e8f0;font-weight:700;font-size:15px;color:#0f172a;'>"
            f"{escape(format_aud(h.get('family_total_aud')))}</td>"
            f"<td style='padding:10px 12px;border-bottom:1px solid #e2e8f0;'>"
            f"{_delta_badge_html(h.get('family_delta_aud'), h.get('family_delta_pct'))}</td>"
            f"<td style='padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#334155;'>{escape(mom_price)}</td>"
            f"<td style='padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#334155;'>{escape(dad_price)}</td>"
            "</tr>"
        )

    # Detailed holiday cards
    detail_cards_html: list[str] = []
    for h in holidays:
        early_note = (
            ""
            if h.get("allow_early_depart", True)
            else " <span style='font-size:11px;background:#fef3c7;color:#92400e;padding:2px 6px;border-radius:4px;'>1月初窗口 · 避开圣诞</span>"
        )
        fam_price = format_aud(h.get("family_total_aud"))
        fam_delta_html = _delta_badge_html(h.get("family_delta_aud"), h.get("family_delta_pct"))

        group_blocks: list[str] = []
        for g in h.get("groups", []):
            url = g.get("google_flights_url") or ""
            link_html = (
                f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer" '
                f'style="display:inline-block;margin-top:10px;padding:7px 14px;background:#2563eb;'
                f'color:#ffffff;text-decoration:none;border-radius:6px;font-size:13px;font-weight:600;">'
                f'打开 Google Flights 查看 / 预订 →</a>'
                if url
                else ""
            )

            if g["status"] == "ok" and g.get("total_price_aud") is not None:
                verified_badge = (
                    '<span style="font-size:11px;background:#dcfce7;color:#166534;padding:2px 7px;'
                    'border-radius:999px;font-weight:600;">✓ 双程已校验 ≤16h</span>'
                    if g.get("return_verified")
                    else '<span style="font-size:11px;background:#f1f5f9;color:#475569;padding:2px 7px;'
                    'border-radius:999px;">仅去程校验</span>'
                )
                insight_html = ""
                if g.get("price_level"):
                    range_txt = ""
                    if g.get("typical_low_aud") and g.get("typical_high_aud"):
                        range_txt = f" (常见 {format_aud(g['typical_low_aud'])}–{format_aud(g['typical_high_aud'])})"
                    insight_html = (
                        f'<div style="font-size:12px;color:#475569;margin-top:6px;">'
                        f'Google 价格评估：<strong>{escape(_price_level_zh(g["price_level"]))}</strong>'
                        f'{escape(range_txt)}</div>'
                    )

                body_html = (
                    f'<div style="margin-top:6px;display:flex;align-items:baseline;flex-wrap:wrap;gap:8px;">'
                    f'<span style="font-size:20px;font-weight:700;color:#0f172a;">{escape(format_aud(g["total_price_aud"]))}</span>'
                    f'<span style="font-size:12px;color:#64748b;">(人均 {escape(format_aud(g["per_person_aud"]))})</span>'
                    f'{_delta_badge_html(g.get("delta_aud"), g.get("delta_pct"))}'
                    f'{verified_badge}'
                    f'</div>'
                    f'{_render_leg_block("去程 (PER→PVG)", g.get("outbound_summary"), g.get("outbound_detail"))}'
                    f'{_render_leg_block("回程 (PVG→PER)", g.get("return_summary"), g.get("return_detail"))}'
                    f'{insight_html}'
                    f'{link_html}'
                )
            else:
                body_html = (
                    f'<div style="margin-top:8px;padding:10px 12px;background:#fff7ed;border:1px solid #fed7aa;'
                    f'border-radius:6px;color:#9a3412;font-size:13px;">'
                    f'暂未找到符合硬约束的方案（{escape(g.get("message") or g["status"])}）'
                    f'</div>'
                    f'{link_html}'
                )

            group_blocks.append(
                '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:14px;margin-top:12px;">'
                f'<div style="font-size:14px;font-weight:700;color:#1e293b;">{escape(g["group_label"])}</div>'
                f'<div style="font-size:12px;color:#475569;margin-top:2px;">'
                f'核心日期：<strong>{escape(g["outbound_date"])} → {escape(g["return_date"])}</strong> '
                f'({int(g["stay_nights"])} 晚 · {int(g["adults"])}大{int(g["children"])}小)</div>'
                f'{body_html}'
                '</div>'
            )

        detail_cards_html.append(
            '<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;'
            'padding:18px;margin-bottom:18px;">'
            '<div style="border-bottom:1px solid #e2e8f0;padding-bottom:10px;">'
            f'<div style="font-size:17px;font-weight:700;color:#0f172a;">{escape(h["holiday_name"])}{early_note}</div>'
            f'<div style="font-size:12px;color:#64748b;margin-top:3px;">西澳公校假期窗口：{escape(h["window"])}</div>'
            '<div style="margin-top:8px;font-size:14px;color:#334155;">'
            f'2大2小全家合计最低价：<strong style="font-size:18px;color:#0f172a;">{escape(fam_price)}</strong> '
            f'{fam_delta_html}'
            '</div>'
            '</div>'
            f'{"".join(group_blocks)}'
            '</div>'
        )

    prev_label = prev["run_date_perth"] if prev else "首次记录（无上期对比）"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{escape(build_email_subject(report_data, config))}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;color:#0f172a;">
  <div style="max-width:780px;margin:0 auto;padding:20px 14px;">
    <div style="background:linear-gradient(135deg,#0f172a 0%,#1d4ed8 100%);color:#ffffff;border-radius:14px;padding:22px 24px;margin-bottom:18px;">
      <div style="font-size:12px;letter-spacing:0.05em;opacity:0.85;text-transform:uppercase;">Perth ({escape(route.origin)}) ⇄ Shanghai ({escape(route.destination)})</div>
      <h1 style="margin:6px 0 8px;font-size:22px;line-height:1.3;">西澳公校假期往返机票月报</h1>
      <div style="font-size:13px;opacity:0.92;line-height:1.6;">
        扫描日期（珀斯时间）：<strong>{escape(run["run_date_perth"])}</strong> · 对比基准：<strong>{escape(prev_label)}</strong><br>
        硬性约束：往返每程严格 <strong>≤ 16小时 ({route.max_leg_duration_minutes}分钟)</strong> · 最多 <strong>{route.max_stops} 次中转</strong> · 经济舱 · <strong>{escape(route.currency)}</strong><br>
        本次 SerpApi 消耗：<strong>{int(run["credits_used"])} / {int(run["max_credits"])} 次</strong>
      </div>
    </div>

    <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:18px;overflow-x:auto;">
      <h2 style="margin:0 0 12px;font-size:16px;color:#0f172a;">各假期 2大2小全家合计最低价总览</h2>
      <table style="width:100%;border-collapse:collapse;font-size:13px;text-align:left;">
        <thead>
          <tr style="background:#f8fafc;color:#475569;">
            <th style="padding:9px 12px;border-bottom:2px solid #e2e8f0;">假期窗口</th>
            <th style="padding:9px 12px;border-bottom:2px solid #e2e8f0;">全家合计 (2大2小)</th>
            <th style="padding:9px 12px;border-bottom:2px solid #e2e8f0;">月度涨跌</th>
            <th style="padding:9px 12px;border-bottom:2px solid #e2e8f0;">妈妈+6岁娃</th>
            <th style="padding:9px 12px;border-bottom:2px solid #e2e8f0;">爸爸+11岁娃</th>
          </tr>
        </thead>
        <tbody>
          {"".join(summary_rows_html)}
        </tbody>
      </table>
    </div>

    <h2 style="margin:0 0 12px;font-size:16px;color:#0f172a;">各假期分组最佳方案详情</h2>
    {"".join(detail_cards_html)}

    <div style="text-align:center;font-size:12px;color:#64748b;padding:8px 0 16px;">
      由 GitHub Actions 每月月初第一个周二（珀斯时间 09:00）自动生成 · 数据已保存至 <code>data/flights.db</code> 供月度涨跌对比。
    </div>
  </div>
</body>
</html>
"""
