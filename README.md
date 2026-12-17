# SEC EDGAR 13D/13G Activist & 13F-HR Whale Holdings Starter (CLI + n8n + Daily Index)

Zero-dependency Python 3 CLI, auto-updated daily [LIVE-WHALE-FILINGS.md](LIVE-WHALE-FILINGS.md) snapshot, and ready-to-import 5-node n8n workflow template for monitoring **U.S. SEC EDGAR Schedule 13D/13D-A activist 5%+ stakes**, **Schedule 13G/13G-A passive whale stakes**, and **Form 13F-HR institutional equity portfolios** directly from official SEC structured XML archives.

## What Is Included
- **`fetch_whales.py`**: Pure Python 3 standard-library CLI (zero `pip install` needed) querying modern SEC `SCHEDULE 13D`, `SCHEDULE 13G`, and `13F-HR` XML archives with SEC Fair Access pacing, exact ownership % / shares extraction, top-10 13F holdings parsing, `HIGH` / `MEDIUM` / `LOW` event-driven priority scoring, and deterministic `snapshot_sha256` fingerprints.
- **`LIVE-WHALE-FILINGS.md` + `update_index.py`**: Daily GitHub Actions live whale-filings table updated automatically via `.github/workflows/daily-snapshot.yml`.
- **`n8n-sec-whale-alert.json`**: 5-node n8n workflow template (`Daily Schedule -> Apify SEC 13D/13G & 13F Monitor -> IF signal_priority == "HIGH" -> Format Alert Code Node -> Slack / Webhook POST`) ready for one-click import.
- **Hosted Cloud Actor**: Run scheduled activist alerts, MCP AI agent queries, or n8n workflows on Apify (`128 MB` RAM, zero proxy cost) at [apify.com/zhengheee/sec-13d-13f-whale-diff](https://apify.com/zhengheee/sec-13d-13f-whale-diff).

## Quickstart (CLI)

Requires Python 3.10+ with no third-party dependencies:

```bash
python fetch_whales.py --days 7 --limit 18
```

Monitor brand-new activist Schedule 13D campaigns (`>= 10%` ownership) in structured JSON:

```bash
python fetch_whales.py --streams 13D --days 14 --min-pct 10 --initial-only --json
```

Extract `$100M+` institutional Form 13F-HR portfolios with top 10 equity holdings and write a Markdown digest:

```bash
python fetch_whales.py --streams 13F --days 14 --min-usd 100000000 --limit 15 --out WHALE_BRIEF.md
```

### CLI Options
| Flag | Default | Description |
| --- | --- | --- |
| `--streams` | `13D,13G,13F` | Comma-separated SEC filing streams (`13D`, `13G`, `13F`). |
| `--query` | `""` | Optional EDGAR full-text, ticker, company, or fund manager search query. |
| `--days` | `7` | Calendar day lookback window (`1` to `90`). |
| `--min-pct` | `0.0` | Minimum beneficial ownership % for Schedule 13D/13G filings. |
| `--min-usd` | `0` | Minimum 13F-HR equity portfolio total in USD. |
| `--initial-only` | `false` | Exclude `/A` amendment filings to surface brand-new activist stakes only. |
| `--no-holdings` | `false` | Skip 13F `informationTable` XML top-10 holdings parsing. |
| `--limit` | `24` | Maximum total deduplicated filings returned (`1` to `200`). |
| `--json` | `false` | Output structured JSON instead of a Markdown brief. |
| `--out` | `""` | Write output to a file path instead of stdout. |

## Sample JSON Output (Live SEC Structured XML)

```json
{
  "accession_number": "0001493152-26-057173",
  "source_stream": "13D",
  "form_type": "SCHEDULE 13D/A",
  "is_amendment": true,
  "filed_date": "2026-12-17",
  "event_or_period_date": "2026-12-15",
  "filer_name": "Ryan D. Moore",
  "filer_cik": "0002149815",
  "issuer_name": "Rainmaker Worldwide Inc.",
  "issuer_cik": "0001872292",
  "tickers": ["RAKR"],
  "cusip": "75088P200",
  "ownership_percent": 27.4,
  "shares_owned": 50930319,
  "signal_tags": ["ACTIVIST_13D", "SUPER_STAKE_10PCT"],
  "signal_priority": "HIGH",
  "filing_index_url": "https://www.sec.gov/Archives/edgar/data/1872292/000149315226057173/0001493152-26-057173-index.htm",
  "snapshot_sha256": "8a4e91..."
}
```

## n8n Workflow Import Guide

1. Open your n8n workspace and click **Workflows -> Import from File**, then select `n8n-sec-whale-alert.json`.
2. Configure two n8n environment variables:
   - `APIFY_API_TOKEN`: Your Apify API token for calling the hosted [SEC 13D/13G Activist & 13F-HR Whale Monitor](https://apify.com/zhengheee/sec-13d-13f-whale-diff).
   - `ALERT_WEBHOOK_URL`: Your Slack Incoming Webhook, Discord, Microsoft Teams, or internal trading-desk webhook URL.
3. Optional: edit the JSON request body inside **Run Apify SEC 13D/13G & 13F Monitor** to narrow by `streams`, `query`, `minOwnershipPct`, or `minPortfolioUsd`.
4. Click **Test Workflow** to confirm live `HIGH` priority activist/whale alerts arrive cleanly, then toggle the workflow **Active**.

## Data Sources & Compliance
- Reads exclusively public U.S. Securities and Exchange Commission EDGAR records (`efts.sec.gov` and `www.sec.gov/Archives/edgar/data/`) with a declared `User-Agent` and polite rate pacing below SEC Fair Access limits.
- Not affiliated with or endorsed by the U.S. SEC. Verify original SEC filings before making investment or legal decisions.

## Hosted Cloud Feed & Custom Wall Street Watchlists
- **Hosted Apify Actor (`128 MB`, zero proxy cost, MCP-ready)**: [apify.com/zhengheee/sec-13d-13f-whale-diff](https://apify.com/zhengheee/sec-13d-13f-whale-diff)
- **Custom Superinvestor & Activist Intelligence Briefings**: [pastlight.dev](https://pastlight.dev/)
