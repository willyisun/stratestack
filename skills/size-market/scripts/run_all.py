#!/usr/bin/env python3
"""One command from model.json to delivered files.

Steps: validate -> compute -> workbook -> app -> independent checks -> summary.

Usage:
  python3 run_all.py path/to/model.json [--outdir DIR] [--strict] [--no-recalc]

  --strict     delivery gate: missing narrative, thin evidence and similar
               warnings become errors (use before handing files to the user)
  --no-recalc  skip the LibreOffice recalculation check (use only when
               LibreOffice is not installed; say so in the delivery note)

Writes <slug>-model.xlsx, <slug>-app.html, <slug>-summary.md and
<slug>-check.json next to model.json (or in --outdir).
Exit code 0 = delivered and checked, 1 = blocked, 2 = could not run.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_app as BA  # noqa: E402
import build_workbook as BW  # noqa: E402
import check_outputs as CO  # noqa: E402
import sm_model as M  # noqa: E402
import validate_model as VM  # noqa: E402


def slug(s):
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(s)).strip("-")
    return s[:60] or "market"


def fmt(x, pct=False):
    if x is None:
        return "—"
    if pct:
        return f"{x * 100:.1f}%"
    return f"{x:,.0f}" if abs(x) >= 100 else f"{x:,.1f}"


def zh_join(L):
    return L(True, False)


def detail_md(eng, L, mu, uu):
    """Structure, players, concentration and scenario paths, all read from engine nodes,
    so the reply can quote every number from this file."""
    m, v, y0, y1 = eng.m, eng.values, eng.y0, eng.y_first
    hist = eng.hist
    out = []
    dimkey = {"region": "regions", "category": "categories", "segment": "segments"}
    dz = {"region": L("地区", "Region"), "category": L("品类", "Category"), "segment": L("客群", "Segment")}
    tot = v.get(f"piv.rev.total.{y0}") or 0
    tot1 = v.get(f"piv.rev.total.{y1}") or 0
    for dim in ("region", "category", "segment"):
        mem = m["dimensions"].get(dimkey[dim], [])
        if len(mem) < 2:
            continue
        out += ["", L(f"### 按{dz[dim]}（收入，{mu}）", f"### By {dz[dim].lower()} (revenue, {mu})"), "",
                L(f"| {dz[dim]} | {y1} | {y0} | {y0} 占比 | CAGR |", f"| {dz[dim]} | {y1} | {y0} | {y0} share | CAGR |"), "|---|---:|---:|---:|---:|"]
        for x in mem:
            a0, a1 = v.get(f"piv.rev.{dim}.{x['id']}.{y1}"), v.get(f"piv.rev.{dim}.{x['id']}.{y0}")
            cg = (a1 / a0) ** (1 / (y0 - y1)) - 1 if a0 and a1 and a0 > 0 and y0 > y1 else None
            out.append(f"| {x.get('name', x['id'])} | {fmt(a0)} | {fmt(a1)} | {fmt(a1 / tot if tot and a1 is not None else None, True)} | {fmt(cg, True)} |")
    if eng.td_cells and any(f"tdr.l1_rev.{r}.{y0}" in v for r in eng.dims["region"]):
        out += ["", L(f"### 潜在规模与渗透率（按地区，{mu}）", f"### Potential and penetration by region ({mu})"), "",
                L("| 地区 | 当前 L2 | 需求侧当前 | 潜在 L1 | 收入渗透率 |", "| Region | Current L2 | Demand-side current | Potential L1 | Revenue penetration |"), "|---|---:|---:|---:|---:|"]
        names = {x["id"]: x.get("name", x["id"]) for x in m["dimensions"]["regions"]}
        for r in eng.dims["region"]:
            if f"tdr.l1_rev.{r}.{y0}" not in v:
                continue
            l2, l1 = v.get(f"piv.rev.region.{r}.{y0}"), v.get(f"tdr.l1_rev.{r}.{y0}")
            out.append(f"| {names[r]} | {fmt(l2)} | {fmt(v.get(f'tdr.rev_cur.{r}.{y0}'))} | {fmt(l1)} | {fmt(l2 / l1 if l1 and l2 is not None else None, True)} |")
    uids = ("hl.l1_users", "hl.active_users", "hl.pay_users", "hl.l1_pay_users", "hl.pen_users", "hl.player_users", "hl.multihoming")
    if any(u in v for u in uids) and all(v.get(u) is None for u in uids):
        out += ["", L(f"### 用户与客户", "### Users and customers"), "",
                L("- 未测：需求侧没有用户或客户数，玩家也没有用户数据。回复里不要写成 0。", "- Not measured: no demand-side counts and no player user data. Do not report this as zero.")]
    elif "hl.l1_users" in v or "hl.player_users" in v:
        out += ["", L(f"### 用户与客户（{uu}）", f"### Users and customers ({uu})"), ""]
        for nid, zl, el in (("hl.l1_users", "需求人群 L1", "With need L1"), ("hl.active_users", "活跃用户（去重）", "Active users (de-dup.)"),
                            ("hl.pay_users", "付费用户", "Paying users"), ("hl.l1_pay_users", "潜在付费用户", "Potential payers"),
                            ("hl.pen_users", "用户渗透率", "User penetration"), ("hl.player_users", "玩家用户加总（不去重）", "Player users summed (not de-dup.)"),
                            ("hl.multihoming", "多产品使用系数", "Multi-homing")):
            if nid in v:
                x = v.get(nid)
                out.append(f"- {L(zl, el)}: " + (L("未测", "not measured") if x is None else fmt(x, nid == "hl.pen_users") if nid != "hl.multihoming" else f"{x:.2f}x"))
    # how much of the current market rests on disclosures vs judgment
    comp, tail_rev = {}, 0
    for p in eng.players:
        n = eng.nodes.get(f"pl.{p['id']}.rev.{y0}")
        st = getattr(n, "status", None) or "estimated"
        comp[st] = comp.get(st, 0) + (v.get(f"pl.{p['id']}.rev.{y0}") or 0)
        if p.get("type") == "long_tail":
            tail_rev += v.get(f"pl.{p['id']}.rev.{y0}") or 0
    if tot:
        lab = {"disclosed": L("披露", "disclosed"), "third_party": L("第三方估计", "third-party"), "derived": L("推导", "derived"),
               "estimated": L("估计（依赖判断）", "estimated (judgment)"), "interpolated": L("插值", "interpolated"),
               "run_rate": L("运行率", "run-rate"), "long_tail": L("长尾", "long tail")}
        parts = [f"{lab.get(k, k)} {x / tot * 100:.0f}%" for k, x in sorted(comp.items(), key=lambda kv: -kv[1]) if x > 0]
        if tail_rev:
            parts.append(L(f"（其中长尾 {tail_rev / tot * 100:.0f}%）", f"(long tail {tail_rev / tot * 100:.0f}% of the total)"))
        out += ["", L(f"### 当前规模的数据构成（{y0}）", f"### What the current market rests on ({y0})"), "", "- " + "；".join(parts) if zh_join(L) else "- " + "; ".join(parts)]
        weak = comp.get("estimated", 0) / tot
        if weak > 0.5:
            out.append(L(f"- 依赖判断假设的部分（估计，例如 ARR × 归因比例）占 {weak * 100:.0f}%，超过一半：回复里把可观测的核心玩家和归因、长尾分两层报告，并说明标题数字主要取决于哪几个归因假设。",
                         f"- Judgment-based share (estimated, e.g. ARR x attribution share) is {weak * 100:.0f}%, more than half: report observed core players and attributed/long-tail revenue separately and name the attribution assumptions that drive the headline."))
    cal = [a for a in m.get("assumptions", []) if a.get("calibrated")]
    if cal:
        out += ["", L("### 需求侧不独立的部分", "### Demand-side items that are not independent"), "",
                L("- 以下假设由自下而上结果或检查校准，用到它们的单元，对账不是独立验证：", "- These assumptions were calibrated to the bottom-up result or a check; reconciliation of the cells that use them is not an independent test:")]
        out += [f"  - {a['id']} {a.get('name', '')}" for a in cal]
    named = [p for p in eng.players if p.get("type") != "long_tail"]
    named.sort(key=lambda p: -(v.get(f"pl.{p['id']}.rev.{y0}") or 0))
    tail = [p for p in eng.players if p.get("type") == "long_tail"]
    show = named[:10] + tail
    if show:
        out += ["", L(f"### 玩家收入与份额（{mu}）", f"### Player revenue and share ({mu})"), "",
                "| " + L("玩家", "Player") + " | " + " | ".join(str(y) for y in hist) + " | " + " | ".join(L(f"{y} 份额", f"{y} share") for y in hist) + " | CAGR |",
                "|---|" + "---:|" * (2 * len(hist) + 1)]
        for p in show:
            pid = p["id"]
            out.append(f"| {p.get('name', pid)} | " + " | ".join(fmt(v.get(f"pl.{pid}.rev.{y}")) for y in hist) + " | "
                       + " | ".join(fmt(v.get(f"shr.rev.{pid}.{y}"), True) for y in hist) + f" | {fmt(v.get(f'pcagr.{pid}'), True)} |")
        if len(named) > 10:
            out.append(L(f"（另有 {len(named) - 10} 家具名玩家见 Excel 07_玩家）", f"({len(named) - 10} more named players in the workbook)"))
    out += ["", L("### 集中度", "### Concentration"), "", "| | " + " | ".join(str(y) for y in hist) + " |", "|---|" + "---:|" * len(hist)]
    for k in ("cr3", "cr5", "hhi"):
        out.append(f"| {k.upper()} | " + " | ".join(fmt(v.get(f"conc.{k}.{y}"), k != "hhi") for y in hist) + " |")
    if eng.fc and any(f"sct.base.{t}" in v for t in eng.fc):
        yrs = [y0] + list(eng.fc)
        out += ["", L(f"### 情景路径（{mu}）", f"### Scenario paths ({mu})"), "", "| | " + " | ".join(str(t) for t in yrs) + " |", "|---|" + "---:|" * len(yrs)]
        for c, zc, ec in (("conservative", "保守", "Conservative"), ("base", "中性", "Base"), ("aggressive", "激进", "Aggressive")):
            out.append(f"| {L(zc, ec)} | " + " | ".join(fmt(v.get(f"sct.{c}.{t}")) for t in yrs) + " |")
    fr = m.get("frontier")
    if fr and "fr.ceiling" in v:
        out += ["", L("### 前沿测算", "### Frontier sizing"), ""]
        for lens in fr.get("lenses", []):
            out.append(f"- {L('镜头', 'Lens')} {lens.get('name', lens['id'])}: {fmt(v.get('fl.%s.value' % lens['id']))} {mu}")
        out.append(f"- {L('选用天花板', 'Chosen ceiling')}: {fmt(v.get('fr.ceiling'))} {mu}")
        for c, zc, ec in (("conservative", "保守", "Conservative"), ("base", "中性", "Base"), ("aggressive", "激进", "Aggressive")):
            t = eng.fc[-1] if eng.fc else y0
            if f"fr.{c}.p.{t}" in v:
                out.append(f"- {L(zc, ec)} {t}: {L('渗透率', 'penetration')} {fmt(v.get(f'fr.{c}.p.{t}'), True)}，{L('规模', 'market')} {fmt(v.get(f'fr.{c}.m.{t}'))} {mu}")
    if "sam.rev" in v:
        out += ["", L("### 可服务市场与被测公司", "### SAM and subject"), ""]
        for nid, zl, el, pc in (("sam.rev", "SAM", "SAM", False), ("som.rev", "被测公司收入", "Subject revenue", False),
                                ("som.rev_share", "占 SAM", "Share of SAM", True), ("som.user_share", "用户份额", "User share", True)):
            if nid in v:
                out.append(f"- {L(zl, el)}: {fmt(v.get(nid), pc)}")
    return out


def summary_md(eng, files, report):
    m, v = eng.m, eng.values
    meta = m["meta"]
    zh = meta.get("lang", "zh") == "zh"
    L = (lambda a, b: a) if zh else (lambda a, b: b)
    mu, uu, y0 = meta.get("money_unit", ""), meta.get("user_unit", ""), eng.y0
    rows = [(L(f"当前规模 L2（{y0}）", f"Current market L2 ({y0})"), fmt(v.get("hl.l2_rev")) + f" {mu}")]
    if "hl.l1_rev" in v:
        rows.append((L("潜在规模 L1", "Potential market L1"), fmt(v.get("hl.l1_rev")) + f" {mu}"))
        rows.append((L("收入渗透率", "Revenue penetration"), fmt(v.get("hl.pen_rev"), True)))
    rows.append((L(f"历史 CAGR {eng.y_first}–{y0}", f"CAGR {eng.y_first}-{y0}"), fmt(v.get("hl.cagr_hist"), True)))
    if eng.fc and "hl.fc.base" in v:
        last = eng.fc[-1]
        for c, zc, ec in (("conservative", "保守", "Conservative"), ("base", "中性", "Base"), ("aggressive", "激进", "Aggressive")):
            rows.append((L(f"{zc}情景 {last}", f"{ec} {last}"), fmt(v.get(f"hl.fc.{c}")) + f" {mu}（CAGR {fmt(v.get(f'hl.fcagr.{c}'), True)}）"))
    if "hl.active_users" in v:
        au = v.get("hl.active_users")
        rows.append((L("活跃用户（去重）", "Active users (de-dup.)"),
                     fmt(au) + f" {uu}" if au is not None else L("未测（需求侧没有用户或客户数）", "not measured (no demand-side user or customer counts)")))
    rows.append(("CR3 / HHI", f"{fmt(v.get('hl.cr3'), True)} / {fmt(v.get('hl.hhi'))}"))
    b = getattr(eng, "bounds", {})
    lines = [f"# {meta.get('title')}", "", L("| 指标 | 数值 |", "| Metric | Value |"), "|---|---|"]
    lines += [f"| {a} | {b_} |" for a, b_ in rows]
    if b:
        lines += ["", L("区间（所有带区间假设同时取不利/有利端）：", "Range (all ranged assumptions at their ends):")]
        bn = {"hl.l2_rev": L("当前规模 L2", "Current L2"), "hl.l1_rev": L("潜在规模 L1", "Potential L1")}
        for k, x in b.items():
            k = bn.get(k, L("中性情景 ", "Base case ") + k.split(".")[-1] if k.startswith("sct.") else k)
            lines.append(f"- {k}: {fmt(x.get('low'))} – {fmt(x.get('high'))}（{L('点值', 'point')} {fmt(x.get('point'))}）")
    lines += detail_md(eng, L, mu, uu)
    tor = getattr(eng, "tornado", [])[:3]
    if tor:
        names = {a["id"]: a.get("name", a["id"]) for a in m.get("assumptions", [])}
        lines += ["", L("最敏感的假设：", "Most sensitive assumptions:")] + [f"- {names.get(t['id'], t['id'])}（{t['id']}）" for t in tor]
    att = [c for c in eng.check_rows if c["status"] != "OK"]
    lines += ["", L("需要说明的检查项：", "Checks needing a note:")] + ([f"- {c['status']} {c['name']} = {c['value']}" for c in att] or [L("- 无", "- none")])
    wb = report.get("workbook", {})
    if wb:
        lines += ["", L(f"Excel 复核：{wb.get('formulas')} 个公式由 LibreOffice 独立重算，{wb.get('mismatches')} 处不一致，{wb.get('errors')} 个错误值。",
                        f"Workbook check: {wb.get('formulas')} formulas recalculated by LibreOffice, {wb.get('mismatches')} mismatches, {wb.get('errors')} error values.")]
    ap = report.get("app", {})
    if ap:
        lines.append(L(f"应用复核：浏览器引擎与 Python 引擎 {ap.get('nodes')} 个节点，{ap.get('mismatches')} 处不一致。",
                       f"App check: {ap.get('nodes')} nodes, {ap.get('mismatches')} mismatches between browser and Python engines."))
    lines += ["", L("文件：", "Files:")] + [f"- {p.name}" for p in files]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--outdir")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--no-recalc", action="store_true")
    a = ap.parse_args(argv)
    mp = Path(a.model)
    print("1/5 validate")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = VM.main([str(mp)] + (["--strict"] if a.strict else []))
    text = buf.getvalue()
    print(text, end="")
    errs = [ln for ln in text.splitlines() if ln.startswith("ERROR")]
    draft = False
    if rc != 0:
        if errs and all(ln.split()[1].startswith("check:") for ln in errs) and not a.strict:
            draft = True
            print("DRAFT: the model computes but fails model checks; building files for diagnosis only, not for delivery.")
        else:
            print("BLOCKED: fix the validation errors above, then rerun.")
            return 1
    print("2/5 compute")
    try:
        eng = M.run(mp)
    except M.ModelError as exc:
        print(f"BLOCKED: {exc}")
        return 1
    if eng.errors:
        print("BLOCKED: calculation errors:\n  " + "\n  ".join(eng.errors[:10]))
        return 1
    out = Path(a.outdir) if a.outdir else mp.parent
    out.mkdir(parents=True, exist_ok=True)
    base = slug(eng.m["meta"].get("title", "market"))
    xlsx, html, md, cj = out / f"{base}-model.xlsx", out / f"{base}-app.html", out / f"{base}-summary.md", out / f"{base}-check.json"
    print("3/5 workbook")
    BW.build(mp, xlsx, eng=eng)
    print("4/5 app")
    BA.build(mp, html, eng=eng)
    print("5/5 independent checks")
    report = {"engine_checks": eng.check_rows}
    ok = True
    if not a.no_recalc:
        ok &= CO.check_workbook(mp, xlsx, eng, report)
    ok &= CO.check_app(html, eng, report)
    cj.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md.write_text(summary_md(eng, [xlsx, html], report), encoding="utf-8")
    wb = report.get("workbook", {})
    if wb:
        print(f"  workbook: {wb.get('status')} ({wb.get('formulas')} formulas, {wb.get('mismatches')} mismatches, {wb.get('errors')} errors, live link {wb.get('live_link', {}).get('status')})")
    apr = report.get("app", {})
    print(f"  app: {apr.get('status')} ({apr.get('nodes')} nodes, {apr.get('mismatches')} mismatches) {apr.get('reason', '')}")
    blocking = [c for c in eng.check_rows if c["status"] == "CHECK"]
    for c in eng.check_rows:
        if c["status"] != "OK":
            print(f"  {c['status']}: {c['name']} = {c['value']}  [{c['where']}]")
    print(f"wrote {xlsx.name}, {html.name}, {md.name}")
    if not ok:
        print("BLOCKED: output checks failed; see " + cj.name)
        return 1
    if blocking or draft:
        print("NOT DELIVERABLE: fix the CHECK items (or explain them in reconciliation_notes and adjust the model), then rerun.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
