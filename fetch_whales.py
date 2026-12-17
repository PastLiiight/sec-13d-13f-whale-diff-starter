from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import http.client
import json
import pathlib
import re
import sys
import time
import urllib.parse

EFTS_ENDPOINT = "https://efts.sec.gov/LATEST/search-index"
ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"
SEC_USER_AGENT = "PastLightData/1.0 (he2619522@gmail.com)"
APIFY_ACTOR_URL = "https://apify.com/zhengheee/sec-13d-13f-whale-diff"
PASTLIGHT_URL = "https://pastlight.dev/"
MIN_REQUEST_GAP_SEC = 0.165
MAX_INFOTABLE_BYTES = 2_500_000

STREAM_TO_EFTS_FORM = {
    "13D": "SCHEDULE 13D",
    "13G": "SCHEDULE 13G",
    "13F": "13F-HR",
}

STREAM_ALIASES = {
    "13D": "13D",
    "SC13D": "13D",
    "SCHEDULE13D": "13D",
    "13G": "13G",
    "SC13G": "13G",
    "SCHEDULE13G": "13G",
    "13F": "13F",
    "13FHR": "13F",
    "FORM13F": "13F",
}

PRIORITY_RANK = {
    "HIGH": 3,
    "MEDIUM": 2,
    "LOW": 1,
}

_LAST_FETCH_TS = 0.0
_CONN_POOL: dict[str, http.client.HTTPSConnection] = {}


def clean_text(val: object) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def pad_cik(raw: object) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits.zfill(10) if digits else ""


def parse_finite_number(raw: object) -> float | None:
    if raw is None or raw == "":
        return None
    cleaned = re.sub(r"[$,%\s,]", "", str(raw)).strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if val == val and abs(val) != float("inf") else None


def normalize_sec_date(raw: object) -> str | None:
    s = clean_text(raw)
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    m = re.match(r"^(\d{2})[/-](\d{2})[/-](\d{4})$", s)
    if m:
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    return None


def extract_tag_text(xml_text: str, tag_name: str) -> str:
    pattern = re.compile(
        rf"<(?:[a-zA-Z0-9_-]+:)?{tag_name}(?:\s[^>]*)?>([\s\S]*?)</(?:[a-zA-Z0-9_-]+:)?{tag_name}>",
        re.IGNORECASE,
    )
    m = pattern.search(xml_text)
    return clean_text(html.unescape(m.group(1))) if m else ""


def extract_all_blocks(xml_text: str, tag_name: str) -> list[str]:
    pattern = re.compile(
        rf"<(?:[a-zA-Z0-9_-]+:)?{tag_name}(?:\s[^>]*)?>([\s\S]*?)</(?:[a-zA-Z0-9_-]+:)?{tag_name}>",
        re.IGNORECASE,
    )
    return [m.group(1) for m in pattern.finditer(xml_text)]


def extract_tickers_from_display_names(display_names: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in display_names:
        s = clean_text(raw)
        for m in re.finditer(r"\(([A-Z0-9.,\s-]{1,36})\)\s*\(CIK", s, re.IGNORECASE):
            for part in m.group(1).split(","):
                tk = part.strip().upper()
                if re.match(r"^[A-Z]{1,6}(?:-[A-Z]{1,2})?$", tk) and tk not in seen:
                    seen.add(tk)
                    out.append(tk)
    return out


def strip_cik_suffix(display_name: str) -> str:
    s = re.sub(r"\s*\(CIK\s*\d+\)\s*$", "", str(display_name or ""), flags=re.IGNORECASE)
    s = re.sub(r"\s*\([A-Z0-9,\s-]+\)\s*$", "", s)
    return clean_text(s)


def format_usd_compact(val: float | int | None) -> str:
    if not isinstance(val, (int, float)):
        return "$0"
    if val >= 1_000_000_000:
        return f"${val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"${val / 1_000_000:.2f}M"
    if val >= 1_000:
        return f"${val / 1_000:.1f}K"
    return f"${round(val)}"


def _get_https_conn(host: str, timeout: float) -> http.client.HTTPSConnection:
    conn = _CONN_POOL.get(host)
    if conn is None:
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        _CONN_POOL[host] = conn
    return conn


def _reset_https_conn(host: str) -> None:
    conn = _CONN_POOL.pop(host, None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def sec_fetch(url: str, accept: str = "application/json", timeout: float = 20.0, max_attempts: int = 3) -> str:
    global _LAST_FETCH_TS
    current_url = url
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        wait_sec = MIN_REQUEST_GAP_SEC - (time.monotonic() - _LAST_FETCH_TS)
        if wait_sec > 0:
            time.sleep(wait_sec)
        _LAST_FETCH_TS = time.monotonic()
        parsed = urllib.parse.urlparse(current_url)
        host = parsed.netloc
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        headers = {
            "User-Agent": SEC_USER_AGENT,
            "Accept": accept,
            "Connection": "keep-alive",
        }
        try:
            conn = _get_https_conn(host, timeout)
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            raw_bytes = resp.read()
            status = resp.status
            if status in {301, 302, 303, 307, 308}:
                loc = resp.getheader("Location")
                if loc:
                    current_url = urllib.parse.urljoin(current_url, loc)
                    continue
            if 200 <= status < 300:
                return raw_bytes.decode("utf-8", errors="replace")
            if status not in {429, 500, 502, 503, 504} or attempt == max_attempts:
                err = RuntimeError(f"SEC HTTP {status}")
                err.status = status
                raise err
            _reset_https_conn(host)
            time.sleep(0.9 * attempt)
        except RuntimeError:
            raise
        except Exception as exc:
            _reset_https_conn(host)
            last_err = exc
            if attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise RuntimeError(f"SEC network error: {exc}") from None
    raise RuntimeError(f"SEC fetch failed: {last_err}")


def compute_snapshot_sha256(record: dict[str, object]) -> str:
    canonical = {
        "accession_number": record["accession_number"],
        "source_stream": record["source_stream"],
        "form_type": record["form_type"],
        "is_amendment": record["is_amendment"],
        "filed_date": record["filed_date"],
        "event_or_period_date": record["event_or_period_date"],
        "filer_name": record["filer_name"],
        "filer_cik": record["filer_cik"],
        "reporting_persons": record["reporting_persons"],
        "issuer_name": record["issuer_name"],
        "issuer_cik": record["issuer_cik"],
        "tickers": record["tickers"],
        "cusip": record["cusip"],
        "security_title": record["security_title"],
        "ownership_percent": record["ownership_percent"],
        "shares_owned": record["shares_owned"],
        "portfolio_value_usd": record["portfolio_value_usd"],
        "holdings_count": record["holdings_count"],
        "top_holdings": record["top_holdings"],
    }
    payload = json.dumps(canonical, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def classify_filing_signal(record: dict[str, object]) -> tuple[list[str], str]:
    tags: list[str] = []
    stream = str(record["source_stream"])
    is_amend = bool(record["is_amendment"])
    pct = record["ownership_percent"]
    pct_val = float(pct) if isinstance(pct, (int, float)) else 0.0

    if stream == "13D":
        tags.append("ACTIVIST_13D")
        if not is_amend:
            tags.append("NEW_ACTIVIST_CAMPAIGN")
        if isinstance(pct, (int, float)) and pct >= 10:
            tags.append("SUPER_STAKE_10PCT")
        priority = "HIGH" if (not is_amend or pct_val >= 10) else "MEDIUM"
        return tags, priority

    if stream == "13G":
        tags.append("PASSIVE_WHALE_13G")
        if not is_amend:
            tags.append("NEW_5PCT_STAKE")
        if isinstance(pct, (int, float)) and pct >= 10:
            tags.append("SUPER_STAKE_10PCT")
        priority = "HIGH" if pct_val >= 10 else "MEDIUM" if pct_val >= 5 else "LOW"
        return tags, priority

    tags.append("INSTITUTIONAL_13F")
    pval = record["portfolio_value_usd"]
    val_num = float(pval) if isinstance(pval, (int, float)) else 0.0
    if val_num >= 1_000_000_000:
        tags.append("MEGA_FUND_1B")
    elif val_num >= 100_000_000:
        tags.append("MID_FUND_100M")
    if is_amend:
        tags.append("RESTATEMENT_OR_AMENDMENT")
    priority = "HIGH" if val_num >= 1_000_000_000 else "MEDIUM" if val_num >= 100_000_000 else "LOW"
    return tags, priority


def parse_schedule_13_xml(stream: str, xml_text: str, meta: dict[str, object]) -> dict[str, object]:
    display_names = meta["display_names"] if isinstance(meta.get("display_names"), list) else []
    ciks = meta["ciks"] if isinstance(meta.get("ciks"), list) else []
    form_type = extract_tag_text(xml_text, "submissionType") or str(meta["form_type"])
    is_amendment = "/A" in form_type.upper()
    issuer_name = extract_tag_text(xml_text, "issuerName") or (strip_cik_suffix(display_names[0]) if display_names else "") or None
    issuer_cik = pad_cik(extract_tag_text(xml_text, "issuerCIK") or extract_tag_text(xml_text, "issuerCik") or (ciks[0] if ciks else "")) or None
    cusip = extract_tag_text(xml_text, "issuerCusipNumber") or None
    security_title = extract_tag_text(xml_text, "securitiesClassTitle") or None
    event_date = normalize_sec_date(
        extract_tag_text(xml_text, "dateOfEvent") or extract_tag_text(xml_text, "eventDateRequiresFilingThisStatement")
    )
    fallback_filer_cik = ciks[1] if len(ciks) > 1 else (ciks[0] if ciks else "")
    filer_cik = pad_cik(extract_tag_text(xml_text, "cik") or fallback_filer_cik)

    person_blocks = (
        extract_all_blocks(xml_text, "reportingPersonInfo")
        if stream == "13D"
        else extract_all_blocks(xml_text, "coverPageHeaderReportingPersonDetails")
    )
    reporting_persons: list[str] = []
    seen_persons: set[str] = set()
    best_pct: float | None = None
    best_shares: int | None = None

    for blk in person_blocks:
        p_name = extract_tag_text(blk, "reportingPersonName")
        if p_name and p_name not in seen_persons:
            seen_persons.add(p_name)
            reporting_persons.append(p_name)
        pct = parse_finite_number(extract_tag_text(blk, "percentOfClass") or extract_tag_text(blk, "classPercent"))
        shares = parse_finite_number(
            extract_tag_text(blk, "aggregateAmountOwned")
            or extract_tag_text(blk, "reportingPersonBeneficiallyOwnedAggregateNumberOfShares")
        )
        if pct is not None and (best_pct is None or pct > best_pct):
            rounded_pct = round(pct, 2)
            best_pct = int(rounded_pct) if rounded_pct == int(rounded_pct) else rounded_pct
        if shares is not None and (best_shares is None or shares > best_shares):
            best_shares = int(round(shares))

    fallback_name = strip_cik_suffix(display_names[1] if len(display_names) > 1 else (display_names[0] if display_names else ""))
    filer_name = (
        reporting_persons[0]
        if reporting_persons
        else extract_tag_text(xml_text, "filingPersonName") or fallback_name or filer_cik
    )

    record: dict[str, object] = {
        "accession_number": str(meta["adsh"]),
        "source_stream": stream,
        "form_type": form_type,
        "is_amendment": is_amendment,
        "filed_date": str(meta["filed_date"]),
        "event_or_period_date": event_date,
        "filer_name": filer_name,
        "filer_cik": filer_cik,
        "reporting_persons": reporting_persons if reporting_persons else ([filer_name] if filer_name else []),
        "issuer_name": issuer_name,
        "issuer_cik": issuer_cik,
        "tickers": extract_tickers_from_display_names(display_names),
        "cusip": cusip,
        "security_title": security_title,
        "ownership_percent": best_pct,
        "shares_owned": best_shares,
        "portfolio_value_usd": None,
        "holdings_count": None,
        "top_holdings": [],
        "filing_index_url": str(meta["filing_index_url"]),
        "primary_xml_url": str(meta["primary_xml_url"]),
    }
    tags, priority = classify_filing_signal(record)
    record["signal_tags"] = tags
    record["signal_priority"] = priority
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    return record


def parse_13f_infotable_xml(xml_text: str) -> dict[str, object]:
    blocks = extract_all_blocks(xml_text, "infoTable")
    rows: list[dict[str, object]] = []
    for blk in blocks:
        issuer = extract_tag_text(blk, "nameOfIssuer")
        cusip = extract_tag_text(blk, "cusip")
        value = parse_finite_number(extract_tag_text(blk, "value"))
        shares = parse_finite_number(extract_tag_text(blk, "sshPrnamt"))
        sec_type = extract_tag_text(blk, "sshPrnamtType") or "SH"
        put_call = extract_tag_text(blk, "putCall")
        if not issuer and not cusip:
            continue
        rows.append(
            {
                "issuer": issuer or cusip,
                "cusip": cusip,
                "value_usd": value if value is not None else 0.0,
                "shares": int(round(shares)) if shares is not None else 0,
                "sec_type": sec_type,
                "put_call": put_call,
            }
        )
    rows.sort(key=lambda r: float(r["value_usd"]), reverse=True)
    top_cusip = str(rows[0]["cusip"]) if rows and rows[0]["cusip"] else None
    formatted: list[str] = []
    for r in rows[:10]:
        pc = f" {str(r['put_call']).upper()}" if r["put_call"] else ""
        cusip_part = f" ({r['cusip']})" if r["cusip"] else ""
        formatted.append(
            f"{r['issuer']}{cusip_part}: {format_usd_compact(float(r['value_usd']))} ({int(r['shares']):,} {r['sec_type']}{pc})"
        )
    return {"top_cusip": top_cusip, "formatted": formatted, "parsed_count": len(rows)}


def parse_form_13f_primary_xml(
    xml_text: str,
    meta: dict[str, object],
    holdings_info: dict[str, object] | None = None,
) -> dict[str, object]:
    display_names = meta["display_names"] if isinstance(meta.get("display_names"), list) else []
    ciks = meta["ciks"] if isinstance(meta.get("ciks"), list) else []
    form_type = extract_tag_text(xml_text, "submissionType") or str(meta["form_type"])
    is_amendment = "/A" in form_type.upper()
    mgr_blocks = extract_all_blocks(xml_text, "filingManager")
    mgr_xml = mgr_blocks[0] if mgr_blocks else ""
    filer_name = (
        extract_tag_text(mgr_xml, "name")
        or (strip_cik_suffix(display_names[0]) if display_names else "")
        or (str(ciks[0]) if ciks else "")
    )
    filer_cik = pad_cik(extract_tag_text(xml_text, "cik") or (ciks[0] if ciks else ""))
    period_date = normalize_sec_date(
        extract_tag_text(xml_text, "reportCalendarOrQuarter") or extract_tag_text(xml_text, "periodOfReport")
    )
    report_type = extract_tag_text(xml_text, "reportType") or "13F HOLDINGS REPORT"
    entry_total = parse_finite_number(extract_tag_text(xml_text, "tableEntryTotal"))
    value_total = parse_finite_number(extract_tag_text(xml_text, "tableValueTotal"))

    holdings_count = (
        int(round(entry_total))
        if entry_total is not None
        else (int(holdings_info["parsed_count"]) if holdings_info else None)
    )
    record: dict[str, object] = {
        "accession_number": str(meta["adsh"]),
        "source_stream": "13F",
        "form_type": form_type,
        "is_amendment": is_amendment,
        "filed_date": str(meta["filed_date"]),
        "event_or_period_date": period_date,
        "filer_name": filer_name,
        "filer_cik": filer_cik,
        "reporting_persons": [filer_name] if filer_name else [],
        "issuer_name": None,
        "issuer_cik": None,
        "tickers": [],
        "cusip": holdings_info.get("top_cusip") if holdings_info else None,
        "security_title": report_type,
        "ownership_percent": None,
        "shares_owned": None,
        "portfolio_value_usd": int(round(value_total)) if value_total is not None else None,
        "holdings_count": holdings_count,
        "top_holdings": list(holdings_info.get("formatted", [])) if holdings_info else [],
        "filing_index_url": str(meta["filing_index_url"]),
        "primary_xml_url": str(meta["primary_xml_url"]),
    }
    tags, priority = classify_filing_signal(record)
    record["signal_tags"] = tags
    record["signal_priority"] = priority
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    return record


def fetch_archive_xml_with_fallback(ciks: list[str], adsh: str, filename: str, timeout: float) -> dict[str, str] | None:
    adsh_nodash = adsh.replace("-", "")
    tried: set[str] = set()
    for cik in ciks:
        digits = re.sub(r"\D", "", str(cik or ""))
        if not digits:
            continue
        num_cik = str(int(digits))
        if num_cik == "0" or num_cik in tried:
            continue
        tried.add(num_cik)
        url = f"{ARCHIVES_BASE}/{num_cik}/{adsh_nodash}/{filename}"
        try:
            xml_text = sec_fetch(url, accept="application/xml, text/xml, text/plain", timeout=timeout)
            return {
                "num_cik": num_cik,
                "xml_text": xml_text,
                "primary_xml_url": url,
                "filing_index_url": f"{ARCHIVES_BASE}/{num_cik}/{adsh_nodash}/{adsh}-index.htm",
            }
        except RuntimeError as exc:
            if getattr(exc, "status", None) == 404:
                continue
            raise
    return None


def fetch_13f_holdings(num_cik: str, adsh: str, timeout: float) -> dict[str, object] | None:
    adsh_nodash = adsh.replace("-", "")
    try:
        raw_idx = sec_fetch(f"{ARCHIVES_BASE}/{num_cik}/{adsh_nodash}/index.json", accept="application/json", timeout=timeout, max_attempts=2)
        idx = json.loads(raw_idx)
        items = idx.get("directory", {}).get("item", []) if isinstance(idx, dict) else []
        candidate = None
        for it in items:
            if not isinstance(it, dict):
                continue
            name = str(it.get("name") or "")
            low = name.lower()
            if low.endswith(".xml") and low != "primary_doc.xml" and not low.startswith("xsl"):
                candidate = it
                break
        if candidate is None:
            return None
        size_val = parse_finite_number(candidate.get("size"))
        if size_val is not None and size_val > MAX_INFOTABLE_BYTES:
            return None
        xml_text = sec_fetch(
            f"{ARCHIVES_BASE}/{num_cik}/{adsh_nodash}/{candidate['name']}",
            accept="application/xml, text/xml",
            timeout=timeout,
            max_attempts=2,
        )
        return parse_13f_infotable_xml(xml_text)
    except Exception:
        return None


def parse_streams(raw_csv: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in raw_csv.split(","):
        key = re.sub(r"[^A-Z0-9]+", "", clean_text(part).upper())
        mapped = STREAM_ALIASES.get(key)
        if mapped and mapped not in seen:
            seen.add(mapped)
            out.append(mapped)
    return out if out else ["13D", "13G", "13F"]


def fetch_stream_filings(
    stream: str,
    days: int,
    query: str,
    min_pct: float,
    min_usd: int,
    initial_only: bool,
    include_holdings: bool,
    target_count: int,
    timeout: float,
) -> list[dict[str, object]]:
    today = datetime.datetime.now(datetime.timezone.utc).date()
    end_date = today.isoformat()
    start_date = (today - datetime.timedelta(days=days)).isoformat()
    params = {
        "forms": STREAM_TO_EFTS_FORM[stream],
        "dateRange": "custom",
        "startdt": start_date,
        "enddt": end_date,
        "from": "0",
    }
    if clean_text(query):
        params["q"] = clean_text(query)

    raw_json = sec_fetch(f"{EFTS_ENDPOINT}?{urllib.parse.urlencode(params)}", accept="application/json", timeout=timeout)
    data = json.loads(raw_json)
    hits = data.get("hits", {}).get("hits", []) if isinstance(data, dict) else []

    deduped: list[dict[str, object]] = []
    seen_adsh: set[str] = set()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        src = hit.get("_source") if isinstance(hit.get("_source"), dict) else {}
        raw_id = str(hit.get("_id") or "")
        parts = raw_id.split(":", 1)
        adsh = clean_text(src.get("adsh") or parts[0])
        filename = clean_text(parts[1]) if len(parts) > 1 else "primary_doc.xml"
        form_type = clean_text(src.get("form") or STREAM_TO_EFTS_FORM[stream])
        if not adsh or adsh in seen_adsh:
            continue
        if initial_only and "/A" in form_type.upper():
            continue
        if not filename.lower().endswith(".xml"):
            continue
        seen_adsh.add(adsh)
        deduped.append(
            {
                "adsh": adsh,
                "filename": filename,
                "form_type": form_type,
                "filed_date": clean_text(src.get("file_date")) or end_date,
                "ciks": src.get("ciks") if isinstance(src.get("ciks"), list) else [],
                "display_names": src.get("display_names") if isinstance(src.get("display_names"), list) else [],
            }
        )

    records: list[dict[str, object]] = []
    scan_cap = min(len(deduped), max(target_count * 2, target_count + 8))
    for item in deduped[:scan_cap]:
        if len(records) >= target_count:
            break
        fetched = fetch_archive_xml_with_fallback(
            item["ciks"],
            str(item["adsh"]),
            str(item["filename"]),
            timeout=timeout,
        )
        if fetched is None:
            continue
        meta = {
            **item,
            "filing_index_url": fetched["filing_index_url"],
            "primary_xml_url": fetched["primary_xml_url"],
        }
        if stream == "13F":
            holdings_info = (
                fetch_13f_holdings(fetched["num_cik"], str(item["adsh"]), timeout=timeout)
                if include_holdings
                else None
            )
            record = parse_form_13f_primary_xml(fetched["xml_text"], meta, holdings_info)
            pval = record["portfolio_value_usd"]
            if min_usd > 0 and (not isinstance(pval, (int, float)) or pval < min_usd):
                continue
        else:
            record = parse_schedule_13_xml(stream, fetched["xml_text"], meta)
            pct = record["ownership_percent"]
            if min_pct > 0 and (not isinstance(pct, (int, float)) or pct < min_pct):
                continue
        records.append(record)
    return records


def merge_balanced(buckets: list[list[dict[str, object]]], max_items: int) -> list[dict[str, object]]:
    non_empty = [b for b in buckets if b]
    if not non_empty:
        return []
    cursors = [0] * len(non_empty)
    selected: list[dict[str, object]] = []
    while len(selected) < max_items:
        progressed = False
        for idx, bucket in enumerate(non_empty):
            if len(selected) >= max_items:
                break
            if cursors[idx] < len(bucket):
                selected.append(bucket[cursors[idx]])
                cursors[idx] += 1
                progressed = True
        if not progressed:
            break
    selected.sort(
        key=lambda r: (
            -PRIORITY_RANK.get(str(r.get("signal_priority")), 0),
            -int(str(r.get("filed_date") or "0000-00-00").replace("-", "")),
            str(r.get("accession_number") or ""),
        )
    )
    return selected


def fetch_whales(
    streams_csv: str = "13D,13G,13F",
    query: str = "",
    days: int = 7,
    min_pct: float = 0.0,
    min_usd: int = 0,
    initial_only: bool = False,
    include_holdings: bool = True,
    limit: int = 24,
    timeout: float = 20.0,
) -> tuple[list[dict[str, object]], dict[str, str]]:
    streams = parse_streams(streams_csv)
    days_clamped = max(1, min(90, int(days)))
    limit_clamped = max(1, min(200, int(limit)))
    per_stream = max(4, int((limit_clamped * 1.2 + len(streams) - 1) // len(streams)))

    buckets: list[list[dict[str, object]]] = []
    errors: dict[str, str] = {}
    for stream in streams:
        try:
            rows = fetch_stream_filings(
                stream=stream,
                days=days_clamped,
                query=query,
                min_pct=max(0.0, float(min_pct)),
                min_usd=max(0, int(min_usd)),
                initial_only=initial_only,
                include_holdings=include_holdings,
                target_count=per_stream,
                timeout=timeout,
            )
            buckets.append(rows)
        except Exception as exc:
            errors[stream] = str(exc)

    if not buckets and errors:
        raise RuntimeError(f"all SEC streams failed: {json.dumps(errors)}")

    return merge_balanced(buckets, limit_clamped), errors


def render_markdown(records: list[dict[str, object]], days: int) -> str:
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    high_cnt = sum(1 for r in records if r.get("signal_priority") == "HIGH")
    lines = [
        "# SEC EDGAR 13D/13G Activist & 13F-HR Whale Filings Brief",
        "",
        f"- Generated: `{now_utc}` | Lookback: `{days}d` | Filings: `{len(records)}` (`HIGH` priority: `{high_cnt}`)",
        "",
    ]
    if not records:
        lines.append("_No filings matched the specified criteria._")
        lines.append("")
    else:
        lines.append("| Priority | Stream | Filed | Filer / Fund | Target / Scope | Stake / Portfolio | Signals | Filing |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in records:
            filer = clean_text(r.get("filer_name")).replace("|", "/")[:36]
            if r.get("source_stream") == "13F":
                scope = f"{r.get('holdings_count') or 0} positions"
                metric = format_usd_compact(r.get("portfolio_value_usd"))
            else:
                tks = f" ({', '.join(r['tickers'])})" if isinstance(r.get("tickers"), list) and r["tickers"] else ""
                scope = clean_text(f"{r.get('issuer_name') or '-'}{tks}").replace("|", "/")[:40]
                pct = r.get("ownership_percent")
                metric = f"{pct}%" if isinstance(pct, (int, float)) else "-"
            sigs = ", ".join(r.get("signal_tags") or [])
            lines.append(
                f"| **{r['signal_priority']}** | `{r['form_type']}` | `{r['filed_date']}` | {filer} | {scope} | `{metric}` | `{sigs}` | [SEC]({r['filing_index_url']}) |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            f"- **Hosted Cloud Actor (128 MB, zero proxy, n8n/MCP ready)**: [apify.com/zhengheee/sec-13d-13f-whale-diff]({APIFY_ACTOR_URL})",
            f"- **Custom Wall Street Activist & Superinvestor Briefings**: [pastlight.dev]({PASTLIGHT_URL})",
        ]
    )
    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fetch_whales.py",
        description="Zero-dependency SEC EDGAR Schedule 13D/13G activist & Form 13F-HR whale CLI.",
    )
    parser.add_argument("--streams", default="13D,13G,13F", help="Comma-separated streams: 13D, 13G, 13F.")
    parser.add_argument("--query", default="", help="Optional EDGAR full-text, ticker, or fund query.")
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (1-90).")
    parser.add_argument("--min-pct", type=float, default=0.0, help="Min ownership percent for 13D/13G.")
    parser.add_argument("--min-usd", type=int, default=0, help="Min portfolio USD for 13F-HR.")
    parser.add_argument("--initial-only", action="store_true", help="Exclude /A amendment filings.")
    parser.add_argument("--no-holdings", action="store_true", help="Skip 13F infotable XML top-10 parsing.")
    parser.add_argument("--limit", type=int, default=24, help="Maximum filings returned (1-200).")
    parser.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout per request in seconds.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON.")
    parser.add_argument("--out", default="", help="Write output to file instead of stdout.")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_arg_parser().parse_args(argv if argv is not None else sys.argv[1:])
    try:
        records, _ = fetch_whales(
            streams_csv=args.streams,
            query=args.query,
            days=args.days,
            min_pct=args.min_pct,
            min_usd=args.min_usd,
            initial_only=args.initial_only,
            include_holdings=not args.no_holdings,
            limit=args.limit,
            timeout=args.timeout,
        )
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output = (
        json.dumps(records, indent=2, ensure_ascii=False) + "\n"
        if args.as_json
        else render_markdown(records, args.days)
    )
    if args.out:
        pathlib.Path(args.out).write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
