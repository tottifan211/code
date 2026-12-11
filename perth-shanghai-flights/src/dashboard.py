"""Optional local FastAPI dashboard for Perth <-> Shanghai flight trends (stdlib CLI does not require this)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import load_config, resolve_database_path
from .planner import build_scan_plan
from .schedule import today_in_timezone
from .storage import FlightStorage

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>PER ⇄ PVG 西澳公校假期机票监控 Dashboard</title>
  <style>
    :root {
      --bg: #f1f5f9;
      --card: #ffffff;
      --ink: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --brand: #1d4ed8;
      --green-bg: #dcfce7;
      --green-fg: #166534;
      --red-bg: #fee2e2;
      --red-fg: #991b1b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.5;
    }
    .wrap { max-width: 1100px; margin: 0 auto; padding: 24px 16px 48px; }
    .hero {
      background: linear-gradient(135deg, #0f172a 0%, #1d4ed8 100%);
      color: #fff;
      border-radius: 16px;
      padding: 24px 28px;
      margin-bottom: 20px;
    }
    .hero h1 { margin: 4px 0 8px; font-size: 24px; }
    .hero p { margin: 0; opacity: 0.9; font-size: 14px; }
    .kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 14px;
      margin-bottom: 20px;
    }
    .kpi {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
    }
    .kpi .label { font-size: 12px; color: var(--muted); }
    .kpi .value { font-size: 22px; font-weight: 700; margin-top: 4px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 18px 20px;
      margin-bottom: 18px;
    }
    .card h2 { margin: 0 0 12px; font-size: 17px; }
    .grid-2 {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 14px;
      margin-top: 12px;
    }
    .group-box {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
    }
    .pill {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
    }
    .pill.down { background: var(--green-bg); color: var(--green-fg); }
    .pill.up { background: var(--red-bg); color: var(--red-fg); }
    .pill.flat { background: #e2e8f0; color: #475569; }
    .pill.ok { background: var(--green-bg); color: var(--green-fg); }
    .btn {
      display: inline-block;
      margin-top: 10px;
      padding: 7px 14px;
      background: var(--brand);
      color: #fff;
      text-decoration: none;
      border-radius: 7px;
      font-size: 13px;
      font-weight: 600;
    }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; }
    th { background: #f8fafc; color: var(--muted); }
    .muted { color: var(--muted); font-size: 13px; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div style="font-size:12px;letter-spacing:.06em;opacity:.85;">PERTH (PER) ⇄ SHANGHAI (PVG)</div>
      <h1>西澳公校假期往返机票监控 Dashboard</h1>
      <p>每程严格 ≤ 16小时 (960分钟) · 最多 1 次中转 · 经济舱 · AUD · 2大2小分拆出行组</p>
    </div>

    <div id="kpis" class="kpis"></div>
    <div id="holidays"></div>
    <div class="card">
      <h2>历史月度全家合计趋势 (AUD)</h2>
      <div id="history"></div>
    </div>
    <div class="card">
      <h2>下次扫描计划预览 (0 额度)</h2>
      <div id="plan"></div>
    </div>
    <div class="card">
      <h2>历史扫描运行记录</h2>
      <div id="runs"></div>
    </div>
  </div>
  <script>
    const fmtAud = (v) => v == null ? '暂无' : 'A$' + Math.round(v).toLocaleString('en-AU');
    const fmtDelta = (d, p) => {
      if (d == null) return '<span class="pill flat">首次记录</span>';
      if (d === 0) return '<span class="pill flat">持平</span>';
      const cls = d < 0 ? 'down' : 'up';
      const arrow = d < 0 ? '▼' : '▲';
      const sign = d < 0 ? '-' : '+';
      const pct = p != null ? ` (${sign}${Math.abs(p).toFixed(1)}%)` : '';
      return `<span class="pill ${cls}">${arrow} ${sign}A$${Math.abs(d).toLocaleString('en-AU')}${pct}</span>`;
    };

    async function loadAll() {
      const [summary, plan, runs] = await Promise.all([
        fetch('/api/summary').then(r => r.json()),
        fetch('/api/plan').then(r => r.json()),
        fetch('/api/runs').then(r => r.json()),
      ]);

      const kpiEl = document.getElementById('kpis');
      const holidaysEl = document.getElementById('holidays');
      const histEl = document.getElementById('history');

      if (!summary.has_data) {
        kpiEl.innerHTML = `<div class="kpi"><div class="label">数据状态</div><div class="value">尚无扫描记录</div></div>`;
        holidaysEl.innerHTML = `<div class="card"><p class="muted">请先运行 <code>python3 monitor.py scan</code> 采集最新机票报价。</p></div>`;
        histEl.innerHTML = `<p class="muted">暂无历史趋势数据。</p>`;
      } else {
        const priced = summary.holidays.filter(h => h.family_total_aud != null);
        const best = priced.length ? priced.reduce((a, b) => a.family_total_aud <= b.family_total_aud ? a : b) : null;
        kpiEl.innerHTML = `
          <div class="kpi"><div class="label">最近扫描日期 (珀斯)</div><div class="value">${summary.latest_run.run_date_perth}</div></div>
          <div class="kpi"><div class="label">全家最低总价 (2大2小)</div><div class="value">${best ? fmtAud(best.family_total_aud) : '暂无'}</div><div class="muted">${best ? best.holiday_name : ''}</div></div>
          <div class="kpi"><div class="label">最近一次额度消耗</div><div class="value">${summary.latest_run.credits_used} / ${summary.latest_run.max_credits}</div></div>
          <div class="kpi"><div class="label">累计扫描次数</div><div class="value">${runs.length}</div></div>
        `;

        holidaysEl.innerHTML = summary.holidays.map(h => `
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
              <div>
                <h2 style="margin:0;">${h.holiday_name}</h2>
                <div class="muted">西澳公校假期：${h.window}</div>
              </div>
              <div style="text-align:right;">
                <div class="muted">2大2小全家合计最低价</div>
                <div style="font-size:22px;font-weight:700;">${fmtAud(h.family_total_aud)} ${fmtDelta(h.family_delta_aud, h.family_delta_pct)}</div>
              </div>
            </div>
            <div class="grid-2">
              ${h.groups.map(g => `
                <div class="group-box">
                  <div style="font-weight:700;">${g.group_label}</div>
                  <div class="muted">${g.outbound_date} → ${g.return_date} (${g.stay_nights}晚)</div>
                  ${g.status === 'ok' && g.total_price_aud != null ? `
                    <div style="margin:8px 0;font-size:19px;font-weight:700;">
                      ${fmtAud(g.total_price_aud)}
                      <span class="muted">(人均 ${fmtAud(g.per_person_aud)})</span>
                      ${fmtDelta(g.delta_aud, g.delta_pct)}
                      ${g.return_verified ? '<span class="pill ok">✓ 双程已校验</span>' : ''}
                    </div>
                    <div style="font-size:13px;"><strong>去程：</strong>${g.outbound_summary || '-'}</div>
                    <div style="font-size:13px;margin-top:4px;"><strong>回程：</strong>${g.return_summary || '-'}</div>
                  ` : `<div style="margin-top:8px;color:#9a3412;font-size:13px;">${g.message || g.status}</div>`}
                  ${g.google_flights_url ? `<a class="btn" href="${g.google_flights_url}" target="_blank" rel="noopener">打开 Google Flights →</a>` : ''}
                </div>
              `).join('')}
            </div>
          </div>
        `).join('');

        if (summary.history.length) {
          histEl.innerHTML = `
            <table>
              <thead><tr><th>扫描日期</th><th>假期</th><th>全家合计</th><th>妈妈+6岁娃</th><th>爸爸+11岁娃</th></tr></thead>
              <tbody>
                ${summary.history.slice().reverse().map(row => `
                  <tr>
                    <td>${row.run_date_perth}</td>
                    <td>${row.holiday_name}</td>
                    <td><strong>${fmtAud(row.family_total_aud)}</strong></td>
                    <td>${fmtAud(row.group_prices.mom_and_6yo)}</td>
                    <td>${fmtAud(row.group_prices.dad_and_11yo)}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          `;
        } else {
          histEl.innerHTML = `<p class="muted">暂无完整的双组历史记录。</p>`;
        }
      }

      document.getElementById('plan').innerHTML = `
        <p class="muted">基准日期：${plan.reference_date} · 预计调用：${plan.estimated_min_credits}~${plan.estimated_max_credits} / 硬上限 ${plan.max_credits_per_run}</p>
        <table>
          <thead><tr><th>假期</th><th>出行组</th><th>去程</th><th>回程</th><th>晚数</th><th>提前天数</th></tr></thead>
          <tbody>
            ${plan.items.map(it => `
              <tr>
                <td>${it.holiday_name}</td>
                <td>${it.group_label}</td>
                <td>${it.outbound_date}</td>
                <td>${it.return_date}</td>
                <td>${it.stay_nights}</td>
                <td>${it.advance_days}天</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `;

      document.getElementById('runs').innerHTML = runs.length ? `
        <table>
          <thead><tr><th>ID</th><th>珀斯日期</th><th>触发方式</th><th>额度消耗</th><th>成功/计划</th><th>状态</th></tr></thead>
          <tbody>
            ${runs.map(r => `
              <tr>
                <td>#${r.id}</td>
                <td>${r.run_date_perth}</td>
                <td>${r.trigger_source}</td>
                <td>${r.credits_used} / ${r.max_credits}</td>
                <td>${r.succeeded_items} / ${r.planned_items}</td>
                <td>${r.status}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      ` : '<p class="muted">暂无运行记录。</p>';
    }

    loadAll();
  </script>
</body>
</html>
"""


def create_app(config_path: str | Path, db_path: str | Path | None = None) -> Any:
    """Create the optional FastAPI application."""
    try:
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI 未安装。核心 CLI 零依赖可直接运行；如需本地 Dashboard，请先安装：\n"
            "  pip install -r requirements-dashboard.txt"
        ) from exc

    config = load_config(config_path)
    resolved_db = resolve_database_path(config, db_path)
    storage = FlightStorage(resolved_db)

    app = FastAPI(title="PER-PVG WA School Holidays Flight Monitor", version="1.0.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return DASHBOARD_HTML

    @app.get("/api/summary")
    def api_summary() -> dict[str, Any]:
        return storage.build_report_data(config)

    @app.get("/api/history")
    def api_history() -> list[dict[str, Any]]:
        return storage.get_family_price_history(config)

    @app.get("/api/runs")
    def api_runs() -> list[dict[str, Any]]:
        return storage.list_runs()

    @app.get("/api/plan")
    def api_plan() -> dict[str, Any]:
        ref_date = today_in_timezone(config.scan.timezone)
        plan = build_scan_plan(config, reference_date=ref_date)
        return {
            "reference_date": plan.reference_date.isoformat(),
            "estimated_min_credits": plan.estimated_min_credits,
            "estimated_max_credits": plan.estimated_max_credits,
            "max_credits_per_run": plan.max_credits_per_run,
            "items": [
                {
                    "holiday_id": it.holiday.id,
                    "holiday_name": it.holiday.name,
                    "group_id": it.group.id,
                    "group_label": it.group.label,
                    "outbound_date": it.outbound_date.isoformat(),
                    "return_date": it.return_date.isoformat(),
                    "stay_nights": it.stay_nights,
                    "advance_days": it.advance_days,
                    "estimated_max_credits": it.estimated_max_credits,
                }
                for it in plan.items
            ],
            "skipped": [
                {
                    "holiday_id": s.holiday.id,
                    "holiday_name": s.holiday.name,
                    "group_id": s.group.id,
                    "outbound_date": s.outbound_date.isoformat(),
                    "return_date": s.return_date.isoformat(),
                    "reason": s.reason,
                }
                for s in plan.skipped
            ],
        }

    return app


def run_dashboard(
    config_path: str | Path,
    db_path: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
) -> int:
    try:
        import uvicorn
    except ImportError:
        print(
            "Uvicorn/FastAPI 未安装。核心 CLI 零依赖运行；如需启动本地 Dashboard，请执行:\n"
            "  pip install -r requirements-dashboard.txt"
        )
        return 1

    app = create_app(config_path=config_path, db_path=db_path)
    uvicorn.run(app, host=host, port=port)
    return 0
