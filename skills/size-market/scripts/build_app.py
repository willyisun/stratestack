#!/usr/bin/env python3
"""Build the offline interactive app (one self-contained HTML file) from model.json.

The app embeds the model, the engine values and a JavaScript port of the
engine (assets/sm-engine.js). It recalculates in the browser when assumptions
change, so the numbers always follow the same formulas as the workbook.
No server, no CDN, no network access.

Usage:
  python3 build_app.py model.json [--out market-app.html]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sm_model as M  # noqa: E402
from sm_labels import T  # noqa: E402

ASSETS = HERE.parent / "assets"


def _clean(v):
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return float(f"{v:.12g}")
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def payload(eng: M.Engine) -> dict:
    m = eng.m
    meta = m["meta"]
    lang = meta.get("lang", "zh")
    li = 0 if lang == "zh" else 1
    inputs, calc, blank, expect, status = {}, {}, [], {}, {}
    for nid, n in eng.nodes.items():
        if n.kind == "blank":
            blank.append(nid)
        elif n.kind == "input":
            inputs[nid] = eng.values.get(nid)
        else:
            calc[nid] = n.text
            expect[nid] = eng.values.get(nid)
        if n.status and (nid.startswith("pl.") or (nid.startswith("mac.") and n.status not in ("observed",))):
            status[nid] = n.status
    regions_json = json.loads((ASSETS / "regions.json").read_text(encoding="utf-8"))
    cmeta = regions_json.get("countries", {})
    countries = {}
    for iso, rid in eng.macro_countries:
        c = cmeta.get(iso, {})
        countries[iso] = {"zh": c.get("name_zh", iso), "en": c.get("name_en", iso), "region": rid}
    players = []
    for p in eng.players:
        players.append({k: p.get(k) for k in ("id", "name", "group", "type", "hq", "entry_year", "inclusion_reason", "founded", "funding", "valuation", "mix_basis")}
                       | {"named": p["id"] in eng.named_ids})
    labels = {k: v[li] for k, v in T.items() if k.split(".")[0] in ("mode", "case", "status", "kind", "ptype")}
    sc = (m.get("scenarios") or {}).get("cases") or {}
    data = {
        "v": 3,
        "lang": lang,
        "meta": meta,
        "mode": eng.mode,
        "dims": {"region": m["dimensions"]["regions"], "category": m["dimensions"]["categories"], "segment": m["dimensions"]["segments"]},
        "years": {"hist": eng.hist, "fc": eng.fc, "y0": eng.y0, "first": eng.y_first, "rr": eng.run_rate_year},
        "has_users": eng.has_users,
        "inputs": inputs, "calc": calc, "blank": blank, "expect": expect, "status": status,
        "players": players, "screened_out": m.get("screened_out", []),
        "sources": m.get("sources", []), "assumptions": m.get("assumptions", []),
        "macro_ind": eng.macro.get("indicators", []) if getattr(eng, "macro", None) else [],
        "countries": countries,
        "td_cells": [[c["r"], c["s"], c.get("kind", "units")] for c in eng.td_cells],
        "sc_cells": [list(x) for x in eng.sc_cells],
        "scenarios": {k: {"rationale": v.get("rationale"), "drivers": v.get("drivers", [])} for k, v in sc.items()},
        "frontier": m.get("frontier"),
        "narrative": m.get("narrative", {}),
        "calibration": m.get("calibration", {}),
        "subject": m.get("subject"),
        "rec_notes": m.get("reconciliation_notes", []),
        "checks": eng.check_rows, "tornado": eng.tornado, "bounds": eng.bounds, "key_outputs": eng.key_outputs(),
        "labels": labels,
    }
    return _clean(data)


def render(eng: M.Engine) -> str:
    tpl = (ASSETS / "app-template.html").read_text(encoding="utf-8")
    js_engine = (ASSETS / "sm-engine.js").read_text(encoding="utf-8")
    js_app = (ASSETS / "sm-app.js").read_text(encoding="utf-8")
    data = json.dumps(payload(eng), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    data = data.replace("</", "<\\/")
    title = str(eng.m["meta"].get("title", "Market sizing"))
    title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    out = tpl.replace("__SM_TITLE__", title).replace("__SM_LANG__", "zh-CN" if eng.m["meta"].get("lang", "zh") == "zh" else "en")
    for key, body in (("__SM_DATA__", data), ("__SM_ENGINE__", js_engine), ("__SM_APP__", js_app)):
        if key not in out:
            raise RuntimeError(f"template is missing {key}")
        out = out.replace(key, body, 1)
    if re.search(r"https?://(?!www\.w3\.org/2000/svg)", js_engine + js_app):
        raise RuntimeError("app code must not reference remote URLs")
    return out


def build(model_path, out=None, eng=None):
    model = M.load_model(model_path)
    eng = eng or M.run(model)
    out = Path(out) if out else Path(model_path).with_name(_slug(model["meta"].get("title", "market")) + "-app.html")
    out.write_text(render(eng), encoding="utf-8")
    return out


def _slug(s):
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(s)).strip("-")
    return s[:60] or "market"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = build(a.model, a.out)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
