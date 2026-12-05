#!/usr/bin/env python3
"""Pull annual revenue of US-listed companies from SEC EDGAR XBRL company facts.

Usage:
  python3 fetch_sec.py --model model.json --ticker ADBE,WIX --years 2022-2025 --ua "Your Name your@email.com" [--dry-run]

What it does:
  * resolves tickers to CIK (https://www.sec.gov/files/company_tickers.json)
  * reads https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
  * picks one annual revenue value per year: SEC calendar frame CY<year> first
    (SEC assigns a fiscal year to the calendar year it mostly covers, e.g. Feb 2025-Jan 2026 -> CY2025),
    otherwise the 10-K / 20-F fiscal year that ends in that year; non-December fiscal years are
    flagged in the row notes
  * appends one source row per company-year to model.sources (id S_SEC_<TICKER>_<YEAR>),
    value converted to meta.money_scale, with the filing link and the XBRL concept used

It never maps revenue to players by itself: company-level revenue is usually
wider than the market. Use the rows in player revenue expressions, times an
explicit segment-share assumption when needed.

SEC asks every client to declare who it is: pass --ua or set SEC_USER_AGENT
to "Name email". Network access: www.sec.gov and data.sec.gov only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

TICKERS = "https://www.sec.gov/files/company_tickers.json"
FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
CONCEPTS = [
    ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("us-gaap", "Revenues"),
    ("us-gaap", "SalesRevenueNet"),
    ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
    ("ifrs-full", "Revenue"),
    ("ifrs-full", "RevenueFromContractsWithCustomers"),
]


def get(url, ua):
    last = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            last = exc
            time.sleep(1.2 * (i + 1))
    raise RuntimeError(f"request failed: {url}: {last}")


def _days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def annual_values(facts):
    """Return {year: (value, entry, taxonomy, concept, currency)}.

    Concepts are tried in priority order; a year is filled from the first concept
    that has an annual (330-400 day) 10-K/20-F/40-F value for it. Within a concept,
    the calendar frame CY<year> wins, then the latest filing."""
    tax = facts.get("facts", {})
    out = {}
    for t, c in CONCEPTS:
        units = tax.get(t, {}).get(c, {}).get("units", {})
        best = {}
        for cur, rows in units.items():
            if not cur.isalpha() or len(cur) != 3:
                continue
            for e in rows:
                if e.get("form") not in ("10-K", "10-K/A", "20-F", "20-F/A", "40-F"):
                    continue
                if not e.get("start") or not e.get("end") or not (330 <= _days(e["start"], e["end"]) <= 400):
                    continue
                frame = e.get("frame") or ""
                y = int(frame[2:6]) if frame.startswith("CY") and len(frame) == 6 else int(e["end"][:4])
                key = (0 if frame.startswith("CY") else 1, "".join(chr(255 - ord(ch)) for ch in e.get("filed", "")))
                if y not in best or key < best[y][5]:
                    best[y] = (float(e["val"]), e, t, c, cur, key)
        for y, row in best.items():
            out.setdefault(y, row)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--ticker", required=True, help="comma-separated tickers")
    ap.add_argument("--years", required=True, help="e.g. 2022-2025")
    ap.add_argument("--ua", default=os.environ.get("SEC_USER_AGENT"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not a.ua or "@" not in a.ua:
        print('SEC needs a contact in the User-Agent: pass --ua "Name email" or set SEC_USER_AGENT.')
        return 2
    y1, y2 = [int(x) for x in a.years.split("-")]
    mp = Path(a.model)
    model = json.loads(mp.read_text(encoding="utf-8"))
    scale = float(model["meta"].get("money_scale", 1e6))
    unit = model["meta"].get("money_unit", "")
    want_cur = model["meta"].get("currency", "USD")
    tick = get(TICKERS, a.ua)
    cik_of = {v["ticker"].upper(): (int(v["cik_str"]), v["title"]) for v in tick.values()}
    today = dt.date.today().isoformat()
    existing = {s["id"] for s in model.get("sources", [])}
    added = []
    for t in [x.strip().upper() for x in a.ticker.split(",") if x.strip()]:
        if t not in cik_of:
            print(f"{t}: not in SEC ticker list (not an SEC filer?)")
            continue
        cik, name = cik_of[t]
        facts = get(FACTS.format(cik=cik), a.ua)
        vals = annual_values(facts)
        for y in range(y1, y2 + 1):
            if y not in vals:
                print(f"{t} {y}: no annual revenue fact found")
                continue
            val, e, tx, concept, cur, _ = vals[y]
            if cur != want_cur:
                print(f"{t} {y}: reported in {cur}, model currency is {want_cur}; add an FX assumption before using it")
            sid = f"S_SEC_{t}_{y}"
            accn = e.get("accn", "")
            # filing index page lists the 10-K documents; the XBRL concept is in the title
            url = (f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{accn}-index.htm" if accn
                   else f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}")
            end = dt.date.fromisoformat(e["end"])
            in_year = sum(1 for k in range(12) if (dt.date.fromisoformat(e["start"]) + dt.timedelta(days=30.44 * k + 15)).year == y)
            fy_note = ""
            if (end.month, end.day) != (12, 31):
                fy_note = (f" Fiscal year {e['start']} to {e['end']} is not the calendar year; {in_year} of 12 months fall in {y}"
                           f" (SEC frame {e.get('frame') or 'none'}). Say so when comparing with calendar-year data.")
            row = {"id": sid, "metric": f"{name} total revenue, fiscal year ending {e['end']} (assigned to {y})", "value": round(val / scale, 6), "unit": unit or cur,
                   "period": f"{e['start']} to {e['end']}" + (f" ({e['frame']})" if e.get("frame") else ""), "geography": "Global",
                   "source_type": "filing", "publisher": name, "title": f"Form {e.get('form')} filed {e.get('filed')}, XBRL {tx}:{concept}",
                   "url": url, "retrieved_at": today, "confidence": "High", "fact_type": "reported",
                   "notes": "Company-level revenue (latest filed value, may include restatement); apply a segment or market-share assumption before using it as market revenue." + fy_note}
            print(f"{sid}: {row['value']:,} {row['unit']}  {row['period']}  {concept}")
            if sid not in existing:
                added.append(row)
    if a.dry_run:
        print(f"dry run: {len(added)} rows not written")
        return 0
    model.setdefault("sources", []).extend(added)
    mp.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"added {len(added)} source rows to {mp.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
