#!/usr/bin/env python3
"""Build the formula-linked Excel workbook from model.json.

Usage:
    python build_workbook.py model.json [--out market-model.xlsx]

Every number in the model sheets is either a source fact (03), an editable assumption (04),
a macro data point (05) or a formula that references them. Formula results computed by the
engine are written as cached values so any viewer shows numbers before recalculation; Excel,
WPS and LibreOffice recalculate on open.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import zipfile
from pathlib import Path

try:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:  # pragma: no cover
    print("ERROR: openpyxl is required. Install it with:  python -m pip install openpyxl")
    sys.exit(2)

import sm_expr as X
import sm_model as M
from sm_labels import COLOR_LEGEND, LAYER_DEFS, SHEETS, T

NAVY = "1F3A5F"
HEAD = "DCE6F0"
INPUT_FILL = "EAF2FB"
USER_FILL = "FFF2CC"
BLUE = "0000FF"
GREEN = "00803C"
GREY = "7F7F7F"
FMT = {
    "money": "#,##0.0", "users": "#,##0.0", "pct": "0.0%", "pct2": "0.00%", "x": '0.00"x"', "num": "#,##0.0###",
    "int": "0", "hhi": "#,##0", "pp": '+0.0" pp";-0.0" pp";0.0" pp"', "pct_na": '0.0%;-0.0%;"n/a"', "raw_m": "#,##0.0,,", "raw": "#,##0", "gen": "General", "year": "0",
}


def colname(i):
    return get_column_letter(i)


class Book:
    def __init__(self, eng: M.Engine, lang: str):
        self.eng, self.m, self.lang = eng, eng.m, lang
        self.li = 0 if lang == "zh" else 1
        self.font_name = "Microsoft YaHei" if lang == "zh" else "Arial"
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.ws = {}
        self.coords: dict[str, tuple] = {}
        self.pending = []
        self.views = []
        self.cached = {}
        self.styles = {}
        self.ranges = {"macro": {}, "cube": {}, "td": {}, "sc": {}}
        self.layout = {"macro_sumifs": self._macro_sumifs, "cube_sumifs": self._cube_sumifs,
                       "td_sumifs": self._td_sumifs, "sc_sumifs": self._sc_sumifs}
        self.meta = self.m["meta"]
        self.dimname = {d: {x["id"]: x.get("name", x["id"]) for x in self.m["dimensions"][M.DIM_KEYS[d]]} for d in M.DIMS}
        self.src = {s["id"]: s for s in self.m.get("sources", [])}
        self.asm = {a["id"]: a for a in self.m.get("assumptions", [])}
        self.players = {p["id"]: p for p in self.m.get("players", [])}

    # ------------------------------------------------------------ basics
    def t(self, key, **kw):
        v = T.get(key)
        s = v[self.li] if v else key
        return s.format(**kw) if kw else s

    @property
    def sheet_by_num(self):
        return {v[self.li][:2]: v[self.li] for v in SHEETS.values()}

    def sname(self, key):
        return SHEETS[key][self.li]

    def sheet(self, key):
        if key not in self.ws:
            ws = self.wb.create_sheet(self.sname(key))
            ws.sheet_view.showGridLines = False
            ws.column_dimensions["A"].width = 2
            self.ws[key] = ws
        return self.ws[key]

    def font(self, **kw):
        base = dict(name=self.font_name, size=10)
        base.update(kw)
        return Font(**base)

    def cell(self, key, col, row, value=None, bold=False, color=None, fill=None, fmt=None, wrap=False, align=None, size=10, italic=False):
        ws = self.sheet(key)
        c = ws.cell(row=row, column=col)
        if value is not None:
            c.value = value
        c.font = self.font(bold=bold, color=color, size=size, italic=italic)
        if fill:
            c.fill = PatternFill("solid", fgColor=fill)
        if fmt:
            c.number_format = FMT.get(fmt, fmt)
        c.alignment = Alignment(wrap_text=wrap, horizontal=align, vertical="center")
        return c

    def title(self, key, text, sub=None):
        self.cell(key, 2, 2, text, bold=True, size=14, color=NAVY)
        if sub:
            self.cell(key, 2, 3, sub, color=GREY)

    def section(self, key, row, text, col=2, span=8):
        ws = self.sheet(key)
        for c in range(col, col + span):
            ws.cell(row=row, column=c).fill = PatternFill("solid", fgColor=NAVY)
        self.cell(key, col, row, text, bold=True, color="FFFFFF", fill=NAVY)
        return row + 1

    def header(self, key, row, labels, col=2, wrap=True):
        thin = Side(style="thin", color="B7C4D6")
        for i, lab in enumerate(labels):
            c = self.cell(key, col + i, row, lab, bold=True, fill=HEAD, wrap=wrap, align="center")
            c.border = Border(bottom=thin)
        self.sheet(key).row_dimensions[row].height = 30
        return row + 1

    def widths(self, key, widths, start=2):
        ws = self.sheet(key)
        for i, w in enumerate(widths):
            ws.column_dimensions[colname(start + i)].width = w

    # ------------------------------------------------------------ nodes
    def place(self, key, col, row, nid, fmt="money", hint=None):
        if nid not in self.eng.nodes:
            raise M.ModelError(f"builder: node {nid} does not exist")
        if nid in self.coords:  # already has a home cell: link to it
            self.view(key, col, row, nid, fmt)
            return
        self.coords[nid] = (self.sname(key), col, row)
        self.pending.append((key, col, row, nid, fmt, hint))

    def view(self, key, col, row, expr, fmt="money"):
        self.views.append((key, col, row, expr, fmt))

    def coord_fn(self, nid):
        return self.coords.get(nid)

    def _rng(self, spec, cur):
        sheet, col, r1, r2 = spec
        pre = "" if sheet == cur else f"'{sheet}'!"
        return f"{pre}{colname(col)}{r1}:{colname(col)}{r2}"

    def _macro_sumifs(self, rid, code, y, cur):
        R = self.ranges["macro"]
        return f'SUMIFS({self._rng(R[code], cur)},{self._rng(R["region"], cur)},"{rid}",{self._rng(R["year"], cur)},{y})'

    def _cube_sumifs(self, m, y, region, category, segment, cur):
        R = self.ranges["cube"][m]
        crit = [f'{self._rng(R["year"], cur)},{y}']
        for dim, v in (("region", region), ("category", category), ("segment", segment)):
            if v is not None:
                crit.append(f'{self._rng(R[dim], cur)},"{v}"')
        return f'SUMIFS({self._rng(R["val"], cur)},' + ",".join(crit) + ")"

    def _td_sumifs(self, fld, y, region, segment, cur, units_only=False):
        parts = []
        for kind in ("units", "pool"):
            R = self.ranges["td"].get(kind)
            if not R or fld not in R or (units_only and kind != "units"):
                continue
            crit = [f'{self._rng(R["year"], cur)},{y}']
            if region is not None:
                crit.append(f'{self._rng(R["region"], cur)},"{region}"')
            if segment is not None:
                crit.append(f'{self._rng(R["segment"], cur)},"{segment}"')
            parts.append(f'SUMIFS({self._rng(R[fld], cur)},' + ",".join(crit) + ")")
        return "+".join(parts) if parts else "0"

    def _sc_sumifs(self, case, t, segment, cur):
        R = self.ranges["sc"][case]
        return f'SUMIFS({self._rng(R[t], cur)},{self._rng(R["segment"], cur)},"{segment}")'

    def unplaced_refs(self):
        need = set()
        for key, col, row, nid, fmt, hint in self.pending:
            n = self.eng.nodes[nid]
            if n.ast is not None and n.xl is None:
                need.update(X.refs(n.ast))
        for key, col, row, expr, fmt in self.views:
            need.update(X.refs(X.parse(expr)))
        return sorted(x for x in need if x not in self.coords)

    def finalize(self):
        miss = self.unplaced_refs()
        if miss:
            raise M.ModelError(f"builder: {len(miss)} referenced nodes have no cell: {miss[:30]}")
        for key, col, row, nid, fmt, hint in self.pending:
            n = self.eng.nodes[nid]
            val = self.eng.values.get(nid)
            ws = self.sheet(key)
            c = ws.cell(row=row, column=col)
            c.number_format = FMT.get(fmt, fmt)
            if n.kind == "blank":
                c.font = self.font(color=GREY)
                continue
            if n.kind == "input":
                c.value = val
                if nid in self.asm:
                    c.font = self.font(color=BLUE)
                    c.fill = PatternFill("solid", fgColor=INPUT_FILL)
                elif nid in self.src and self.src[nid].get("fact_type") == "user_input":
                    c.font = self.font(color=BLUE)
                    c.fill = PatternFill("solid", fgColor=USER_FILL)
                elif nid.startswith("mac.") and n.status in ("carried_forward", "carried_back"):
                    c.font = self.font(color=GREY, italic=True)
                else:
                    c.font = self.font()
                continue
            if n.ast[0] == "num":
                c.value = n.ast[1]
                if hint == "input":
                    c.font = self.font(color=BLUE)
                    c.fill = PatternFill("solid", fgColor=INPUT_FILL)
                else:
                    c.font = self.font()
                continue
            if n.xl is not None:
                body = n.xl(self.coord_fn, self.sname(key), self.layout)
            else:
                body = X.to_excel(n.ast, self.coord_fn, self.sname(key))
            c.value = "=" + body
            c.font = self.font(color=GREEN if "!" in body else None)
            if hint == "input":
                c.fill = PatternFill("solid", fgColor=INPUT_FILL)
            self.cached[(self.sname(key), c.coordinate)] = val
        for key, col, row, expr, fmt in self.views:
            ast = X.parse(expr)
            body = X.to_excel(ast, self.coord_fn, self.sname(key))
            ws = self.sheet(key)
            c = ws.cell(row=row, column=col)
            c.value = "=" + body
            c.number_format = FMT.get(fmt, fmt)
            c.font = self.font(color=GREEN if "!" in body else None)
            try:
                v = X.evaluate(ast, lambda k: self.eng.values.get(k) or 0.0)
            except X.EvalError:
                v = None
            self.cached[(self.sname(key), c.coordinate)] = v

    # ------------------------------------------------------------ helpers
    def L(self, zh, en):
        return zh if self.li == 0 else en

    def status_label(self, st):
        return self.t(f"status.{st}") if st else ""

    def dlabel(self, dim):
        return {"region": self.L("地区", "Region"), "category": self.L("品类", "Category"), "segment": self.L("客群", "Segment")}[dim]

    # ------------------------------------------------------------ sheets
    def build(self):
        for k in ("readme", "summary", "scope", "sources", "assumptions", "macro", "players", "bottomup"):
            self.sheet(k)
        if self.eng.td_cells:
            self.sheet("topdown")
        for k in ("reconcile", "structure", "trends"):
            self.sheet(k)
        if (self.m.get("frontier") or {}).get("lenses"):
            self.sheet("frontier")
        self.sheet("competition")
        self.sheet("checks")
        self.s_sources()
        self.s_assumptions()
        self.s_macro()
        self.s_players()
        self.s_bottomup()
        if self.eng.td_cells:
            self.s_topdown()
        self.s_reconcile()
        self.s_structure()
        self.s_trends()
        if (self.m.get("frontier") or {}).get("lenses"):
            self.s_frontier()
        self.s_competition()
        self.s_checks()
        self.s_scope()
        self.s_summary()
        self.s_readme()
        self.finalize()
        self.charts()

    def s_sources(self):
        k = "sources"
        self.title(k, self.t("sec.src"))
        labels = [self.L(*x) for x in [("ID", "ID"), ("指标", "Metric"), ("数值", "Value"), ("单位", "Unit"), ("期间", "Period"),
                                        ("地区", "Geography"), ("来源类型", "Source type"), ("发布者", "Publisher"), ("文档", "Document"),
                                        ("完整 URL", "URL"), ("获取日期", "Retrieved"), ("可信度", "Confidence"), ("事实类型", "Fact type"),
                                        ("说明 / 页码 / 局限", "Notes / page / limits")]]
        r = self.header(k, 4, labels)
        for s in self.m.get("sources", []):
            vals = [s.get("id"), s.get("metric"), None, s.get("unit"), s.get("period"), s.get("geography"), s.get("source_type"),
                    s.get("publisher"), s.get("title"), s.get("url"), s.get("retrieved_at"), s.get("confidence"), s.get("fact_type"), s.get("notes")]
            for i, v in enumerate(vals):
                if i == 2:
                    continue
                c = self.cell(k, 2 + i, r, v, wrap=i in (1, 8, 13))
                if i == 9 and isinstance(v, str) and v.startswith("http"):
                    c.hyperlink = v
                    c.font = self.font(color="1F4E99", underline="single")
            if s["id"] in self.eng.nodes:
                self.place(k, 4, r, s["id"], "num")
            else:
                self.cell(k, 4, r, self.L("见 05_宏观底表", "see 05_Macro"), color=GREY)
            r += 1
        ws = self.sheet(k)
        ws.freeze_panes = "C5"
        ws.auto_filter.ref = f"B4:O{max(5, r - 1)}"
        self.widths(k, [10, 34, 12, 10, 12, 12, 14, 18, 28, 40, 11, 9, 11, 40])

    def s_assumptions(self):
        k = "assumptions"
        self.title(k, self.t("sec.asm"), self.L("改 F 列（点值）即可联动全模型；G、H 列是敏感性分析用的低值和高值。O、P 列为生成时的敏感性快照。",
                                                 "Edit column F (point) to update the whole model; G and H are the low/high values used for sensitivity. O–P are build-time snapshots."))
        labels = [self.L(*x) for x in [("ID", "ID"), ("假设", "Assumption"), ("分组", "Group"), ("类型", "Kind"), ("点值", "Point"), ("低值", "Low"),
                                        ("高值", "High"), ("单位", "Unit"), ("依据", "Rationale"), ("来源 ID", "Source IDs"),
                                        ("必须为真的条件", "Must be true"), ("验证信号与阈值", "Signpost & threshold"), ("影响排名", "Impact rank"),
                                        ("对当前规模影响（低→高）", "Effect on L2 (low→high)"), ("对潜在规模/情景影响（低→高）", "Effect on L1 / scenario (low→high)")]]
        r = self.header(k, 5, labels)
        tor = {x["id"]: x for x in getattr(self.eng, "tornado", [])}
        keys = self.eng.key_outputs()
        for a in self.m.get("assumptions", []):
            pct = "%" in str(a.get("unit", ""))
            fmt = "pct" if pct else "num"
            self.cell(k, 2, r, a["id"], bold=bool(a.get("creative")))
            self.cell(k, 3, r, a.get("name"), wrap=True)
            self.cell(k, 4, r, a.get("group"))
            self.cell(k, 5, r, self.t(f"kind.{a.get('kind')}") if a.get("kind") else "")
            self.place(k, 6, r, a["id"], fmt)
            for col, f in ((7, "low"), (8, "high")):
                if a.get(f) is not None:
                    self.cell(k, col, r, a[f], color=BLUE, fill=INPUT_FILL, fmt=fmt)
            self.cell(k, 9, r, a.get("unit"))
            self.cell(k, 10, r, a.get("rationale"), wrap=True)
            self.cell(k, 11, r, ", ".join(a.get("source_ids") or []))
            self.cell(k, 12, r, a.get("must_be_true"), wrap=True)
            self.cell(k, 13, r, a.get("signpost"), wrap=True)
            tr = tor.get(a["id"])
            if tr:
                self.cell(k, 14, r, tr["rank"], fmt="int", align="center")
                for col, key in ((15, keys[0]), (16, keys[1] if len(keys) > 1 else None)):
                    if key:
                        lo, hi = tr["low"].get(key), tr["high"].get(key)
                        if lo is not None and hi is not None:
                            self.cell(k, col, r, f"{lo:,.1f} → {hi:,.1f}", color=GREY)
            r += 1
        ws = self.sheet(k)
        ws.freeze_panes = "D6"
        ws.auto_filter.ref = f"B5:P{max(6, r - 1)}"
        self.widths(k, [16, 30, 10, 8, 11, 10, 10, 9, 40, 12, 28, 28, 8, 20, 22])

    def s_macro(self):
        k = "macro"
        eng = self.eng
        self.title(k, self.L("宏观与用户基数", "Macro and user bases"),
                   self.L("数值保留原始单位（人、美元）；显示为百万。灰色斜体表示目标年份未发布、沿用了较早年份。",
                          "Values keep original units (persons, US$) and display in millions. Grey italic = carried from an earlier year."))
        defs = eng.macro_defs
        codes = eng.macro_codes
        if not codes:
            self.cell(k, 2, 5, self.L("未加载宏观数据（运行 fetch_macro.py）。", "No macro data loaded (run fetch_macro.py)."), color=GREY)
            return
        sum_codes = [c for c in codes if defs[c].get("agg", "sum") == "sum" or defs[c].get("region_formula")]
        r = self.section(k, 5, self.t("sec.macro_r"), span=3 + len(sum_codes))
        r = self.header(k, r, [self.L("大区", "Region"), self.L("名称", "Name"), self.L("年份", "Year")] + [defs[c]["name"] for c in sum_codes])
        regions = self.m["dimensions"]["regions"]
        for reg in regions:
            for y in eng.hist:
                self.cell(k, 2, r, reg["id"])
                self.cell(k, 3, r, reg.get("name"))
                self.cell(k, 4, r, y, fmt="year")
                for i, c in enumerate(sum_codes):
                    nid = f"macr.{reg['id']}.{c}.{y}"
                    if nid in eng.nodes:
                        uk = defs[c].get("unit_kind")
                        fmt = "raw_m" if uk in ("persons", "money_usd", "count") else ("num" if uk == "percent" else "raw")
                        self.place(k, 5 + i, r, nid, fmt)
                r += 1
        r += 2
        raw_codes = [c for c in codes if defs[c].get("kind") != "derived"]
        der_codes = [c for c in codes if defs[c].get("kind") == "derived"]
        cols = []
        for c in raw_codes:
            cols += [defs[c]["name"], self.L("实际年份", "Actual yr")]
        cols += [defs[c]["name"] for c in der_codes]
        r = self.section(k, r, self.t("sec.macro_c"), span=5 + len(cols))
        r = self.header(k, r, ["ISO3", self.L("国家/地区", "Economy"), self.L("大区", "Region"), self.L("年份", "Year")] + cols)
        r0 = r
        reg_of = {c: reg["id"] for reg in regions for c in reg.get("countries", [])}
        names = self._country_names()
        for iso, rid in eng.macro_countries:
            for y in eng.hist:
                self.cell(k, 2, r, iso)
                self.cell(k, 3, r, names.get(iso, iso))
                self.cell(k, 4, r, rid)
                self.cell(k, 5, r, y, fmt="year")
                col = 6
                for c in raw_codes:
                    nid = f"mac.{iso}.{c}.{y}"
                    uk = defs[c].get("unit_kind")
                    self.place(k, col, r, nid, "raw_m" if uk in ("persons", "money_usd", "count") else "num")
                    row = eng.macro_rows.get((iso, c, y))
                    if row and row.get("actual_year"):
                        self.cell(k, col + 1, r, row["actual_year"], fmt="year", color=GREY if row["actual_year"] != y else None)
                    col += 2
                for c in der_codes:
                    self.place(k, col, r, f"mac.{iso}.{c}.{y}", "raw_m")
                    col += 1
                r += 1
        r1 = r - 1
        sheet = self.sname(k)
        self.ranges["macro"]["region"] = (sheet, 4, r0, r1)
        self.ranges["macro"]["year"] = (sheet, 5, r0, r1)
        col = 6
        for c in raw_codes:
            self.ranges["macro"][c] = (sheet, col, r0, r1)
            col += 2
        for c in der_codes:
            self.ranges["macro"][c] = (sheet, col, r0, r1)
            col += 1
        ws = self.sheet(k)
        ws.freeze_panes = "F6"
        self.widths(k, [8, 22, 8, 7] + [14, 8] * len(raw_codes) + [14] * len(der_codes))
        for i in range(len(sum_codes)):
            ws.column_dimensions[colname(5 + i)].width = max(ws.column_dimensions[colname(5 + i)].width or 0, 14)

    def _country_names(self):
        try:
            import json
            reg = json.loads((M.SKILL_DIR / "assets" / "regions.json").read_text(encoding="utf-8"))
            key = "name_zh" if self.li == 0 else "name_en"
            return {k: v[key] for k, v in reg["countries"].items()}
        except Exception:
            return {}

    def s_players(self):
        k = "players"
        eng = self.eng
        self.title(k, self.L("玩家", "Players"), self.L(f"金额：{self.meta.get('money_unit')}；用户：{self.meta.get('user_unit')}",
                                                         f"Money: {self.meta.get('money_unit')}; users: {self.meta.get('user_unit')}"))
        r = self.section(k, 5, self.t("sec.roster"), span=12)
        r = self.header(k, r, [self.L(*x) for x in [("ID", "ID"), ("名称", "Name"), ("所属集团", "Group"), ("类型", "Type"), ("总部", "HQ"),
                                                     ("成立", "Founded"), ("进入年份", "Entry year"), ("融资额", "Funding"), ("最近估值", "Valuation"),
                                                     ("纳入理由", "Why included"), ("分摊依据", "Split basis"), ("说明", "Notes")]])
        for pid in eng.pids:
            p = self.players[pid]
            basis = "; ".join(f"{self.dlabel(d)}: {v}" for d, v in (p.get("mix_basis") or {}).items())
            vals = [pid, p.get("name"), p.get("group"), self.t(f"ptype.{p.get('type')}"), p.get("hq"), p.get("founded"), p.get("entry_year"),
                    p.get("funding"), p.get("valuation"), p.get("inclusion_reason"), basis, p.get("notes")]
            for i, v in enumerate(vals):
                self.cell(k, 2 + i, r, v, wrap=i in (9, 10, 11))
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.screened"), span=4)
        r = self.header(k, r, [self.L("名称", "Name"), self.L("排除理由", "Reason")])
        for x in self.m.get("screened_out", []):
            self.cell(k, 2, r, x.get("name"))
            self.cell(k, 3, r, x.get("reason"), wrap=True)
            r += 1
        years = list(eng.hist) + ([int(eng.run_rate_year)] if eng.run_rate_year else [])
        ylab = [str(y) if y != eng.run_rate_year else f"{y} {self.t('status.run_rate')}" for y in years]
        self.series_rows = {}
        for m, sec, fmt in (("rev", "sec.rev", "money"), ("users", "sec.users", "users"), ("pay", "sec.pay", "users")):
            if m != "rev" and not eng.has_users[m]:
                continue
            r += 1
            r = self.section(k, r, self.t(sec), span=3 + 2 * len(years))
            r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + ylab + [self.L(f"{y} 状态", f"{y} status") for y in ylab] + [self.L("说明", "Notes")])
            first = r
            for pid in eng.pids:
                self.cell(k, 2, r, pid)
                self.cell(k, 3, r, self.players[pid].get("name"))
                notes = []
                for i, y in enumerate(years):
                    nid = f"pl.{pid}.{m}.{y}"
                    if nid in eng.nodes:
                        self.place(k, 4 + i, r, nid, fmt)
                        n = eng.nodes[nid]
                        self.cell(k, 4 + len(years) + i, r, self.status_label(n.status), color=GREY, align="center")
                        if n.note:
                            notes.append(f"{y}: {n.note}")
                self.cell(k, 4 + 2 * len(years), r, "; ".join(notes), wrap=True)
                r += 1
            self.series_rows[m] = (first, r - 1, years)
            if m == "rev":
                self.cell(k, 3, r, self.L("合计", "Total"), bold=True)
                for i, y in enumerate(years):
                    if y in eng.hist:
                        self.place(k, 4 + i, r, f"plsum.rev.{y}", "money")
                    elif f"rr.rev.total" in eng.nodes:
                        self.place(k, 4 + i, r, "rr.rev.total", "money")
                r += 1
            elif m == "users" and eng.has_users["users"]:
                self.cell(k, 3, r, self.L("合计（不去重）", "Total (not de-duplicated)"), bold=True)
                for i, y in enumerate(years):
                    if y in eng.hist:
                        self.place(k, 4 + i, r, f"plsum.users.{y}", "users")
                r += 1
        ws = self.sheet(k)
        ws.freeze_panes = "D5"
        self.widths(k, [8, 22, 14, 14] + [11] * (2 * len(years)) + [36])
        ws.column_dimensions["K"].width = max(ws.column_dimensions["K"].width or 0, 30)

    def s_bottomup(self):
        k = "bottomup"
        eng = self.eng
        self.title(k, self.L("自下而上：玩家收入分摊到地区、品类、客群", "Bottom-up: player revenue split by region, category, segment"),
                   self.L("每行分摊比例合计应为 100%；默认三个维度相互独立分摊，有联合披露的玩家可单独设置年份。",
                          "Each row should sum to 100%. Splits are independent across dimensions unless year-specific values are given."))
        r = 5
        for prefix, dim, y in eng.mix_blocks:
            members = eng.dims[dim]
            if prefix == "mix":
                title = self.t("sec.mix", dim=self.dlabel(dim)) if y is None else self.t("sec.mixy", dim=self.dlabel(dim), year=y)
            else:
                title = self.t("sec.umix", dim=self.dlabel(dim)) if y is None else self.t("sec.umixy", dim=self.dlabel(dim), year=y)
            r = self.section(k, r, title, span=3 + len(members) + 2)
            r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + [self.dimname[dim][mm] for mm in members] + [self.L("合计", "Sum"), self.L("偏差", "Deviation")])
            for pid in eng.pids:
                self.cell(k, 2, r, pid)
                self.cell(k, 3, r, self.players[pid].get("name"))
                for i, mm in enumerate(members):
                    nid = f"{prefix}.{dim}.{pid}.{mm}" if y is None else f"{prefix}y.{dim}.{y}.{pid}.{mm}"
                    self.place(k, 4 + i, r, nid, "pct", hint="input")
                sid = f"{prefix}sum.{dim}.{pid}" if y is None else f"{prefix}ysum.{dim}.{y}.{pid}"
                did = f"{prefix}dev.{dim}.{pid}" if y is None else f"{prefix}ydev.{dim}.{y}.{pid}"
                self.place(k, 4 + len(members), r, sid, "pct")
                self.place(k, 5 + len(members), r, did, "pct2")
                r += 1
            self.cell(k, 3 + len(members) + 1, r, self.L("最大偏差", "Max deviation"), bold=True)
            self.place(k, 5 + len(members), r, f"chk.mixblk.{prefix}.{dim}.{'d' if y is None else y}", "pct2")
            r += 2
        for m, sec in (("rev", "sec.cube_rev"), ("users", "sec.cube_users")):
            if m == "users" and not eng.has_users["users"]:
                continue
            r = self.section(k, r, self.t(sec), span=9)
            r = self.header(k, r, [self.L("年份", "Year"), self.L("地区", "Region"), self.L("地区名", "Region name"), self.L("品类", "Category"),
                                   self.L("品类名", "Category name"), self.L("客群", "Segment"), self.L("客群名", "Segment name"),
                                   self.L(f"值（{self.meta.get('money_unit') if m == 'rev' else self.meta.get('user_unit')}）", "Value")])
            r0 = r
            for y in eng.hist:
                for rg in eng.dims["region"]:
                    for c in eng.dims["category"]:
                        for s in eng.dims["segment"]:
                            self.cell(k, 2, r, y, fmt="year")
                            self.cell(k, 3, r, rg)
                            self.cell(k, 4, r, self.dimname["region"][rg])
                            self.cell(k, 5, r, c)
                            self.cell(k, 6, r, self.dimname["category"][c])
                            self.cell(k, 7, r, s)
                            self.cell(k, 8, r, self.dimname["segment"][s])
                            self.place(k, 9, r, f"cube.{m}.{y}.{rg}.{c}.{s}", "money" if m == "rev" else "users")
                            r += 1
            sheet = self.sname(k)
            self.ranges["cube"][m] = {"year": (sheet, 2, r0, r - 1), "region": (sheet, 3, r0, r - 1), "category": (sheet, 5, r0, r - 1),
                                      "segment": (sheet, 7, r0, r - 1), "val": (sheet, 9, r0, r - 1)}
            r += 2
            S = eng.dims["segment"]
            r = self.section(k, r, self.L("地区 × 客群汇总（用于两条主线对账与情景起点）", "Region x segment totals (for reconciliation and scenario start)")
                             + ("" if m == "rev" else self.L("：用户", ": users")), span=3 + len(S))
            r = self.header(k, r, [self.L("年份", "Year"), self.L("地区", "Region"), self.L("地区名", "Region name")] + [self.dimname["segment"][x] for x in S])
            for y in eng.hist:
                for rg in eng.dims["region"]:
                    self.cell(k, 2, r, y, fmt="year")
                    self.cell(k, 3, r, rg)
                    self.cell(k, 4, r, self.dimname["region"][rg])
                    for i, x in enumerate(S):
                        self.place(k, 5 + i, r, f"burs.{m}.{rg}.{x}.{y}", "money" if m == "rev" else "users")
                    r += 1
            r += 2
        ws = self.sheet(k)
        n = max([len(eng.dims[d]) for d in M.DIMS])
        self.widths(k, [8, 18] + [10] * (n + 2))
        ws.column_dimensions["D"].width = 14
        ws.column_dimensions["F"].width = 14
        ws.column_dimensions["H"].width = 14
        ws.column_dimensions["I"].width = 12

    def s_topdown(self):
        k = "topdown"
        eng = self.eng
        self.title(k, self.L("自上而下：需求侧梯子", "Top-down: demand ladder"),
                   self.L("现值一套算需求侧当前规模，用来和自下而上对账；天花板一套算潜在规模（L1）。",
                          "Current rates give the demand-side current market (reconciled with bottom-up); ceiling rates give potential (L1)."))
        units = [c for c in eng.td_cells if c.get("kind", "units") == "units"]
        pool = [c for c in eng.td_cells if c.get("kind") == "pool"]
        r = 5
        sheet = self.sname(k)
        U, P = self.meta.get("user_unit"), self.meta.get("money_unit")
        if units:
            flds = [("base", f"基数（{U}）", f"Base ({U})", "users"), ("need_rate", "需求率", "Need rate", "pct"),
                    ("need_users", f"需求人群 L1（{U}）", f"With need L1 ({U})", "users"), ("active_rate", "使用率（现值）", "Usage rate", "pct"),
                    ("active_users", f"活跃用户（{U}）", f"Active ({U})", "users"), ("pay_rate", "付费率（现值）", "Paying rate", "pct"),
                    ("pay_users", f"付费用户（{U}）", f"Paying ({U})", "users"), ("arppu", "ARPPU（现值，年）", "ARPPU (annual)", "num"),
                    ("rev_cur", f"需求侧当前收入（{P}）", f"Demand-side current ({P})", "money"), ("active_ceil", "使用率天花板", "Usage ceiling", "pct"),
                    ("pay_ceil", "付费率天花板", "Paying ceiling", "pct"), ("arppu_ceil", "ARPPU 天花板", "ARPPU ceiling", "num"),
                    ("l1_pay_users", f"潜在付费用户（{U}）", f"Potential payers ({U})", "users"), ("l1_rev", f"潜在收入 L1（{P}）", f"Potential L1 ({P})", "money")]
            r = self.section(k, r, self.t("sec.td_units"), span=5 + len(flds))
            r = self.header(k, r, [self.L("年份", "Year"), self.L("地区", "Region"), self.L("地区名", "Name"), self.L("客群", "Segment"),
                                   self.L("客群名", "Name")] + [self.L(z, e) for _, z, e, _ in flds])
            r0 = r
            for y in eng.hist:
                for c in units:
                    self.cell(k, 2, r, y, fmt="year")
                    self.cell(k, 3, r, c["r"])
                    self.cell(k, 4, r, self.dimname["region"][c["r"]])
                    self.cell(k, 5, r, c["s"])
                    self.cell(k, 6, r, self.dimname["segment"][c["s"]])
                    for i, (f, _, _, fmt) in enumerate(flds):
                        self.place(k, 7 + i, r, f"td.{c['r']}.{c['s']}.{y}.{f}", fmt)
                    r += 1
            R = {"year": (sheet, 2, r0, r - 1), "region": (sheet, 3, r0, r - 1), "segment": (sheet, 5, r0, r - 1)}
            for i, (f, _, _, _) in enumerate(flds):
                R[f] = (sheet, 7 + i, r0, r - 1)
            self.ranges["td"]["units"] = R
            r += 2
        if pool:
            flds = [("base", f"支出池（{P}）", f"Spend pool ({P})", "money"), ("share_cur", "当前占比", "Current share", "pct"),
                    ("rev_cur", f"需求侧当前收入（{P}）", f"Demand-side current ({P})", "money"), ("share_ceil", "占比天花板", "Ceiling share", "pct"),
                    ("l1_rev", f"潜在收入 L1（{P}）", f"Potential L1 ({P})", "money"), ("need_users", f"潜在客户（{U}）", f"Potential customers ({U})", "users"),
                    ("active_users", f"当前客户（{U}）", f"Current customers ({U})", "users"), ("pay_users", f"付费客户（{U}）", f"Paying customers ({U})", "users"),
                    ("l1_pay_users", f"潜在付费客户（{U}）", f"Potential paying customers ({U})", "users")]
            r = self.section(k, r, self.t("sec.td_pool"), span=5 + len(flds))
            r = self.header(k, r, [self.L("年份", "Year"), self.L("地区", "Region"), self.L("地区名", "Name"), self.L("客群", "Segment"),
                                   self.L("客群名", "Name")] + [self.L(z, e) for _, z, e, _ in flds])
            r0 = r
            for y in eng.hist:
                for c in pool:
                    self.cell(k, 2, r, y, fmt="year")
                    self.cell(k, 3, r, c["r"])
                    self.cell(k, 4, r, self.dimname["region"][c["r"]])
                    self.cell(k, 5, r, c["s"])
                    self.cell(k, 6, r, self.dimname["segment"][c["s"]])
                    for i, (f, _, _, fmt) in enumerate(flds):
                        self.place(k, 7 + i, r, f"td.{c['r']}.{c['s']}.{y}.{f}", fmt)
                    r += 1
            R = {"year": (sheet, 2, r0, r - 1), "region": (sheet, 3, r0, r - 1), "segment": (sheet, 5, r0, r - 1)}
            for i, (f, _, _, _) in enumerate(flds):
                R[f] = (sheet, 7 + i, r0, r - 1)
            self.ranges["td"]["pool"] = R
            r += 2
        # totals
        tf = [("need_users", "需求人群 L1", "With need L1", "users"), ("active_users", "活跃用户", "Active users", "users"),
              ("pay_users", "付费用户", "Paying users", "users"), ("rev_cur", "需求侧当前收入", "Demand-side current", "money"),
              ("l1_pay_users", "潜在付费用户", "Potential payers", "users"), ("l1_rev", "潜在收入 L1", "Potential L1", "money")]
        r = self.section(k, r, self.t("sec.td_tot"), span=1 + len(tf))
        r = self.header(k, r, [self.L("年份", "Year")] + [self.L(z, e) for _, z, e, _ in tf])
        for y in eng.hist:
            self.cell(k, 2, r, y, fmt="year")
            for i, (f, _, _, fmt) in enumerate(tf):
                nid = f"tdt.{f}.{y}"
                self.place(k, 3 + i, r, nid, fmt)
                eng.nodes[nid].xl = (lambda f=f, y=y: (lambda coords, cur, layout: layout["td_sumifs"](f, y, None, None, cur)))()
            r += 1
        r += 1
        segf = [("base", "基数 L0", "Base L0", "users"), ("need_users", "需求人群 L1", "With need L1", "users"), ("active_users", "活跃用户", "Active", "users"),
                ("pay_users", "付费用户", "Paying", "users"), ("rev_cur", "需求侧当前收入", "Demand-side current", "money"), ("l1_rev", "潜在收入 L1", "Potential L1", "money")]
        r = self.section(k, r, self.t("sec.td_seg") + f"（{eng.y0}）", span=2 + len(segf))
        r = self.header(k, r, [self.L("客群", "Segment"), self.L("名称", "Name")] + [self.L(z, e) for _, z, e, _ in segf])
        for s in eng.dims["segment"]:
            if not any(f"tds.{f}.{s}.{eng.y0}" in eng.nodes for f, *_ in segf):
                continue
            self.cell(k, 2, r, s)
            self.cell(k, 3, r, self.dimname["segment"][s])
            for i, (f, _, _, fmt) in enumerate(segf):
                nid = f"tds.{f}.{s}.{eng.y0}"
                if nid in eng.nodes:
                    self.place(k, 4 + i, r, nid, fmt)
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.td_reg") + f"（{eng.y0}）", span=4)
        r = self.header(k, r, [self.L("地区", "Region"), self.L("名称", "Name"), self.L("需求侧当前收入", "Demand-side current"), self.L("潜在收入 L1", "Potential L1")])
        for rg in eng.dims["region"]:
            if f"tdr.rev_cur.{rg}.{eng.y0}" not in eng.nodes:
                continue
            self.cell(k, 2, r, rg)
            self.cell(k, 3, r, self.dimname["region"][rg])
            self.place(k, 4, r, f"tdr.rev_cur.{rg}.{eng.y0}", "money")
            self.place(k, 5, r, f"tdr.l1_rev.{rg}.{eng.y0}", "money")
            r += 1
        # place remaining tds/tdr nodes for other years (needed by app only; keep them in a compact block)
        r += 1
        extra = [nid for nid in eng.nodes if (nid.startswith("tds.") or nid.startswith("tdr.")) and nid not in self.coords]
        if extra:
            r = self.section(k, r, self.L("其他年份的按客群、按地区合计", "Segment and region totals for other years"), span=3)
            r = self.header(k, r, [self.L("项目", "Item"), self.L("值", "Value")])
            for nid in extra:
                self.cell(k, 2, r, nid, color=GREY)
                self.place(k, 3, r, nid, "money" if ("rev" in nid) else "users")
                r += 1
        ws = self.sheet(k)
        ws.freeze_panes = "G7"
        self.widths(k, [8, 8, 12, 8, 12] + [12] * 14)

    def s_reconcile(self):
        k = "reconcile"
        eng = self.eng
        y0 = eng.y0
        self.title(k, self.L("勾稽：两条主线、三层规模、校准", "Reconciliation: two lines, three layers, calibration"))
        r = 5
        if eng.td_cells:
            warn, block = eng.rec_thresholds
            r = self.section(k, r, self.t("sec.rec", y0=y0), span=12)
            self.cell(k, 2, r, self.L(f"差距超过 {warn:.0%} 必须写原因；超过 {block:.0%} 必须先修正口径。",
                                      f"Gaps above {warn:.0%} need a reason; above {block:.0%} fix the definition first."), color=GREY)
            r += 1
            r = self.header(k, r, [self.L(*x) for x in [("地区", "Region"), ("客群", "Segment"), ("自下而上 L2", "Bottom-up L2"), ("需求侧当前", "Demand-side current"),
                                                         ("差距", "Gap"), ("潜在 L1", "Potential L1"), ("渗透率", "Penetration"), ("超阻断", "Over block"),
                                                         ("超提示", "Over warn"), ("当前>潜在", "L2>L1"), ("原因说明", "Explanation")]])
            rn = self.m.get("reconciliation_notes", [])
            note_for = lambda r, s: "; ".join(n.get("note", "") for n in rn if n.get("region") in (r, "*") and n.get("segment") in (s, "*"))
            for c in eng.td_cells:
                p = f"rec.{c['r']}.{c['s']}."
                self.cell(k, 2, r, self.dimname["region"][c["r"]])
                self.cell(k, 3, r, self.dimname["segment"][c["s"]])
                for i, (f, fmt) in enumerate((("bu", "money"), ("td", "money"), ("gap", "pct"), ("l1", "money"), ("pen", "pct"),
                                              ("flag_block", "int"), ("flag_warn", "int"), ("flag_l1", "int"))):
                    self.place(k, 4 + i, r, p + f, fmt)
                self.cell(k, 12, r, note_for(c["r"], c["s"]), wrap=True)
                r += 1
            self.cell(k, 3, r, self.L("合计（有需求侧的单元）", "Total (cells with demand side)"), bold=True)
            self.place(k, 4, r, "rec.bu_cov", "money")
            self.place(k, 5, r, "rec.td", "money")
            self.place(k, 6, r, "rec.gap", "pct")
            self.place(k, 9, r, "rec.n_block", "int")
            self.place(k, 10, r, "rec.n_warn", "int")
            self.place(k, 11, r, "rec.n_l1", "int")
            r += 1
            self.cell(k, 3, r, self.L("未被需求侧覆盖的当前规模", "Current market outside demand-side cells"))
            self.place(k, 4, r, "rec.uncovered", "money")
            r += 2
        r = self.section(k, r, self.t("sec.layers_sum", y0=y0), span=5)
        r = self.header(k, r, [self.L("层级", "Layer"), self.L(f"用户口径（{self.meta.get('user_unit')}）", "Users"),
                               self.L(f"收入口径（{self.meta.get('money_unit')}）", "Revenue"), self.L("说明", "Note")])
        rows = []
        if eng.td_cells:
            rows.append(("L0", self.L("可触达基数（按客群见 08）", "Reachable base (by segment in 08)"), None, None))
            rows.append(("L1", self.L("潜在规模（TAM）", "Potential (TAM)"), "hl.l1_users", "hl.l1_rev" if "hl.l1_rev" in eng.nodes else None))
            rows.append(("L1'", self.L("潜在付费用户", "Potential payers"), "hl.l1_pay_users", None))
            rows.append(("L2", self.L("当前规模：需求侧活跃 / 自下而上收入", "Current: demand-side active / bottom-up revenue"), "hl.active_users", "hl.l2_rev"))
            rows.append(("L2'", self.L("需求侧付费用户 / 需求侧当前收入", "Demand-side payers / demand-side revenue"), "hl.pay_users", "hl.td_rev"))
        else:
            rows.append(("L1", self.L("潜在规模（TAM）", "Potential (TAM)"), None, "hl.l1_rev" if "hl.l1_rev" in eng.nodes else None))
            rows.append(("L2", self.L("当前规模（自下而上）", "Current (bottom-up)"), None, "hl.l2_rev"))
        if eng.has_users["users"]:
            rows.append(("Σ", self.L("玩家用户加总（不去重）", "Player users summed (not de-duplicated)"), "hl.player_users", None))
        if "sam.rev" in eng.nodes:
            rows.append(("L3", self.L("SAM（被测公司可服务的当前规模）", "SAM (serviceable current market)"),
                         "sam.active_users" if "sam.active_users" in eng.nodes else None, "sam.rev"))
            rows.append(("L4", self.L("被测公司", "Subject company"), "som.users" if "som.users" in eng.nodes else None,
                         "som.rev" if "som.rev" in eng.nodes else None))
        for lab, note, u, v in rows:
            self.cell(k, 2, r, lab, bold=True)
            if u:
                self.place(k, 3, r, u, "users")
            if v:
                self.place(k, 4, r, v, "money")
            self.cell(k, 5, r, note)
            self.sheet(k).merge_cells(start_row=r, start_column=5, end_row=r, end_column=11)
            r += 1
        for lab, nid, fmt in ((self.L("渗透率（收入）= L2 ÷ L1", "Penetration (revenue) = L2 / L1"), "hl.pen_rev", "pct"),
                              (self.L("渗透率（用户）= 活跃 ÷ 需求人群", "Penetration (users) = active / with need"), "hl.pen_users", "pct"),
                              (self.L("多产品使用系数 = 玩家用户加总 ÷ 去重活跃用户", "Multi-homing = player users / de-duplicated active"), "hl.multihoming", "x"),
                              (self.L("被测公司收入份额 = 公司收入 ÷ SAM", "Subject revenue share = revenue / SAM"), "som.rev_share", "pct"),
                              (self.L("被测公司用户份额", "Subject user share"), "som.user_share", "pct")):
            if nid in eng.nodes:
                self.cell(k, 2, r, lab)
                self.place(k, 4, r, nid, fmt)
                r += 1
        r += 1
        cal = self.m.get("calibration") or {}
        if cal.get("leader_checks"):
            r = self.section(k, r, self.t("sec.leader"), span=10)
            r = self.header(k, r, [self.L(*x) for x in [("名称", "Name"), ("相关收入", "Relevant revenue"), ("份额点值", "Share point"), ("份额低", "Share low"),
                                                         ("份额高", "Share high"), ("倒推市场", "Implied market"), ("倒推低", "Implied low"),
                                                         ("倒推高", "Implied high"), ("÷ 当前规模", "÷ current market"), ("说明", "Note")]])
            for i, lc in enumerate(cal["leader_checks"], start=1):
                p = f"lc.{i}."
                self.cell(k, 2, r, lc.get("name"))
                for j, (f, fmt) in enumerate((("rev", "money"), ("share_point", "pct"), ("share_low", "pct"), ("share_high", "pct"),
                                              ("point", "money"), ("low", "money"), ("high", "money"), ("ratio", "x"))):
                    self.place(k, 3 + j, r, p + f, fmt)
                self.cell(k, 11, r, lc.get("note"), wrap=True)
                r += 1
            r += 1
        if cal.get("external"):
            r = self.section(k, r, self.t("sec.ext"), span=6)
            r = self.header(k, r, [self.L("名称", "Name"), self.L("数值", "Value"), self.L("÷ 当前规模", "÷ current market"), self.L("口径说明", "Definition")])
            for i, ex in enumerate(cal["external"], start=1):
                self.cell(k, 2, r, ex.get("name"))
                self.place(k, 3, r, f"ext.{i}.value", "money")
                self.place(k, 4, r, f"ext.{i}.ratio", "x")
                self.cell(k, 5, r, ex.get("definition"), wrap=True)
                r += 1
            r += 1
        sub = self.m.get("subject")
        if sub and "sam.rev" in eng.nodes:
            r = self.section(k, r, self.t("sec.sam"), span=4)
            f = sub.get("sam") or {}
            desc = "; ".join(f"{self.dlabel(d)}: {', '.join(self.dimname[d][x] for x in (f.get(M.DIM_KEYS[d]) or eng.dims[d]))}" for d in M.DIMS)
            self.cell(k, 2, r, sub.get("name"), bold=True)
            self.cell(k, 3, r, desc, wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=3, end_row=r, end_column=11)
            self.sheet(k).row_dimensions[r].height = 32
            r += 1
            for lab, nid, fmt in ((self.L("SAM（当前规模口径）", "SAM (current)"), "sam.rev", "money"),
                                  (self.L("SAM（潜在规模口径）", "SAM (potential)"), "sam.l1_rev", "money"),
                                  (self.L("被测公司收入", "Subject revenue"), "som.rev", "money"),
                                  (self.L("占 SAM", "Share of SAM"), "som.rev_share", "pct"),
                                  (self.L("占全部当前规模", "Share of current market"), "som.rev_share_l2", "pct")):
                if nid in eng.nodes and nid not in self.coords:
                    self.cell(k, 2, r, lab)
                    self.place(k, 3, r, nid, fmt)
                    r += 1
        # remaining helper nodes
        helper = {"sam.l1_rev_rs": self.L("辅助：SAM 地区与客群范围内的潜在规模", "Helper: potential market within SAM regions and segments"),
                  "sam.cat_share": self.L("辅助：SAM 品类在当前规模中的占比", "Helper: SAM categories' share of current market"),
                  "hl.l1_rev_td": self.L("辅助：需求侧潜在规模（自上而下合计）", "Helper: demand-side potential (top-down total)")}
        for nid in ("sam.l1_rev_rs", "sam.cat_share", "hl.l1_rev_td"):
            if nid in eng.nodes and nid not in self.coords:
                self.cell(k, 2, r, helper[nid], color=GREY)
                self.place(k, 3, r, nid, "pct" if "share" in nid else "money")
                r += 1
        self.widths(k, [16, 16, 14, 14, 12, 14, 12, 10, 10, 10, 40])

    def s_structure(self):
        k = "structure"
        eng = self.eng
        y0, yf = eng.y0, eng.y_first
        H = eng.hist
        self.title(k, self.L("结构与集中度", "Structure and concentration"), self.L(f"收入单位：{self.meta.get('money_unit')}", f"Money: {self.meta.get('money_unit')}"))
        r = 5
        self.dim_rows = {}
        for dim in M.DIMS:
            r = self.section(k, r, self.t("sec.by", dim=self.dlabel(dim)), span=3 + len(H) + 2)
            r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + [str(y) for y in H] + [self.L(f"{y0} 占比", f"{y0} share"), self.L(f"CAGR {yf}–{y0}", f"CAGR {yf}–{y0}")])
            first = r
            for mm in eng.dims[dim]:
                self.cell(k, 2, r, mm)
                self.cell(k, 3, r, self.dimname[dim][mm])
                for i, y in enumerate(H):
                    self.place(k, 4 + i, r, f"piv.rev.{dim}.{mm}.{y}", "money")
                self.view(k, 4 + len(H), r, f"DIV0(piv.rev.{dim}.{mm}.{y0},piv.rev.total.{y0})", "pct")
                self.place(k, 5 + len(H), r, f"dcagr.{dim}.{mm}", "pct")
                r += 1
            self.dim_rows[dim] = (first, r - 1)
            self.cell(k, 3, r, self.L("合计", "Total"), bold=True)
            for i, y in enumerate(H):
                if dim == "region":
                    self.place(k, 4 + i, r, f"piv.rev.total.{y}", "money")
                else:
                    self.view(k, 4 + i, r, f"piv.rev.total.{y}", "money")
            r += 2
        if eng.has_users["users"]:
            for dim in M.DIMS:
                r = self.section(k, r, self.t("sec.by", dim=self.dlabel(dim)) + self.L("（玩家用户加总，不去重）", " (player users, not de-duplicated)"), span=2 + len(H))
                r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + [str(y) for y in H])
                for mm in eng.dims[dim]:
                    self.cell(k, 2, r, mm)
                    self.cell(k, 3, r, self.dimname[dim][mm])
                    for i, y in enumerate(H):
                        self.place(k, 4 + i, r, f"piv.users.{dim}.{mm}.{y}", "users")
                    r += 1
                if dim == "region":
                    self.cell(k, 3, r, self.L("合计", "Total"), bold=True)
                    for i, y in enumerate(H):
                        self.place(k, 4 + i, r, f"piv.users.total.{y}", "users")
                    r += 1
                r += 1
        C = eng.dims["category"]
        r = self.section(k, r, self.t("sec.x2", y0=y0), span=2 + len(C))
        r = self.header(k, r, [self.L("地区", "Region"), self.L("名称", "Name")] + [self.dimname["category"][c] for c in C])
        for rg in eng.dims["region"]:
            self.cell(k, 2, r, rg)
            self.cell(k, 3, r, self.dimname["region"][rg])
            for i, c in enumerate(C):
                self.place(k, 4 + i, r, f"x2.rev.{rg}.{c}", "money")
            r += 1
        r += 1
        if eng.has_users["users"]:
            r = self.section(k, r, self.t("sec.x2", y0=y0).replace(self.L("收入", "revenue"), self.L("用户", "users")), span=2 + len(C))
            r = self.header(k, r, [self.L("地区", "Region"), self.L("名称", "Name")] + [self.dimname["category"][c] for c in C])
            for rg in eng.dims["region"]:
                self.cell(k, 2, r, rg)
                self.cell(k, 3, r, self.dimname["region"][rg])
                for i, c in enumerate(C):
                    self.place(k, 4 + i, r, f"x2.users.{rg}.{c}", "users")
                r += 1
            r += 1
        # player shares
        r = self.section(k, r, self.t("sec.pshare"), span=6 + 2 * len(H))
        hdr = [self.L("ID", "ID"), self.L("名称", "Name"), self.L(f"{y0} 收入", f"{y0} revenue")] + [self.L(f"{y} 份额", f"{y} share") for y in H]
        hdr += [self.L(f"份额变化 {yf}→{y0}", f"Share change {yf}→{y0}"), self.L("收入 CAGR", "Revenue CAGR"), self.L("老玩家增量", "Incumbent Δ"),
                self.L("新进入者贡献", "Entrant contribution")]
        if eng.has_users["users"]:
            hdr += [self.L(f"{y0} 用户份额", f"{y0} user share")]
        r = self.header(k, r, hdr)
        first = r
        for pid in eng.pids:
            self.cell(k, 2, r, pid)
            self.cell(k, 3, r, self.players[pid].get("name"), italic=pid not in eng.named_ids)
            self.view(k, 4, r, f"pl.{pid}.rev.{y0}", "money")
            for i, y in enumerate(H):
                self.place(k, 5 + i, r, f"shr.rev.{pid}.{y}", "pct")
            col = 5 + len(H)
            self.view(k, col, r, f"shr.rev.{pid}.{y0}-shr.rev.{pid}.{yf}", "pct")
            self.place(k, col + 1, r, f"pcagr.{pid}", "pct_na")
            self.place(k, col + 2, r, f"gd.inc.{pid}", "money")
            self.place(k, col + 3, r, f"gd.ent.{pid}", "money")
            if eng.has_users["users"]:
                for y in H:
                    if y != y0:
                        continue
                    self.place(k, col + 4, r, f"shr.users.{pid}.{y0}", "pct")
            r += 1
        r += 1
        if eng.has_users["users"]:
            # other-year user shares (app uses them); compact block
            r = self.section(k, r, self.L("玩家用户份额（各年）", "Player user share (all years)"), span=2 + len(H))
            r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + [str(y) for y in H])
            for pid in eng.pids:
                self.cell(k, 2, r, pid)
                self.cell(k, 3, r, self.players[pid].get("name"))
                for i, y in enumerate(H):
                    if f"shr.users.{pid}.{y}" not in self.coords:
                        self.place(k, 4 + i, r, f"shr.users.{pid}.{y}", "pct")
                r += 1
            r += 1
        r = self.section(k, r, self.t("sec.conc"), span=1 + len(H))
        r = self.header(k, r, [self.L("指标", "Metric")] + [str(y) for y in H])
        for kk, lab, fmt in (("cr3", "CR3", "pct"), ("cr5", "CR5", "pct"), ("hhi", "HHI", "hhi")):
            self.cell(k, 2, r, lab)
            for i, y in enumerate(H):
                self.place(k, 3 + i, r, f"conc.{kk}.{y}", fmt)
            r += 1
        self.cell(k, 2, r, self.L("YoY 增速", "YoY growth"))
        for i, y in enumerate(H[1:], start=1):
            self.place(k, 3 + i, r, f"yoy.rev.{y}", "pct")
        r += 1
        self.cell(k, 2, r, self.L("长尾组件不计入 CR 与 HHI。", "Long-tail components are excluded from CR and HHI."), color=GREY)
        r += 2
        r = self.section(k, r, self.t("sec.gd", yf=yf, y0=y0), span=3)
        for lab, nid in ((self.L("市场增量", "Market change"), "gd.total"), (self.L("老玩家增量", "Incumbents"), "gd.inc"),
                         (self.L("新进入者贡献", "Entrants"), "gd.ent")):
            self.cell(k, 2, r, lab)
            self.place(k, 3, r, nid, "money")
            r += 1
        self.cell(k, 2, r, self.L(f"老玩家 = {yf} 年已有收入的玩家；新进入者 = {yf} 年收入为 0。", f"Incumbent = revenue in {yf}; entrant = zero revenue in {yf}."), color=GREY)
        r += 2
        R = eng.dims["region"]
        for sec, pre, members, dim in (("sec.plr", "plr", R, "region"), ("sec.plc", "plc", C, "category")):
            r = self.section(k, r, self.t(sec, y0=y0), span=2 + len(members))
            r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name")] + [self.dimname[dim][x] for x in members])
            for pid in eng.pids:
                self.cell(k, 2, r, pid)
                self.cell(k, 3, r, self.players[pid].get("name"))
                for i, x in enumerate(members):
                    self.place(k, 4 + i, r, f"{pre}.{pid}.{x}", "money")
                r += 1
            r += 1
        r = self.section(k, r, self.t("sec.rconc", y0=y0), span=3)
        r = self.header(k, r, [self.L("维度", "Dimension"), self.L("名称", "Name"), "CR3"])
        for rg in R:
            self.cell(k, 2, r, self.dlabel("region"))
            self.cell(k, 3, r, self.dimname["region"][rg])
            self.place(k, 4, r, f"rconc.cr3.{rg}", "pct")
            r += 1
        for c in C:
            self.cell(k, 2, r, self.dlabel("category"))
            self.cell(k, 3, r, self.dimname["category"][c])
            self.place(k, 4, r, f"cconc.cr3.{c}", "pct")
            r += 1
        ws = self.sheet(k)
        self.widths(k, [10, 20] + [12] * (6 + 2 * len(H)))

    def s_trends(self):
        k = "trends"
        eng = self.eng
        y0, fc, H = eng.y0, eng.fc, eng.hist
        self.title(k, self.L("趋势与情景", "Trends and scenarios"), self.L(f"收入单位：{self.meta.get('money_unit')}", f"Money: {self.meta.get('money_unit')}"))
        r = self.section(k, 5, self.t("sec.hist_t"), span=2 + len(H))
        r = self.header(k, r, [self.L("指标", "Metric")] + [str(y) for y in H])
        self.cell(k, 2, r, self.L("当前规模（自下而上）", "Current market (bottom-up)"))
        for i, y in enumerate(H):
            self.view(k, 3 + i, r, f"piv.rev.total.{y}", "money")
        r += 1
        self.cell(k, 2, r, self.L("YoY", "YoY"))
        for i, y in enumerate(H[1:], start=1):
            self.view(k, 3 + i, r, f"yoy.rev.{y}", "pct")
        r += 1
        self.cell(k, 2, r, self.L(f"CAGR {eng.y_first}–{y0}", f"CAGR {eng.y_first}–{y0}"))
        self.place(k, 3, r, "hl.cagr_hist", "pct")
        r += 1
        if "rr.rev.total" in eng.nodes:
            r += 1
            ry = eng.run_rate_year
            r = self.section(k, r, self.L(f"{ry} 运行率（只含有 {ry} 数据的玩家）", f"{ry} run-rate (players with {ry} data only)"), span=4)
            for lab, nid, fmt in ((self.L(f"这些玩家 {y0} 收入", f"Their {y0} revenue"), "rr.rev.base", "money"),
                                  (self.L(f"这些玩家 {ry} 运行率", f"Their {ry} run-rate"), "rr.rev.total", "money"),
                                  (self.L("运行率增速", "Run-rate growth"), "rr.rev.growth", "pct"),
                                  (self.L(f"覆盖 {y0} 当前规模的比例", f"Share of {y0} market covered"), "rr.rev.coverage", "pct")):
                self.cell(k, 2, r, lab)
                self.place(k, 3, r, nid, fmt)
                r += 1
        if eng.td_cells:
            self.cell(k, 2, r, self.L("需求侧活跃用户（去重）", "Demand-side active users"))
            for i, y in enumerate(H):
                self.view(k, 3 + i, r, f"tdt.active_users.{y}", "users")
            r += 1
            self.cell(k, 2, r, self.L("潜在规模 L1（需求侧）", "Potential L1 (demand side)"))
            for i, y in enumerate(H):
                self.view(k, 3 + i, r, f"tdt.l1_rev.{y}", "money")
            r += 1
        r += 1
        cases = (self.m.get("scenarios") or {}).get("cases") or {}
        if eng.mode != "frontier" and cases:
            for case in M.CASES:
                spec = cases[case]
                r = self.section(k, r, self.t("sec.drivers", case=self.t(f"case.{case}")), span=4 + len(fc))
                self.cell(k, 2, r, spec.get("rationale"), wrap=True)
                self.sheet(k).merge_cells(start_row=r, start_column=2, end_row=r, end_column=3 + len(fc))
                self.sheet(k).row_dimensions[r].height = 30
                r += 1
                r = self.header(k, r, [self.L("适用范围", "Scope"), self.L("驱动", "Driver")] + [str(t) for t in fc] + [self.L("依据", "Rationale")])
                for kk, d in enumerate(spec.get("drivers", [])):
                    sc = d.get("scope") or {}
                    scope = " / ".join(filter(None, [self.dimname["region"].get(sc.get("region")), self.dimname["segment"].get(sc.get("segment"))])) or self.L("默认", "Default")
                    for drv, lab in (("volume", self.L("需求量增长", "Volume growth")), ("price", self.L("价格/Mix 变化", "Price/mix")),
                                     ("uplift", self.L("结构性采用增量", "Structural uplift")), ("constraint", self.L("约束系数", "Constraint factor"))):
                        self.cell(k, 2, r, scope)
                        self.cell(k, 3, r, lab)
                        for i, t in enumerate(fc):
                            self.place(k, 4 + i, r, f"scd.{case}.{kk}.{drv}.{t}", "x" if drv == "constraint" else "pct", hint="input")
                        if drv == "volume":
                            self.cell(k, 4 + len(fc), r, d.get("rationale"), wrap=True)
                        r += 1
                r += 1
            for case in M.CASES:
                r = self.section(k, r, self.t("sec.sc_cells", case=self.t(f"case.{case}")), span=5 + len(fc))
                r = self.header(k, r, [self.L("地区", "Region"), self.L("客群", "Segment"), self.L("地区名", "Region"), self.L("客群名", "Segment")] + [str(t) for t in [y0] + fc])
                r0 = r
                for rg, s in eng.sc_cells:
                    self.cell(k, 2, r, rg)
                    self.cell(k, 3, r, s)
                    self.cell(k, 4, r, self.dimname["region"][rg])
                    self.cell(k, 5, r, self.dimname["segment"][s])
                    for i, t in enumerate([y0] + fc):
                        self.place(k, 6 + i, r, f"sc.{case}.{rg}.{s}.{t}", "money")
                    r += 1
                sheet = self.sname(k)
                R = {"segment": (sheet, 3, r0, r - 1)}
                for i, t in enumerate([y0] + fc):
                    R[t] = (sheet, 6 + i, r0, r - 1)
                self.ranges["sc"][case] = R
                self.cell(k, 4, r, self.L("合计", "Total"), bold=True)
                for i, t in enumerate([y0] + fc):
                    self.place(k, 6 + i, r, f"sct.{case}.{t}", "money")
                r += 1
                for s in eng.dims["segment"]:
                    self.cell(k, 5, r, self.dimname["segment"][s], color=GREY)
                    for i, t in enumerate([y0] + fc):
                        self.place(k, 6 + i, r, f"scs.{case}.{s}.{t}", "money")
                    r += 1
                for rg in eng.dims["region"]:
                    self.cell(k, 4, r, self.dimname["region"][rg], color=GREY)
                    for i, t in enumerate([y0] + fc):
                        self.place(k, 6 + i, r, f"scr.{case}.{rg}.{t}", "money")
                    r += 1
                r += 1
            if eng.td_cells:
                r = self.section(k, r, self.t("sec.sc_users"), span=3 + len(fc))
                r = self.header(k, r, [self.L("情景", "Case"), self.L("地区", "Region"), self.L("客群", "Segment")] + [str(t) for t in fc])
                for case in M.CASES:
                    for c in eng.td_cells:
                        self.cell(k, 2, r, self.t(f"case.{case}"))
                        self.cell(k, 3, r, self.dimname["region"][c["r"]])
                        self.cell(k, 4, r, self.dimname["segment"][c["s"]])
                        for i, t in enumerate(fc):
                            self.place(k, 5 + i, r, f"scu.{case}.{c['r']}.{c['s']}.{t}", "users")
                        r += 1
                    self.cell(k, 4, r, self.L("合计", "Total"), bold=True)
                    for i, t in enumerate(fc):
                        self.place(k, 5 + i, r, f"scut.{case}.{t}", "users")
                    r += 2
        if eng.mode == "frontier" and f"fr.base.p.{y0}" in eng.nodes:
            for case in M.CASES:
                p = f"fr.{case}."
                r = self.section(k, r, self.t("sec.logistic", case=self.t(f"case.{case}")), span=2 + len(fc) + 1)
                for lab, nid, fmt in ((self.L("天花板（Y0）", "Ceiling (Y0)"), p + "ceiling", "money"), (self.L("扩散速度 k", "Speed k"), p + "k", "num"),
                                      (self.L("解锁前速度", "Speed before unlock"), p + "k_pre", "num"), (self.L("解锁年份", "Unlock year"), p + "unlock", "year"),
                                      (self.L("天花板年增长", "Ceiling growth"), p + "g", "pct")):
                    self.cell(k, 2, r, lab)
                    self.place(k, 3, r, nid, fmt)
                    r += 1
                r = self.header(k, r, [self.L("指标", "Metric")] + [str(t) for t in [y0] + fc])
                self.cell(k, 2, r, self.L("当年速度", "Speed used"))
                for i, t in enumerate(fc, start=1):
                    self.place(k, 3 + i, r, p + f"kk.{t}", "num")
                r += 1
                self.cell(k, 2, r, self.L("渗透率", "Penetration"))
                for i, t in enumerate([y0] + fc):
                    self.place(k, 3 + i, r, p + f"p.{t}", "pct2")
                r += 1
                self.cell(k, 2, r, self.L("天花板", "Ceiling"))
                for i, t in enumerate(fc, start=1):
                    self.place(k, 3 + i, r, p + f"cap.{t}", "money")
                r += 1
                self.cell(k, 2, r, self.L("市场规模", "Market"))
                for i, t in enumerate([y0] + fc):
                    self.place(k, 3 + i, r, p + f"m.{t}", "money")
                r += 2
        # summary
        r = self.section(k, r, self.t("sec.sc_sum"), span=4 + len(fc))
        r = self.header(k, r, [self.L("情景", "Case")] + [str(t) for t in [y0] + fc] + [self.L("CAGR", "CAGR"), self.L("÷ 潜在规模", "÷ potential")])
        self.sc_sum_rows = r
        for case in M.CASES:
            self.cell(k, 2, r, self.t(f"case.{case}"))
            for i, t in enumerate([y0] + fc):
                nid = f"sct.{case}.{t}"
                if nid in eng.nodes:
                    if nid in self.coords:
                        self.view(k, 3 + i, r, nid, "money")
                    else:
                        self.place(k, 3 + i, r, nid, "money")
            if f"hl.fcagr.{case}" in eng.nodes:
                self.place(k, 4 + len(fc), r, f"hl.fcagr.{case}", "pct")
                self.place(k, 3 + len(fc) + 2, r, f"hl.fc.{case}", "money") if False else None
                if "hl.l1_rev" in eng.nodes:
                    self.view(k, 5 + len(fc), r, f"DIV0(sct.{case}.{fc[-1]},hl.l1_rev)", "pct")
            r += 1
        for case in M.CASES:
            if f"hl.fc.{case}" in eng.nodes:
                self.cell(k, 2, r, self.L(f"{self.t('case.' + case)}末年", f"{self.t('case.' + case)} final year"), color=GREY)
                self.place(k, 3, r, f"hl.fc.{case}", "money")
                r += 1
        self.widths(k, [26, 14, 12, 12, 12, 12, 12, 12, 12, 40])

    def s_frontier(self):
        k = "frontier"
        eng = self.eng
        fr = self.m["frontier"]
        self.title(k, self.L("前沿测算：天花板镜头与创造性假设", "Frontier sizing: ceiling lenses and creative assumptions"))
        r = self.section(k, 5, self.t("sec.hyp"), span=4)
        hyp = fr.get("hypothesis") or {}
        for key, lab in (("who", self.L("谁", "Who")), ("job", self.L("做什么事", "Job")), ("replaces", self.L("替代什么", "Replaces")),
                         ("unlock", self.L("解锁门槛", "Unlock threshold")), ("new_demand", self.L("新增需求", "New demand"))):
            if hyp.get(key):
                self.cell(k, 2, r, lab, bold=True)
                self.cell(k, 3, r, hyp[key], wrap=True)
                self.sheet(k).merge_cells(start_row=r, start_column=3, end_row=r, end_column=6)
                r += 1
        r += 1
        r = self.section(k, r, self.t("sec.lenses"), span=6)
        r = self.header(k, r, [self.L("镜头", "Lens"), self.L("步骤", "Step"), self.L("表达式", "Expression"), self.L("值", "Value"), self.L("单位", "Unit"), self.L("说明", "Note")])
        for lens in fr.get("lenses", []):
            for i, st in enumerate(lens.get("steps", []), start=1):
                self.cell(k, 2, r, lens.get("name") if i == 1 else "")
                self.cell(k, 3, r, st.get("label"))
                self.cell(k, 4, r, st.get("expr"), color=GREY)
                self.place(k, 5, r, f"fl.{lens['id']}.{i}", "num")
                self.cell(k, 6, r, st.get("unit"))
                if i == 1:
                    self.cell(k, 7, r, lens.get("note"), wrap=True)
                r += 1
            self.cell(k, 3, r, self.L("镜头结果（各步相乘）", "Lens result (product of steps)"), bold=True)
            self.place(k, 5, r, f"fl.{lens['id']}.value", "money")
            r += 2
        if fr.get("ceiling"):
            r = self.section(k, r, self.t("sec.ceiling"), span=4)
            names = {f"fl.{ln['id']}.value": ln.get("name", ln["id"]) for ln in fr.get("lenses", [])}
            shown = re.sub(r"fl\.[A-Za-z0-9_]+\.value", lambda mm: names.get(mm.group(0), mm.group(0)), str(fr["ceiling"].get("expr")))
            self.cell(k, 2, r, shown, color=GREY)
            self.place(k, 3, r, "fr.ceiling", "money")
            self.cell(k, 4, r, fr["ceiling"].get("rationale"), wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=4, end_row=r, end_column=7)
            r += 2
        if fr.get("sanity"):
            r = self.section(k, r, self.t("sec.sanity"), span=6)
            r = self.header(k, r, [self.L("检查", "Check"), self.L("隐含值", "Implied"), self.L("对照值", "Benchmark"), self.L("比值", "Ratio"), self.L("上限", "Max"), self.L("说明", "Note")])
            for i, chk in enumerate(fr["sanity"], start=1):
                self.cell(k, 2, r, chk.get("name"))
                self.place(k, 3, r, f"fs.{i}.value", "num")
                self.place(k, 4, r, f"fs.{i}.compare", "num")
                self.place(k, 5, r, f"fs.{i}.ratio", "x")
                self.cell(k, 6, r, chk.get("max_ratio"), fmt="x")
                self.cell(k, 7, r, chk.get("note"), wrap=True)
                r += 1
            r += 1
        creative = [a for a in self.m.get("assumptions", []) if a.get("creative")]
        if creative:
            r = self.section(k, r, self.t("sec.creative"), span=7)
            r = self.header(k, r, [self.L(*x) for x in [("ID", "ID"), ("假设", "Assumption"), ("点值", "Point"), ("类型", "Kind"), ("必须为真的条件", "Must be true"),
                                                         ("反面证据", "Counter-evidence"), ("验证信号与阈值", "Signpost")]])
            for a in creative:
                self.cell(k, 2, r, a["id"])
                self.cell(k, 3, r, a.get("name"), wrap=True)
                self.view(k, 4, r, a["id"], "pct" if "%" in str(a.get("unit", "")) else "num")
                self.cell(k, 5, r, self.t(f"kind.{a.get('kind')}"))
                self.cell(k, 6, r, a.get("must_be_true"), wrap=True)
                self.cell(k, 7, r, a.get("counter_evidence"), wrap=True)
                self.cell(k, 8, r, a.get("signpost"), wrap=True)
                r += 1
        self.widths(k, [22, 26, 28, 14, 14, 30, 30])

    def s_competition(self):
        k = "competition"
        eng = self.eng
        y0 = eng.y0
        nar = self.m.get("narrative") or {}
        self.title(k, self.L("竞争、价值归属与关键成功要素", "Competition, value capture and KSFs"))
        r = self.section(k, 5, self.t("sec.compmap"), span=12)
        r = self.header(k, r, [self.L(*x) for x in [("名称", "Name"), ("类型", "Type"), ("总部", "HQ"), ("进入年份", "Entry"), ("主要品类", "Main category"),
                                                     ("主要客群", "Main segment"), (f"{y0} 收入", f"{y0} revenue"), ("收入份额", "Revenue share"),
                                                     (f"{y0} 用户", f"{y0} users"), ("收入 CAGR", "Revenue CAGR"), ("融资额", "Funding"), ("最近估值", "Valuation")]])
        order = sorted(eng.pids, key=lambda p: -(eng.values.get(f"pl.{p}.rev.{y0}") or 0))
        for pid in order:
            p = self.players[pid]

            def top(dim):
                best = max(eng.dims[dim], key=lambda m: eng.values.get(eng.mix_id("mix", dim, pid, m, y0)) or 0)
                return self.dimname[dim][best]
            self.cell(k, 2, r, p.get("name"))
            self.cell(k, 3, r, self.t(f"ptype.{p.get('type')}"))
            self.cell(k, 4, r, p.get("hq"))
            self.cell(k, 5, r, p.get("entry_year"))
            self.cell(k, 6, r, top("category"))
            self.cell(k, 7, r, top("segment"))
            self.view(k, 8, r, f"pl.{pid}.rev.{y0}", "money")
            self.view(k, 9, r, f"shr.rev.{pid}.{y0}", "pct")
            if eng.has_users["users"] and eng.nodes[f"pl.{pid}.users.{y0}"].kind != "blank":
                self.view(k, 10, r, f"pl.{pid}.users.{y0}", "users")
            self.view(k, 11, r, f"pcagr.{pid}", "pct_na")
            self.cell(k, 12, r, p.get("funding"))
            self.cell(k, 13, r, p.get("valuation"))
            r += 1
        r += 1
        for key, sec in (("structure", "sec.structure"), ("change", "sec.change"), ("competition", "sec.competition")):
            r = self.section(k, r, self.t(sec), span=12)
            self.cell(k, 2, r, nar.get(key) or "", wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=2, end_row=r, end_column=13)
            self.sheet(k).row_dimensions[r].height = max(30, 15 * (1 + len(nar.get(key) or "") // 110))
            r += 2
        r = self.section(k, r, self.t("sec.ksf"), span=12)
        r = self.header(k, r, [self.L("能力", "Capability"), self.L("经营指标", "Operating metric"), self.L("经济结果", "Economic effect"), self.L("证据", "Evidence")])
        for x in nar.get("ksf", []):
            x = x if isinstance(x, dict) else {"capability": str(x)}
            for i, f in enumerate(("capability", "metric", "effect", "evidence")):
                self.cell(k, 2 + i, r, x.get(f), wrap=True)
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.falsifiers"), span=12)
        r = self.header(k, r, [self.L("指标", "Indicator"), self.L("阈值", "Threshold"), self.L("方向", "Direction")])
        for x in nar.get("falsifiers", []):
            x = x if isinstance(x, dict) else {"indicator": str(x)}
            for i, f in enumerate(("indicator", "threshold", "direction")):
                self.cell(k, 2 + i, r, x.get(f), wrap=True)
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.fragile"), span=12)
        r = self.header(k, r, [self.L("ID", "ID"), self.L("假设", "Assumption"), self.L("点值", "Point"), self.L("依据", "Rationale")])
        for aid in nar.get("fragile_assumptions", []):
            a = self.asm.get(aid)
            if not a:
                continue
            self.cell(k, 2, r, aid)
            self.cell(k, 3, r, a.get("name"), wrap=True)
            self.view(k, 4, r, aid, "pct" if "%" in str(a.get("unit", "")) else "num")
            self.cell(k, 5, r, a.get("rationale"), wrap=True)
            r += 1
        self.widths(k, [24, 24, 24, 30, 12, 12, 12, 11, 11, 11, 12, 12])

    def s_checks(self):
        k = "checks"
        eng = self.eng
        self.title(k, self.t("sec.checks"), self.L("公式检查随模型实时更新；“生成时校验”为脚本在生成文件时的结果。",
                                                   "Formula checks update live; build-time validation is the script result when the file was generated."))
        r = self.header(k, 5, [self.L(*x) for x in [("检查项", "Check"), ("实际值", "Actual"), ("容差", "Tolerance"), ("状态", "Status"), ("位置", "Where")]])
        rows = []
        if "chk.mix" in eng.nodes:
            rows.append((self.L("分摊比例合计为 100%（最大偏差）", "Splits sum to 100% (max deviation)"), "chk.mix", "0.001", "pct2", "07"))
        rows.append((self.L("明细表合计 = 玩家收入合计", "Detail total = player revenue total"), "chk.cube_tie", "0.000001", "num", "07"))
        if "rec.n_block" in eng.nodes:
            rows.append((self.L("差距超过阻断阈值的单元数", "Cells above block threshold"), "rec.n_block", "0", "int", "09"))
            rows.append((self.L("当前规模高于潜在规模的单元数", "Cells with L2 > L1"), "rec.n_l1", "0", "int", "09"))
        if "chk.sc_order" in eng.nodes:
            rows.append((self.L("末年 保守 ≤ 中性 ≤ 激进（1 = 是）", "Final year conservative ≤ base ≤ aggressive (1 = yes)"), "chk.sc_order", "=1", "int", "11"))
            rows.append((self.L("三情景起点 = 当前规模（差额）", "Scenario start = current market (difference)"), "chk.sc_y0", "0.000001", "num", "11"))
        if "chk.rr_vs_base" in eng.nodes:
            self.cell(k, 2, r, self.L("中性情景首年增长倍数 ÷ 已覆盖玩家运行率增长倍数（0.67–1.5 合理）",
                                      "Base first-year growth multiple / covered players' run-rate multiple (0.67-1.5 ok)"))
            self.place(k, 3, r, "chk.rr_vs_base", "x")
            self.cell(k, 4, r, "0.67–1.5", align="center")
            c = self.cell(k, 5, r, f'=IF(AND(C{r}>=0.67,C{r}<=1.5),"OK","WARN")', bold=True, align="center")
            x = eng.values.get("chk.rr_vs_base") or 0
            self.cached[(self.sname(k), c.coordinate)] = "OK" if 0.67 <= x <= 1.5 else "WARN"
            self.cell(k, 6, r, self.sname("trends"))
            r += 1
        if "chk.fc_l1" in eng.nodes:
            rows.append((self.L("激进情景末年超过潜在规模（1 = 是，需解释）", "Aggressive final year above potential (1 = explain)"), "chk.fc_l1", "0", "int", "11"))
        for lab, nid, tol, fmt, where in rows:
            self.cell(k, 2, r, lab)
            self.place(k, 3, r, nid, fmt)
            self.cell(k, 4, r, "1" if tol == "=1" else tol, align="center")
            ref = f"C{r}"
            if tol == "=1":
                formula = f'=IF({ref}=1,"OK","CHECK")'
                ok = eng.values.get(nid) == 1
            else:
                formula = f'=IF(ABS({ref})<={float(tol)},"OK","CHECK")'
                ok = abs(eng.values.get(nid) or 0) <= float(tol)
            c = self.cell(k, 5, r, formula, bold=True, align="center")
            self.cached[(self.sname(k), c.coordinate)] = "OK" if ok else "CHECK"
            self.cell(k, 6, r, self.sheet_by_num.get(where, where))
            r += 1
        self.check_status_range = f"E6:E{r - 1}"
        r += 1
        self.cell(k, 2, r, self.L("生成时校验（validate_model.py 与引擎检查）", "Build-time validation (validate_model.py and engine checks)"), bold=True)
        r += 1
        for c in eng.check_rows:
            self.cell(k, 2, r, c["name"])
            v = c["value"]
            self.cell(k, 3, r, v if isinstance(v, (int, float)) else str(v), fmt="num")
            self.cell(k, 5, r, c["status"], bold=True, align="center")
            self.cell(k, 6, r, c["where"])
            r += 1
        ws = self.sheet(k)
        red = Font(name=self.font_name, color="C00000", bold=True)
        ws.conditional_formatting.add(f"E6:E{r}", CellIsRule(operator="equal", formula=['"CHECK"'], font=red))
        ws.conditional_formatting.add(f"E6:E{r}", CellIsRule(operator="equal", formula=['"WARN"'], font=Font(name=self.font_name, color="B07A00", bold=True)))
        self.widths(k, [64, 14, 14, 10, 34])

    def s_scope(self):
        k = "scope"
        meta = self.meta
        self.title(k, self.t("sec.def"))
        r = 5
        rows = [(self.L("市场", "Market"), meta.get("title")), (self.L("市场定义", "Definition"), meta.get("market_definition")),
                (self.L("业务描述（用户输入）", "Business description (user input)"), meta.get("business_description")),
                (self.L("市场类型", "Market type"), self.t(f"mode.{meta.get('mode')}")),
                (self.L("需求类型", "Demand type"), self.t(f"demand.{meta.get('demand_type')}") if meta.get("demand_type") else ""),
                (self.L("收入口径", "Revenue concept"), meta.get("revenue_concept")),
                (self.L("基准年", "Base year"), str(meta.get("base_year"))),
                (self.L("历史年份", "History"), ", ".join(map(str, meta.get("history_years", [])))),
                (self.L("预测年份", "Forecast"), ", ".join(map(str, meta.get("forecast_years", [])))),
                (self.L("币种与单位", "Currency and units"), f"{meta.get('currency')}; {meta.get('money_unit')}; {self.L('用户', 'users')} {meta.get('user_unit')}"),
                (self.L("包含", "Includes"), "; ".join(meta.get("includes", []))), (self.L("排除", "Excludes"), "; ".join(meta.get("excludes", [])))]
        for lab, v in rows:
            self.cell(k, 2, r, lab, bold=True)
            self.cell(k, 3, r, v, wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=3, end_row=r, end_column=7)
            if isinstance(v, str) and len(v) > 80:
                self.sheet(k).row_dimensions[r].height = 15 * (1 + len(v) // 80)
            r += 1
        r += 1
        for key, sec in (("region", "sec.regions"), ("category", "sec.categories"), ("segment", "sec.segments")):
            items = self.m["dimensions"][M.DIM_KEYS[key]]
            r = self.section(k, r, self.t(sec), span=6)
            if key == "region":
                r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name"), self.L("国家数", "Countries"), self.L("国家/地区", "Economies")])
                for it in items:
                    self.cell(k, 2, r, it["id"])
                    self.cell(k, 3, r, it.get("name"))
                    self.cell(k, 4, r, len(it.get("countries", [])))
                    self.cell(k, 5, r, ", ".join(it.get("countries", [])), wrap=True)
                    self.sheet(k).merge_cells(start_row=r, start_column=5, end_row=r, end_column=7)
                    self.sheet(k).row_dimensions[r].height = 15 * (1 + len(it.get("countries", [])) // 14)
                    r += 1
            else:
                r = self.header(k, r, [self.L("ID", "ID"), self.L("名称", "Name"), self.L("类型", "Kind") if key == "segment" else "", self.L("定义", "Definition")])
                for it in items:
                    self.cell(k, 2, r, it["id"])
                    self.cell(k, 3, r, it.get("name"))
                    self.cell(k, 4, r, it.get("kind", ""))
                    self.cell(k, 5, r, it.get("definition"), wrap=True)
                    self.sheet(k).merge_cells(start_row=r, start_column=5, end_row=r, end_column=7)
                    r += 1
            r += 1
        self.widths(k, [22, 30, 10, 30, 20, 20])

    def s_summary(self):
        k = "summary"
        eng = self.eng
        meta = self.meta
        y0, fc, H = eng.y0, eng.fc, eng.hist
        self.title(k, meta.get("title"), self.t("subtitle", as_of=meta.get("as_of"), mode=self.t(f"mode.{meta.get('mode')}"),
                                                 money=meta.get("money_unit"), users=meta.get("user_unit")))
        self.cell(k, 2, 4, meta.get("market_definition"), wrap=True, color=GREY)
        self.sheet(k).merge_cells("B4:I4")
        self.sheet(k).row_dimensions[4].height = 30
        r = self.section(k, 6, self.t("sec.kpi"), span=8)
        kpis = [(self.L(f"当前规模 L2（{y0}）", f"Current market L2 ({y0})"), "hl.l2_rev", "money"),
                (self.L("潜在规模 L1", "Potential L1"), "hl.l1_rev", "money"),
                (self.L("渗透率（收入）", "Penetration (revenue)"), "hl.pen_rev", "pct"),
                (self.L(f"历史 CAGR {eng.y_first}–{y0}", f"CAGR {eng.y_first}–{y0}"), "hl.cagr_hist", "pct"),
                (self.L(f"中性情景 {fc[-1]}" if fc else "中性情景", f"Base case {fc[-1]}" if fc else "Base case"), "hl.fc.base", "money"),
                (self.L("中性情景 CAGR", "Base-case CAGR"), "hl.fcagr.base", "pct"),
                (self.L("需求人群 L1（用户）", "With need L1 (users)"), "hl.l1_users", "users"),
                (self.L("活跃用户（去重）", "Active users (de-duplicated)"), "hl.active_users", "users"),
                (self.L("付费用户", "Paying users"), "hl.pay_users", "users"),
                (self.L("玩家用户加总（不去重）", "Player users (not de-duplicated)"), "hl.player_users", "users"),
                ("CR3", "hl.cr3", "pct"), ("CR5", "hl.cr5", "pct"), ("HHI", "hl.hhi", "hhi")]
        if eng.run_rate_year:
            kpis.insert(1, (self.L(f"{eng.run_rate_year} 运行率增速（有数据的玩家）", f"{eng.run_rate_year} run-rate growth (players with data)"), "rr.rev.growth", "pct"))
        kpis = [x for x in kpis if x[1] in eng.nodes]
        user_ids = {"hl.l1_users", "hl.active_users", "hl.pay_users", "hl.player_users", "hl.cr3", "hl.cr5", "hl.hhi"}
        left = [x for x in kpis if x[1] not in user_ids]
        right = [x for x in kpis if x[1] in user_ids]
        rr = self.header(k, r, [self.L("收入口径", "Revenue"), self.L("数值", "Value"), "", self.L("用户与集中度", "Users and concentration"), "", self.L("数值", "Value")])
        self.sheet(k).merge_cells(start_row=r, start_column=5, end_row=r, end_column=6)
        for col0, items in ((2, left), (5, right)):
            for i, (lab, nid, fmt) in enumerate(items):
                self.cell(k, col0, rr + i, lab)
                vcol = col0 + 1 if col0 == 2 else col0 + 2
                if col0 == 5:
                    self.sheet(k).merge_cells(start_row=rr + i, start_column=5, end_row=rr + i, end_column=6)
                self.place(k, vcol, rr + i, nid, fmt)
        r = rr + max(len(left), len(right)) + 1
        # range snapshot
        b = getattr(eng, "bounds", {})
        if b:
            r = self.section(k, r, self.t("sec.range"), span=8)
            r = self.header(k, r, [self.L("指标", "Metric"), self.L("点值", "Point"), self.L("低", "Low"), self.L("高", "High")])
            names = {"hl.l2_rev": self.L("当前规模 L2", "Current L2"), "hl.l1_rev": self.L("潜在规模 L1", "Potential L1")}
            for key, v in b.items():
                lab = names.get(key, self.L(f"中性情景 {fc[-1]}", f"Base {fc[-1]}") if fc else key)
                self.cell(k, 2, r, lab)
                for i, f in enumerate(("point", "low", "high")):
                    self.cell(k, 3 + i, r, v.get(f), fmt="money")
                r += 1
            self.cell(k, 2, r, self.L("低/高：所有带区间的假设同时取对结果不利/有利的一端，是模型边界，不是统计置信区间；改假设后需重新生成。",
                                      "Low/high: every ranged assumption at its unfavourable/favourable end at once. A model boundary, not a confidence interval; regenerate after edits."),
                      color=GREY, wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=2, end_row=r, end_column=9)
            self.sheet(k).row_dimensions[r].height = 30
            r += 2
        # history by region (chart data)
        r = self.section(k, r, self.t("sec.hist") + self.L("：按地区", ": by region"), span=2 + len(H))
        r = self.header(k, r, [self.L("地区", "Region")] + [str(y) for y in H] + [self.L("CAGR", "CAGR")])
        self.chart_hist = (r - 1, r, r + len(eng.dims["region"]) - 1, len(H))
        for rg in eng.dims["region"]:
            self.cell(k, 2, r, self.dimname["region"][rg])
            for i, y in enumerate(H):
                self.view(k, 3 + i, r, f"piv.rev.region.{rg}.{y}", "money")
            self.view(k, 3 + len(H), r, f"dcagr.region.{rg}", "pct")
            r += 1
        self.cell(k, 2, r, self.L("合计", "Total"), bold=True)
        for i, y in enumerate(H):
            self.view(k, 3 + i, r, f"piv.rev.total.{y}", "money")
        self.view(k, 3 + len(H), r, "hl.cagr_hist", "pct")
        r += 2
        if fc and "sct.base." + str(fc[-1]) in eng.nodes:
            r = self.section(k, r, self.t("sec.scen"), span=2 + len(fc))
            r = self.header(k, r, [self.L("情景", "Case")] + [str(t) for t in [y0] + fc])
            self.chart_sc = (r - 1, r, r + 2, 1 + len(fc))
            for case in M.CASES:
                self.cell(k, 2, r, self.t(f"case.{case}"))
                for i, t in enumerate([y0] + fc):
                    self.view(k, 3 + i, r, f"sct.{case}.{t}", "money")
                r += 1
            r += 1
        # top players
        r = self.section(k, r, self.t("sec.top"), span=6)
        r = self.header(k, r, [self.L("名称", "Name"), self.L(f"{y0} 收入", f"{y0} revenue"), self.L("份额", "Share"),
                               self.L(f"份额变化 {eng.y_first}→{y0}", f"Share change {eng.y_first}-{y0}"), self.L("CAGR", "CAGR"), self.L("类型", "Type")])
        order = sorted(eng.named_ids, key=lambda p: -(eng.values.get(f"pl.{p}.rev.{y0}") or 0))[:10]
        for pid in order:
            self.cell(k, 2, r, self.players[pid].get("name"))
            self.view(k, 3, r, f"pl.{pid}.rev.{y0}", "money")
            self.view(k, 4, r, f"shr.rev.{pid}.{y0}", "pct")
            self.view(k, 5, r, f"(shr.rev.{pid}.{y0}-shr.rev.{pid}.{eng.y_first})*100", "pp")
            self.view(k, 6, r, f"pcagr.{pid}", "pct_na")
            self.cell(k, 7, r, self.t(f"ptype.{self.players[pid].get('type')}"))
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.findings"), span=8)
        for x in (self.m.get("narrative") or {}).get("key_findings", []):
            self.cell(k, 2, r, "• " + x, wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=2, end_row=r, end_column=9)
            self.sheet(k).row_dimensions[r].height = max(18, 15 * (1 + len(x) // 95))
            r += 1
        self.chart_anchor = r + 1
        self.widths(k, [24, 14, 14, 14, 14, 14, 14, 14, 14])

    def s_readme(self):
        k = "readme"
        meta = self.meta
        self.title(k, self.L("市场规模测算模型", "Market sizing model") + f" ｜ {meta.get('title')}",
                   self.L("由 size-market v3 生成。全部外部数字在 03_来源，全部判断在 04_假设，其余都是公式。",
                          "Generated by size-market v3. External numbers live in 03, judgments in 04; everything else is a formula."))
        r = self.section(k, 5, self.t("sec.info"), span=6)
        for lab, v in ((self.L("研究截止日", "As of"), meta.get("as_of")), (self.L("市场类型", "Market type"), self.t(f"mode.{meta.get('mode')}")),
                       (self.L("基准年", "Base year"), str(meta.get("base_year"))), (self.L("收入口径", "Revenue concept"), meta.get("revenue_concept")),
                       (self.L("金额单位", "Money unit"), meta.get("money_unit")), (self.L("用户单位", "User unit"), meta.get("user_unit")),
                       (self.L("运行深度", "Depth"), meta.get("depth", "full"))):
            self.cell(k, 2, r, lab, bold=True)
            self.cell(k, 3, r, v)
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.layers"), span=6)
        for zh, zd, en, ed in LAYER_DEFS:
            self.cell(k, 2, r, self.L(zh, en), bold=True)
            self.cell(k, 3, r, self.L(zd, ed), wrap=True)
            self.sheet(k).merge_cells(start_row=r, start_column=3, end_row=r, end_column=7)
            r += 1
        self.cell(k, 2, r, self.L("渗透率", "Penetration"), bold=True)
        self.cell(k, 3, r, self.L("L2 ÷ L1，分用户和收入两个口径；拆开看是用的人不够多、付费的人不够多，还是付得不够多。",
                                  "L2 / L1 for users and revenue; split into too few users, too few payers, or too little paid."), wrap=True)
        self.sheet(k).merge_cells(start_row=r, start_column=3, end_row=r, end_column=7)
        r += 2
        r = self.section(k, r, self.t("sec.colors"), span=6)
        for zh, zd, en, ed in COLOR_LEGEND:
            c = self.cell(k, 2, r, self.L(zh, en), bold=True)
            if "蓝" in zh:
                c.font = self.font(bold=True, color=BLUE)
                c.fill = PatternFill("solid", fgColor=USER_FILL if "黄" in zh else INPUT_FILL)
            elif "绿" in zh:
                c.font = self.font(bold=True, color=GREEN)
            elif "灰" in zh:
                c.font = self.font(bold=True, color=GREY, italic=True)
            elif "红" in zh:
                c.font = self.font(bold=True, color="C00000")
            self.cell(k, 3, r, self.L(zd, ed))
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.status"), span=6)
        for st in ("disclosed", "third_party", "derived", "estimated", "interpolated", "not_entered", "missing"):
            desc = {"disclosed": self.L("直接引用一条一手来源（财报、公司公告、官方统计）或用户给的数", "Directly cites one primary source (filing, company IR, official statistics) or a user input"),
                    "third_party": self.L("直接引用一条研究机构、媒体或监测平台的估计，不是公司披露", "Directly cites a research firm, media or panel estimate; not a company disclosure"),
                    "derived": self.L("由来源经公式换算（如 ARR × 换算系数）", "Converted from sources by formula"),
                    "estimated": self.L("依赖判断或类比假设（例如 ARR × 归因比例）", "Leans on a judgment or analog assumption (e.g. ARR x attribution share)"),
                    "interpolated": self.L("两个披露点之间插值", "Interpolated between disclosures"),
                    "not_entered": self.L("该年尚未进入市场，计 0", "Not yet in market; counted as 0"),
                    "missing": self.L("没有数据，留空，不计入", "No data; left blank")}[st]
            self.cell(k, 2, r, self.t(f"status.{st}"), bold=True)
            self.cell(k, 3, r, desc)
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.nav"), span=6)
        nav = {"summary": ("核心数字、区间、历史、情景、核心玩家", "Key numbers, range, history, scenarios, players"),
               "scope": ("市场定义、地区、品类、客群", "Definition and dimensions"),
               "sources": ("一行一个数据点，带链接", "One data point per row with URL"),
               "assumptions": ("全部可改的判断及敏感性排名", "All editable judgments with sensitivity rank"),
               "macro": ("国家和大区的人口、联网、GDP 等", "Population, internet, GDP by country and region"),
               "players": ("玩家名单、排除名单、逐年收入与用户", "Players, exclusions, yearly revenue and users"),
               "bottomup": ("分摊比例与地区×品类×客群明细", "Splits and the region x category x segment detail"),
               "topdown": ("需求侧梯子：现值与天花板", "Demand ladder: current and ceiling"),
               "reconcile": ("两条主线对账、三层规模、龙头倒推", "Reconciliation, layers, leader check"),
               "structure": ("按维度的规模、份额、集中度、增长拆分", "Structure, shares, concentration, growth split"),
               "trends": ("历史与三情景", "History and three scenarios"),
               "frontier": ("天花板镜头、扩散路径与创造性假设", "Ceiling lenses, diffusion and creative assumptions"),
               "competition": ("竞争者地图、KSF、证伪指标", "Competitor map, KSFs, falsifiers"),
               "checks": ("模型检查", "Model checks")}
        for key in self.ws:
            if key == "readme":
                continue
            self.cell(k, 2, r, self.sname(key), bold=True)
            self.cell(k, 3, r, self.L(*nav.get(key, ("", ""))))
            r += 1
        r += 1
        r = self.section(k, r, self.t("sec.howto"), span=6)
        for line in (self.L("改 04_假设 的 F 列，或 03_来源 的 D 列，整个模型随之更新。", "Edit 04 column F or 03 column D and the whole model updates."),
                     self.L("分摊比例在 07_自下而上 的蓝色单元格里直接修改，每行合计应为 100%。", "Edit splits in the blue cells of 07; each row should sum to 100%."),
                     self.L("01_结论 的区间和 04_假设 的影响排名是生成时快照，大改后请重新运行 run_all.py。", "Ranges in 01 and impact ranks in 04 are snapshots; rerun run_all.py after major edits."),
                     self.L("同目录的 HTML 应用可离线打开，用滑块试验关键假设。", "The HTML app in the same folder works offline with sliders for key assumptions.")):
            self.cell(k, 2, r, "• " + line)
            r += 1
        lim = (self.m.get("narrative") or {}).get("limitations", [])
        if lim:
            r += 1
            r = self.section(k, r, self.t("sec.limits"), span=6)
            for x in lim:
                self.cell(k, 2, r, "• " + x, wrap=True)
                self.sheet(k).merge_cells(start_row=r, start_column=2, end_row=r, end_column=7)
                r += 1
        self.widths(k, [22, 70, 10, 10, 10, 10])

    def charts(self):
        ws = self.sheet("summary")
        anchor = getattr(self, "chart_anchor", 40)
        if hasattr(self, "chart_hist"):
            hdr, r1, r2, n = self.chart_hist
            ch = BarChart()
            ch.type = "col"
            ch.grouping = "stacked"
            ch.overlap = 100
            ch.title = self.L("当前规模：按地区", "Current market by region")
            ch.y_axis.title = self.meta.get("money_unit")
            data = Reference(ws, min_col=2, max_col=2 + n, min_row=r1, max_row=r2)
            ch.add_data(data, from_rows=True, titles_from_data=True)
            ch.set_categories(Reference(ws, min_col=3, max_col=2 + n, min_row=hdr, max_row=hdr))
            ch.height, ch.width = 8, 16
            ws.add_chart(ch, f"B{anchor}")
        if hasattr(self, "chart_sc"):
            hdr, r1, r2, n = self.chart_sc
            ch = LineChart()
            ch.title = self.L("三情景", "Scenarios")
            ch.y_axis.title = self.meta.get("money_unit")
            data = Reference(ws, min_col=2, max_col=2 + n, min_row=r1, max_row=r2)
            ch.add_data(data, from_rows=True, titles_from_data=True)
            ch.set_categories(Reference(ws, min_col=3, max_col=2 + n, min_row=hdr, max_row=hdr))
            ch.height, ch.width = 8, 14
            ws.add_chart(ch, f"G{anchor}")

    # ------------------------------------------------------------ save
    def save(self, path):
        missing = [nid for nid in self.eng.nodes if nid not in self.coords]
        self.unplaced = missing
        self.wb.calculation.fullCalcOnLoad = True
        order = ["readme", "summary", "scope", "sources", "assumptions", "macro", "players", "bottomup", "topdown",
                 "reconcile", "structure", "trends", "frontier", "competition", "checks"]
        self.wb._sheets = [self.ws[k] for k in order if k in self.ws]
        self.wb.active = 1
        for ws in self.wb.worksheets:
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            ws.page_setup.orientation = "landscape"
            ws.sheet_view.showGridLines = False
        self.wb.save(path)
        inject_cached(path, self.cached, {self.ws[k].title: f"xl/worksheets/sheet{i + 1}.xml" for i, k in enumerate([k for k in order if k in self.ws])})


CELL_RE = re.compile(r'<c r="([A-Z]+[0-9]+)"([^>]*)><f>(.*?)</f><v\s*/?>(?:</v>)?</c>', re.S)


def inject_cached(path, cached, sheet_files):
    """Write engine results into <v> of formula cells so previews show numbers."""
    by_file = {}
    for (sheet, coord), v in cached.items():
        by_file.setdefault(sheet_files[sheet], {})[coord] = v
    tmp = Path(str(path) + ".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename in by_file:
                vals = by_file[item.filename]
                text = data.decode("utf-8")

                def rep(m):
                    coord, attrs, f = m.group(1), m.group(2), m.group(3)
                    v = vals.get(coord)
                    attrs = re.sub(r'\s+t="[^"]*"', "", attrs)
                    if v is None:
                        return f'<c r="{coord}"{attrs}><f>{f}</f></c>'
                    if isinstance(v, str):
                        return f'<c r="{coord}"{attrs} t="str"><f>{f}</f><v>{html.escape(v)}</v></c>'
                    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
                        return f'<c r="{coord}"{attrs}><f>{f}</f></c>'
                    return f'<c r="{coord}"{attrs}><f>{f}</f><v>{repr(float(v))}</v></c>'

                text = CELL_RE.sub(rep, text)
                data = text.encode("utf-8")
            zout.writestr(item, data)
    tmp.replace(path)


def build(model_path, out=None, eng=None):
    model = M.load_model(model_path)
    eng = eng or M.run(model)
    lang = model["meta"].get("lang", "zh")
    book = Book(eng, lang)
    book.build()
    out = Path(out) if out else Path(model_path).with_name(_slug(model["meta"].get("title", "market")) + "-model.xlsx")
    book.save(out)
    return out, book


def _slug(s):
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(s)).strip("-")
    return s[:60] or "market"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out, book = build(a.model, a.out)
    print(f"wrote {out}: {len(book.coords)} cells linked to engine nodes, {len(book.unplaced)} nodes not placed")
    if book.unplaced:
        print("unplaced (app only):", ", ".join(book.unplaced[:20]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
