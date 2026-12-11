# Perth (PER) ⇄ Shanghai (PVG) 西澳公校假期往返机票定时监控

面向西澳家庭（**2 大 2 小分拆出行组**）的 Perth (`PER`) → Shanghai (`PVG`) → Perth (`PER`) 往返机票定时监控与月度价格对比工具。

- **核心 CLI 零外部依赖**：纯 Python 3.12 标准库（`tomllib`、`urllib`、`sqlite3`、`smtplib`、`zoneinfo`），GitHub Actions 无需 `pip install` 即可秒级运行。
- **严格双程约束**：去程与回程均通过 `departure_token` 逐程严格校验，**每程 ≤ 16 小时（960 分钟）**、**最多 1 次中转**、**经济舱**、**AUD**。
- **省额度 + 硬上限保护**：每个假期每组仅查 1 组核心日期，`verify_return_leg = true`、`verify_top_k = 1`、`min_advance_days = 30`、`max_advance_days = 330`，单月仅消耗约 **12–16 次** SerpApi 调用；代码层强制 `max_credits_per_run = 20` 硬上限。
- **每月月初第一个周二自动巡检**：GitHub Actions 定时于珀斯时间 `09:00` 触发，自动发送中文 HTML 邮件报告，并将更新后的 `data/flights.db` 自动提交保存，持续追踪月度涨跌。
- **可选本地 Dashboard**：附带 FastAPI 本地可视化面板，随时查看各假期最低价、分拆组行程和历史月度趋势。

---

## 出行组与假期配置 (`config.toml`)

### 2 大 2 小分拆出行组 (`[[traveler_groups]]`)

| 组别 ID | 成员 | 出发偏移 (`depart_offset_days`) | 停留晚数 | 规则说明 |
| --- | --- | --- | --- | --- |
| `mom_and_6yo` | 妈妈 + 6岁娃（1成人 + 1儿童） | `-7` | 18–21 晚（默认 20 晚） | 比西澳公校假期提前 1 周出发；当假期 `allow_early_depart = false` 时自动不提前 |
| `dad_and_11yo` | 爸爸 + 11岁娃（1成人 + 1儿童） | `-1` | 10–14 晚（默认 14 晚） | 假期前一天（周五放学后）出发；与妈妈组可在同日返程 |

### 西澳公校假期窗口（2027–2028）

| 假期 ID | 名称 | 窗口日期 | `allow_early_depart` |
| --- | --- | --- | --- |
| `summer_2027` | 2027 Summer 暑假 (1月初) | `2027-01-03 ~ 2027-01-31` | `false`（避开圣诞） |
| `autumn_2027` | 2027 Autumn 秋假 | `2027-04-10 ~ 2027-04-26` | `true` |
| `winter_2027` | 2027 Winter 寒假 | `2027-07-03 ~ 2027-07-18` | `true` |
| `spring_2027` | 2027 Spring 春假 | `2027-09-25 ~ 2027-10-10` | `true` |
| `summer_2028` | 2028 Summer 暑假 (1月初) | `2028-01-03 ~ 2028-02-01` | `false`（避开圣诞） |
| `autumn_2028` | 2028 Autumn 秋假 | `2028-04-08 ~ 2028-04-23` | `true` |
| `winter_2028` | 2028 Winter 寒假 | `2028-07-01 ~ 2028-07-16` | `true` |
| `spring_2028` | 2028 Spring 春假 | `2028-09-23 ~ 2028-10-08` | `true` |

---

## 快速开始（CLI 零依赖）

在 `perth-shanghai-flights/` 目录下运行（需 Python 3.12+）：

```bash
# 1. 预览本次扫描计划与预计 SerpApi 额度（0 额度消耗）
python3 monitor.py plan

# 指定珀斯日期模拟某个月的扫描计划（0 额度）
python3 monitor.py plan --date 2027-01-05

# 2. 执行实时扫描（消耗约 12-16 次 SerpApi 额度，受 max_credits_per_run=20 硬上限保护）
export SERPAPI_API_KEY="your_serpapi_key"
python3 monitor.py scan

# 仅在珀斯时间当月第 1 个周二执行扫描并发送中文 HTML 邮件（否则 0 额度安全退出）
python3 monitor.py scan --only-first-tuesday --email
# 也可省略 scan 子命令直接简写：
python3 monitor.py --only-first-tuesday --email

# 3. 仅基于 data/flights.db 输出最新报告或重发中文 HTML 邮件（0 额度）
python3 monitor.py report --out-html report_preview.local.html
python3 monitor.py email_only
```

### 运行离线单元测试（0 额度）

```bash
python3 -m unittest discover -s tests -v
```

---

## 可选本地 Dashboard（FastAPI）

如需在本地浏览器查看交互式趋势面板：

```bash
pip install -r requirements-dashboard.txt
python3 monitor.py dashboard --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000` 查看各假期 2大2小合计最低价、两组详细航程、Google Flights 直达链接、历史月度涨跌和下次扫描计划。

---

## GitHub Actions 定时配置与 Secrets

根目录已配置 [`.github/workflows/perth-shanghai-monthly.yml`](../.github/workflows/perth-shanghai-monthly.yml)：

- **定时触发**：`cron: "0 1 1-7 * *"`（UTC 01:00 = 珀斯 AWST 09:00，每月 1–7 日触发，CLI 自动按 `Australia/Perth` 判断是否当月第 1 个周二，非第 1 个周二则 **0 额度退出**）。
- **手动触发 (`workflow_dispatch`)**：可在 GitHub Actions 页面手动选择：
  - `plan`（0 额度，查看扫描窗口与预计消耗）
  - `scan`（执行实时扫描，按需发邮件并自动提交更新后的 `data/flights.db`）
  - `email_only`（0 额度，直接用 `data/flights.db` 最新数据发送中文 HTML 邮件）

请在 GitHub 仓库的 **Settings → Secrets and variables → Actions** 中配置以下 Secrets：

| Secret 名称 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- |
| `SERPAPI_API_KEY` | 必填 | SerpApi Private API Key | `...` |
| `SMTP_USER` | 必填 | SMTP 登录邮箱账号 | `you@gmail.com` |
| `SMTP_PASSWORD` | 必填 | SMTP 密码或应用专用密码 (App Password) | `xxxx xxxx xxxx xxxx` |
| `EMAIL_TO` | 必填 | 收件人邮箱（支持英文逗号分隔多个地址） | `mom@example.com,dad@example.com` |
| `SMTP_HOST` | 可选 | 留空时按 `SMTP_USER` 域名自动推断（Gmail `smtp.gmail.com`、Outlook `smtp.office365.com`、QQ `smtp.qq.com`、163 `smtp.163.com` 等） | `smtp.gmail.com` |
| `SMTP_PORT` | 可选 | 留空时自动匹配默认端口（`587` STARTTLS / `465` SSL） | `587` |
| `EMAIL_FROM` | 可选 | 留空时默认使用 `SMTP_USER` | `you@gmail.com` |
