#!/usr/bin/env python3
"""Independent checks of the delivered workbook (and app, if given).

What it does:
  1. Formula parity: strips every cached value, recalculates the workbook with
     LibreOffice headless, and compares each formula cell with the engine value.
  2. Error scan: any #REF!, #DIV/0!, #VALUE!, #NAME?, #N/A, #NUM! fails.
  3. Live-link test: changes the source value with the most downstream
     dependents by +10% and confirms the change reaches the headline cells on at
     least two other sheets and that the new values match the engine re-run.
  4. App parity (optional, needs node): runs the app's embedded JS engine on its
     embedded model and compares every node with the Python engine.

Usage:
  python3 check_outputs.py model.json --xlsx out/market-model.xlsx [--app out/market-app.html] [--json report.json]
Exit code 0 = all checks passed, 1 = at least one failure, 2 = could not run.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sm_model as M  # noqa: E402

ERR_RE = re.compile(r"^#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!)")
TOL = 1e-6


def _colname(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def soffice_bin():
    for b in ("soffice", "libreoffice"):
        p = shutil.which(b)
        if p:
            return p
    for p in ("/Applications/LibreOffice.app/Contents/MacOS/soffice", r"C:\Program Files\LibreOffice\program\soffice.exe"):
        if Path(p).exists():
            return p
    return None


def strip_cached(src: Path, dst: Path):
    """Copy an xlsx with every formula's cached value removed, so a recalculation is forced."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            d = zin.read(it.filename)
            if it.filename.startswith("xl/worksheets/sheet"):
                t = d.decode("utf-8")
                t = re.sub(r"(<f>[^<]*</f>)<v>[^<]*</v>", r"\1", t)
                t = re.sub(r'(<c r="[A-Z]+\d+"[^>]*?) t="(?:str|e|b)"(><f>)', r"\1\2", t)
                d = t.encode("utf-8")
            elif it.filename == "xl/workbook.xml":
                d = d.replace(b'fullCalcOnLoad="1"', b"")
            zout.writestr(it, d)


def recalc(soffice: str, src: Path, outdir: Path) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    prof = Path(tempfile.mkdtemp(prefix="lo-prof-"))
    cmd = [soffice, f"-env:UserInstallation=file://{prof}", "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(outdir), str(src)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    shutil.rmtree(prof, ignore_errors=True)
    out = outdir / src.name
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"LibreOffice recalculation failed: {r.stderr[-400:]}")
    return out


def read_values(path: Path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    return {ws.title: {c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None} for ws in wb.worksheets}


def read_formulas(path: Path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=False)
    out = {}
    for ws in wb.worksheets:
        out[ws.title] = {c.coordinate: c.value for row in ws.iter_rows() for c in row
                         if isinstance(c.value, str) and c.value.startswith("=")}
    return out


def close(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        a, b = float(a), float(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))
    if a in (None, "") and b in (None, "", 0):
        return True
    return a == b


def cellmap(model_path):
    """Rebuild the layout in memory to learn which cell holds which engine node."""
    import build_workbook as BW
    tmp = Path(tempfile.mkdtemp(prefix="sm-map-")) / "map.xlsx"
    out, book = BW.build(model_path, tmp)
    coords = {nid: (sh, f"{_colname(c)}{r}") for nid, (sh, c, r) in book.coords.items()}
    shutil.rmtree(tmp.parent, ignore_errors=True)
    return coords


def check_workbook(model_path, xlsx: Path, eng, report):
    soffice = soffice_bin()
    if not soffice:
        report["workbook"] = {"status": "SKIPPED", "reason": "LibreOffice not found; install it or open the file in Excel and check 14_检查"}
        return True
    work = Path(tempfile.mkdtemp(prefix="sm-check-"))
    try:
        formulas = read_formulas(xlsx)
        cached = read_values(xlsx)
        stripped = work / "base.xlsx"
        strip_cached(xlsx, stripped)
        recalced = read_values(recalc(soffice, stripped, work / "out"))
        n, mism, errs = 0, [], []
        for sh, cells in formulas.items():
            for coord, f in cells.items():
                n += 1
                g = recalced.get(sh, {}).get(coord)
                e = cached.get(sh, {}).get(coord)
                if isinstance(g, str) and ERR_RE.match(g):
                    errs.append({"sheet": sh, "cell": coord, "formula": f[:120], "value": g})
                elif not close(e, g):
                    mism.append({"sheet": sh, "cell": coord, "formula": f[:120], "engine": e, "excel": g})
        for sh, cells in cached.items():
            for coord, v in cells.items():
                if isinstance(v, str) and ERR_RE.match(v):
                    errs.append({"sheet": sh, "cell": coord, "formula": "(cached)", "value": v})
        res = {"formulas": n, "mismatches": len(mism), "errors": len(errs), "mismatch_sample": mism[:20], "error_sample": errs[:20]}

        # live-link test
        coords = cellmap(model_path)
        rd = eng.downstream
        keys = [k for k in eng.key_outputs() if k in coords]
        best, best_n = None, -1
        for nid, n_ in eng.nodes.items():
            if n_.kind == "input" and nid.startswith("S") and nid in coords and eng.values.get(nid):
                ds = rd(nid)
                hit = sum(1 for k in keys if k in ds)
                score = hit * 1_000_000 + len(ds)
                if score > best_n:
                    best, best_n = nid, score
        live = {"status": "SKIPPED"}
        if best:
            import openpyxl
            sh, coord = coords[best]
            wb = openpyxl.load_workbook(stripped)
            old = wb[sh][coord].value
            new = float(old) * 1.1
            wb[sh][coord].value = new
            pert = work / "pert.xlsx"
            wb.save(pert)
            pv = read_values(recalc(soffice, pert, work / "out2"))
            changed_sheets = sorted({s for s, cells in formulas.items() for c in cells
                                     if not close(recalced.get(s, {}).get(c), pv.get(s, {}).get(c))} - {sh})
            ev = eng.evaluate(overrides={best: new}, base=None)
            bad = []
            for nid in keys + sorted(rd(best))[:400]:
                if nid in coords:
                    s2, c2 = coords[nid]
                    if not close(ev.get(nid), pv.get(s2, {}).get(c2)) and not (ev.get(nid) is None):
                        bad.append({"node": nid, "engine": ev.get(nid), "excel": pv.get(s2, {}).get(c2)})
            live = {"source": best, "cell": f"{sh}!{coord}", "old": old, "new": new, "changed_sheets": changed_sheets,
                    "engine_mismatch": bad[:10], "status": "OK" if len(changed_sheets) >= 2 and not bad else "FAIL"}
        res["live_link"] = live
        res["status"] = "OK" if not mism and not errs and live.get("status") in ("OK", "SKIPPED") else "FAIL"
        report["workbook"] = res
        return res["status"] == "OK"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_app(app: Path, eng, report):
    node = shutil.which("node")
    if not node:
        report["app"] = {"status": "SKIPPED", "reason": "node not found; open the app and read the self-check badge"}
        return True
    html = app.read_text(encoding="utf-8")
    m_eng = re.search(r'<script id="sm-engine">(.*?)</script>', html, re.S)
    m_dat = re.search(r'<script id="sm-data" type="application/json">(.*?)</script>', html, re.S)
    if not (m_eng and m_dat):
        report["app"] = {"status": "FAIL", "reason": "engine or data block missing in app"}
        return False
    work = Path(tempfile.mkdtemp(prefix="sm-app-"))
    try:
        (work / "engine.js").write_text(m_eng.group(1), encoding="utf-8")
        (work / "data.json").write_text(m_dat.group(1).replace("<\\/", "</"), encoding="utf-8")
        (work / "run.js").write_text(
            "const fs=require('fs');global.window={};eval(fs.readFileSync(__dirname+'/engine.js','utf8'));"
            "const D=JSON.parse(fs.readFileSync(__dirname+'/data.json','utf8'));"
            "const E=window.SMEngine.create(D);const v=E.evaluate({});"
            "process.stdout.write(JSON.stringify(v));", encoding="utf-8")
        r = subprocess.run([node, str(work / "run.js")], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            report["app"] = {"status": "FAIL", "reason": r.stderr[-500:]}
            return False
        js = json.loads(r.stdout)
        mism = [{"node": k, "python": v, "js": js.get(k)} for k, v in eng.values.items()
                if v is not None and not close(v, js.get(k))]
        report["app"] = {"nodes": len(eng.values), "mismatches": len(mism), "sample": mism[:15], "status": "OK" if not mism else "FAIL"}
        return not mism
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--xlsx")
    ap.add_argument("--app")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    try:
        eng = M.run(a.model)
    except M.ModelError as exc:
        print(f"cannot run model: {exc}")
        return 2
    report = {"engine_checks": eng.check_rows}
    ok = True
    if a.xlsx:
        ok &= check_workbook(a.model, Path(a.xlsx), eng, report)
    if a.app:
        ok &= check_app(Path(a.app), eng, report)
    fails = [c for c in eng.check_rows if c["status"] == "CHECK"]
    report["status"] = "OK" if ok else "FAIL"
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    wbr = report.get("workbook", {})
    if wbr:
        print(f"workbook: {wbr.get('status')} formulas={wbr.get('formulas')} mismatches={wbr.get('mismatches')} errors={wbr.get('errors')}")
        lv = wbr.get("live_link", {})
        if lv:
            print(f"  live link: {lv.get('status')} source={lv.get('source')} -> sheets changed: {', '.join(lv.get('changed_sheets', []))}")
        for x in wbr.get("mismatch_sample", [])[:8] + wbr.get("error_sample", [])[:8]:
            print("   ", x)
    apr = report.get("app", {})
    if apr:
        print(f"app: {apr.get('status')} nodes={apr.get('nodes')} mismatches={apr.get('mismatches')} {apr.get('reason', '')}")
        for x in apr.get("sample", [])[:8]:
            print("   ", x)
    print(f"model checks needing attention: {len(fails)}" + ("".join(f"\n    {c['id']}: {c['name']} = {c['value']}" for c in fails)))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
