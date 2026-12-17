from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

APIFY_ACTOR_URL = "https://apify.com/zhengheee/sec-13d-13f-whale-diff"
PASTLIGHT_URL = "https://pastlight.dev/"
FETCHER_PATH = pathlib.Path(__file__).resolve().parent / "fetch_whales.py"


def escape_cell(value: object, max_len: int = 56) -> str:
    text = str(value or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text or "-"


def format_usd(val: object) -> str:
    if not isinstance(val, (int, float)):
        return "-"
    if val >= 1_000_000_000:
        return f"${val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"${val / 1_000_000:.2f}M"
    if val >= 1_000:
        return f"${val / 1_000:.1f}K"
    return f"${round(val)}"


def fetch_records(days: int, limit: int, timeout: float, retries: int = 3, retry_delay: float = 3.0) -> list[dict]:
    cmd = [
        sys.executable,
        "-B",
        str(FETCHER_PATH),
        "--days",
        str(days),
        "--limit",
        str(limit),
        "--timeout",
        str(timeout),
        "--json",
    ]
    last_err = ""
    for attempt in range(retries):
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, list) and len(data) > 0:
                return [row for row in data if isinstance(row, dict)]
            last_err = "empty filings payload from fetch_whales.py"
        else:
            last_err = (proc.stderr or proc.stdout).strip()[:300]
        if attempt + 1 < retries:
            time.sleep(retry_delay)
    raise RuntimeError(f"failed to fetch SEC 13D/13G/13F filings: {last_err}")


def render_markdown(records: list[dict], days: int) -> str:
    latest_date = max((str(r.get("filed_date") or "") for r in records), default="n/a")
    cnt_13d = sum(1 for r in records if r.get("source_stream") == "13D")
    cnt_13g = sum(1 for r in records if r.get("source_stream") == "13G")
    cnt_13f = sum(1 for r in records if r.get("source_stream") == "13F")
    high_cnt = sum(1 for r in records if r.get("signal_priority") == "HIGH")

    lines = [
        "# Live SEC EDGAR 13D/13G Activist & 13F-HR Whale Filings Index",
        "",
        "Auto-updated daily snapshot parsed directly from official **U.S. SEC EDGAR structured XML** (`SCHEDULE 13D`, `SCHEDULE 13G`, and `13F-HR` + `informationTable`).",
        "",
        f"- **Featured Filings:** `{len(records)}` (`13D Activist`: `{cnt_13d}`, `13G Passive >5%`: `{cnt_13g}`, `13F-HR Institutional`: `{cnt_13f}`, `HIGH Priority`: `{high_cnt}`)",
        f"- **Latest SEC Filing Date:** `{latest_date}` (Lookback window: `{days}d`)",
        f"- **Hosted Apify Actor (128 MB, Zero Proxy Cost, MCP & n8n Ready):** [apify.com/zhengheee/sec-13d-13f-whale-diff]({APIFY_ACTOR_URL})",
        f"- **Managed Superinvestor & Activist Cross-Filing Alerts:** [pastlight.dev]({PASTLIGHT_URL})",
        "",
        "## Latest High-Signal Activist Stakes & Institutional 13F Filings",
        "",
        "| Priority | Form | Filed | Filer / Fund | Target Issuer / Top Holding | Stake % / 13F AUM | Signals | SHA-256 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for r in records:
        prio = str(r.get("signal_priority") or "LOW")
        form = escape_cell(r.get("form_type"), 18)
        filed = escape_cell(r.get("filed_date"), 12)
        filer = escape_cell(r.get("filer_name"), 30)
        url = str(r.get("filing_index_url") or "").strip()
        form_cell = f"[{form}]({url})" if url else form
        if r.get("source_stream") == "13F":
            top_h = r.get("top_holdings") if isinstance(r.get("top_holdings"), list) else []
            target = escape_cell(top_h[0] if top_h else f"{r.get('holdings_count') or 0} positions", 44)
            metric = format_usd(r.get("portfolio_value_usd"))
        else:
            tks = r.get("tickers") if isinstance(r.get("tickers"), list) else []
            tk_str = f" ({', '.join(tks[:2])})" if tks else ""
            target = escape_cell(f"{r.get('issuer_name') or '-'}{tk_str}", 44)
            pct = r.get("ownership_percent")
            metric = f"{pct}%" if isinstance(pct, (int, float)) else "-"
        sigs = escape_cell(", ".join(r.get("signal_tags") or []), 34)
        sha = str(r.get("snapshot_sha256") or "")[:12] or "-"
        lines.append(
            f"| **{prio}** | {form_cell} | `{filed}` | {filer} | {target} | `{metric}` | `{sigs}` | `{sha}` |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            f"Run scheduled activist 13D alerts and institutional 13F-HR portfolio scans via the hosted Apify Actor at [{APIFY_ACTOR_URL}]({APIFY_ACTOR_URL}), or request private Wall Street filings briefings at [{PASTLIGHT_URL}]({PASTLIGHT_URL}).",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="update_index.py")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--limit", type=int, default=18)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--output", default="LIVE-WHALE-FILINGS.md")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    try:
        records = fetch_records(args.days, args.limit, args.timeout)
    except (RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    rendered = render_markdown(records, args.days)
    output_path = pathlib.Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    previous = output_path.read_text(encoding="utf-8") if output_path.exists() else ""
    if rendered != previous:
        output_path.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"updated {output_path} ({len(records)} filings)")
    else:
        print(f"unchanged {output_path} ({len(records)} filings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
