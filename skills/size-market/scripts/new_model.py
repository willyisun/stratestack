#!/usr/bin/env python3
"""Create a model.json skeleton with default dimensions and empty sections.

Usage:
    python new_model.py --out work/model.json --title "全球 AI 视频生成市场" \
        --mode emerging --lang zh [--base-year 2025] [--regions all|NAM,CHN,EUR] [--run-rate-year 2026]

Regions: 'all' keeps the default 10-region scheme from assets/regions.json. A comma list keeps
those regions and moves every other country into ROW (其他地区 / Rest of world).
Mode: established | emerging | frontier. Frontier forecasts 5 years, others 3.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--mode", choices=["established", "emerging", "frontier"], required=True)
    ap.add_argument("--lang", choices=["zh", "en"], default="zh")
    ap.add_argument("--base-year", type=int, default=dt.date.today().year - 1)
    ap.add_argument("--history", type=int, default=4, help="number of history years including base year")
    ap.add_argument("--forecast", type=int, default=None)
    ap.add_argument("--regions", default="all")
    ap.add_argument("--run-rate-year", type=int, default=None)
    ap.add_argument("--depth", choices=["full", "quick"], default="full")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if out.exists() and not args.force:
        print(f"ERROR: {out} exists; use --force to overwrite")
        return 2
    reg = json.loads((ASSETS / "regions.json").read_text(encoding="utf-8"))
    name_key = "name_zh" if args.lang == "zh" else "name_en"
    regions = [{"id": r["id"], "name": r[name_key], "countries": r["countries"]} for r in reg["regions"]]
    if args.regions != "all":
        keep = [x.strip() for x in args.regions.split(",") if x.strip()]
        unknown = [k for k in keep if k not in {r["id"] for r in regions}]
        if unknown:
            print(f"ERROR: unknown region ids {unknown}; available: {[r['id'] for r in regions]}")
            return 2
        rest = [c for r in regions if r["id"] not in keep for c in r["countries"]]
        regions = [r for r in regions if r["id"] in keep]
        regions.append({"id": "ROW", "name": "其他地区" if args.lang == "zh" else "Rest of world", "countries": sorted(rest)})
    n_fc = args.forecast or (5 if args.mode == "frontier" else 3)
    hist = list(range(args.base_year - args.history + 1, args.base_year + 1))
    fc = list(range(args.base_year + 1, args.base_year + 1 + n_fc))
    model = {
        "schema_version": "3.0",
        "meta": {
            "title": args.title,
            "market_definition": "",
            "business_description": "",
            "mode": args.mode,
            "lang": args.lang,
            "depth": args.depth,
            "as_of": dt.date.today().isoformat(),
            "base_year": args.base_year,
            "history_years": hist,
            "forecast_years": fc,
            "run_rate_year": args.run_rate_year,
            "currency": "USD",
            "money_unit": "百万美元" if args.lang == "zh" else "USD mm",
            "money_scale": 1e6,
            "user_unit": "百万" if args.lang == "zh" else "mm",
            "user_scale": 1e6,
            "revenue_concept": "",
            "demand_type": "",
            "includes": [],
            "excludes": [],
            "reconcile_warn": 0.3,
            "reconcile_block": 1.0,
        },
        "dimensions": {
            "regions": regions,
            "categories": [{"id": "C1", "name": "", "definition": ""}],
            "segments": [{"id": "G1", "name": "", "kind": "people", "definition": ""}],
        },
        "sources": [],
        "assumptions": [],
        "macro": {},
        "players": [],
        "screened_out": [],
        "topdown": {"cells": []},
        "reconciliation_notes": [],
        "calibration": {"leader_checks": [], "external": []},
        "subject": None,
        "scenarios": {"cases": {}},
        "narrative": {"key_findings": [], "structure": "", "change": "", "competition": "", "ksf": [{"capability": "", "metric": "", "effect": "", "evidence": ""}],
                      "falsifiers": [{"indicator": "", "threshold": "", "direction": ""}],
                      "fragile_assumptions": [], "limitations": []},
    }
    if args.mode == "frontier":
        blank_case = {"k": None, "k_pre": None, "unlock_year": None, "ceiling_growth": None}
        model["frontier"] = {"hypothesis": {"who": "", "job": "", "replaces": "", "unlock": ""}, "lenses": [], "ceiling": None,
                             "diffusion": {"p_floor": 0, "cases": {c: dict(blank_case) for c in ("conservative", "base", "aggressive")}},
                             "sanity": []}
    elif args.mode == "emerging":
        # emerging: ceiling lenses only, as an independent check on L1 (no diffusion block)
        model["frontier"] = {"hypothesis": {"who": "", "job": "", "replaces": "", "unlock": ""}, "lenses": [], "ceiling": None, "sanity": []}
    if args.mode != "frontier":
        model["scenarios"]["cases"] = {c: {"rationale": "", "drivers": []} for c in ("conservative", "base", "aggressive")}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out}: mode={args.mode} history={hist} forecast={fc} regions={[r['id'] for r in regions]}")
    print("next: fill meta, dimensions.categories/segments; run fetch_macro.py --model", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
