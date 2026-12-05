"""Compile model.json into a calculation graph and evaluate it.

The same graph drives three outputs:
  * build_workbook.py places every node in a cell and translates its expression into an Excel formula;
  * build_app.py embeds the graph so the offline app recomputes it in the browser;
  * check_outputs.py compares LibreOffice-recalculated workbook values with this engine.

Node naming is stable and documented in references/model-schema.md (section "Node IDs").
"""

from __future__ import annotations

import json
import math
import re
from collections import OrderedDict
from pathlib import Path

import sm_expr as X

CASES = ("conservative", "base", "aggressive")
DIMS = ("region", "category", "segment")
DIM_KEYS = {"region": "regions", "category": "categories", "segment": "segments"}
METRICS = ("rev", "users", "pay")
METRIC_FIELDS = {"rev": "revenue", "users": "users", "pay": "paying_users"}
TD_FIELDS_UNITS = (
    "base", "need_rate", "need_users", "active_rate", "active_users", "pay_rate", "pay_users",
    "arppu", "rev_cur", "active_ceil", "pay_ceil", "arppu_ceil", "l1_pay_users", "l1_rev",
)
TD_FIELDS_POOL = ("base", "share_cur", "rev_cur", "share_ceil", "l1_rev", "need_users", "active_users", "pay_users")
TD_SUM_FIELDS = ("need_users", "active_users", "pay_users", "rev_cur", "l1_pay_users", "l1_rev")
SKILL_DIR = Path(__file__).resolve().parent.parent


class ModelError(ValueError):
    pass


class Node:
    __slots__ = ("id", "text", "ast", "kind", "status", "note", "xl")

    def __init__(self, nid, text=None, kind="calc", status=None, note=None, xl=None):
        self.id = nid
        self.kind = kind  # input | calc | blank
        self.status = status
        self.note = note
        self.xl = xl  # optional Excel override: callable(coords_fn, cur_sheet) -> str
        if kind == "blank":
            self.text, self.ast = None, None
        else:
            self.text = str(text) if not isinstance(text, (int, float)) else X._num(float(text))
            self.ast = X.parse(text)


def load_model(path) -> dict:
    path = Path(path)
    with open(path, encoding="utf-8") as fh:
        model = json.load(fh)
    model["_dir"] = str(path.resolve().parent)
    return model


def load_macro(model) -> dict:
    mac = model.get("macro") or {}
    if mac.get("file"):
        base = Path(model.get("_dir", "."))
        fpath = base / mac["file"]
        if not fpath.exists():
            raise ModelError(f"macro file {fpath} not found; run fetch_macro.py")
        loaded = json.loads(fpath.read_text(encoding="utf-8"))
        extra = {k: v for k, v in mac.items() if k != "file"}
        loaded.setdefault("indicators", [])
        loaded["indicators"] = loaded["indicators"] + extra.get("indicators", [])
        loaded["data"] = loaded.get("data", []) + extra.get("data", [])
        return loaded
    return mac


def _code_sub(formula, codes, repl):
    if not codes:
        return formula
    pat = re.compile(r"(?<![\w.])(" + "|".join(sorted(map(re.escape, codes), key=len, reverse=True)) + r")(?![\w.])")
    return pat.sub(lambda m: repl(m.group(1)), formula)


def _years(model):
    meta = model["meta"]
    hist = [int(y) for y in meta["history_years"]]
    fc = [int(y) for y in meta.get("forecast_years", [])]
    return hist, fc


def _sub(text, **kw):
    s = str(text)
    for k, v in kw.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def resolve_year(spec, year, where):
    """spec: expr | {year: expr, 'default': expr}. Entries may be {'expr':..}."""
    if spec is None:
        return None
    if isinstance(spec, dict) and "expr" not in spec:
        key = str(year)
        if key in spec:
            return spec[key]
        if "default" in spec:
            return spec["default"]
        raise ModelError(f"{where}: no value for year {year} and no 'default'")
    return spec


def _entry(spec):
    """Return (expr, status, note) from an entry that may be a dict."""
    if isinstance(spec, dict):
        return spec.get("expr"), spec.get("status"), spec.get("note")
    return spec, None, None


PRIMARY_TYPES = {"filing", "prospectus", "official-statistics", "regulator", "company-ir", "government"}


def infer_status(expr, src_types=None, asm_kinds=None):
    """disclosed only when the single cited row is primary (filing, IR, statistics) or user-given;
    a lone research/media/panel number is a third-party estimate; sources through a formula are
    derived; anything that leans on a judgment or analog assumption (e.g. ARR x attribution share)
    is estimated."""
    if expr is None:
        return "missing"
    ast = X.parse(expr)
    ids = X.refs(ast)
    has_s = any(i.startswith("S") for i in ids)
    has_a = any(i.startswith("A") for i in ids)
    if ast[0] == "ref" and has_s:
        st, ft = (src_types or {}).get(ast[1], (None, None))
        if src_types is None or st in PRIMARY_TYPES or ft == "user_input":
            return "disclosed"
        return "third_party"
    if has_s and not has_a:
        return "derived"
    if has_s and has_a:
        kinds = {(asm_kinds or {}).get(i) for i in ids if i.startswith("A")}
        return "derived" if asm_kinds is not None and kinds <= {"derived"} else "estimated"
    if has_a:
        return "estimated"
    return "structural"


class Engine:
    def __init__(self, model: dict):
        self.m = model
        self.meta = model["meta"]
        self.hist, self.fc = _years(model)
        self.y0 = self.hist[-1]
        self.y_first = self.hist[0]
        self.mode = self.meta.get("mode", "established")
        self.dims = {d: [m["id"] for m in model["dimensions"][DIM_KEYS[d]]] for d in DIMS}
        self.nodes: "OrderedDict[str, Node]" = OrderedDict()
        self.values: dict[str, float | None] = {}
        self.errors: list[str] = []
        players = [p for p in model.get("players", []) if p.get("status", "included") == "included"]
        named = [p for p in players if p.get("type") != "long_tail"]
        tail = [p for p in players if p.get("type") == "long_tail"]
        self.players = named + tail
        self.named_ids = [p["id"] for p in named]
        self.pids = [p["id"] for p in self.players]
        self.has_users = {m: any(p.get(METRIC_FIELDS[m]) for p in self.players) for m in ("users", "pay")}
        self.mix_years: dict[tuple, list[int]] = {}
        self.td_cells: list[dict] = []
        self.sc_cells: list[tuple] = []
        self.user_scale = float(self.meta.get("user_scale", 1e6))
        self.money_scale = float(self.meta.get("money_scale", 1e6))
        self.run_rate_year = self.meta.get("run_rate_year")
        self.src_types = {s["id"]: (s.get("source_type"), s.get("fact_type")) for s in model.get("sources", []) if "id" in s}
        self.asm_kinds = {a["id"]: a.get("kind") for a in model.get("assumptions", []) if "id" in a}

    # ------------------------------------------------------------ helpers
    def add(self, nid, text=None, kind="calc", **kw):
        if nid in self.nodes:
            raise ModelError(f"duplicate node {nid}")
        if kind != "blank" and text is None:
            raise ModelError(f"{nid}: missing value or expression")
        try:
            self.nodes[nid] = Node(nid, text, kind, **kw)
        except X.ExprError as exc:
            raise ModelError(f"{nid}: {exc}")
        return nid

    def vec(self, ids):
        return "[" + ",".join(ids) + "]"

    def blank(self, nid):
        n = self.nodes.get(nid)
        return n is None or n.kind == "blank"

    def add_sum(self, nid, ids, **kw):
        """SUM over ids; blank when every component is blank (not measured is not zero)."""
        if all(self.blank(i) for i in ids):
            return self.add(nid, kind="blank", status="missing")
        return self.add(nid, f"SUM({self.vec(ids)})", **kw)

    def add_if(self, nid, expr, needs):
        """Add expr, or a blank node when any required input is blank."""
        if any(self.blank(i) for i in needs):
            return self.add(nid, kind="blank", status="missing")
        return self.add(nid, expr)

    # ------------------------------------------------------------ build
    def build(self):
        self._inputs()
        self._macro()
        self._players()
        self._mixes()
        self._cube()
        self._pivots()
        self._player_metrics()
        self._topdown()
        self._reconcile()
        self._headline_pre()
        self._calibration()
        self._scenarios()
        self._frontier()
        self._headline_post()
        self._subject()
        return self

    def _inputs(self):
        for s in self.m.get("sources", []):
            v = s.get("value")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                self.add(s["id"], v, kind="input")
        for a in self.m.get("assumptions", []):
            self.add(a["id"], a["value"], kind="input")

    def _macro(self):
        mac = load_macro(self.m)
        self.macro = mac
        self.macro_codes = []
        self.macro_defs = {}
        data = {}
        for row in mac.get("data", []):
            data[(row["iso3"], row["code"], int(row["year"]))] = row
        self.macro_rows = data
        countries = []
        for r in self.m["dimensions"]["regions"]:
            for c in r.get("countries", []):
                countries.append((c, r["id"]))
        self.macro_countries = countries
        defs = mac.get("indicators", [])
        for d in defs:
            self.macro_defs[d["code"]] = d
            self.macro_codes.append(d["code"])
        if not defs:
            return
        for iso, _reg in countries:
            for y in self.hist:
                for d in defs:
                    code = d["code"]
                    nid = f"mac.{iso}.{code}.{y}"
                    if d.get("kind") == "derived":
                        f = _code_sub(d["formula"], self.macro_codes, lambda c2: f"mac.{iso}.{c2}.{y}")
                        self.add(nid, f)
                    else:
                        row = data.get((iso, code, y))
                        if row is None or row.get("value") is None:
                            self.add(nid, kind="blank", status="missing")
                        else:
                            self.add(nid, row["value"], kind="input", status=row.get("status"))
        for r in self.m["dimensions"]["regions"]:
            rid = r["id"]
            for y in self.hist:
                for d in defs:
                    code = d["code"]
                    nid = f"macr.{rid}.{code}.{y}"
                    if d.get("agg", "sum") == "sum":
                        ids = [f"mac.{c}.{code}.{y}" for c in r.get("countries", [])]
                        self.add(nid, f"SUM({self.vec(ids)})" if ids else 0, xl=self._xl_macro_sum(rid, code, y))
                    else:
                        f = d.get("region_formula")
                        if not f:
                            continue
                        f = _code_sub(f, self.macro_codes, lambda c2: f"macr.{rid}.{c2}.{y}")
                        self.add(nid, f)

    def _xl_macro_sum(self, rid, code, y):
        def fn(coords, cur_sheet, layout):
            return layout["macro_sumifs"](rid, code, y, cur_sheet)
        return fn

    def _players(self):
        self.rr_covered = []
        for p in self.players:
            pid = p["id"]
            entry = int(p.get("entry_year", self.y_first))
            years = list(self.hist) + ([int(self.run_rate_year)] if self.run_rate_year else [])
            for m in METRICS:
                field = METRIC_FIELDS[m]
                spec = p.get(field)
                if m != "rev" and not self.has_users[m]:
                    continue
                for y in years:
                    nid = f"pl.{pid}.{m}.{y}"
                    if y < entry:
                        self.add(nid, 0, status="not_entered")
                        continue
                    entry_spec = None
                    if isinstance(spec, dict):
                        entry_spec = spec.get(str(y), spec.get("default"))
                    if entry_spec is None:
                        if m == "rev" and y != self.run_rate_year:
                            raise ModelError(f"player {pid}: revenue missing for {y} (entry_year {entry}); estimate it with an assumption")
                        self.add(nid, kind="blank", status="missing")
                        continue
                    expr, status, note = _entry(entry_spec)
                    self.add(nid, expr, status=status or infer_status(expr, self.src_types, self.asm_kinds), note=note)
                    if m == "rev" and y == self.run_rate_year:
                        self.rr_covered.append(pid)
            if self.run_rate_year and int(self.run_rate_year) < entry:
                self.rr_covered.append(pid)

    def _mix_spec(self, p, key, dim):
        spec = (p.get(key) or {}).get(dim)
        return spec

    @staticmethod
    def _split_mix(spec, where):
        """Return (default_dict, {year: dict}) for a mix spec."""
        if spec is None:
            return None, {}
        if not isinstance(spec, dict):
            raise ModelError(f"{where}: mix must be an object of member -> expr")
        if "default" in spec or any(str(k).isdigit() for k in spec):
            if "default" not in spec:
                raise ModelError(f"{where}: year-specific mix needs a 'default' entry")
            years = {int(k): v for k, v in spec.items() if str(k).isdigit()}
            return spec["default"], years
        return spec, {}

    def _mixes(self):
        """Create default and year-specific mix blocks for revenue (mix) and users (umix)."""
        self.mix_block_years = {}
        self.mix_blocks = []  # (prefix, dim, year|None)
        for prefix, key in (("mix", "mix"), ("umix", "user_mix")):
            for dim in DIMS:
                members = self.dims[dim]
                parsed = {}
                years_over = set()
                for p in self.players:
                    d, yrs = self._split_mix(self._mix_spec(p, key, dim), f"player {p['id']} {key}.{dim}")
                    parsed[p["id"]] = (d, yrs)
                    years_over |= set(yrs)
                if prefix == "umix" and not any(v[0] is not None for v in parsed.values()):
                    self.mix_block_years[(prefix, dim)] = None
                    continue
                # a split written with {y} (e.g. cloud revenue / total revenue of the same year)
                # is re-evaluated in every history year instead of reusing the base-year ratio
                dyn = {pid for pid, (d, _) in parsed.items() if d is not None and "{y}" in json.dumps(d, ensure_ascii=False)}
                if dyn:
                    years_over |= set(self.hist)
                years_over = sorted(y for y in years_over if y in self.hist)
                self.mix_block_years[(prefix, dim)] = years_over
                self.mix_blocks.append((prefix, dim, None))
                for y in years_over:
                    self.mix_blocks.append((prefix, dim, y))
                for p in self.players:
                    pid = p["id"]
                    d, yrs = parsed[pid]
                    if d is None and prefix == "mix":
                        if len(members) == 1:
                            d = {members[0]: 1}
                        else:
                            raise ModelError(f"player {pid}: mix.{dim} is required")
                    for mem in members:
                        nid = f"{prefix}.{dim}.{pid}.{mem}"
                        if d is None:
                            self.add(nid, f"mix.{dim}.{pid}.{mem}")
                        else:
                            self.add(nid, _sub(d.get(mem, 0), r=mem, y=self.y0))
                    self.add(f"{prefix}sum.{dim}.{pid}", "SUM(" + self.vec([f"{prefix}.{dim}.{pid}.{m}" for m in members]) + ")")
                    self.add(f"{prefix}dev.{dim}.{pid}", f"ABS({prefix}sum.{dim}.{pid}-1)")
                    for y in years_over:
                        yspec = yrs.get(y) or (d if pid in dyn else None)
                        for mem in members:
                            nid = f"{prefix}y.{dim}.{y}.{pid}.{mem}"
                            self.add(nid, f"{prefix}.{dim}.{pid}.{mem}" if yspec is None else _sub(yspec.get(mem, 0), r=mem, y=y))
                        self.add(f"{prefix}ysum.{dim}.{y}.{pid}", "SUM(" + self.vec([f"{prefix}y.{dim}.{y}.{pid}.{m}" for m in members]) + ")")
                        self.add(f"{prefix}ydev.{dim}.{y}.{pid}", f"ABS({prefix}ysum.{dim}.{y}.{pid}-1)")
                self.add(f"chk.mixblk.{prefix}.{dim}.d", "MAX(" + self.vec([f"{prefix}dev.{dim}.{p}" for p in self.pids]) + ")")
                for y in years_over:
                    self.add(f"chk.mixblk.{prefix}.{dim}.{y}", "MAX(" + self.vec([f"{prefix}ydev.{dim}.{y}.{p}" for p in self.pids]) + ")")

    def mix_id(self, prefix, dim, pid, mem, y):
        blk = self.mix_block_years.get((prefix, dim))
        if blk is None and prefix == "umix":
            prefix = "mix"
            blk = self.mix_block_years.get((prefix, dim))
        if blk and y in blk:
            return f"{prefix}y.{dim}.{y}.{pid}.{mem}"
        return f"{prefix}.{dim}.{pid}.{mem}"

    def _cube(self):
        R, C, S = self.dims["region"], self.dims["category"], self.dims["segment"]
        self.cube_keys = []
        for m in ("rev", "users"):
            if m == "users" and not self.has_users["users"]:
                continue
            prefix = "mix" if m == "rev" else "umix"
            for y in self.hist:
                metric_vec = self.vec([f"pl.{p}.{m}.{y}" for p in self.pids])
                for r in R:
                    for c in C:
                        for s in S:
                            nid = f"cube.{m}.{y}.{r}.{c}.{s}"
                            vr = self.vec([self.mix_id(prefix, "region", p, r, y) for p in self.pids])
                            vc = self.vec([self.mix_id(prefix, "category", p, c, y) for p in self.pids])
                            vs = self.vec([self.mix_id(prefix, "segment", p, s, y) for p in self.pids])
                            self.add(nid, f"SUMPRODUCT({metric_vec},{vr},{vc},{vs})")

    def _pivots(self):
        R, C, S = self.dims["region"], self.dims["category"], self.dims["segment"]
        for m in ("rev", "users"):
            if m == "users" and not self.has_users["users"]:
                continue
            for y in self.hist:
                allc = [f"cube.{m}.{y}.{r}.{c}.{s}" for r in R for c in C for s in S]
                self.add(f"piv.{m}.total.{y}", f"SUM({self.vec(allc)})")
                self.add(f"plsum.{m}.{y}", f"SUM({self.vec([f'pl.{p}.{m}.{y}' for p in self.pids])})")
                for r in R:
                    self.add(f"piv.{m}.region.{r}.{y}", f"SUM({self.vec([f'cube.{m}.{y}.{r}.{c}.{s}' for c in C for s in S])})")
                for c in C:
                    self.add(f"piv.{m}.category.{c}.{y}", f"SUM({self.vec([f'cube.{m}.{y}.{r}.{c}.{s}' for r in R for s in S])})",
                             xl=self._xl_cube_sumifs(m, y, category=c))
                for s in S:
                    self.add(f"piv.{m}.segment.{s}.{y}", f"SUM({self.vec([f'cube.{m}.{y}.{r}.{c}.{s}' for r in R for c in C])})",
                             xl=self._xl_cube_sumifs(m, y, segment=s))
                for r in R:
                    for s in S:
                        self.add(f"burs.{m}.{r}.{s}.{y}", f"SUM({self.vec([f'cube.{m}.{y}.{r}.{c}.{s}' for c in C])})",
                                 xl=self._xl_cube_sumifs(m, y, region=r, segment=s))
            # region x category at base year
            for r in R:
                for c in C:
                    self.add(f"x2.{m}.{r}.{c}", f"SUM({self.vec([f'cube.{m}.{self.y0}.{r}.{c}.{s}' for s in S])})")
        cov = [p for p in self.pids if p in set(getattr(self, "rr_covered", []))]
        if self.run_rate_year and cov:
            self.add("rr.rev.total", f"SUM({self.vec([f'pl.{p}.rev.{self.run_rate_year}' for p in cov])})")
            self.add("rr.rev.base", f"SUM({self.vec([f'pl.{p}.rev.{self.y0}' for p in cov])})")
            self.add("rr.rev.growth", "DIV0(rr.rev.total,rr.rev.base)-1")
            self.add("rr.rev.coverage", f"DIV0(rr.rev.base,piv.rev.total.{self.y0})")

    def _xl_cube_sumifs(self, m, y, region=None, category=None, segment=None):
        def fn(coords, cur_sheet, layout):
            return layout["cube_sumifs"](m, y, region, category, segment, cur_sheet)
        return fn

    def _player_metrics(self):
        y0, yf = self.y0, self.y_first
        R, C = self.dims["region"], self.dims["category"]
        for y in self.hist:
            for p in self.pids:
                self.add(f"shr.rev.{p}.{y}", f"DIV0(pl.{p}.rev.{y},piv.rev.total.{y})")
            if self.has_users["users"]:
                for p in self.pids:
                    self.add(f"shr.users.{p}.{y}", f"DIV0(pl.{p}.users.{y},plsum.users.{y})")
            named_rev = self.vec([f"pl.{p}.rev.{y}" for p in self.named_ids])
            named_shr = self.vec([f"shr.rev.{p}.{y}" for p in self.named_ids])
            if self.named_ids:
                self.add(f"conc.cr3.{y}", f"DIV0(LARGESUM({named_rev},3),piv.rev.total.{y})")
                self.add(f"conc.cr5.{y}", f"DIV0(LARGESUM({named_rev},5),piv.rev.total.{y})")
                self.add(f"conc.hhi.{y}", f"SUMSQ({named_shr})*10000")
            else:
                for k in ("cr3", "cr5", "hhi"):
                    self.add(f"conc.{k}.{y}", 0)
        n = len(self.hist) - 1
        for p in self.pids:
            self.add(f"gd.inc.{p}", f"IF(pl.{p}.rev.{yf}>0,pl.{p}.rev.{y0}-pl.{p}.rev.{yf},0)")
            self.add(f"gd.ent.{p}", f"IF(pl.{p}.rev.{yf}=0,pl.{p}.rev.{y0},0)")
            self.add(f"pcagr.{p}", f"IF(pl.{p}.rev.{yf}>0,(DIV0(pl.{p}.rev.{y0},pl.{p}.rev.{yf}))^(1/{n})-1,0)")
        self.add("gd.inc", f"SUM({self.vec([f'gd.inc.{p}' for p in self.pids])})")
        self.add("gd.ent", f"SUM({self.vec([f'gd.ent.{p}' for p in self.pids])})")
        self.add("gd.total", f"piv.rev.total.{y0}-piv.rev.total.{yf}")
        for i in range(1, len(self.hist)):
            y, yp = self.hist[i], self.hist[i - 1]
            self.add(f"yoy.rev.{y}", f"DIV0(piv.rev.total.{y},piv.rev.total.{yp})-1")
        self.add("hl.cagr_hist", f"IF(piv.rev.total.{yf}>0,(DIV0(piv.rev.total.{y0},piv.rev.total.{yf}))^(1/{n})-1,0)")
        for dim in ("region", "category", "segment"):
            for mem in self.dims[dim]:
                self.add(f"dcagr.{dim}.{mem}",
                         f"IF(piv.rev.{dim}.{mem}.{yf}>0,(DIV0(piv.rev.{dim}.{mem}.{y0},piv.rev.{dim}.{mem}.{yf}))^(1/{n})-1,0)")
        # player x region / category at base year
        for p in self.pids:
            for r in R:
                self.add(f"plr.{p}.{r}", f"pl.{p}.rev.{y0}*{self.mix_id('mix', 'region', p, r, y0)}")
            for c in C:
                self.add(f"plc.{p}.{c}", f"pl.{p}.rev.{y0}*{self.mix_id('mix', 'category', p, c, y0)}")
        for r in R:
            v = self.vec([f"plr.{p}.{r}" for p in self.named_ids])
            self.add(f"rconc.cr3.{r}", f"DIV0(LARGESUM({v},3),piv.rev.region.{r}.{y0})" if self.named_ids else 0)
        for c in C:
            v = self.vec([f"plc.{p}.{c}" for p in self.named_ids])
            self.add(f"cconc.cr3.{c}", f"DIV0(LARGESUM({v},3),piv.rev.category.{c}.{y0})" if self.named_ids else 0)

    # ------------------------------------------------------------ top-down
    def _expand_cells(self):
        td = self.m.get("topdown") or {}
        cells = []
        R, S = self.dims["region"], self.dims["segment"]
        for i, spec in enumerate(td.get("cells", [])):
            regs = spec.get("regions", spec.get("region"))
            segs = spec.get("segments", spec.get("segment"))
            regs = R if regs in ("*", ["*"], None) else ([regs] if isinstance(regs, str) else regs)
            segs = S if segs in ("*", ["*"], None) else ([segs] if isinstance(segs, str) else segs)
            for r in regs:
                for s in segs:
                    cells.append(dict(spec=spec, r=r, s=s, idx=i))
        seen = set()
        for c in cells:
            key = (c["r"], c["s"])
            if key in seen:
                raise ModelError(f"topdown cell {key} defined twice")
            seen.add(key)
        return cells

    def _td_expr(self, spec, key, y, r, s, sub=None):
        val = spec.get(key)
        if sub is not None:
            val = (val or {}).get(sub) if isinstance(val, dict) else None
        if val is None:
            return None
        e = resolve_year(val, y, f"topdown {r}/{s} {key}{'.' + sub if sub else ''}")
        return _sub(e, r=r, s=s, y=y)

    def _td_base(self, spec, y, r, s):
        b = spec.get("base")
        if isinstance(b, dict) and "macro" in b:
            code = b["macro"]
            d = self.macro_defs.get(code)
            if d is None:
                raise ModelError(f"topdown {r}/{s}: macro indicator {code} not defined")
            scale = {"persons": self.user_scale, "money_usd": self.money_scale}.get(d.get("unit_kind"), 1)
            e = f"macr.{r}.{code}.{y}"
            if scale != 1:
                e = f"{e}/{X._num(scale)}"
            if b.get("share") is not None:
                e = f"{e}*({_sub(resolve_year(b['share'], y, 'base.share'), r=r, s=s, y=y)})"
            return e
        e = resolve_year(b, y, f"topdown {r}/{s} base")
        return _sub(e, r=r, s=s, y=y)

    def _topdown(self):
        self.td_cells = self._expand_cells()
        if not self.td_cells:
            return
        for y in self.hist:
            for c in self.td_cells:
                spec, r, s = c["spec"], c["r"], c["s"]
                kind = spec.get("kind", "units")
                c["kind"] = kind
                p = f"td.{r}.{s}.{y}."
                self.add(p + "base", self._td_base(spec, y, r, s))
                if kind == "units":
                    self.add(p + "need_rate", self._td_expr(spec, "need_rate", y, r, s) or 1)
                    self.add(p + "need_users", f"{p}base*{p}need_rate")
                    self.add(p + "active_rate", self._td_expr(spec, "active_rate", y, r, s, "current"))
                    self.add(p + "active_users", f"{p}need_users*{p}active_rate")
                    self.add(p + "pay_rate", self._td_expr(spec, "paying_rate", y, r, s, "current"))
                    self.add(p + "pay_users", f"{p}active_users*{p}pay_rate")
                    self.add(p + "arppu", self._td_expr(spec, "arppu", y, r, s, "current"))
                    self.add(p + "rev_cur", f"{p}pay_users*{p}arppu/{X._num(self.money_scale / self.user_scale)}"
                             if self.money_scale != self.user_scale else f"{p}pay_users*{p}arppu")
                    self.add(p + "active_ceil", self._td_expr(spec, "active_rate", y, r, s, "ceiling"))
                    self.add(p + "pay_ceil", self._td_expr(spec, "paying_rate", y, r, s, "ceiling"))
                    self.add(p + "arppu_ceil", self._td_expr(spec, "arppu", y, r, s, "ceiling"))
                    self.add(p + "l1_pay_users", f"{p}need_users*{p}active_ceil*{p}pay_ceil")
                    self.add(p + "l1_rev", f"{p}l1_pay_users*{p}arppu_ceil/{X._num(self.money_scale / self.user_scale)}"
                             if self.money_scale != self.user_scale else f"{p}l1_pay_users*{p}arppu_ceil")
                else:  # spend pool
                    self.add(p + "share_cur", self._td_expr(spec, "share", y, r, s, "current"))
                    self.add(p + "rev_cur", f"{p}base*{p}share_cur")
                    self.add(p + "share_ceil", self._td_expr(spec, "share", y, r, s, "ceiling"))
                    self.add(p + "l1_rev", f"{p}base*{p}share_ceil")
                    cust = spec.get("customers") or {}
                    for fld, key in (("need_users", "potential"), ("active_users", "current"), ("pay_users", "paying")):
                        e = self._td_expr(spec, "customers", y, r, s, key) if key in cust else None
                        if e is None and fld == "pay_users" and "current" in cust:
                            e = f"{p}active_users"
                        if e is None:
                            self.add(p + fld, kind="blank")
                        else:
                            self.add(p + fld, e)
                    if "potential" in cust:
                        self.add(p + "l1_pay_users", f"{p}need_users")
                    else:
                        self.add(p + "l1_pay_users", kind="blank", status="missing")
            for fld in TD_SUM_FIELDS:
                ids = [f"td.{c['r']}.{c['s']}.{y}.{fld}" for c in self.td_cells]
                self.add_sum(f"tdt.{fld}.{y}", ids)
            for r in self.dims["region"]:
                ids = [f"td.{c['r']}.{c['s']}.{y}.rev_cur" for c in self.td_cells if c["r"] == r]
                ids1 = [f"td.{c['r']}.{c['s']}.{y}.l1_rev" for c in self.td_cells if c["r"] == r]
                if ids:
                    self.add(f"tdr.rev_cur.{r}.{y}", f"SUM({self.vec(ids)})", xl=self._xl_td_sumifs("rev_cur", y, region=r))
                    self.add(f"tdr.l1_rev.{r}.{y}", f"SUM({self.vec(ids1)})", xl=self._xl_td_sumifs("l1_rev", y, region=r))
            for s in self.dims["segment"]:
                ub = [f"td.{c['r']}.{c['s']}.{y}.base" for c in self.td_cells if c["s"] == s and c.get("kind", "units") == "units"]
                if ub:
                    self.add(f"tds.base.{s}.{y}", f"SUM({self.vec(ub)})", xl=self._xl_td_sumifs("base", y, segment=s, units_only=True))
                for fld in ("rev_cur", "l1_rev", "need_users", "active_users", "pay_users"):
                    ids = [f"td.{c['r']}.{c['s']}.{y}.{fld}" for c in self.td_cells if c["s"] == s]
                    if ids:
                        self.add_sum(f"tds.{fld}.{s}.{y}", ids, xl=self._xl_td_sumifs(fld, y, segment=s))

    def _xl_td_sumifs(self, fld, y, region=None, segment=None, units_only=False):
        def fn(coords, cur_sheet, layout):
            return layout["td_sumifs"](fld, y, region, segment, cur_sheet, units_only)
        return fn

    def _reconcile(self):
        if not self.td_cells:
            return
        y0 = self.y0
        warn = float(self.meta.get("reconcile_warn", 0.3))
        block = float(self.meta.get("reconcile_block", 1.0))
        self.rec_thresholds = (warn, block)
        for c in self.td_cells:
            r, s = c["r"], c["s"]
            p = f"rec.{r}.{s}."
            self.add(p + "bu", f"burs.rev.{r}.{s}.{y0}")
            self.add(p + "td", f"td.{r}.{s}.{y0}.rev_cur")
            self.add(p + "gap", f"DIV0({p}td-{p}bu,{p}bu)")
            self.add(p + "l1", f"td.{r}.{s}.{y0}.l1_rev")
            self.add(p + "pen", f"DIV0({p}bu,{p}l1)")
            self.add(p + "flag_block", f"IF(ABS({p}gap)>{X._num(block)},1,0)")
            self.add(p + "flag_warn", f"IF(ABS({p}gap)>{X._num(warn)},1,0)")
            self.add(p + "flag_l1", f"IF({p}bu>{p}l1,1,0)")
        keys = [f"rec.{c['r']}.{c['s']}." for c in self.td_cells]
        self.add("rec.bu_cov", f"SUM({self.vec([k + 'bu' for k in keys])})")
        self.add("rec.td", f"SUM({self.vec([k + 'td' for k in keys])})")
        self.add("rec.gap", "DIV0(rec.td-rec.bu_cov,rec.bu_cov)")
        self.add("rec.uncovered", f"piv.rev.total.{y0}-rec.bu_cov")
        self.add("rec.n_block", f"SUM({self.vec([k + 'flag_block' for k in keys])})")
        self.add("rec.n_warn", f"SUM({self.vec([k + 'flag_warn' for k in keys])})")
        self.add("rec.n_l1", f"SUM({self.vec([k + 'flag_l1' for k in keys])})")

    def _headline_pre(self):
        y0 = self.y0
        self.add("hl.l2_rev", f"piv.rev.total.{y0}")
        if self.td_cells:
            self.add("hl.td_rev", f"tdt.rev_cur.{y0}")
            for h, t in (("l1_users", "need_users"), ("active_users", "active_users"), ("pay_users", "pay_users"), ("l1_pay_users", "l1_pay_users")):
                self.add_if(f"hl.{h}", f"tdt.{t}.{y0}", [f"tdt.{t}.{y0}"])
            self.add_if("hl.pen_users", "DIV0(hl.active_users,hl.l1_users)", ["hl.active_users", "hl.l1_users"])
            self.add("hl.l1_rev_td", f"tdt.l1_rev.{y0}")
        if self.has_users["users"]:
            self.add("hl.player_users", f"plsum.users.{y0}")
            if self.td_cells:
                self.add_if("hl.multihoming", "DIV0(hl.player_users,hl.active_users)", ["hl.active_users"])
        for k in ("cr3", "cr5", "hhi"):
            self.add(f"hl.{k}", f"conc.{k}.{y0}")

    def _calibration(self):
        cal = self.m.get("calibration") or {}
        for i, lc in enumerate(cal.get("leader_checks", []), start=1):
            p = f"lc.{i}."
            self.add(p + "rev", lc["revenue"])
            sh = lc["share"]
            self.add(p + "share_point", sh["point"])
            self.add(p + "share_low", sh.get("low", sh["point"]))
            self.add(p + "share_high", sh.get("high", sh["point"]))
            self.add(p + "point", f"DIV0({p}rev,{p}share_point)")
            self.add(p + "low", f"DIV0({p}rev,{p}share_high)")
            self.add(p + "high", f"DIV0({p}rev,{p}share_low)")
            self.add(p + "ratio", f"DIV0({p}point,hl.l2_rev)")
        for i, ex in enumerate(cal.get("external", []), start=1):
            p = f"ext.{i}."
            self.add(p + "value", ex["value"])
            self.add(p + "ratio", f"DIV0({p}value,hl.l2_rev)")

    def _driver_for(self, case_spec, r, s):
        best, best_score = None, -1
        for k, d in enumerate(case_spec.get("drivers", [])):
            sc = d.get("scope") or {}
            if sc.get("region") not in (None, r) or sc.get("segment") not in (None, s):
                continue
            score = (2 if sc.get("segment") else 0) + (1 if sc.get("region") else 0)
            if sc.get("region") and sc.get("segment"):
                score = 4
            if score > best_score:
                best, best_score = k, score
        if best is None:
            raise ModelError(f"scenario has no driver for {r}/{s}; add a driver with scope {{}} as default")
        return best

    def _scenarios(self):
        sc = (self.m.get("scenarios") or {}).get("cases") or {}
        if self.mode == "frontier" or not sc:
            return
        y0, fc = self.y0, self.fc
        R, S = self.dims["region"], self.dims["segment"]
        self.sc_cells = [(r, s) for r in R for s in S]
        for case in CASES:
            spec = sc.get(case)
            if spec is None:
                raise ModelError(f"scenarios.cases.{case} missing")
            for k, d in enumerate(spec.get("drivers", [])):
                for t in fc:
                    for drv in ("volume", "price", "uplift", "constraint"):
                        default = 1 if drv == "constraint" else 0
                        e = resolve_year(d.get(drv, default), t, f"scenario {case} driver {k} {drv}")
                        self.add(f"scd.{case}.{k}.{drv}.{t}", e)
            for r, s in self.sc_cells:
                k = self._driver_for(spec, r, s)
                self.add(f"sc.{case}.{r}.{s}.{y0}", f"burs.rev.{r}.{s}.{y0}")
                prev = f"sc.{case}.{r}.{s}.{y0}"
                for t in fc:
                    d = f"scd.{case}.{k}."
                    nid = f"sc.{case}.{r}.{s}.{t}"
                    self.add(nid, f"{prev}*(1+{d}volume.{t})*(1+{d}price.{t})*(1+{d}uplift.{t})*{d}constraint.{t}")
                    prev = nid
            for t in [y0] + fc:
                self.add(f"sct.{case}.{t}", f"SUM({self.vec([f'sc.{case}.{r}.{s}.{t}' for r, s in self.sc_cells])})")
                for s in S:
                    self.add(f"scs.{case}.{s}.{t}", f"SUM({self.vec([f'sc.{case}.{r}.{s}.{t}' for r in R])})",
                             xl=self._xl_sc_sumifs(case, t, segment=s))
                for r in R:
                    self.add(f"scr.{case}.{r}.{t}", f"SUM({self.vec([f'sc.{case}.{r}.{s}.{t}' for s in S])})")
            # users forecast on top-down cells
            if self.td_cells:
                for c in self.td_cells:
                    r, s = c["r"], c["s"]
                    k = self._driver_for(spec, r, s)
                    prev = f"td.{r}.{s}.{y0}.active_users"
                    for t in fc:
                        nid = f"scu.{case}.{r}.{s}.{t}"
                        self.add_if(nid, f"{prev}*(1+scd.{case}.{k}.volume.{t})", [prev])
                        prev = nid
                for t in fc:
                    self.add_sum(f"scut.{case}.{t}", ["scu.%s.%s.%s.%s" % (case, c["r"], c["s"], t) for c in self.td_cells])

    def _xl_sc_sumifs(self, case, t, segment=None):
        def fn(coords, cur_sheet, layout):
            return layout["sc_sumifs"](case, t, segment, cur_sheet)
        return fn

    def _frontier(self):
        fr = self.m.get("frontier")
        if not fr:
            return
        for lens in fr.get("lenses", []):
            lid = lens["id"]
            ids = []
            for i, st in enumerate(lens.get("steps", []), start=1):
                nid = f"fl.{lid}.{i}"
                self.add(nid, st["expr"])
                ids.append(nid)
            self.add(f"fl.{lid}.value", "*".join(ids) if ids else 0)
        if fr.get("ceiling"):
            self.add("fr.ceiling", fr["ceiling"]["expr"])
        for i, chk in enumerate(fr.get("sanity", []), start=1):
            self.add(f"fs.{i}.value", chk["expr"])
            self.add(f"fs.{i}.compare", chk["compare"])
            self.add(f"fs.{i}.ratio", f"DIV0(fs.{i}.value,fs.{i}.compare)")
        if self.mode != "frontier":
            return
        diff = fr.get("diffusion") or {}
        y0 = self.y0
        for case in CASES:
            cs = (diff.get("cases") or {}).get(case)
            if cs is None:
                raise ModelError(f"frontier.diffusion.cases.{case} missing")
            p = f"fr.{case}."
            self.add(p + "ceiling", cs.get("ceiling", "fr.ceiling"))
            self.add(p + "k", cs["k"])
            # null in the skeleton means "not set": fall back to the documented defaults
            self.add(p + "k_pre", cs.get("k_pre") if cs.get("k_pre") is not None else f"{p}k")
            self.add(p + "unlock", cs.get("unlock_year") if cs.get("unlock_year") is not None else y0)
            self.add(p + "g", cs.get("ceiling_growth") if cs.get("ceiling_growth") is not None else 0)
            floor = diff.get("p_floor", 0)
            self.add(p + f"p.{y0}", f"MAX(DIV0(hl.l2_rev,{p}ceiling),{floor})" if floor not in (0, "0") else f"DIV0(hl.l2_rev,{p}ceiling)")
            self.add(p + f"m.{y0}", "hl.l2_rev")
            prev = p + f"p.{y0}"
            for i, t in enumerate(self.fc, start=1):
                self.add(p + f"kk.{t}", f"IF({t}<{p}unlock,{p}k_pre,{p}k)")
                self.add(p + f"p.{t}", f"IF({prev}>0,1/(1+(1-{prev})/{prev}*EXP(-{p}kk.{t})),0)")
                self.add(p + f"cap.{t}", f"{p}ceiling*(1+{p}g)^{i}")
                self.add(p + f"m.{t}", f"{p}p.{t}*{p}cap.{t}")
                prev = p + f"p.{t}"
            for t in [y0] + self.fc:
                self.add(f"sct.{case}.{t}", f"{p}m.{t}")

    def _headline_post(self):
        fc, y0 = self.fc, self.y0
        if self.mode == "frontier" and "fr.ceiling" in self.nodes:
            self.add("hl.l1_rev", "fr.ceiling")
        elif "hl.l1_rev_td" in self.nodes:
            self.add("hl.l1_rev", "hl.l1_rev_td")
        elif "fr.ceiling" in self.nodes:
            self.add("hl.l1_rev", "fr.ceiling")
        if "hl.l1_rev" in self.nodes:
            self.add("hl.pen_rev", "DIV0(hl.l2_rev,hl.l1_rev)")
        if fc and f"sct.base.{fc[-1]}" in self.nodes:
            last = fc[-1]
            n = len(fc)
            for case in CASES:
                self.add(f"hl.fc.{case}", f"sct.{case}.{last}")
                self.add(f"hl.fcagr.{case}", f"IF(sct.{case}.{y0}>0,(DIV0(sct.{case}.{last},sct.{case}.{y0}))^(1/{n})-1,0)")
            self.add("chk.sc_order", f"IF(sct.conservative.{last}<=sct.base.{last},1,0)*IF(sct.base.{last}<=sct.aggressive.{last},1,0)")
            self.add("chk.sc_y0", f"ABS(sct.base.{y0}-hl.l2_rev)+ABS(sct.conservative.{y0}-hl.l2_rev)+ABS(sct.aggressive.{y0}-hl.l2_rev)")
            if "hl.l1_rev" in self.nodes:
                self.add("chk.fc_l1", f"IF(sct.aggressive.{last}>hl.l1_rev,1,0)")
                self.add("chk.fc_l1_base", f"IF(sct.base.{last}>hl.l1_rev,1,0)")
            if self.run_rate_year and int(self.run_rate_year) in fc and "rr.rev.growth" in self.nodes:
                t = int(self.run_rate_year)
                self.add("chk.rr_vs_base", f"DIV0(DIV0(sct.base.{t},sct.base.{y0}),1+rr.rev.growth)")
        blks = [n for n in self.nodes if n.startswith("chk.mixblk.")]
        if blks:
            self.add("chk.mix", "MAX(" + ",".join(blks) + ")")
        self.add("chk.cube_tie", "+".join(f"ABS(piv.rev.total.{y}-plsum.rev.{y})" for y in self.hist))

    def _subject(self):
        sub = self.m.get("subject")
        if not sub:
            return
        y0 = self.y0
        f = sub.get("sam") or {}
        R = f.get("regions") or self.dims["region"]
        C = f.get("categories") or self.dims["category"]
        S = f.get("segments") or self.dims["segment"]
        ids = [f"cube.rev.{y0}.{r}.{c}.{s}" for r in R for c in C for s in S]
        self.add("sam.rev", f"SUM({self.vec(ids)})")
        if sub.get("player_id"):
            self.add("som.rev", f"pl.{sub['player_id']}.rev.{y0}")
            if self.has_users["users"]:
                self.add("som.users", f"pl.{sub['player_id']}.users.{y0}")
        else:
            if sub.get("revenue") is not None:
                self.add("som.rev", sub["revenue"])
            if sub.get("users") is not None:
                self.add("som.users", sub["users"])
        if "som.rev" in self.nodes:
            self.add("som.rev_share", "DIV0(som.rev,sam.rev)")
            self.add("som.rev_share_l2", "DIV0(som.rev,hl.l2_rev)")
        if self.td_cells:
            cells = [c for c in self.td_cells if c["r"] in R and c["s"] in S]
            if cells:
                self.add_sum("sam.active_users", ["td.%s.%s.%s.active_users" % (c["r"], c["s"], y0) for c in cells])
                self.add("sam.l1_rev_rs", "SUM(" + self.vec(["td.%s.%s.%s.l1_rev" % (c["r"], c["s"], y0) for c in cells]) + ")")
                cat_all = [f"cube.rev.{y0}.{r}.{c}.{s}" for r in R for c in self.dims["category"] for s in S]
                self.add("sam.cat_share", f"DIV0(sam.rev,SUM({self.vec(cat_all)}))")
                self.add("sam.l1_rev", "sam.l1_rev_rs*sam.cat_share")
                if "som.users" in self.nodes:
                    self.add_if("som.user_share", "DIV0(som.users,sam.active_users)", ["sam.active_users", "som.users"])

    # ------------------------------------------------------------ evaluate
    def order(self):
        if hasattr(self, "_order"):
            return self._order
        order, state = [], {}
        deps = {nid: ([] if n.ast is None else X.refs(n.ast)) for nid, n in self.nodes.items()}
        for nid in self.nodes:
            if nid in state:
                continue
            stack = [(nid, iter(deps[nid]))]
            state[nid] = 1
            while stack:
                cur, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    stack.pop()
                    state[cur] = 2
                    order.append(cur)
                    continue
                if nxt not in self.nodes:
                    raise ModelError(f"{cur} references unknown id '{nxt}'")
                st = state.get(nxt)
                if st == 1:
                    raise ModelError(f"circular reference through {nxt} (from {cur})")
                if st is None:
                    state[nxt] = 1
                    stack.append((nxt, iter(deps[nxt])))
        self._order = order
        self._deps = deps
        return order

    def evaluate(self, overrides=None, only=None, base=None):
        vals = dict(base) if base is not None else {}
        overrides = overrides or {}
        errs = []
        for nid in (only if only is not None else self.order()):
            n = self.nodes[nid]
            if nid in overrides:
                vals[nid] = float(overrides[nid])
                continue
            if n.kind == "blank":
                vals[nid] = None
                continue
            try:
                vals[nid] = float(X.evaluate(n.ast, lambda k: vals.get(k) or 0.0))
            except (X.EvalError, TypeError, ValueError, OverflowError) as exc:
                vals[nid] = None
                errs.append(f"{nid}: {exc}")
        if base is None and overrides == {} and only is None:
            self.values = vals
            self.errors = errs
        return vals

    def dependents(self):
        if hasattr(self, "_rdeps"):
            return self._rdeps
        self.order()
        rd = {k: [] for k in self.nodes}
        for k, ds in self._deps.items():
            for d in ds:
                rd[d].append(k)
        self._rdeps = rd
        return rd

    def downstream(self, nid):
        rd = self.dependents()
        seen, stack = set(), [nid]
        while stack:
            cur = stack.pop()
            for nx in rd.get(cur, []):
                if nx not in seen:
                    seen.add(nx)
                    stack.append(nx)
        return seen

    def key_outputs(self):
        keys = ["hl.l2_rev"]
        if "hl.l1_rev" in self.nodes:
            keys.append("hl.l1_rev")
        if self.fc and f"sct.base.{self.fc[-1]}" in self.nodes:
            keys.append(f"sct.base.{self.fc[-1]}")
        return keys

    def sensitivity(self):
        """One-at-a-time tornado plus extreme-combination bounds for key outputs."""
        if not self.values:
            self.evaluate()
        keys = self.key_outputs()
        order = self.order()
        pos = {n: i for i, n in enumerate(order)}
        rows = []
        for a in self.m.get("assumptions", []):
            lo, hi = a.get("low"), a.get("high")
            if lo is None or hi is None or a["id"] not in self.nodes:
                continue
            ds = self.downstream(a["id"])
            sub = sorted((d for d in ds), key=pos.get)
            res = {}
            for label, v in (("low", lo), ("high", hi)):
                vals = self.evaluate(overrides={a["id"]: v}, only=[a["id"]] + sub, base=self.values)
                res[label] = {k: vals.get(k) for k in keys}
            rows.append({"id": a["id"], "low": res["low"], "high": res["high"]})
        bounds = {}
        for k in keys:
            base = self.values.get(k) or 0.0
            dn, up = {}, {}
            for r in rows:
                vl, vh = r["low"][k], r["high"][k]
                if vl is None or vh is None:
                    continue
                a = next(x for x in self.m["assumptions"] if x["id"] == r["id"])
                if vl <= vh:
                    dn[r["id"]], up[r["id"]] = a["low"], a["high"]
                else:
                    dn[r["id"]], up[r["id"]] = a["high"], a["low"]
            low_vals = self.evaluate(overrides=dn, base=None) if dn else self.values
            high_vals = self.evaluate(overrides=up, base=None) if up else self.values
            bounds[k] = {"point": base, "low": low_vals.get(k), "high": high_vals.get(k)}
        for r in rows:
            spans = []
            for k in keys:
                b = self.values.get(k) or 0.0
                vl, vh = r["low"][k], r["high"][k]
                if b and vl is not None and vh is not None:
                    spans.append(abs(vh - vl) / abs(b))
            r["impact"] = max(spans) if spans else 0.0
        rows.sort(key=lambda r: -r["impact"])
        for i, r in enumerate(rows, start=1):
            r["rank"] = i
        self.tornado = rows
        self.bounds = bounds
        return rows, bounds

    # ------------------------------------------------------------ checks
    def checks(self):
        v = self.values
        out = []
        li = 0 if self.meta.get("lang", "zh") == "zh" else 1
        try:
            from sm_labels import SHEETS
        except ImportError:  # pragma: no cover
            SHEETS = {}

        def sh(key):
            return SHEETS[key][li] if key in SHEETS else key

        def add(cid, names, value, ok, where, level="error"):
            out.append({"id": cid, "name": names[li], "value": value, "status": "OK" if ok else ("CHECK" if level == "error" else "WARN"), "where": where})

        l2 = max(1, v.get("hl.l2_rev") or 1)
        if "chk.mix" in v:
            add("mix", ("分摊比例合计为 100%", "Splits sum to 100%"), v["chk.mix"], (v["chk.mix"] or 0) <= 1e-3, sh("bottomup"))
        add("cube_tie", ("明细表合计 = 玩家收入合计", "Detail total = player revenue total"), v.get("chk.cube_tie"), (v.get("chk.cube_tie") or 0) <= 1e-6 * l2, sh("bottomup"))
        if "rec.n_block" in v:
            def cells_with(flag):
                out = []
                for c in self.td_cells:
                    q = "rec.%s.%s." % (c["r"], c["s"])
                    if (v.get(q + flag) or 0) > 0:
                        out.append("%s/%s (gap %+.0f%%)" % (c["r"], c["s"], 100 * (v.get(q + "gap") or 0)) if flag != "flag_l1"
                                   else "%s/%s (%.3g > %.3g)" % (c["r"], c["s"], v.get(q + "bu") or 0, v.get(q + "l1") or 0))
                return (": " + ", ".join(out[:12]) + (" ..." if len(out) > 12 else "")) if out else ""
            add("rec_block", ("两条主线差距超过阻断阈值的单元数", "Cells with a gap above the block threshold"), v["rec.n_block"], (v["rec.n_block"] or 0) == 0, sh("reconcile") + cells_with("flag_block"))
            notes = {(n.get("region"), n.get("segment")) for n in self.m.get("reconciliation_notes", [])}
            noted = lambda r, s: any(nr in (r, "*") and ns in (s, "*") for nr, ns in notes)
            missing = [c["r"] + "/" + c["s"] for c in self.td_cells
                       if (v.get("rec.%s.%s.flag_warn" % (c["r"], c["s"])) or 0) > 0 and not noted(c["r"], c["s"])]
            add("rec_notes", ("差距超过提示阈值且未写原因的单元", "Cells above the warning threshold without a reason"), len(missing), not missing,
                sh("reconcile") + "; model.reconciliation_notes" + ((": " + ", ".join(missing[:12]) + (" ..." if len(missing) > 12 else "")) if missing else ""), level="warn")
            add("rec_l1", ("当前规模高于潜在规模的单元数", "Cells where current market exceeds potential"), v["rec.n_l1"], (v["rec.n_l1"] or 0) == 0, sh("reconcile") + cells_with("flag_l1"))
        if "chk.sc_order" in v:
            add("sc_order", ("末年 保守 ≤ 中性 ≤ 激进", "Final year conservative <= base <= aggressive"), v["chk.sc_order"], v["chk.sc_order"] == 1, sh("trends"))
            add("sc_y0", ("三情景起点 = 当前规模", "Scenarios start at the current market"), v["chk.sc_y0"], (v["chk.sc_y0"] or 0) <= 1e-6 * l2, sh("trends"))
        if "chk.rr_vs_base" in v:
            x = v["chk.rr_vs_base"] or 0
            add("rr_vs_base", ("中性情景首年增速与已覆盖玩家运行率增速一致（比值 0.67–1.5）", "Base first-year growth consistent with covered players' run-rate (ratio 0.67-1.5)"),
                x, 0.67 <= x <= 1.5, sh("trends") + "; " + sh("players"), level="warn")
        if "chk.fc_l1" in v:
            add("fc_l1", ("激进情景末年超过潜在规模（1 = 是，需解释）", "Aggressive final year above potential (1 = yes, explain)"), v["chk.fc_l1"], v["chk.fc_l1"] == 0, sh("trends"), level="warn")
        if "chk.fc_l1_base" in v:
            add("fc_l1_base", ("中性情景末年超过潜在规模（1 = 是；天花板偏低或中性情景偏乐观，回复里必须说明）", "Base final year above potential (1 = yes; ceiling too low or base too optimistic; must be explained in the reply)"),
                v["chk.fc_l1_base"], v["chk.fc_l1_base"] == 0, sh("trends"), level="warn")
        l2v = v.get("hl.l2_rev") or 0
        if l2v > 0:
            weak = sum(v.get(f"pl.{p}.rev.{self.y0}") or 0 for p in self.pids
                       if getattr(self.nodes.get(f"pl.{p}.rev.{self.y0}"), "status", None) in ("estimated", None))
            add("l2_judgment", ("当前规模中依赖判断假设的部分不超过一半（超过时回复要把可观测核心与归因分层报告）",
                                "Judgment-based share of the current market at most half (if above, report observed core and attributed layers separately)"),
                weak / l2v, weak / l2v <= 0.5, sh("players"), level="warn")
        bl1 = (getattr(self, "bounds", {}) or {}).get("hl.l1_rev") or {}
        if bl1.get("low") is not None and v.get("hl.l2_rev") is not None:
            add("l1_low", ("潜在规模区间下界不低于当前规模", "Potential range low end is not below the current market"), bl1["low"],
                bl1["low"] >= v["hl.l2_rev"], sh("assumptions") + "; " + sh("topdown"), level="warn")
        if "som.rev_share" in v:
            shr = v["som.rev_share"] or 0
            add("som", ("被测公司收入份额在 0–100%", "Subject revenue share within 0-100%"), shr, 0 <= shr <= 1, sh("reconcile"))
        for k in [n for n in v if n.startswith("fs.") and n.endswith(".ratio")]:
            i = int(k.split(".")[1])
            chk = self.m["frontier"]["sanity"][i - 1]
            mx = chk.get("max_ratio")
            if mx is not None:
                add("fs%d" % i, ("前沿一致性：" + str(chk["name"]), "Frontier sanity: " + str(chk["name"])), v[k], (v[k] or 0) <= mx, sh("frontier"), level="warn")
        add("eval", ("计算无错误", "No calculation errors"), len(self.errors), not self.errors, "; ".join(self.errors[:5]))
        self.check_rows = out
        return out


def run(model_or_path):
    model = load_model(model_or_path) if isinstance(model_or_path, (str, Path)) else model_or_path
    eng = Engine(model).build()
    eng.evaluate()
    eng.sensitivity()
    eng.checks()
    return eng


def results_payload(eng: Engine) -> dict:
    """Serializable results for the app and for check_outputs."""
    return {
        "values": eng.values,
        "errors": eng.errors,
        "tornado": eng.tornado,
        "bounds": eng.bounds,
        "checks": eng.check_rows,
        "nodes": {nid: n.text for nid, n in eng.nodes.items() if n.kind != "blank"},
        "blank": [nid for nid, n in eng.nodes.items() if n.kind == "blank"],
        "status": {nid: n.status for nid, n in eng.nodes.items() if n.status},
        "order": eng.order(),
        "inputs": [nid for nid, n in eng.nodes.items() if n.kind == "input"],
        "key_outputs": eng.key_outputs(),
        "players": eng.pids,
        "named_players": eng.named_ids,
        "td_cells": [[c["r"], c["s"], c.get("kind", "units")] for c in eng.td_cells],
        "sc_cells": [list(x) for x in eng.sc_cells],
        "has_users": eng.has_users,
        "mix_block_years": {f"{k[0]}:{k[1]}": v for k, v in eng.mix_block_years.items()},
    }
