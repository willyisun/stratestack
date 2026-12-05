#!/usr/bin/env python3
"""Fetch country-level macro indicators from the World Bank (and IMF for gaps).

Usage:
    python fetch_macro.py --model model.json [--indicators POP,NET_PCT,...] [--extra CODE:WB_CODE:unit_kind:agg]

Writes macro.json next to model.json, sets model.macro.file, and adds one source row per
indicator (fact_type "dataset") to model.sources. Every data point keeps the actual
observation year and a status: observed, carried_forward (latest earlier year used) or
carried_back (nearest later year used). Nothing is interpolated or adjusted.

Network access: api.worldbank.org and www.imf.org only. No API key needed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

WB = "https://api.worldbank.org/v2/country/all/indicator/{code}?date={start}:{end}&format=json&per_page=20000"
IMF = "https://www.imf.org/external/datamapper/api/v1/{code}"

# code: (wb_code, name_zh, name_en, unit_kind, agg, region_formula, imf_code, imf_scale)
DEFAULTS = {
    "POP": ("SP.POP.TOTL", "人口", "Population", "persons", "sum", None, "LP", 1e6),
    "POP15_64": ("SP.POP.1564.TO", "15–64 岁人口", "Population ages 15-64", "persons", "sum", None, None, None),
    "POP65": ("SP.POP.65UP.TO", "65 岁及以上人口", "Population ages 65+", "persons", "sum", None, None, None),
    "NET_PCT": ("IT.NET.USER.ZS", "个人联网比例（%）", "Individuals using the Internet (%)", "percent", "none", "DIV0(NET_USERS,POP)*100", None, None),
    "GDP": ("NY.GDP.MKTP.CD", "GDP（现价美元）", "GDP (current US$)", "money_usd", "sum", None, "NGDPD", 1e9),
    "GDP_PC": ("NY.GDP.PCAP.CD", "人均 GDP（现价美元）", "GDP per capita (current US$)", "usd_per_person", "none", "DIV0(GDP,POP)", "NGDPDPC", 1),
    "HFCE": ("NE.CON.PRVT.CD", "居民最终消费支出（现价美元）", "Households final consumption (current US$)", "money_usd", "sum", None, None, None),
    "LABOR": ("SL.TLF.TOTL.IN", "劳动力人口", "Labor force", "persons", "sum", None, None, None),
    "MOBILE_SUBS": ("IT.CEL.SETS", "移动电话订阅数", "Mobile cellular subscriptions", "count", "sum", None, None, None),
}
DERIVED = {
    "NET_USERS": ("POP*NET_PCT/100", "联网人口", "Internet users", "persons", "sum", None),
}
DEFAULT_SET = ["POP", "POP15_64", "POP65", "NET_PCT", "NET_USERS", "GDP", "GDP_PC", "HFCE", "LABOR"]


def get_json(url, tries=3, ua=None):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua} if ua else {})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # network errors are reported, not hidden
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"request failed: {url}: {last}")


def pick(series: dict, year: int, window: int = 6):
    if year in series:
        return series[year], year, "observed"
    earlier = [y for y in series if y < year and year - y <= window]
    if earlier:
        y = max(earlier)
        return series[y], y, "carried_forward"
    later = [y for y in series if y > year and y - year <= window]
    if later:
        y = min(later)
        return series[y], y, "carried_back"
    return None, None, "missing"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--indicators", default=",".join(DEFAULT_SET))
    ap.add_argument("--extra", action="append", default=[], help="CODE:WB_CODE:unit_kind:agg  (unit_kind persons|money_usd|count|percent)")
    ap.add_argument("--no-imf", action="store_true", help="do not fill gaps (e.g. TWN) from the IMF")
    args = ap.parse_args(argv)

    mpath = Path(args.model)
    model = json.loads(mpath.read_text(encoding="utf-8"))
    hist = [int(y) for y in model["meta"]["history_years"]]
    lang = model["meta"].get("lang", "zh")
    countries = sorted({c for r in model["dimensions"]["regions"] for c in r.get("countries", [])})
    if not countries:
        print("ERROR: dimensions.regions[].countries is empty; run new_model.py or list ISO3 codes per region")
        return 2
    wanted = [c.strip() for c in args.indicators.split(",") if c.strip()]
    for ex in args.extra:
        code, wb, unit_kind, agg = ex.split(":")
        DEFAULTS[code] = (wb, code, code, unit_kind, agg, None, None, None)
        wanted.append(code)
    today = dt.date.today().isoformat()
    start, end = min(hist) - 6, max(hist)

    indicators, data, sources = [], [], []
    for code in wanted:
        if code in DERIVED:
            continue
        if code not in DEFAULTS:
            print(f"WARNING: unknown indicator {code}; use --extra")
            continue
        wb, zh, en, unit_kind, agg, rformula, imf_code, imf_scale = DEFAULTS[code]
        url = WB.format(code=wb, start=start, end=end)
        payload = get_json(url)
        rows = payload[1] if isinstance(payload, list) and len(payload) > 1 and payload[1] else []
        series: dict[str, dict[int, float]] = {}
        for r in rows:
            iso = r.get("countryiso3code")
            if iso in countries and r.get("value") is not None:
                series.setdefault(iso, {})[int(r["date"])] = float(r["value"])
        sid = f"S_WB_{code}"
        sources.append({
            "id": sid, "metric": f"{zh} / {en}", "value": None, "unit": unit_kind, "period": f"{start}–{end}",
            "geography": "World Bank economies", "source_type": "official-statistics", "publisher": "World Bank WDI",
            "title": f"World Development Indicators: {wb}", "url": url.replace("per_page=20000", "per_page=20000"),
            "retrieved_at": today, "confidence": "High", "fact_type": "dataset",
            "notes": "Country values in macro.json; latest earlier year used when the target year is not yet published (status carried_forward).",
        })
        imf_used = False
        imf_all = None
        for iso in countries:
            s = series.get(iso, {})
            if not s and imf_code and not args.no_imf:
                try:
                    if imf_all is None:
                        imf_all = (get_json(IMF.format(code=imf_code), tries=2).get("values") or {}).get(imf_code, {})
                    vals = imf_all.get(iso, {})
                    s = {int(k): float(v) * imf_scale for k, v in vals.items() if v is not None and int(k) <= end}
                    if s:
                        imf_used = True
                        for y in hist:
                            v, ay, st = pick(s, y)
                            if v is not None:
                                data.append({"iso3": iso, "code": code, "year": y, "value": v, "actual_year": ay,
                                             "status": st, "source_id": f"S_IMF_{imf_code}"})
                        continue
                except RuntimeError as exc:
                    print(f"WARNING: IMF fallback failed for {iso} {code}: {exc}")
            for y in hist:
                v, ay, st = pick(s, y)
                data.append({"iso3": iso, "code": code, "year": y, "value": v, "actual_year": ay, "status": st, "source_id": sid})
        if imf_used:
            sources.append({
                "id": f"S_IMF_{imf_code}", "metric": f"{zh}（IMF 补缺）", "value": None, "unit": unit_kind,
                "period": f"{start}–{end}", "geography": "Economies missing in WDI", "source_type": "official-statistics",
                "publisher": "IMF World Economic Outlook (DataMapper)", "title": f"IMF DataMapper {imf_code}",
                "url": f"https://www.imf.org/external/datamapper/{imf_code}", "retrieved_at": today, "confidence": "High",
                "fact_type": "dataset", "notes": "Used only for economies absent from World Bank WDI (e.g. TWN). Includes IMF estimates for recent years.",
            })
        indicators.append({"code": code, "name": zh if lang == "zh" else en, "unit_kind": unit_kind, "kind": "wb",
                           "wb_code": wb, "agg": agg, "region_formula": rformula, "source_id": sid})
        n_missing = sum(1 for d in data if d["code"] == code and d["value"] is None)
        print(f"{code:12s} {wb:18s} countries={len(series):3d} missing_points={n_missing}")
    for code in wanted:
        if code in DERIVED:
            f, zh, en, unit_kind, agg, rformula = DERIVED[code]
            indicators.append({"code": code, "name": zh if lang == "zh" else en, "unit_kind": unit_kind, "kind": "derived",
                               "formula": f, "agg": agg, "region_formula": rformula})
    # derived indicators must come after their inputs
    macro = {"indicators": indicators, "data": data, "generated_at": today}
    out = mpath.with_name("macro.json")
    out.write_text(json.dumps(macro, ensure_ascii=False), encoding="utf-8")
    model["macro"] = {"file": out.name}
    keep = [s for s in model.get("sources", []) if not (s.get("id", "").startswith("S_WB_") or s.get("id", "").startswith("S_IMF_"))]
    model["sources"] = keep + sources
    mpath.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    missing = sorted({(d["iso3"], d["code"]) for d in data if d["value"] is None})
    print(f"wrote {out} ({len(data)} points); model.macro.file set; {len(sources)} source rows added")
    if missing:
        print(f"note: {len(missing)} country-indicator pairs have no data within 6 years (treated as blank): "
              + ", ".join(f"{a}:{b}" for a, b in missing[:15]) + (" ..." if len(missing) > 15 else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
