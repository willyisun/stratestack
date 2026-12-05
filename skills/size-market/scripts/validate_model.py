#!/usr/bin/env python3
"""Validate model.json before building outputs.

Usage:
    python validate_model.py model.json [--strict]

Prints ERROR / WARNING lines with the JSON location and a fix hint, then PASS or FAIL.
--strict turns delivery warnings (empty narrative, thin evidence) into errors; use it
before final delivery. Exit code 0 = pass, 1 = errors, 2 = cannot read.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import sm_expr as X
import sm_model as M

ID_DIM = re.compile(r"^[A-Z][A-Z0-9_]*$")
ID_S = re.compile(r"^S[A-Za-z0-9_]+$")
ID_A = re.compile(r"^A[A-Za-z0-9_]+$")
ID_P = re.compile(r"^P[A-Za-z0-9_]+$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MODES = {"established", "emerging", "frontier"}
PLAYER_TYPES = {"listed", "listed_segment", "private", "bigtech_unit", "open_source", "long_tail"}
FACT_TYPES = {"reported", "user_input", "dataset"}
KINDS = {"analog", "derived", "judgment"}
PRIMARY = {"filing", "prospectus", "official-statistics", "regulator", "company-ir", "government"}
# regulators and exchanges that host filings; a filing row elsewhere is usually a company PDF (fine) or an aggregator (not a filing)
FILING_HOSTS = ("sec.gov", "hkexnews.hk", "hkex.com.hk", "cninfo.com.cn", "sse.com.cn", "szse.cn", "bse.cn", "edinet-fsa.go.jp",
                "disclosure.edinet", "jpx.co.jp", "companieshouse.gov.uk", "find-and-update.company-information.service.gov.uk",
                "sedarplus.ca", "sedar.com", "asx.com.au", "dart.fss.or.kr", "kind.krx.co.kr", "nseindia.com", "bseindia.com",
                "sgx.com", "twse.com.tw", "mops.twse.com.tw", "euronext.com", "londonstockexchange.com", "bundesanzeiger.de",
                "unternehmensregister.de", "infogreffe.fr", "annualreports.com", "q4cdn.com", "gcs-web.com", "investis.com")
AGGREGATOR_HINTS = ("sacra", "getlatka", "latka", "growjo", "craft.co", "zoominfo", "crunchbase", "pitchbook", "statista", "similarweb",
                    "medium.com", "substack", "linkedin.com", "reddit.com", "wikipedia.org", "botmemo", "leadwave", "aipopdb")
THRESHOLDS = {  # (sources, primary, filings)
    "established": (20, 5, 3),
    "emerging": (15, 3, 1),
    "frontier": (12, 2, 0),
}


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []
        self.seen = set()

    def err(self, where, msg):
        self.errors.append(f"ERROR   {where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"WARNING {where}: {msg}")


def valid_url(u):
    if not isinstance(u, str):
        return False
    p = urlparse(u)
    return p.scheme in ("http", "https") and bool(p.netloc)


def check_expr(rep, where, expr, known, allow_nodes=False, allow_literals=False):
    if expr is None:
        rep.err(where, "missing expression")
        return []
    if isinstance(expr, bool):
        rep.err(where, "boolean is not a valid expression")
        return []
    try:
        ast = X.parse(expr)
    except X.ExprError as exc:
        rep.err(where, f"{exc}")
        return []
    ids = X.refs(ast)
    dead = X.dead_refs(ast)
    if dead:
        key = ("dead", str(expr))
        if key not in rep.seen:
            rep.seen.add(key)
            rep.err(where, f"{dead} multiplied by 0 cannot change the result; a reference that does nothing is not evidence. "
                           f"Cite supporting sources in the assumption's source_ids instead (same expression elsewhere not repeated)")
        ids = [i for i in ids if i not in dead]
    for i in ids:
        if i[0] in "SA" and i not in known:
            rep.err(where, f"unknown id '{i}' (add it to sources or assumptions)")
        elif i[0] not in "SA" and not allow_nodes:
            rep.err(where, f"'{i}' is not a source (S...) or assumption (A...) id")
    bad = [] if allow_literals else X.bad_literals(ast)
    if bad:
        allowed = ", ".join(f"{a:g}" for a in sorted(X.ALLOWED_LITERALS))
        rep.err(where, f"hard-coded number(s) {bad} in '{expr}'; move them to assumptions with a rationale "
                       f"(allowed literals: {allowed}; splits in players[].mix may use any number)")
    return ids


def walk_year_spec(spec):
    """Yield (key, expr) from expr | {year|default: expr|{expr}}."""
    if isinstance(spec, dict) and "expr" not in spec:
        for k, v in spec.items():
            yield k, (v.get("expr") if isinstance(v, dict) else v)
    elif isinstance(spec, dict):
        yield None, spec.get("expr")
    else:
        yield None, spec


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print(__doc__)
        return 2
    strict = "--strict" in argv
    path = Path([a for a in argv if not a.startswith("--")][0])
    try:
        model = M.load_model(path)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR cannot read {path}: {exc}")
        return 2
    rep = Report()
    meta = model.get("meta") or {}
    mode = meta.get("mode")

    # ---- meta
    for f in ("title", "market_definition", "mode", "base_year", "history_years", "forecast_years", "money_unit",
              "user_unit", "revenue_concept", "as_of", "lang"):
        if meta.get(f) in (None, "", []):
            rep.err(f"meta.{f}", "required")
    if mode and mode not in MODES:
        rep.err("meta.mode", f"must be one of {sorted(MODES)}")
    hist = meta.get("history_years") or []
    fc = meta.get("forecast_years") or []
    if hist and meta.get("base_year") != hist[-1]:
        rep.err("meta.base_year", "must equal the last history year")
    if len(hist) < 2:
        rep.err("meta.history_years", "need at least 2 years (default 4: base year and 3 years before)")
    elif hist != list(range(hist[0], hist[0] + len(hist))):
        rep.err("meta.history_years", "years must be consecutive")
    if len(hist) < 4:
        rep.warn("meta.history_years", "fewer than 4 years: 3-year history growth cannot be shown")
    if fc and hist and fc != list(range(hist[-1] + 1, hist[-1] + 1 + len(fc))):
        rep.err("meta.forecast_years", "must start the year after base_year and be consecutive")
    if meta.get("as_of") and not DATE.match(str(meta["as_of"])):
        rep.err("meta.as_of", "use YYYY-MM-DD")
    if meta.get("demand_type") not in ("incremental", "replacement", "hybrid"):
        rep.warn("meta.demand_type", "set incremental | replacement | hybrid (增量 / 替代 / 混合)")

    # ---- dimensions
    dims = model.get("dimensions") or {}
    seen_c = {}
    for key in ("regions", "categories", "segments"):
        items = dims.get(key) or []
        if not items:
            rep.err(f"dimensions.{key}", "at least one member required")
        ids = set()
        for i, it in enumerate(items):
            w = f"dimensions.{key}[{i}]"
            if not ID_DIM.match(str(it.get("id", ""))):
                rep.err(w + ".id", "use upper-case letters, digits, underscore (e.g. NAM, APP, CON)")
            if it.get("id") in ids:
                rep.err(w + ".id", "duplicate")
            ids.add(it.get("id"))
            if not it.get("name"):
                rep.err(w + ".name", "required")
            if key != "regions" and not it.get("definition"):
                rep.warn(w + ".definition", "define the member so categories stay mutually exclusive")
            if key == "regions":
                for c in it.get("countries", []):
                    if c in seen_c:
                        rep.err(w, f"country {c} also in region {seen_c[c]}")
                    seen_c[c] = it.get("id")
    if not seen_c:
        rep.warn("dimensions.regions", "no countries listed; macro data and top-down bases cannot be built")

    # ---- sources
    known = set()
    src_ids = set()
    n_primary = n_filings = 0
    for i, s in enumerate(model.get("sources", [])):
        w = f"sources[{i}] ({s.get('id')})"
        sid = s.get("id", "")
        if not ID_S.match(str(sid)):
            rep.err(w + ".id", "must start with S and use letters, digits, underscore")
        if sid in src_ids:
            rep.err(w + ".id", "duplicate")
        src_ids.add(sid)
        known.add(sid)
        for f in ("metric", "unit", "period", "geography", "publisher", "title", "url", "retrieved_at", "confidence", "fact_type", "source_type"):
            if s.get(f) in (None, ""):
                rep.err(w + f".{f}", "required")
        ft = s.get("fact_type")
        if ft not in FACT_TYPES:
            rep.err(w + ".fact_type", f"one of {sorted(FACT_TYPES)} (reported = a number printed in a document, whoever published it; "
                                      "user_input = given by the user; dataset = written by fetch_macro.py); use source_type for filing/research/media; "
                                      "assumptions and calculations do not belong in sources")
        if ft != "dataset":
            v = s.get("value")
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                rep.err(w + ".value", "one numeric value per row; split multi-metric documents into several rows")
        if s.get("url") and not valid_url(s["url"]) and not (ft == "user_input" and str(s["url"]).lower() in ("user-provided", "n/a")):
            rep.err(w + ".url", "full http(s) URL of the opened document (or 'user-provided' for user inputs)")
        if s.get("retrieved_at") and not DATE.match(str(s["retrieved_at"])):
            rep.err(w + ".retrieved_at", "use YYYY-MM-DD")
        if s.get("confidence") not in ("High", "Medium", "Low"):
            rep.err(w + ".confidence", "High | Medium | Low")
        st = str(s.get("source_type", "")).lower()
        host = (urlparse(str(s.get("url", ""))).hostname or "").lower()
        if st in PRIMARY and any(h in host for h in AGGREGATOR_HINTS):
            rep.warn(w + ".source_type", f"'{st}' but the link is {host}, a secondary site; label it research or media "
                     "(a number relayed by a third party is not a primary source) or link the original document. Not counted as primary")
            st = "research"
        elif st in ("filing", "prospectus") and host and not any(host == h or host.endswith("." + h) or h in host for h in FILING_HOSTS):
            rep.warn(w + ".source_type", f"'{st}' linked to {host}: fine if this is the company's own copy of the filing; "
                     "if it is a site retelling the filing, label it research or media")
        if st in PRIMARY:
            n_primary += 1
        if st in ("filing", "prospectus"):
            n_filings += 1
        if "example.com" in str(s.get("url", "")):
            rep.warn(w + ".url", "placeholder URL")

    # ---- assumptions
    a_ids = set()
    creative = 0
    for i, a in enumerate(model.get("assumptions", [])):
        w = f"assumptions[{i}] ({a.get('id')})"
        aid = a.get("id", "")
        if not ID_A.match(str(aid)):
            rep.err(w + ".id", "must start with A and use letters, digits, underscore")
        if aid in a_ids or aid in src_ids:
            rep.err(w + ".id", "duplicate id")
        a_ids.add(aid)
        known.add(aid)
        v = a.get("value")
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            rep.err(w + ".value", "numeric point value required")
        lo, hi = a.get("low"), a.get("high")
        if (lo is None or hi is None) and a.get("group") != "scenario":
            rep.warn(w, "no low/high range: excluded from sensitivity and bounds (set group 'scenario' for scenario drivers)")
        elif lo is not None and hi is not None and isinstance(v, (int, float)) and not (min(lo, hi) <= v <= max(lo, hi)):
            rep.err(w, f"value {v} must lie between low {lo} and high {hi}")
        if a.get("kind") not in KINDS:
            rep.err(w + ".kind", "analog (类比) | derived (推算) | judgment (判断)")
        if not a.get("rationale"):
            rep.err(w + ".rationale", "explain the basis for this number")
        for sid in a.get("source_ids", []) or []:
            if sid not in src_ids:
                rep.err(w + ".source_ids", f"unknown source {sid}")
        if a.get("creative"):
            creative += 1
            for f in ("must_be_true", "signpost"):
                if not a.get(f):
                    rep.err(w + f".{f}", "creative assumptions need must_be_true and signpost")

    # ---- players
    used = set()
    td_used = set()
    dim_ids = {k: {m["id"] for m in dims.get(k, [])} for k in ("regions", "categories", "segments")}
    p_ids = set()
    for i, p in enumerate(model.get("players", [])):
        w = f"players[{i}] ({p.get('id')} {p.get('name')})"
        if not ID_P.match(str(p.get("id", ""))):
            rep.err(w + ".id", "must start with P (e.g. P01)")
        if p.get("id") in p_ids:
            rep.err(w + ".id", "duplicate")
        p_ids.add(p.get("id"))
        if p.get("type") not in PLAYER_TYPES:
            rep.err(w + ".type", f"one of {sorted(PLAYER_TYPES)}")
        if not p.get("inclusion_reason"):
            rep.err(w + ".inclusion_reason", "state why the player is inside the market boundary")
        if p.get("status", "included") != "included":
            continue
        entry = p.get("entry_year", hist[0] if hist else None)
        for field in ("revenue", "users", "paying_users"):
            spec = p.get(field) or {}
            if not isinstance(spec, dict):
                rep.err(w + f".{field}", "object of year -> expr")
                continue
            for k, e in walk_year_spec(spec):
                used.update(check_expr(rep, w + f".{field}.{k}", e, known))
        if hist and entry is not None:
            for y in hist:
                if y >= entry and str(y) not in (p.get("revenue") or {}) and "default" not in (p.get("revenue") or {}):
                    rep.err(w + f".revenue.{y}", f"missing (entry_year {entry}); estimate with an assumption and mark status")
        for dim, key in (("region", "regions"), ("category", "categories"), ("segment", "segments")):
            for mkey in ("mix", "user_mix"):
                spec = (p.get(mkey) or {}).get(dim)
                if spec is None:
                    if mkey == "mix" and len(dim_ids[key]) > 1:
                        rep.err(w + f".mix.{dim}", "required: share of revenue by member, summing to 1")
                    continue
                blocks = [spec] if not ("default" in spec or any(str(k).isdigit() for k in spec)) else list(spec.values())
                for b in blocks:
                    for mem, e in b.items():
                        if mem not in dim_ids[key]:
                            rep.err(w + f".{mkey}.{dim}", f"unknown member '{mem}'")
                        e2 = str(e).replace("{y}", str(meta.get("base_year", 0))) if isinstance(e, str) else e
                        ids = check_expr(rep, w + f".{mkey}.{dim}.{mem}", e2, known, allow_nodes=True, allow_literals=True)
                        for i in ids:
                            if i[0] not in "SA" and not re.fullmatch(r"pl\.[A-Za-z0-9_]+\.(rev|users|pay)\.\d{4}", i):
                                rep.err(w + f".{mkey}.{dim}.{mem}", f"'{i}': a split may cite sources, assumptions or player nodes pl.<ID>.rev|users|pay.{{y}} only")
                            elif i.startswith("pl.") and i.split(".")[1] not in {x.get("id") for x in model.get("players", [])}:
                                rep.err(w + f".{mkey}.{dim}.{mem}", f"'{i}': unknown player")
                        used.update(ids)
                basis_key = "mix_basis" if mkey == "mix" else "user_mix_basis"
                if len(dim_ids[key]) > 1 and not (p.get(basis_key) or {}).get(dim):
                    rep.err(w + f".{basis_key}.{dim}", "state the basis of this split (e.g. 'S012 10-K geographic note' or 'judgment: traffic mix')")
    # identical regional splits across named players mean the regional structure only restates one assumption
    sig = {}
    for p in model.get("players", []):
        if p.get("type") == "long_tail" or len(dim_ids["regions"]) < 2:
            continue
        spec = (p.get("mix") or {}).get("region")
        if spec is not None:
            sig.setdefault(json.dumps(spec, sort_keys=True, ensure_ascii=False), []).append(p.get("id"))
    for k, ids in sig.items():
        if len(ids) >= 3:
            rep.warn("players.mix.region", f"{len(ids)} players share the same regional split ({', '.join(ids[:6])}); use each company's "
                     "geographic disclosure, traffic or download mix, or home-market share, otherwise say in the reply that the regional view is an allocation")
    if not model.get("screened_out"):
        rep.warn("screened_out", "record candidates you excluded and why (筛选漏斗留档)")

    # ---- top-down
    for i, c in enumerate((model.get("topdown") or {}).get("cells", [])):
        w = f"topdown.cells[{i}]"
        kind = c.get("kind", "units")
        regs = c.get("regions", c.get("region", "*"))
        regs = sorted(dim_ids["regions"]) if regs in ("*", ["*"]) else ([regs] if isinstance(regs, str) else regs)
        segs = c.get("segments", c.get("segment", "*"))
        segs = sorted(dim_ids["segments"]) if segs in ("*", ["*"]) else ([segs] if isinstance(segs, str) else segs)
        keys = ["need_rate"] if kind == "units" else []
        subkeys = {"units": [("active_rate", "current"), ("active_rate", "ceiling"), ("paying_rate", "current"),
                             ("paying_rate", "ceiling"), ("arppu", "current"), ("arppu", "ceiling")],
                   "pool": [("share", "current"), ("share", "ceiling")]}[kind]
        for r in regs:
            for sg in segs:
                exprs = []
                b = c.get("base")
                if isinstance(b, dict) and "macro" in b:
                    if b.get("share") is not None:
                        exprs.append(("base.share", b["share"]))
                else:
                    exprs.append(("base", b))
                    if r == regs[0] and len(regs) > 1 and "{r}" not in json.dumps(b, ensure_ascii=False):
                        rep.err(w + ".base", f"this cell covers {len(regs)} regions but base has no {{r}} placeholder, so the same "
                                             f"number would be counted once per region ({len(regs)}x). Write a per-region expression "
                                             f"(e.g. S_firms_{{r}} or S_global*A_share_{{r}}), use {{\"macro\": CODE, \"share\": ...}}, or split the cell")
                for k in keys:
                    if c.get(k) is not None:
                        exprs.append((k, c[k]))
                for k, sk in subkeys:
                    v = (c.get(k) or {}).get(sk) if isinstance(c.get(k), dict) else None
                    if v is None:
                        rep.err(w + f".{k}.{sk}", "required")
                    else:
                        exprs.append((f"{k}.{sk}", v))
                for label, spec in exprs:
                    for yk, e in walk_year_spec(spec):
                        e2 = M._sub(e, r=r, s=sg) if e is not None else None
                        ids_td = check_expr(rep, f"{w}[{r}/{sg}].{label}{'.' + yk if yk else ''}", e2, known)
                        used.update(ids_td)
                        td_used.update(ids_td)
    for i, n in enumerate(model.get("reconciliation_notes", []) or []):
        rg_, sg_ = n.get("region"), n.get("segment")
        if not n.get("note"):
            rep.err(f"reconciliation_notes[{i}].note", "write the reason for the gap")
        if rg_ != "*" and rg_ not in dim_ids["regions"] or sg_ != "*" and sg_ not in dim_ids["segments"]:
            rep.err(f"reconciliation_notes[{i}]", "needs region and segment ids of the cell it explains "
                    "(e.g. {\"region\": \"EUR\", \"segment\": \"CON\", \"note\": \"...\"}; \"*\" covers all regions or all segments)")
    if mode != "frontier" and not (model.get("topdown") or {}).get("cells"):
        rep.err("topdown.cells", "the demand-side (top-down) ladder is required outside frontier mode")

    # ---- calibration / subject / scenarios / frontier expressions
    cal = model.get("calibration") or {}
    for i, lc in enumerate(cal.get("leader_checks", [])):
        used.update(check_expr(rep, f"calibration.leader_checks[{i}].revenue", lc.get("revenue"), known))
        for k in ("point", "low", "high"):
            if (lc.get("share") or {}).get(k) is not None:
                used.update(check_expr(rep, f"calibration.leader_checks[{i}].share.{k}", lc["share"][k], known))
    for i, ex in enumerate(cal.get("external", [])):
        used.update(check_expr(rep, f"calibration.external[{i}].value", ex.get("value"), known))
        if not ex.get("definition"):
            rep.warn(f"calibration.external[{i}].definition", "state the report's definition so the comparison is fair")
    sub = model.get("subject")
    if sub:
        for k in ("revenue", "users"):
            if sub.get(k) is not None:
                used.update(check_expr(rep, f"subject.{k}", sub[k], known))
        if sub.get("player_id") and sub["player_id"] not in p_ids:
            rep.err("subject.player_id", "not a player id")
    if mode != "frontier":
        cases = (model.get("scenarios") or {}).get("cases") or {}
        for case in M.CASES:
            cs = cases.get(case)
            w = f"scenarios.cases.{case}"
            if not cs:
                rep.err(w, "required")
                continue
            if not cs.get("rationale"):
                rep.err(w + ".rationale", "explain the scenario in one or two sentences")
            if not any(not (d.get("scope") or {}) for d in cs.get("drivers", [])):
                rep.err(w + ".drivers", "add one driver with scope {} as the default")
            for k, d in enumerate(cs.get("drivers", [])):
                for drv in ("volume", "price", "uplift", "constraint"):
                    if drv in d:
                        for yk, e in walk_year_spec(d[drv]):
                            used.update(check_expr(rep, f"{w}.drivers[{k}].{drv}{'.' + yk if yk else ''}", e, known))
                if not d.get("rationale"):
                    rep.err(f"{w}.drivers[{k}].rationale", "explain the values, including why the constraint factor is what it is")
    fr = model.get("frontier")
    if mode == "frontier":
        if not fr:
            rep.err("frontier", "required in frontier mode")
        else:
            if len(fr.get("lenses", [])) < 3:
                rep.err("frontier.lenses", "at least 3 independent lenses (replacement, analog, value capture, wallet, supply)")
            if not fr.get("ceiling"):
                rep.err("frontier.ceiling", "required: expression choosing or combining lens values, with rationale")
            for case in M.CASES:
                cs = ((fr.get("diffusion") or {}).get("cases") or {}).get(case)
                if not cs or cs.get("k") is None:
                    rep.err(f"frontier.diffusion.cases.{case}.k", "required (logistic speed; see references/frontier-sizing.md)")
            if creative < 3:
                rep.err("assumptions", "frontier mode needs at least 3 assumptions marked creative: true with must_be_true and signpost")
            for k in ("who", "job", "replaces", "unlock"):
                if not (fr.get("hypothesis") or {}).get(k):
                    rep.err(f"frontier.hypothesis.{k}", "required")
    if fr:
        lens_ids = {l.get("id") for l in fr.get("lenses", [])}
        for i, lens in enumerate(fr.get("lenses", [])):
            for j, st in enumerate(lens.get("steps", [])):
                ids_l = check_expr(rep, f"frontier.lenses[{i}].steps[{j}]", st.get("expr"), known, allow_nodes=True)
                for nid in ids_l:
                    if nid[0] not in "SA" and not (nid.startswith(("mac.", "macr.", "fl.")) or re.fullmatch(r"pl\.[A-Za-z0-9_]+\.(rev|users|pay)\.\d{4}", nid)):
                        rep.err(f"frontier.lenses[{i}].steps[{j}]", f"'{nid}': lens steps may cite sources, assumptions, macro nodes "
                                f"(mac.<ISO3>.<CODE>.<year>, macr.<REGION>.<CODE>.<year>), earlier lens steps (fl.<lens>.<n>) or player nodes")
                used.update(ids_l)
        if fr.get("ceiling"):
            used.update(check_expr(rep, "frontier.ceiling.expr", fr["ceiling"].get("expr"), known, allow_nodes=True))
        for case, cs in ((fr.get("diffusion") or {}).get("cases") or {}).items():
            for k in ("ceiling", "k", "k_pre", "unlock_year", "ceiling_growth"):
                if cs.get(k) is not None:
                    e = cs[k]
                    if k == "unlock_year" and isinstance(e, int):
                        continue
                    used.update(check_expr(rep, f"frontier.diffusion.cases.{case}.{k}", e, known, allow_nodes=True))
        for i, chk in enumerate(fr.get("sanity", [])):
            used.update(check_expr(rep, f"frontier.sanity[{i}].expr", chk.get("expr"), known, allow_nodes=True))
            used.update(check_expr(rep, f"frontier.sanity[{i}].compare", chk.get("compare"), known, allow_nodes=True))
            mr = chk.get("max_ratio")
            if mr is not None and (not isinstance(mr, (int, float)) or isinstance(mr, bool)):
                rep.err(f"frontier.sanity[{i}].max_ratio", "a number (warning threshold for implied / benchmark)")

    # ---- engine build and checks
    eng = None
    if not rep.errors:
        try:
            eng = M.run(model)
        except M.ModelError as exc:
            rep.err("engine", str(exc))
    if eng:
        for e in eng.errors[:20]:
            rep.err("engine", e)
        for c in eng.check_rows:
            if c["status"] == "CHECK":
                rep.err(f"check:{c['id']}", f"{c['name']} = {c['value']} ({c['where']})")
            elif c["status"] == "WARN":
                rep.warn(f"check:{c['id']}", f"{c['name']} = {c['value']} ({c['where']})")
        # ceiling lenses that each close on an unsourced judgment do not corroborate one another
        frx = model.get("frontier") or {}
        asm = {a["id"]: a for a in model.get("assumptions", []) if "id" in a}
        loose = {}
        for lens in frx.get("lenses", []) or []:
            ids = set()
            for st in lens.get("steps", []) or []:
                try:
                    ids.update(X.refs(X.parse(st.get("expr"))))
                except Exception:
                    pass
            bare = sorted(i for i in ids if i in asm and (asm[i].get("kind") == "judgment" or not asm[i].get("source_ids")))
            if bare:
                loose[lens.get("id")] = bare
        lens_ids = [l.get("id") for l in frx.get("lenses", []) or []]
        if len(lens_ids) >= 2 and all(l in loose for l in lens_ids):
            rep.warn("frontier.lenses", "every lens leans on a judgment or an unsourced factor (" +
                     "; ".join(f"{k}: {', '.join(v[:3])}" for k, v in loose.items()) +
                     "). Agreement between lenses is then not evidence: anchor at least one lens's closing factor on an analog market "
                     "or survey (kind analog with source_ids), or say in the reply that the ceiling rests on these judgments")
        # scenario constraint is a yearly multiplier that compounds; a cap-like value is a modelling error
        for nid, val in eng.values.items():
            if nid.startswith("scd.") and ".constraint." in nid and val is not None and not (0.5 <= val <= 1.2):
                rep.err(nid, f"constraint = {val:g}: it multiplies every forecast year and compounds (0.97 = about 3% drag a year; "
                             f"three years at 0.97 = 0.913). It is not a cap or a share; put caps in volume/price or the ceiling")
                break
        # macro coverage
        for c in eng.td_cells:
            b = c["spec"].get("base")
            if isinstance(b, dict) and "macro" in b:
                code = b["macro"]
                miss = [iso for iso, reg in eng.macro_countries if reg == c["r"]
                        and eng.values.get(f"mac.{iso}.{code}.{eng.y0}") is None]
                pop = lambda iso: eng.values.get(f"mac.{iso}.POP.{eng.y0}") or 0
                tot = sum(pop(iso) for iso, reg in eng.macro_countries if reg == c["r"])
                share = sum(pop(i) for i in miss) / tot if tot else 0
                if share > 0.05:
                    rep.warn(f"macro {c['r']}.{code}", f"countries without data hold {share:.0%} of the region's population: {miss[:8]}")
        if meta.get("run_rate_year"):
            ry = meta["run_rate_year"]
            cov = sum((eng.values.get(f"pl.{p}.rev.{eng.y0}") or 0) for p in eng.pids if eng.values.get(f"pl.{p}.rev.{ry}") is not None)
            tot = eng.values.get("hl.l2_rev") or 0
            if tot and cov / tot < 0.6:
                rep.warn("meta.run_rate_year", f"run-rate data covers only {cov / tot:.0%} of base-year revenue; label it as partial")

    # ---- usage and evidence breadth
    # demand-side assumptions back-solved from the bottom-up result make the reconciliation circular
    CAL = re.compile(r"校准|倒推|反推|凑平|配平|使.{0,16}(一致|通过|吻合|匹配)|calibrat|back.?solv|to match|so that .{0,40}pass|to pass", re.I)
    for a in model.get("assumptions", []):
        txt = str(a.get("rationale", ""))
        hits = [m_ for m_ in CAL.finditer(txt)
                if not re.search(r"(不|未|没有|没|非|无需|\bnot\b|\bno\b|\bwithout\b)[^，。,;；.]{0,16}$", txt[max(0, m_.start() - 24):m_.start()], re.I)]
        if a.get("id") in td_used and hits and not a.get("calibrated"):
            rep.err(f"assumptions ({a['id']})", "this demand-side assumption reads as tuned to the bottom-up result or to pass a check. "
                    "Replace it with independent evidence (surveys, panels, company-disclosed users or customers, analog markets). "
                    "If no independent evidence exists, keep it and set \"calibrated\": true; the summary and reply must then say "
                    "that the reconciliation for those cells is not an independent check")
    # a source that is not in any formula is still evidence when an assumption, player,
    # check or narrative cites it (source_ids, rationale, notes); warn only if nothing cites it
    cited = set()
    rest = {k: v for k, v in model.items() if k != "sources"}
    blob = json.dumps(rest, ensure_ascii=False)
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", blob):
        if tok in src_ids:
            cited.add(tok)
    for sid in sorted(src_ids - used - cited):
        s = next(x for x in model["sources"] if x["id"] == sid)
        if s.get("fact_type") != "dataset":
            rep.warn(f"sources ({sid})", "not used in any formula and not cited by any assumption, player or note; cite it (source_ids) or remove it")
    for aid in a_ids - used:
        rep.warn(f"assumptions ({aid})", "not used in any expression")
    th = THRESHOLDS.get(mode, (15, 3, 1))
    if meta.get("depth") == "quick":
        th = tuple(max(1, t // 2) for t in th)
    n_src = sum(1 for s in model.get("sources", []) if s.get("fact_type") != "dataset")
    delivery = []
    if n_src < th[0]:
        delivery.append(("sources", f"{n_src} evidence rows; target {th[0]} for {mode} mode (document why if the market is narrow)"))
    if n_primary < th[1]:
        delivery.append(("sources", f"{n_primary} primary rows (filing, official statistics, company IR); target {th[1]}"))
    if n_filings < th[2]:
        delivery.append(("sources", f"{n_filings} filings/prospectuses; target {th[2]} when public comparables exist"))
    nar = model.get("narrative") or {}
    if len(nar.get("key_findings", [])) < 3:
        delivery.append(("narrative.key_findings", "write 3-5 findings tied to numbers"))
    for f in ("structure", "change", "competition"):
        if not nar.get(f):
            delivery.append((f"narrative.{f}", "required before delivery"))
    for key, fields in (("ksf", ("capability", "metric", "effect", "evidence")), ("falsifiers", ("indicator", "threshold", "direction"))):
        for i, x in enumerate(nar.get(key, []) or []):
            if not isinstance(x, dict):
                rep.err(f"narrative.{key}[{i}]", "must be an object with " + ", ".join(fields) + " (see references/model-schema.md)")
            else:
                miss = [f for f in fields if not x.get(f)]
                if miss:
                    rep.err(f"narrative.{key}[{i}]", "missing " + ", ".join(miss))
    if len(nar.get("ksf", [])) < 3:
        delivery.append(("narrative.ksf", "3-5 KSFs as capability -> metric -> effect -> evidence"))
    if len(nar.get("falsifiers", [])) < 2:
        delivery.append(("narrative.falsifiers", "at least 2 indicators with threshold and direction"))
    if mode == "emerging" and not ((model.get("frontier") or {}).get("lenses")):
        delivery.append(("frontier.lenses", "emerging mode: add at least one ceiling lens (replacement pool, analog market, value capture or wallet; "
                                            "see references/frontier-sizing.md) as a check on L1 that does not start from current revenue"))
    if len(nar.get("fragile_assumptions", [])) < 2:
        delivery.append(("narrative.fragile_assumptions", "list the 2-3 assumptions that most change the answer"))
    for where, msg in delivery:
        (rep.err if strict else rep.warn)(where, msg)

    for line in rep.errors:
        print(line)
    for line in rep.warnings:
        print(line)
    if rep.errors:
        print(f"FAIL: {len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
        return 1
    extra = f", {len(eng.nodes)} nodes" if eng else ""
    print(f"PASS: {n_src} evidence rows, {len(a_ids)} assumptions, {len(p_ids)} players{extra}, {len(rep.warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
