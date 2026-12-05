/* size-market v3 offline app. Reads #sm-data, recalculates with window.SMEngine, draws inline SVG. No network. */
(function () {
  "use strict";
  var D = JSON.parse(document.getElementById("sm-data").textContent);
  var E = window.SMEngine.create(D);
  var ZH = D.lang === "zh";
  function L(zh, en) { return ZH ? zh : en; }
  var Y = D.years, H = Y.hist, FC = Y.fc || [], Y0 = Y.y0, YF = Y.first;
  var LAST = FC.length ? FC[FC.length - 1] : null;
  var NARROW = window.innerWidth < 640;
  function CW(w) { return NARROW ? 380 : (w || 640); }
  var CASES = ["conservative", "base", "aggressive"];
  var CASE_COLOR = { conservative: "#8FA1B5", base: "#1F3A5F", aggressive: "#2F6DB5" };
  var PAL = ["#1F3A5F", "#2F6DB5", "#6FA8DC", "#3E8E7E", "#9CC5A1", "#C9A227", "#D9895B", "#9C5B7E", "#7A8FA6", "#B9C3CF", "#4F6D8F", "#A8C6E6"];
  var MU = D.meta.money_unit || "", UU = D.meta.user_unit || "";
  var LB = D.labels || {};
  var DIMS = ["region", "category", "segment"];
  var DIMNAME = { region: L("地区", "Region"), category: L("品类", "Category"), segment: L("客群", "Segment") };
  var NM = {};
  DIMS.forEach(function (d) { NM[d] = {}; (D.dims[d] || []).forEach(function (x) { NM[d][x.id] = x.name || x.id; }); });
  var MEM = {}; DIMS.forEach(function (d) { MEM[d] = (D.dims[d] || []).map(function (x) { return x.id; }); });
  var PL = {}; D.players.forEach(function (p) { PL[p.id] = p; });
  var PIDS = D.players.map(function (p) { return p.id; });
  var NAMED = D.players.filter(function (p) { return p.named; }).map(function (p) { return p.id; });
  var ASM = {}; D.assumptions.forEach(function (a) { ASM[a.id] = a; });
  var SRC = {}; D.sources.forEach(function (s) { SRC[s.id] = s; });

  // ------------------------------------------------------------------ values
  var BASE = E.evaluate({});
  var V = BASE, OV = {};
  function v(id) { var x = V[id]; return x === undefined ? null : x; }
  function bv(id) { var x = BASE[id]; return x === undefined ? null : x; }
  function has(id) { return id in E.kind; }
  function measured(id) { return has(id) && E.kind[id] !== "blank"; }
  function recompute() { V = Object.keys(OV).length ? E.evaluate(OV) : BASE; }

  // self-check against the Python engine values embedded at build time
  var selfCheck = (function () {
    var n = 0, bad = [];
    Object.keys(D.expect).forEach(function (k) {
      n++;
      var a = D.expect[k], b = BASE[k];
      if (a === null && (b === null || b === undefined)) return;
      if (a === null || b === null || b === undefined || Math.abs(a - b) > 1e-6 * Math.max(1, Math.abs(a), Math.abs(b))) bad.push(k);
    });
    return { n: n, bad: bad };
  })();

  // ------------------------------------------------------------------ format
  var LOC = ZH ? "zh-CN" : "en-US";
  function num(x, d) {
    if (x === null || x === undefined || !isFinite(x)) return "—";
    if (x === 0 && d === undefined) return "0";
    if (d === undefined) d = Math.abs(x) >= 1000 ? 0 : (Math.abs(x) >= 10 ? 1 : 2);
    return x.toLocaleString(LOC, { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fm(x) { return num(x); }
  function pct(x, d) { if (x === null || x === undefined || !isFinite(x)) return "—"; return (x * 100).toFixed(d === undefined ? 1 : d) + "%"; }
  function pp(x) { if (x === null || !isFinite(x)) return "—"; if (Math.abs(x) < 0.0005) return "0.0 pp"; return (x >= 0 ? "+" : "") + (x * 100).toFixed(1) + " pp"; }
  function xx(x) { return x === null || !isFinite(x) ? "—" : x.toFixed(2) + "x"; }
  function esc(s) { return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function cagr(a, b, n) { return a > 0 && n > 0 ? Math.pow(b / a, 1 / n) - 1 : null; }
  function lab(k) { return LB[k] || k; }
  function colorOf(i) { return PAL[i % PAL.length]; }
  function safeUrl(u) { return /^https?:\/\//i.test(u || "") ? u : null; }

  // ------------------------------------------------------------------ svg
  function niceMax(m) {
    if (!(m > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log10(m))), f = m / p;
    var steps = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10], n = 10;
    for (var i = 0; i < steps.length; i++) { if (f <= steps[i] + 1e-9) { n = steps[i]; break; } }
    return n * p;
  }
  function axisFmt(t, pctMode) { return pctMode ? Math.round(t * 100) + "%" : num(t, t !== 0 && Math.abs(t) < 10 ? 1 : 0); }

  function lineChart(o) {
    var W = CW(o.w), Hh = NARROW ? Math.round((o.h || 230) * 0.85) : (o.h || 230), ml = 54, mr = 14, mt = 10, mb = 24, xs = o.xs;
    var all = [];
    o.series.forEach(function (s) { xs.forEach(function (x) { var y = s.vals[x]; if (y !== null && y !== undefined && isFinite(y)) all.push(y); }); });
    var amax = Math.max.apply(null, all.concat([0]));
    var ymax = o.pct && amax <= 1 ? Math.min(1, niceMax(amax * 1.04)) : niceMax(amax * 1.04), ymin = Math.min(0, Math.min.apply(null, all.concat([0])));
    var iw = W - ml - mr, ih = Hh - mt - mb;
    function X(i) { return ml + (xs.length === 1 ? iw / 2 : (i * iw) / (xs.length - 1)); }
    function Yp(y) { return mt + ih - ((y - ymin) / (ymax - ymin || 1)) * ih; }
    var s = '<svg class="chart" viewBox="0 0 ' + W + " " + Hh + '" role="img">';
    if (o.split !== undefined) {
      var si = xs.indexOf(o.split);
      if (si >= 0 && si < xs.length - 1) s += '<rect x="' + X(si) + '" y="' + mt + '" width="' + (X(xs.length - 1) - X(si)) + '" height="' + ih + '" fill="#F2F5F9"/>' +
        '<text x="' + (X(si) + 6) + '" y="' + (mt + 12) + '" font-size="10.5" fill="#6B7A8D">' + esc(L("预测", "Forecast")) + "</text>";
    }
    for (var k = 0; k <= 4; k++) {
      var t = ymin + ((ymax - ymin) * k) / 4, yy = Yp(t);
      s += '<line x1="' + ml + '" x2="' + (W - mr) + '" y1="' + yy + '" y2="' + yy + '" stroke="#E6EBF1"/>' +
        '<text x="' + (ml - 6) + '" y="' + (yy + 3.5) + '" font-size="10.5" text-anchor="end" fill="#6B7A8D">' + axisFmt(t, o.pct) + "</text>";
    }
    xs.forEach(function (x, i) { s += '<text x="' + X(i) + '" y="' + (Hh - 6) + '" font-size="10.5" text-anchor="middle" fill="#6B7A8D">' + esc(x) + "</text>"; });
    o.series.forEach(function (se) {
      var pts = [];
      xs.forEach(function (x, i) { var y = se.vals[x]; if (y !== null && y !== undefined && isFinite(y)) pts.push([X(i), Yp(y), x, y]); });
      if (!pts.length) return;
      s += '<path d="M' + pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join("L") + '" fill="none" stroke="' + se.color + '" stroke-width="' + (se.width || 2) + '"' + (se.dash ? ' stroke-dasharray="5 4"' : "") + "/>";
      pts.forEach(function (p) {
        s += '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="3" fill="#fff" stroke="' + se.color + '" stroke-width="1.6"><title>' + esc(se.name + " " + p[2] + ": " + (o.pct ? pct(p[3]) : num(p[3]))) + "</title></circle>";
      });
    });
    return s + "</svg>" + legend(o.series.map(function (se) { return [se.name, se.color]; }));
  }

  function legend(items) {
    return '<div class="legend">' + items.map(function (it) { return "<span><i style=\"background:" + it[1] + '"></i>' + esc(it[0]) + "</span>"; }).join("") + "</div>";
  }

  function stackCols(o) {
    var W = CW(o.w), Hh = NARROW ? Math.round((o.h || 230) * 0.85) : (o.h || 230), ml = 54, mr = 10, mt = 10, mb = 24, xs = o.xs;
    var tot = xs.map(function (x) { return o.series.reduce(function (a, se) { return a + Math.max(0, se.vals[x] || 0); }, 0); });
    var ymax = o.norm ? 1 : niceMax(Math.max.apply(null, tot.concat([0])) * 1.04);
    var iw = W - ml - mr, ih = Hh - mt - mb, bw = Math.min(56, (iw / xs.length) * 0.62);
    function Yp(y) { return mt + ih - (y / ymax) * ih; }
    var s = '<svg class="chart" viewBox="0 0 ' + W + " " + Hh + '">';
    for (var k = 0; k <= 4; k++) {
      var t = (ymax * k) / 4, yy = Yp(t);
      s += '<line x1="' + ml + '" x2="' + (W - mr) + '" y1="' + yy + '" y2="' + yy + '" stroke="#E6EBF1"/><text x="' + (ml - 6) + '" y="' + (yy + 3.5) + '" font-size="10.5" text-anchor="end" fill="#6B7A8D">' + axisFmt(t, o.norm) + "</text>";
    }
    xs.forEach(function (x, i) {
      var cx = ml + (iw / xs.length) * (i + 0.5), acc = 0;
      o.series.forEach(function (se) {
        var val = Math.max(0, se.vals[x] || 0), h = o.norm ? (tot[i] ? val / tot[i] : 0) : val;
        if (h <= 0) return;
        var y1 = Yp(acc + h), y2 = Yp(acc);
        s += '<rect x="' + (cx - bw / 2) + '" y="' + y1 + '" width="' + bw + '" height="' + Math.max(0.5, y2 - y1) + '" fill="' + se.color + '"><title>' + esc(se.name + " " + x + ": " + num(val) + (tot[i] ? " (" + pct(val / tot[i]) + ")" : "")) + "</title></rect>";
        acc += h;
      });
      s += '<text x="' + cx + '" y="' + (Hh - 6) + '" font-size="10.5" text-anchor="middle" fill="#6B7A8D">' + esc(x) + "</text>";
      if (!o.norm) s += '<text x="' + cx + '" y="' + (Yp(tot[i]) - 4) + '" font-size="10" text-anchor="middle" fill="#46566B">' + num(tot[i]) + "</text>";
    });
    return s + "</svg>" + legend(o.series.map(function (se) { return [se.name, se.color]; }));
  }

  function barsH(items, o) {
    o = o || {};
    var mx = o.max || Math.max.apply(null, items.map(function (i) { return Math.abs(i.value || 0); }).concat([0])) || 1;
    return '<div class="hb">' + items.map(function (it) {
      var w = Math.max(it.value > 0 ? 0.4 : 0, (Math.abs(it.value || 0) / mx) * 100);
      var txt = it.right !== undefined ? it.right : (o.fmt || num)(it.value);
      return '<div class="hb-l" title="' + esc(it.label) + '">' + esc(it.label) + '</div><div class="hb-t"><div class="hb-b" style="width:calc(' + (w * 0.62).toFixed(2) + "%);background:" + (it.color || "#2F6DB5") + '" title="' + esc(it.label + ": " + txt) + '"></div><div class="hb-v">' + esc(txt) + "</div></div>";
    }).join("") + "</div>";
  }

  function squarify(items, x, y, w, h) {
    var total = items.reduce(function (a, i) { return a + Math.max(0, i.value); }, 0), out = [];
    if (!(total > 0) || w <= 0 || h <= 0) return out;
    var sc = (w * h) / total;
    var nodes = items.filter(function (i) { return i.value > 0; }).map(function (i) { return { it: i, a: i.value * sc }; }).sort(function (a, b) { return b.a - a.a; });
    var rx = x, ry = y, rw = w, rh = h, row = [];
    function worst(r, len) {
      var s = 0, mx = 0, mn = Infinity;
      r.forEach(function (q) { s += q.a; mx = Math.max(mx, q.a); mn = Math.min(mn, q.a); });
      return Math.max((len * len * mx) / (s * s), (s * s) / (len * len * mn));
    }
    function lay(r) {
      var s = r.reduce(function (a, q) { return a + q.a; }, 0);
      if (rw >= rh) { var cw = s / rh, cy = ry; r.forEach(function (q) { var ch = q.a / cw; out.push({ it: q.it, x: rx, y: cy, w: cw, h: ch }); cy += ch; }); rx += cw; rw -= cw; }
      else { var chh = s / rw, cx = rx; r.forEach(function (q) { var cww = q.a / chh; out.push({ it: q.it, x: cx, y: ry, w: cww, h: chh }); cx += cww; }); ry += chh; rh -= chh; }
    }
    var i = 0;
    while (i < nodes.length) {
      var len = Math.min(rw, rh), n = nodes[i];
      if (!row.length || worst(row.concat([n]), len) <= worst(row, len)) { row.push(n); i++; }
      else { lay(row); row = []; }
    }
    if (row.length) lay(row);
    return out;
  }

  function treemap(items, o) {
    var W = CW(o.w), Hh = NARROW ? 300 : (o.h || 340), total = items.reduce(function (a, i) { return a + Math.max(0, i.value); }, 0);
    var s = '<svg class="chart tm" viewBox="0 0 ' + W + " " + Hh + '">';
    squarify(items, 0, 0, W, Hh).forEach(function (r) {
      var it = r.it, kids = it.children && it.children.length ? it.children : null, head = kids && r.h > 34 ? 16 : 0;
      s += '<g data-act="tm" data-id="' + esc(it.id) + '">';
      if (kids) {
        s += '<rect x="' + r.x + '" y="' + r.y + '" width="' + r.w + '" height="' + r.h + '" fill="' + it.color + '" opacity=".25"><title>' + esc(it.label + ": " + num(it.value) + " (" + pct(it.value / total) + ")") + "</title></rect>";
        squarify(kids, r.x + 1.5, r.y + head + 1.5, r.w - 3, r.h - head - 3).forEach(function (c) {
          s += '<rect x="' + c.x + '" y="' + c.y + '" width="' + c.w + '" height="' + c.h + '" fill="' + c.it.color + '"><title>' + esc(it.label + " / " + c.it.label + ": " + num(c.it.value) + " (" + pct(c.it.value / total) + ")") + "</title></rect>";
          if (c.w > 52 && c.h > 26) s += '<text x="' + (c.x + 4) + '" y="' + (c.y + 13) + '" font-size="10.5" fill="#fff" pointer-events="none">' + esc(clip(c.it.label, c.w)) + "</text>";
        });
        if (head) s += '<text x="' + (r.x + 4) + '" y="' + (r.y + 12) + '" font-size="11.5" font-weight="600" fill="#16263A" pointer-events="none">' + esc(clip(it.label + " " + pct(it.value / total), r.w)) + "</text>";
      } else {
        s += '<rect x="' + r.x + '" y="' + r.y + '" width="' + r.w + '" height="' + r.h + '" fill="' + it.color + '"><title>' + esc(it.label + ": " + num(it.value) + " (" + pct(it.value / total) + ")") + "</title></rect>";
        if (r.w > 50 && r.h > 30) s += '<text x="' + (r.x + 5) + '" y="' + (r.y + 15) + '" font-size="11.5" font-weight="600" fill="#fff" pointer-events="none">' + esc(clip(it.label, r.w)) + '</text><text x="' + (r.x + 5) + '" y="' + (r.y + 29) + '" font-size="10.5" fill="#fff" pointer-events="none">' + esc(pct(it.value / total)) + "</text>";
      }
      s += "</g>";
    });
    return s + "</svg>";
  }
  function clip(t, w) { var n = Math.max(2, Math.floor(w / 11)); t = String(t); return t.length > n ? t.slice(0, n - 1) + "…" : t; }

  function tornado(rows, base, fmt) {
    if (!rows.length) return '<div class="empty">' + esc(L("没有影响这个结果的带区间假设。", "No ranged assumption affects this output.")) + "</div>";
    var lo = Math.min.apply(null, rows.map(function (r) { return Math.min(r.lo, r.hi); }).concat([base]));
    var hi = Math.max.apply(null, rows.map(function (r) { return Math.max(r.lo, r.hi); }).concat([base]));
    var span = hi - lo || Math.abs(base) || 1;
    function P(x) { return ((x - lo) / span) * 100; }
    var b = P(base);
    return '<div class="tn">' + rows.map(function (r) {
      var a1 = P(r.lo), a2 = P(r.hi);
      return '<div class="tn-l">' + esc(r.label) + '</div><div class="tn-t"><div class="tn-0" style="left:' + b.toFixed(2) + '%"></div>' +
        '<div class="tn-b lo" style="left:' + Math.min(a1, b).toFixed(2) + "%;width:" + Math.abs(b - a1).toFixed(2) + '%" title="' + esc(L("取低值 ", "At low ") + fmt(r.lo)) + '"></div>' +
        '<div class="tn-b hi" style="left:' + Math.min(a2, b).toFixed(2) + "%;width:" + Math.abs(a2 - b).toFixed(2) + '%" title="' + esc(L("取高值 ", "At high ") + fmt(r.hi)) + '"></div></div>' +
        '<div class="tn-v">' + esc(fmt(r.lo) + " – " + fmt(r.hi)) + "</div>";
    }).join("") + '</div><div class="small muted" style="margin-top:4px">' + esc(L("竖线 = 当前值 ", "Line = current ") + fmt(base)) + "</div>" + legend([[L("取低值", "At low"), "#B9C3CF"], [L("取高值", "At high"), "#2F6DB5"]]);
  }

  // ------------------------------------------------------------------ data helpers
  function cube(m, y, f) {
    var s = 0;
    MEM.region.forEach(function (r) {
      if (f.region && f.region !== r) return;
      MEM.category.forEach(function (c) {
        if (f.category && f.category !== c) return;
        MEM.segment.forEach(function (sg) {
          if (f.segment && f.segment !== sg) return;
          s += v("cube." + m + "." + y + "." + r + "." + c + "." + sg) || 0;
        });
      });
    });
    return s;
  }
  function pname(p) { return (PL[p] && PL[p].name) || p; }
  function plStatus(p, m, y) { return D.status["pl." + p + "." + m + "." + y] || ""; }
  function tag(st, text) { return st ? '<span class="tag ' + esc(st) + '">' + esc(text || lab("status." + st)) + "</span>" : ""; }

  // ------------------------------------------------------------------ state
  var S = { tab: "overview", m: "rev", year: Y0, dimA: "region", dimB: "category", focus: null, pm: "rev", py: Y0, sc: "base",
    my: Y0, mi: (D.macro_ind[0] || {}).code, mr: "", mq: "", lq: "", sq: "", tk: (D.key_outputs || [])[0], tdc: 0, ladder: "rev" };
  var TABS = [["overview", L("总览", "Overview")], ["structure", L("结构", "Structure")], ["demand", L("需求侧与对账", "Demand side")],
    ["players", L("玩家", "Players")], ["trends", L("趋势与情景", "Trends")], ["macro", L("基础数据", "Base data")],
    ["lab", L("假设实验室", "Assumption lab")]];
  if (D.frontier && (D.frontier.lenses || []).length) TABS.push(["frontier", L("前沿测算", "Frontier")]);
  TABS.push(["sources", L("来源", "Sources")]);
  if (!D.td_cells.length) TABS = TABS.filter(function (t) { return t[0] !== "demand"; });

  // ------------------------------------------------------------------ header
  function header() {
    document.getElementById("t-title").textContent = D.meta.title || "";
    document.getElementById("t-sub").textContent = D.meta.market_definition || "";
    var chips = [L("截至 ", "As of ") + (D.meta.as_of || ""), lab("mode." + D.mode), L("金额：", "Money: ") + MU, L("用户：", "Users: ") + UU, L("口径：", "Revenue: ") + (D.meta.revenue_concept || "")];
    document.getElementById("t-chips").innerHTML = chips.map(function (c) { return '<span class="chip">' + esc(c) + "</span>"; }).join("");
    var b = document.getElementById("t-badge");
    b.innerHTML = selfCheck.bad.length
      ? '<span class="badge bad" title="' + esc(selfCheck.bad.slice(0, 8).join(", ")) + '">' + esc(L("引擎自检：", "Engine self-check: ") + selfCheck.bad.length + L(" 项与 Excel 不一致", " differ from workbook")) + "</span>"
      : '<span class="badge ok">' + esc(L("引擎自检：与 Excel 一致（", "Engine self-check: matches workbook (") + selfCheck.n.toLocaleString() + L(" 项）", " nodes)")) + "</span>";
    document.getElementById("nav").innerHTML = TABS.map(function (t) { return '<button data-tab="' + t[0] + '"' + (S.tab === t[0] ? ' class="on"' : "") + ">" + esc(t[1]) + "</button>"; }).join("");
    document.getElementById("foot").innerHTML = esc(L("由 size-market v3 生成。实验室里的改动只在本页有效；要保存，把导出的数值写回 model.json 并重新运行 run_all.py。",
      "Generated by size-market v3. Lab changes live only in this page; to keep them, write the exported values back to model.json and rerun run_all.py."));
  }

  function seg(name, opts, cur) {
    return '<span class="seg">' + opts.map(function (o) { return '<button data-set="' + name + '" data-val="' + esc(o[0]) + '"' + (String(cur) === String(o[0]) ? ' class="on"' : "") + ">" + esc(o[1]) + "</button>"; }).join("") + "</span>";
  }
  function sel(name, opts, cur) {
    return '<select data-set="' + name + '">' + opts.map(function (o) { return '<option value="' + esc(o[0]) + '"' + (String(cur) === String(o[0]) ? " selected" : "") + ">" + esc(o[1]) + "</option>"; }).join("") + "</select>";
  }
  function card(title, hint, body, cls) { return '<div class="card ' + (cls || "") + '"><h3>' + esc(title) + "</h3>" + (hint ? '<p class="hint">' + esc(hint) + "</p>" : "") + body + "</div>"; }
  function metricOpts() { return D.has_users.users ? [["rev", L("收入", "Revenue")], ["users", L("用户", "Users")]] : [["rev", L("收入", "Revenue")]]; }

  function kpi(l, id, f, sub) {
    if (!measured(id)) return "";
    var cur = v(id), b = bv(id), d = "";
    if (Object.keys(OV).length && b !== null && cur !== null && Math.abs(cur - b) > 1e-9 * Math.max(1, Math.abs(b))) {
      d = '<div class="d ' + (cur > b ? "up" : "dn") + '">' + esc(L("原值 ", "Was ") + f(b)) + "</div>";
    }
    return '<div class="kpi"><div class="l">' + esc(l) + '</div><div class="v">' + esc(f(cur)) + "</div>" + (sub ? '<div class="d">' + esc(sub) + "</div>" : "") + d + "</div>";
  }

  // ------------------------------------------------------------------ overview
  function vOverview() {
    var h = '<div class="kpis">' +
      kpi(L("当前规模 L2（" + Y0 + "，" + MU + "）", "Current market L2 (" + Y0 + ", " + MU + ")"), "hl.l2_rev", fm, L("自下而上：玩家收入加总", "Bottom-up: sum of player revenue")) +
      kpi(L("潜在规模 L1（" + MU + "）", "Potential market L1 (" + MU + ")"), "hl.l1_rev", fm, D.mode === "frontier" ? L("前沿天花板", "Frontier ceiling") : L("自上而下：需求侧天花板", "Top-down: demand-side ceiling")) +
      kpi(L("收入渗透率 L2 ÷ L1", "Revenue penetration L2 / L1"), "hl.pen_rev", pct) +
      kpi(L("历史 CAGR " + YF + "–" + Y0, "CAGR " + YF + "–" + Y0), "hl.cagr_hist", pct) +
      (LAST ? kpi(L("中性情景 " + LAST, "Base case " + LAST), "hl.fc.base", fm, "CAGR " + pct(v("hl.fcagr.base"))) : "") +
      kpi("CR3", "hl.cr3", pct, "HHI " + num(v("hl.hhi"), 0)) +
      kpi(L("活跃用户（去重，" + UU + "）", "Active users (de-dup., " + UU + ")"), "hl.active_users", fm) +
      kpi(L("用户渗透率", "User penetration"), "hl.pen_users", pct) + "</div>";
    // ladder
    var userLadder = ["hl.l1_users", "hl.active_users", "hl.pay_users", "hl.player_users"].some(measured);
    if (!userLadder) S.ladder = "rev";
    var rows = S.ladder === "rev"
      ? [["L1", L("潜在规模", "Potential"), "hl.l1_rev"], ["L2'", L("需求侧当前收入", "Demand-side current"), "hl.td_rev"], ["L2", L("当前规模（自下而上）", "Current (bottom-up)"), "hl.l2_rev"],
         ["L3", "SAM", "sam.rev"], ["L4", (D.subject && D.subject.name) || L("被测公司", "Subject"), "som.rev"]]
      : [["L1", L("需求人群", "With need"), "hl.l1_users"], ["L1'", L("潜在付费用户", "Potential payers"), "hl.l1_pay_users"], ["L2", L("活跃用户（去重）", "Active (de-dup.)"), "hl.active_users"],
         ["L2'", L("付费用户", "Paying"), "hl.pay_users"], ["Σ", L("玩家用户加总（不去重）", "Player users (not de-dup.)"), "hl.player_users"]];
    rows = rows.filter(function (r) { return has(r[2]) && v(r[2]) !== null; });
    var top = rows.length ? v(rows[0][2]) : 0;
    var ladder = barsH(rows.map(function (r, i) {
      return { label: r[0] + " " + r[1], value: v(r[2]), color: i === 0 ? "#9FB6D3" : (r[0] === "L2" ? "#1F3A5F" : "#2F6DB5"), right: num(v(r[2])) + (i && top ? "  (" + pct(v(r[2]) / top) + " " + L("于 ", "of ") + rows[0][0] + ")" : "") };
    }), { labelW: 170, rightW: 150 });
    var lad = card(L("规模阶梯", "Sizing ladder"), L("L1 来自需求侧（人数 × 渗透 × 付费 × 客单价，或支出池 × 份额），L2 来自供给侧玩家收入加总。两者之比就是渗透率。", "L1 comes from the demand side; L2 from summing players. Their ratio is penetration."),
      (userLadder ? '<div class="ctrl">' + seg("ladder", [["rev", L("收入口径", "Revenue")], ["users", L("用户口径", "Users")]], S.ladder) + "</div>" : "") + ladder);
    // trend
    var ser = [{ name: L("历史", "History"), color: "#16263A", vals: {} }];
    H.forEach(function (y) { ser[0].vals[y] = v("piv.rev.total." + y); });
    var xs = H.slice();
    if (LAST) {
      FC.forEach(function (t) { xs.push(t); });
      CASES.forEach(function (c) {
        var s = { name: lab("case." + c), color: CASE_COLOR[c], dash: c !== "base", vals: {} };
        [Y0].concat(FC).forEach(function (t) { s.vals[t] = v("sct." + c + "." + t); });
        ser.push(s);
      });
    }
    var tr = card(L("历史与三情景（" + MU + "）", "History and scenarios (" + MU + ")"), "", lineChart({ xs: xs, series: ser, split: Y0 }));
    // bounds
    var bd = "";
    Object.keys(D.bounds || {}).forEach(function (k) {
      var b = D.bounds[k];
      bd += "<tr><td>" + esc(outName(k)) + '</td><td class="n">' + num(b.low) + '</td><td class="n"><b>' + num(b.point) + '</b></td><td class="n">' + num(b.high) + "</td></tr>";
    });
    var bcard = card(L("区间（生成时）", "Range (at build)"), L("所有带区间的假设同时取对结果不利/有利的一端。这是模型边界，不是统计置信区间。", "All ranged assumptions at their unfavourable/favourable ends at once: a model boundary, not a confidence interval."),
      '<div class="tw"><table><tr><th>' + esc(L("指标", "Metric")) + '</th><th class="n">' + esc(L("低", "Low")) + '</th><th class="n">' + esc(L("点值", "Point")) + '</th><th class="n">' + esc(L("高", "High")) + "</th></tr>" + bd + "</table></div>");
    var nar = D.narrative || {};
    var fr = (nar.fragile_assumptions || []).map(function (id) { return ASM[id] ? esc(ASM[id].name) + ' <span class="muted small">' + esc(id) + "</span>" : esc(id); });
    var fcard = card(L("关键结论", "Key findings"), "", '<ul class="list">' + (nar.key_findings || []).map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>" +
      (fr.length ? '<div class="note"><b>' + esc(L("最脆弱的假设：", "Most fragile assumptions: ")) + "</b>" + fr.join("；") + "</div>" : ""));
    var ck = (D.checks || []).map(function (c) {
      return "<tr><td>" + esc(c.name) + '</td><td class="n">' + esc(typeof c.value === "number" ? num(c.value) : c.value) + "</td><td>" + '<span class="badge ' + (c.status === "OK" ? "ok" : c.status === "WARN" ? "warn" : "bad") + '">' + esc(c.status) + "</span></td></tr>";
    }).join("");
    var ccard = card(L("模型检查（生成时）", "Model checks (at build)"), "", '<div class="tw"><table>' + ck + "</table></div>");
    return h + '<div class="grid g2">' + lad + tr + "</div><div style=\"height:14px\"></div><div class=\"grid g3\">" + fcard + bcard + ccard + "</div>";
  }
  function outName(k) {
    if (k === "hl.l2_rev") return L("当前规模 L2", "Current L2");
    if (k === "hl.l1_rev") return L("潜在规模 L1", "Potential L1");
    if (k.indexOf("sct.base.") === 0) return L("中性情景 ", "Base case ") + k.split(".")[2];
    return k;
  }

  // ------------------------------------------------------------------ structure
  function vStructure() {
    var m = S.m, y = S.year, A = S.dimA, B = S.dimB === A ? "" : S.dimB;
    var otherDims = DIMS.filter(function (d) { return d !== A; });
    var ctrl = '<div class="ctrl">' + seg("m", metricOpts(), m) + "<label>" + esc(L("年份", "Year")) + " " + sel("year", H.map(function (x) { return [x, x]; }), y) + "</label><label>" +
      esc(L("一级", "Level 1")) + " " + sel("dimA", DIMS.map(function (d) { return [d, DIMNAME[d]]; }), A) + "</label><label>" + esc(L("二级", "Level 2")) + " " +
      sel("dimB", [["", L("无", "None")]].concat(otherDims.map(function (d) { return [d, DIMNAME[d]]; })), B) + "</label></div>";
    var total = cube(m, y, {});
    var colorB = {}; if (B) MEM[B].forEach(function (b, i) { colorB[b] = colorOf(i); });
    var items = MEM[A].map(function (a, i) {
      var f = {}; f[A] = a;
      var it = { id: a, label: NM[A][a], value: cube(m, y, f), color: colorOf(i) };
      if (B) it.children = MEM[B].map(function (b) { var g = {}; g[A] = a; g[B] = b; return { id: b, label: NM[B][b], value: cube(m, y, g), color: colorB[b] }; });
      return it;
    });
    var tm = card(L("构成：", "Composition: ") + DIMNAME[A] + (B ? " × " + DIMNAME[B] : "") + "（" + y + "，" + (m === "rev" ? MU : UU) + "）",
      L("面积 = 规模。点击方块看这一块的细分。用户口径是各玩家用户按分摊比例加总，未去重。", "Area = size. Click a block to drill down. Users are player users split by mix, not de-duplicated."),
      treemap(items, { w: 660, h: 330 }) + (B ? legend(MEM[B].map(function (b) { return [NM[B][b], colorB[b]]; })) : ""));
    // table
    var yp = H[H.indexOf(y) - 1], n = H.indexOf(y) - H.indexOf(YF);
    var rows = items.slice().sort(function (a, b) { return b.value - a.value; }).map(function (it) {
      var f = {}; f[A] = it.id;
      var prev = yp ? cube(m, yp, f) : null, first = cube(m, YF, f);
      var cr = m === "rev" && y === Y0 ? (A === "region" ? v("rconc.cr3." + it.id) : A === "category" ? v("cconc.cr3." + it.id) : null) : null;
      return "<tr" + (S.focus === it.id ? ' style="background:#EEF4FB"' : "") + '><td><a href="#" data-act="focus" data-id="' + esc(it.id) + '">' + esc(it.label) + '</a></td><td class="n">' + num(it.value) + '</td><td class="n">' + pct(total ? it.value / total : null) +
        '</td><td class="n">' + (prev ? pct(it.value / prev - 1) : "—") + '</td><td class="n">' + (first > 0 && n > 0 ? pct(cagr(first, it.value, n)) : "n/a") + '</td><td class="n">' + (cr === null ? "—" : pct(cr)) + "</td></tr>";
    }).join("");
    var tbl = card(DIMNAME[A] + L("明细", " detail"), L("CR3 = 该块内前三名已列名玩家的收入份额（仅基准年、收入口径）。", "CR3 = top-3 named players' share within the block (base year, revenue)."),
      '<div class="tw"><table><tr><th>' + esc(DIMNAME[A]) + '</th><th class="n">' + esc(L("规模", "Size")) + '</th><th class="n">' + esc(L("占比", "Share")) + '</th><th class="n">YoY</th><th class="n">CAGR ' + YF + "–" + y + '</th><th class="n">CR3</th></tr>' + rows +
      '<tr class="tot"><td>' + esc(L("合计", "Total")) + '</td><td class="n">' + num(total) + '</td><td class="n">100%</td><td></td><td></td><td></td></tr></table></div>');
    // history stacked
    var ser = MEM[A].map(function (a, i) { var s = { name: NM[A][a], color: colorOf(i), vals: {} }; H.forEach(function (yy) { var f = {}; f[A] = a; s.vals[yy] = cube(m, yy, f); }); return s; });
    var hist = card(L("历年变化：", "Over time: ") + DIMNAME[A], "", '<div class="ctrl">' + seg("norm", [["0", L("绝对值", "Absolute")], ["1", L("占比", "Share")]], S.norm ? "1" : "0") + "</div>" + stackCols({ xs: H, series: ser, norm: S.norm }));
    // drill-down matrix
    var dd = "";
    if (S.focus && MEM[A].indexOf(S.focus) >= 0) {
      var R2 = otherDims[0], C2 = otherDims[1];
      var mx = 0, cells = {};
      MEM[R2].forEach(function (r) { MEM[C2].forEach(function (c) { var f = {}; f[A] = S.focus; f[R2] = r; f[C2] = c; var val = cube(m, y, f); cells[r + "|" + c] = val; mx = Math.max(mx, val); }); });
      var ft = 0; Object.keys(cells).forEach(function (k) { ft += cells[k]; });
      var body = '<div class="tw"><table><tr><th>' + esc(DIMNAME[R2] + " \\ " + DIMNAME[C2]) + "</th>" + MEM[C2].map(function (c) { return '<th class="n">' + esc(NM[C2][c]) + "</th>"; }).join("") + '<th class="n">' + esc(L("合计", "Total")) + "</th></tr>" +
        MEM[R2].map(function (r) {
          var rt = 0;
          return "<tr><td>" + esc(NM[R2][r]) + "</td>" + MEM[C2].map(function (c) { var val = cells[r + "|" + c]; rt += val; return '<td class="n" style="background:rgba(47,109,181,' + (mx ? (0.06 + 0.5 * val / mx).toFixed(3) : 0) + ')">' + num(val) + "</td>"; }).join("") + '<td class="n"><b>' + num(rt) + "</b></td></tr>";
        }).join("") + '<tr class="tot"><td>' + esc(L("合计", "Total")) + "</td>" + MEM[C2].map(function (c) { var ct = 0; MEM[R2].forEach(function (r) { ct += cells[r + "|" + c]; }); return '<td class="n">' + num(ct) + "</td>"; }).join("") + '<td class="n">' + num(ft) + "</td></tr></table></div>";
      dd = card(L("细分：", "Drill-down: ") + NM[A][S.focus] + "（" + y + "）", L("颜色越深规模越大。", "Darker = larger."), body);
    }
    return ctrl + '<div class="grid g21">' + tm + tbl + '</div><div style="height:14px"></div><div class="grid g2">' + hist + (dd || card(L("细分", "Drill-down"), "", '<div class="empty">' + esc(L("点击左上方块或表格里的名称。", "Click a block or a name in the table.")) + "</div>")) + "</div>";
  }

  // ------------------------------------------------------------------ demand side
  function vDemand() {
    var cells = D.td_cells, rows = "";
    cells.forEach(function (c, i) {
      var p = "rec." + c[0] + "." + c[1] + ".", note = (D.rec_notes || []).filter(function (n) { return (n.region === c[0] || n.region === "*") && (n.segment === c[1] || n.segment === "*"); }).map(function (n) { return n.note; }).join("; ");
      var gap = v(p + "gap"), flag = v(p + "flag_block") ? "bad" : v(p + "flag_warn") ? "warn" : "ok";
      rows += "<tr" + (S.tdc === i ? ' style="background:#EEF4FB"' : "") + '><td><a href="#" data-act="tdc" data-id="' + i + '">' + esc(NM.region[c[0]] + " / " + NM.segment[c[1]]) + '</a></td><td class="n">' + num(v(p + "bu")) + '</td><td class="n">' + num(v(p + "td")) +
        '</td><td class="n"><span class="badge ' + flag + '">' + (gap === null ? "—" : (gap >= 0 ? "+" : "") + pct(gap, 0)) + '</span></td><td class="n">' + num(v(p + "l1")) + '</td><td class="n">' + pct(v(p + "pen")) + "</td><td class=\"small muted\">" + esc(note) + "</td></tr>";
    });
    var t = card(L("两条主线逐单元对账（" + Y0 + "，" + MU + "）", "Two lines, cell by cell (" + Y0 + ", " + MU + ")"),
      L("自下而上 = 玩家收入按地区与客群分摊后的加总；自上而下 = 需求侧当前收入。差距超过 " + pct(D.meta.reconcile_warn || 0.3, 0) + " 要写原因，超过 " + pct(D.meta.reconcile_block || 1, 0) + " 视为口径有问题。",
        "Bottom-up = player revenue split by region and segment; top-down = demand-side current revenue. Gaps above " + pct(D.meta.reconcile_warn || 0.3, 0) + " need a reason; above " + pct(D.meta.reconcile_block || 1, 0) + " signal a definition problem."),
      '<div class="tw"><table><tr><th>' + esc(L("单元", "Cell")) + '</th><th class="n">' + esc(L("自下而上", "Bottom-up")) + '</th><th class="n">' + esc(L("自上而下", "Top-down")) + '</th><th class="n">' + esc(L("差距", "Gap")) + '</th><th class="n">L1</th><th class="n">' + esc(L("渗透率", "Penetration")) + "</th><th>" + esc(L("差距原因", "Reason")) + "</th></tr>" + rows +
      '<tr class="tot"><td>' + esc(L("覆盖单元合计", "Covered cells")) + '</td><td class="n">' + num(v("rec.bu_cov")) + '</td><td class="n">' + num(v("rec.td")) + '</td><td class="n">' + pct(v("rec.gap"), 0) + "</td><td></td><td></td><td></td></tr></table></div>" +
      (v("rec.uncovered") ? '<div class="note">' + esc(L("没有需求侧单元覆盖的当前规模：", "Current market outside demand-side cells: ") + num(v("rec.uncovered")) + " " + MU) + "</div>" : ""));
    // funnel for selected cell
    var c = cells[S.tdc] || cells[0], q = "td." + c[0] + "." + c[1] + "." + Y0 + ".", fun;
    if (c[2] === "units" && has(q + "need_rate")) {
      var cur = [[L("可触达基数", "Reachable base"), q + "base"], [L("有需求", "With need"), q + "need_users"], [L("活跃", "Active"), q + "active_users"], [L("付费", "Paying"), q + "pay_users"]];
      var ceil = [[L("有需求", "With need"), q + "need_users"], [L("潜在付费（天花板）", "Potential payers (ceiling)"), q + "l1_pay_users"]];
      fun = barsH(cur.map(function (r, i) { return { label: r[0], value: v(r[1]), color: i ? "#2F6DB5" : "#9FB6D3", right: num(v(r[1])) + " " + UU }; }), { labelW: 120, rightW: 130 }) +
        '<div class="tw"><table><tr><th>' + esc(L("环节", "Step")) + '</th><th class="n">' + esc(L("当前", "Current")) + '</th><th class="n">' + esc(L("天花板", "Ceiling")) + "</th></tr>" +
        "<tr><td>" + esc(L("需求率", "Need rate")) + '</td><td class="n">' + pct(v(q + "need_rate")) + '</td><td class="n">' + pct(v(q + "need_rate")) + "</td></tr>" +
        "<tr><td>" + esc(L("活跃率", "Active rate")) + '</td><td class="n">' + pct(v(q + "active_rate")) + '</td><td class="n">' + pct(v(q + "active_ceil")) + "</td></tr>" +
        "<tr><td>" + esc(L("付费率", "Paying rate")) + '</td><td class="n">' + pct(v(q + "pay_rate")) + '</td><td class="n">' + pct(v(q + "pay_ceil")) + "</td></tr>" +
        "<tr><td>" + esc(L("付费用户年均支出", "Annual spend per payer")) + '</td><td class="n">' + num(v(q + "arppu")) + '</td><td class="n">' + num(v(q + "arppu_ceil")) + "</td></tr>" +
        '<tr class="tot"><td>' + esc(L("收入（" + MU + "）", "Revenue (" + MU + ")")) + '</td><td class="n">' + num(v(q + "rev_cur")) + '</td><td class="n">' + num(v(q + "l1_rev")) + "</td></tr></table></div>";
      void ceil;
    } else {
      fun = '<div class="tw"><table><tr><th></th><th class="n">' + esc(L("当前", "Current")) + '</th><th class="n">' + esc(L("天花板", "Ceiling")) + "</th></tr>" +
        "<tr><td>" + esc(L("支出池", "Spend pool")) + '</td><td class="n">' + num(v(q + "base")) + '</td><td class="n">' + num(v(q + "base")) + "</td></tr>" +
        "<tr><td>" + esc(L("本市场可拿到的份额", "Share this market can take")) + '</td><td class="n">' + pct(v(q + "share_cur")) + '</td><td class="n">' + pct(v(q + "share_ceil")) + "</td></tr>" +
        '<tr class="tot"><td>' + esc(L("收入（" + MU + "）", "Revenue (" + MU + ")")) + '</td><td class="n">' + num(v(q + "rev_cur")) + '</td><td class="n">' + num(v(q + "l1_rev")) + "</td></tr></table></div>";
    }
    var f = card(L("需求漏斗：", "Demand funnel: ") + NM.region[c[0]] + " / " + NM.segment[c[1]] + "（" + Y0 + "）", L("点击左表的单元切换。当前值决定 L2'，天花板值决定 L1。", "Click a cell on the left. Current values give L2', ceiling values give L1."), fun);
    // by segment
    var segs = MEM.segment.filter(function (s) { return has("tds.l1_rev." + s + "." + Y0); });
    var sb = barsH(segs.map(function (s, i) { return { label: NM.segment[s], value: v("tds.l1_rev." + s + "." + Y0), color: colorOf(i), right: num(v("tds.l1_rev." + s + "." + Y0)) + " / " + L("当前 ", "now ") + num(v("tds.rev_cur." + s + "." + Y0)) }; }), { labelW: 110, rightW: 170 });
    var sc = card(L("各客群潜在规模 L1（" + MU + "）", "Potential L1 by segment (" + MU + ")"), L("右侧数字：L1 / 需求侧当前收入。", "Right: L1 / demand-side current revenue."), sb);
    return '<div class="grid g21">' + t + f + '</div><div style="height:14px"></div><div class="grid g2">' + sc + "</div>";
  }

  // ------------------------------------------------------------------ players
  function vPlayers() {
    var m = S.pm, y = S.py, yp = H[H.indexOf(y) - 1];
    var ctrl = '<div class="ctrl">' + seg("pm", metricOpts(), m) + "<label>" + esc(L("年份", "Year")) + " " + sel("py", H.map(function (x) { return [x, x]; }), y) + "</label></div>";
    var tot = m === "rev" ? v("piv.rev.total." + y) : v("plsum.users." + y);
    var list = PIDS.map(function (p) { return { p: p, val: v("pl." + p + "." + m + "." + y) }; }).filter(function (x) { return x.val !== null; }).sort(function (a, b) { return b.val - a.val; });
    var col = {}; PIDS.forEach(function (p, i) { col[p] = PL[p].named ? colorOf(i) : "#C5CDD8"; });
    var rank = barsH(list.map(function (x) {
      var prev = yp ? v("pl." + x.p + "." + m + "." + yp) : null;
      return { label: pname(x.p) + (PL[x.p].entry_year > YF ? " *" : ""), value: x.val, color: col[x.p], right: num(x.val) + "  " + pct(tot ? x.val / tot : null) + (prev ? "  YoY " + pct(x.val / prev - 1, 0) : "") };
    }), { labelW: 150, rightW: 190 });
    var c1 = card(L("排名：", "Ranking: ") + (m === "rev" ? L("收入（" + MU + "）", "revenue (" + MU + ")") : L("用户（" + UU + "，不去重）", "users (" + UU + ", not de-dup.)")) + " " + y,
      L("* = " + YF + " 之后进入的新玩家。灰色 = 长尾或未单列部分。", "* = entered after " + YF + ". Grey = long tail."), rank);
    var ser = PIDS.map(function (p) { var s = { name: pname(p), color: col[p], vals: {} }; H.forEach(function (yy) { s.vals[yy] = v("pl." + p + "." + m + "." + yy); }); return s; });
    var c2 = card(L("份额变化", "Share over time"), L("此消彼长：每根柱子是当年 100%。", "Each column is 100% of that year."), stackCols({ xs: H, series: ser, norm: true }));
    var cs = [{ name: "CR3", color: "#1F3A5F", vals: {} }, { name: "CR5", color: "#2F6DB5", dash: true, vals: {} }];
    H.forEach(function (yy) { cs[0].vals[yy] = v("conc.cr3." + yy); cs[1].vals[yy] = v("conc.cr5." + yy); });
    var c3 = card(L("集中度（收入）", "Concentration (revenue)"), "HHI: " + H.map(function (yy) { return yy + " " + num(v("conc.hhi." + yy), 0); }).join(" · "), lineChart({ xs: H, series: cs, pct: true, h: 200 }));
    var inc = v("gd.inc"), ent = v("gd.ent"), gt = v("gd.total");
    var gitems = PIDS.map(function (p) { return { p: p, inc: v("gd.inc." + p) || 0, ent: v("gd.ent." + p) || 0 }; }).sort(function (a, b) { return (b.inc + b.ent) - (a.inc + a.ent); });
    var c4 = card(L("增长来自谁（" + YF + "→" + Y0 + "，" + MU + "）", "Who drove growth (" + YF + "→" + Y0 + ", " + MU + ")"),
      L("存量玩家增量 ", "Incumbents ") + num(inc) + L("，新进入者 ", ", entrants ") + num(ent) + L("，合计 ", ", total ") + num(gt) + (gt ? L("；新进入者贡献 ", "; entrants' share ") + pct(ent / gt) : ""),
      barsH(gitems.map(function (g) { return { label: pname(g.p), value: g.inc + g.ent, color: g.ent ? "#C9A227" : "#2F6DB5", right: num(g.inc + g.ent) + (g.ent ? L("（新进入）", " (entrant)") : "") }; }), { labelW: 150, rightW: 150 }));
    var c5 = "";
    if (D.has_users.users) {
      var sr = NAMED.map(function (p) {
        var hasU = v("pl." + p + ".users." + Y0) !== null, us = hasU ? v("shr.users." + p + "." + Y0) : null;
        return "<tr><td>" + esc(pname(p)) + '</td><td class="n">' + pct(v("shr.rev." + p + "." + Y0)) + '</td><td class="n">' + (hasU ? pct(us) : esc(L("无数据", "no data"))) + '</td><td class="n">' + (us ? xx(v("shr.rev." + p + "." + Y0) / us) : "—") + "</td></tr>";
      }).join("");
      c5 = card(L("用户份额 vs 收入份额（" + Y0 + "）", "User share vs revenue share (" + Y0 + ")"), L("比值 > 1：变现强于用户规模；< 1：用户多、变现弱。用户份额分母是玩家用户加总（不去重）。", "Ratio > 1: monetises above its user base. User share denominator = summed player users (not de-dup.)."),
        '<div class="tw"><table><tr><th>' + esc(L("玩家", "Player")) + '</th><th class="n">' + esc(L("收入份额", "Revenue share")) + '</th><th class="n">' + esc(L("用户份额", "User share")) + '</th><th class="n">' + esc(L("比值", "Ratio")) + "</th></tr>" + sr + "</table></div>");
    }
    var tb = PIDS.map(function (p) {
      var P = PL[p];
      return "<tr><td><b>" + esc(P.name) + "</b>" + (P.group && P.group !== P.name ? '<div class="small muted">' + esc(P.group) + "</div>" : "") + "</td><td>" + esc(lab("ptype." + P.type)) + "</td><td>" + esc(P.hq || "") + '</td><td class="n">' + esc(P.entry_year || "") + '</td><td class="n">' + num(v("pl." + p + ".rev." + Y0)) +
        '</td><td class="n">' + (v("pl." + p + ".rev." + YF) > 0 ? pct(v("pcagr." + p)) : "n/a") + '</td><td class="n">' + pp((v("shr.rev." + p + "." + Y0) || 0) - (v("shr.rev." + p + "." + YF) || 0)) + "</td><td>" + H.map(function (yy) { return tag(plStatus(p, "rev", yy), yy + " " + lab("status." + plStatus(p, "rev", yy))); }).join(" ") + '</td><td class="small">' + esc(P.inclusion_reason || "") + "</td></tr>";
    }).join("");
    var c6 = card(L("玩家清单", "Player list"), L("状态：披露 = 直接来自一条一手来源；第三方估计 = 研究机构、媒体或监测平台的数；推导 = 来源经公式换算；估计 = 依赖判断或类比假设（例如 ARR × 归因比例）。", "Status: disclosed = one primary source; third-party = research, media or panel estimate; derived = source through a formula; estimated = leans on a judgment or analog assumption (e.g. ARR x attribution share)."),
      '<div class="tw"><table><tr><th>' + esc(L("名称", "Name")) + "</th><th>" + esc(L("类型", "Type")) + "</th><th>" + esc(L("总部", "HQ")) + '</th><th class="n">' + esc(L("进入", "Entry")) + '</th><th class="n">' + esc(Y0 + L(" 收入", " revenue")) + '</th><th class="n">CAGR</th><th class="n">' + esc(L("份额变化", "Share chg.")) + "</th><th>" + esc(L("数据状态", "Data status")) + "</th><th>" + esc(L("纳入理由", "Why included")) + "</th></tr>" + tb + "</table></div>" +
      ((D.screened_out || []).length ? '<div class="note"><b>' + esc(L("筛掉的候选：", "Screened out: ")) + "</b>" + D.screened_out.map(function (x) { return esc(x.name) + "（" + esc(x.reason) + "）"; }).join("；") + "</div>" : ""));
    return ctrl + '<div class="grid g2">' + c1 + c2 + c3 + c4 + "</div><div style=\"height:14px\"></div>" + (c5 ? '<div class="grid g2">' + c5 + "<div></div></div><div style=\"height:14px\"></div>" : "") + c6;
  }

  // ------------------------------------------------------------------ trends
  function vTrends() {
    var ctrl = '<div class="ctrl">' + (LAST ? seg("sc", CASES.map(function (c) { return [c, lab("case." + c)]; }), S.sc) : "") + "</div>";
    var ser = [{ name: L("历史", "History"), color: "#16263A", vals: {} }], xs = H.concat(FC);
    H.forEach(function (y) { ser[0].vals[y] = v("piv.rev.total." + y); });
    CASES.forEach(function (c) { if (!LAST) return; var s = { name: lab("case." + c), color: CASE_COLOR[c], dash: c !== "base", vals: {} }; [Y0].concat(FC).forEach(function (t) { s.vals[t] = v("sct." + c + "." + t); }); ser.push(s); });
    var c1 = card(L("当前规模：历史与情景（" + MU + "）", "Current market: history and scenarios (" + MU + ")"), "", lineChart({ xs: xs, series: ser, split: Y0, h: 250 }));
    var tr = "<tr><th>" + esc(L("情景", "Case")) + "</th>" + [Y0].concat(FC).map(function (t) { return '<th class="n">' + t + "</th>"; }).join("") + '<th class="n">CAGR</th></tr>';
    CASES.forEach(function (c) { if (!LAST) return; tr += "<tr><td>" + esc(lab("case." + c)) + "</td>" + [Y0].concat(FC).map(function (t) { return '<td class="n">' + num(v("sct." + c + "." + t)) + "</td>"; }).join("") + '<td class="n">' + pct(v("hl.fcagr." + c)) + "</td></tr>"; });
    var yoy = "<tr><th>" + esc(L("历史", "History")) + "</th>" + H.map(function (y) { return '<th class="n">' + y + "</th>"; }).join("") + "</tr><tr><td>" + esc(L("规模", "Size")) + "</td>" + H.map(function (y) { return '<td class="n">' + num(v("piv.rev.total." + y)) + "</td>"; }).join("") + "</tr><tr><td>YoY</td>" + H.map(function (y) { return '<td class="n">' + (has("yoy.rev." + y) ? pct(v("yoy.rev." + y)) : "—") + "</td>"; }).join("") + "</tr>";
    var rr = has("rr.rev.total") ? '<div class="note">' + esc(L(Y.rr + " 运行率：有数据的玩家合计 " + num(v("rr.rev.total")) + "，对应他们 " + Y0 + " 收入增长 " + pct(v("rr.rev.growth")) + "；这些玩家占 " + Y0 + " 当前规模的 " + pct(v("rr.rev.coverage")) + "。",
      Y.rr + " run-rate: players with data total " + num(v("rr.rev.total")) + ", growth vs their " + Y0 + " revenue " + pct(v("rr.rev.growth")) + "; they cover " + pct(v("rr.rev.coverage")) + " of the " + Y0 + " market.")) + "</div>" : "";
    var c2 = card(L("数字表", "Table"), "", '<div class="tw"><table>' + yoy + "</table></div>" + (LAST ? '<div class="tw" style="margin-top:10px"><table>' + tr + "</table></div>" : "") + rr);
    var out = ctrl + '<div class="grid g21">' + c1 + c2 + "</div>";
    if (LAST && D.mode !== "frontier") {
      var c = S.sc;
      var segSer = MEM.segment.map(function (s, i) { var o = { name: NM.segment[s], color: colorOf(i), vals: {} }; [Y0].concat(FC).forEach(function (t) { o.vals[t] = v("scs." + c + "." + s + "." + t); }); return o; });
      var regSer = MEM.region.map(function (r, i) { var o = { name: NM.region[r], color: colorOf(i), vals: {} }; [Y0].concat(FC).forEach(function (t) { o.vals[t] = v("scr." + c + "." + r + "." + t); }); return o; });
      var c3 = card(lab("case." + c) + L("情景：按客群", " case: by segment"), "", stackCols({ xs: [Y0].concat(FC), series: segSer }));
      var c4 = card(lab("case." + c) + L("情景：按地区", " case: by region"), "", stackCols({ xs: [Y0].concat(FC), series: regSer }));
      var spec = (D.scenarios || {})[c] || { drivers: [] };
      var dr = (spec.drivers || []).map(function (d, k) {
        var scope = d.scope || {}, sc = [scope.region ? NM.region[scope.region] : "", scope.segment ? NM.segment[scope.segment] : ""].filter(Boolean).join(" / ") || L("默认", "Default");
        return "<tr><td>" + esc(sc) + "</td>" + ["volume", "price", "uplift", "constraint"].map(function (drv) {
          return '<td class="n">' + FC.map(function (t) { var x = v("scd." + c + "." + k + "." + drv + "." + t); return drv === "constraint" ? num(x, 2) : pct(x, 0); }).join(" / ") + "</td>";
        }).join("") + '<td class="small">' + esc(d.rationale || "") + "</td></tr>";
      }).join("");
      var c5 = card(L("驱动因子（", "Drivers (") + FC.join(" / ") + "）", L("下一年 = 上一年 × (1+量) × (1+价) × (1+新场景) × 约束系数。", "Next = previous × (1+volume) × (1+price) × (1+new use) × constraint."),
        '<div class="tw"><table><tr><th>' + esc(L("范围", "Scope")) + '</th><th class="n">' + esc(L("量", "Volume")) + '</th><th class="n">' + esc(L("价", "Price")) + '</th><th class="n">' + esc(L("新场景", "New use")) + '</th><th class="n">' + esc(L("约束", "Constraint")) + "</th><th>" + esc(L("理由", "Rationale")) + "</th></tr>" + dr + "</table></div>" +
        (spec.rationale ? '<div class="note">' + esc(spec.rationale) + "</div>" : ""));
      out += '<div style="height:14px"></div><div class="grid g2">' + c3 + c4 + "</div><div style=\"height:14px\"></div>" + c5;
    }
    var dg = DIMS.map(function (d) {
      return card(DIMNAME[d] + L("历史 CAGR（收入）", " historical CAGR (revenue)"), YF + "–" + Y0, barsH(MEM[d].map(function (x, i) { return { label: NM[d][x], value: v("dcagr." + d + "." + x), color: colorOf(i), right: v("piv.rev." + d + "." + x + "." + YF) > 0 ? pct(v("dcagr." + d + "." + x)) : "n/a" }; }), { labelW: 110, rightW: 70, fmt: pct, rowH: 22 }));
    }).join("");
    return out + '<div style="height:14px"></div><div class="grid g3">' + dg + "</div>";
  }

  // ------------------------------------------------------------------ macro
  function macroFmt(ind, x) {
    if (x === null || x === undefined) return "—";
    if (ind.unit_kind === "persons") return num(x / 1e6, 1);
    if (ind.unit_kind === "money_usd") return num(x / 1e9, 0);
    if (ind.unit_kind === "percent") return num(x, 1) + "%";
    return num(x, 0);
  }
  function macroUnit(ind) {
    if (ind.unit_kind === "persons") return L("百万人", "m people");
    if (ind.unit_kind === "money_usd") return L("十亿美元", "USD bn");
    if (ind.unit_kind === "percent") return "%";
    return ind.unit_kind === "usd_per_person" ? L("美元/人", "USD/person") : "";
  }
  function vMacro() {
    var inds = D.macro_ind || [];
    if (!inds.length) return card(L("基础数据", "Base data"), "", '<div class="empty">' + esc(L("这个模型没有拉取宏观数据（运行 fetch_macro.py）。", "No macro data in this model (run fetch_macro.py).")) + "</div>");
    var y = S.my, ind = inds.filter(function (i) { return i.code === S.mi; })[0] || inds[0];
    var ctrl = '<div class="ctrl"><label>' + esc(L("年份", "Year")) + " " + sel("my", H.map(function (x) { return [x, x]; }), y) + "</label><label>" + esc(L("指标", "Indicator")) + " " + sel("mi", inds.map(function (i) { return [i.code, i.name]; }), ind.code) + "</label></div>";
    var head = "<tr><th>" + esc(L("地区", "Region")) + "</th>" + inds.map(function (i) { return '<th class="n">' + esc(i.name) + '<div class="small muted">' + esc(macroUnit(i)) + "</div></th>"; }).join("") + '<th class="n">' + esc(L("当前规模", "Current market")) + '<div class="small muted">' + esc(MU) + '</div></th><th class="n">' + esc(L("人均当前规模", "Per capita")) + '<div class="small muted">' + esc(L("美元/人", "USD/person")) + "</div></th></tr>";
    var body = MEM.region.map(function (r) {
      var pop = v("macr." + r + ".POP." + y), rev = v("piv.rev.region." + r + "." + y);
      return "<tr><td>" + esc(NM.region[r]) + "</td>" + inds.map(function (i) { return '<td class="n">' + macroFmt(i, v("macr." + r + "." + i.code + "." + y)) + "</td>"; }).join("") + '<td class="n">' + num(rev) + '</td><td class="n">' + (pop ? num((rev * (D.meta.money_scale || 1e6)) / pop, 2) : "—") + "</td></tr>";
    }).join("");
    var c1 = card(L("按地区（" + y + "）", "By region (" + y + ")"), L("人均当前规模是展示用计算：当前规模 × 金额单位 ÷ 人口。", "Per capita is a display calculation: current market × money unit / population."), '<div class="tw"><table>' + head + body + "</table></div>");
    var c2 = card(ind.name + "（" + y + "，" + macroUnit(ind) + "）", "", barsH(MEM.region.map(function (r, i) { var x = v("macr." + r + "." + ind.code + "." + y); return { label: NM.region[r], value: x, color: colorOf(i), right: macroFmt(ind, x) }; }), { labelW: 100, rightW: 90 }));
    var q = (S.mq || "").toLowerCase(), list = Object.keys(D.countries).filter(function (iso) {
      var c = D.countries[iso];
      if (S.mr && c.region !== S.mr) return false;
      return !q || iso.toLowerCase().indexOf(q) >= 0 || String(c.zh).toLowerCase().indexOf(q) >= 0 || String(c.en).toLowerCase().indexOf(q) >= 0;
    });
    list.sort(function (a, b) { return (v("mac." + b + "." + ind.code + "." + y) || 0) - (v("mac." + a + "." + ind.code + "." + y) || 0); });
    var shown = list.slice(0, 60);
    var ct = shown.map(function (iso) {
      var c = D.countries[iso];
      return "<tr><td>" + esc(ZH ? c.zh : c.en) + ' <span class="muted small">' + iso + "</span></td><td>" + esc(NM.region[c.region] || c.region) + "</td>" + H.map(function (yy) {
        var st = D.status["mac." + iso + "." + ind.code + "." + yy];
        return '<td class="n"' + (st ? ' style="color:#8A97A8;font-style:italic" title="' + esc(st) + '"' : "") + ">" + macroFmt(ind, v("mac." + iso + "." + ind.code + "." + yy)) + "</td>";
      }).join("") + "</tr>";
    }).join("");
    var c3 = card(L("国家明细：", "Countries: ") + ind.name, L("灰色斜体 = 当年没有观测值，沿用最近年份。按 " + y + " 排序，最多显示 60 个。", "Grey italic = no observation that year, nearest year carried. Sorted by " + y + ", up to 60 shown."),
      '<div class="ctrl"><label>' + esc(L("地区", "Region")) + " " + sel("mr", [["", L("全部", "All")]].concat(MEM.region.map(function (r) { return [r, NM.region[r]]; })), S.mr) + '</label><input type="search" data-set="mq" placeholder="' + esc(L("搜索国家", "Search country")) + '" value="' + esc(S.mq) + '"></div>' +
      '<div class="tw"><table><tr><th>' + esc(L("国家", "Country")) + "</th><th>" + esc(L("地区", "Region")) + "</th>" + H.map(function (yy) { return '<th class="n">' + yy + "</th>"; }).join("") + "</tr>" + ct + "</table></div>" +
      (list.length > 60 ? '<div class="small muted">' + esc(L("另有 " + (list.length - 60) + " 个，请搜索。", (list.length - 60) + " more; use search.")) + "</div>" : ""));
    var srcs = inds.map(function (i) { var s = SRC[i.source_id]; var u = s && safeUrl(s.url); return s ? "<li>" + esc(i.name) + "：" + (u ? '<a href="' + esc(u) + '" target="_blank" rel="noopener">' + esc(s.publisher || s.title || i.source_id) + "</a>" : esc(s.publisher || i.source_id)) + ' <span class="muted small">' + esc(s.retrieved_at || "") + "</span></li>" : ""; }).join("");
    return ctrl + c1 + '<div style="height:14px"></div><div class="grid g2">' + c2 + card(L("数据来源", "Sources"), "", '<ul class="list small">' + srcs + "</ul>") + '</div><div style="height:14px"></div>' + c3;
  }

  // ------------------------------------------------------------------ lab
  function asmRange(a) {
    var val = a.value, lo = a.low, hi = a.high;
    if (lo === undefined || lo === null || hi === undefined || hi === null) { lo = val === 0 ? 0 : val * 0.5; hi = val === 0 ? 1 : val * 1.5; if (lo > hi) { var t = lo; lo = hi; hi = t; } }
    return [Math.min(lo, val), Math.max(hi, val)];
  }
  function asmFmt(a, x) { var u = (a.unit || "").toLowerCase(); return u === "%" || u === "pct" || u === "share" || (Math.abs(x) <= 1.5 && /率|比例|份额|share|rate|%/.test((a.name || "") + u)) ? pct(x) : num(x, Math.abs(x) < 10 ? 3 : 1); }
  function labOutputs() {
    var ids = ["hl.l2_rev", "hl.l1_rev", "hl.pen_rev", "hl.td_rev", "hl.active_users", "hl.l1_users", "hl.fc.base", "hl.fcagr.base", "hl.cr3"].filter(has);
    var names = { "hl.l2_rev": L("当前规模 L2", "Current L2"), "hl.l1_rev": L("潜在规模 L1", "Potential L1"), "hl.pen_rev": L("收入渗透率", "Revenue penetration"), "hl.td_rev": L("需求侧当前收入 L2'", "Demand-side current L2'"),
      "hl.active_users": L("活跃用户", "Active users"), "hl.l1_users": L("需求人群", "With need"), "hl.fc.base": L("中性情景 ", "Base case ") + LAST, "hl.fcagr.base": L("中性 CAGR", "Base CAGR"), "hl.cr3": "CR3" };
    var pctIds = { "hl.pen_rev": 1, "hl.fcagr.base": 1, "hl.cr3": 1 };
    var rows = ids.map(function (id) {
      var a = bv(id), b = v(id), f = pctIds[id] ? pct : num, ch = a !== null && b !== null && Math.abs(b - a) > 1e-9 * Math.max(1, Math.abs(a));
      var dlt = !ch ? "" : pctIds[id] ? pp(b - a) : a ? (b >= a ? "+" : "") + pct(b / a - 1) : "";
      return "<tr><td>" + esc(names[id]) + '</td><td class="n">' + f(a) + '</td><td class="n"' + (ch ? ' style="color:#0B57D0;font-weight:600"' : "") + ">" + f(b) + '</td><td class="n">' + dlt + "</td></tr>";
    }).join("");
    var changed = Object.keys(OV);
    var exp = {}; changed.forEach(function (k) { exp[k] = OV[k]; });
    return '<div class="tw"><table><tr><th>' + esc(L("输出", "Output")) + '</th><th class="n">' + esc(L("原值", "Original")) + '</th><th class="n">' + esc(L("现在", "Now")) + '</th><th class="n">' + esc(L("变化", "Change")) + "</th></tr>" + rows + "</table></div>" +
      '<div class="ctrl" style="margin-top:10px"><button class="act" data-act="reset">' + esc(L("全部恢复", "Reset all")) + "</button><span class=\"small muted\">" + esc(L("已改 ", "Changed: ") + changed.length) + "</span></div>" +
      (changed.length ? '<p class="hint">' + esc(L("把下面的值写回 model.json 对应假设的 value，再运行 run_all.py，Excel 会同步更新。", "Write these into the matching assumption values in model.json and rerun run_all.py to update the workbook.")) + '</p><textarea readonly>' + esc(JSON.stringify(exp, null, 1)) + "</textarea>" : "");
  }
  function liveTornado(key) {
    var rows = [];
    D.assumptions.forEach(function (a) {
      if (a.low === undefined || a.low === null || a.high === undefined || a.high === null || !has(a.id)) return;
      var ds = E.downstream(a.id);
      if (ds.indexOf(key) < 0) return;
      var sub = [a.id].concat(ds), o1 = Object.assign({}, OV), o2 = Object.assign({}, OV);
      o1[a.id] = a.low; o2[a.id] = a.high;
      var lo = E.evaluate(o1, sub, V)[key], hi = E.evaluate(o2, sub, V)[key];
      if (lo === null || hi === null) return;
      rows.push({ label: (a.name || a.id) + " [" + asmFmt(a, a.low) + "–" + asmFmt(a, a.high) + "]", lo: lo, hi: hi, span: Math.abs(hi - lo) });
    });
    rows.sort(function (a, b) { return b.span - a.span; });
    return rows.slice(0, 12);
  }
  var FEEDS = {};
  function feeds(id) {
    if (FEEDS[id]) return FEEDS[id];
    var ds = E.downstream(id), g = L("其他判断", "Other judgments");
    function any(pre) { return ds.some(function (d) { return d.indexOf(pre) === 0; }); }
    if (any("pl.") || any("mix")) g = L("玩家收入与分摊", "Player revenue and splits");
    else if (any("td.")) g = L("需求侧（自上而下）", "Demand side (top-down)");
    else if (any("scd.") || any("fr.")) g = L("情景与扩散", "Scenarios and diffusion");
    else if (any("fl.")) g = L("前沿天花板", "Frontier ceiling");
    else if (any("lc.") || any("ext.")) g = L("校准", "Calibration");
    return (FEEDS[id] = g);
  }
  function vLab() {
    var q = (S.lq || "").toLowerCase();
    var groups = {};
    D.assumptions.forEach(function (a) {
      if (q && ((a.id + " " + (a.name || "") + " " + (a.rationale || "")).toLowerCase().indexOf(q) < 0)) return;
      var g = a.creative ? L("创造性假设", "Creative assumptions") : a.group === "scenario" ? L("情景驱动", "Scenario drivers") : (a.group || feeds(a.id));
      (groups[g] = groups[g] || []).push(a);
    });
    var html = "", ORDER = [L("玩家收入与分摊", "Player revenue and splits"), L("需求侧（自上而下）", "Demand side (top-down)"), L("情景驱动", "Scenario drivers"), L("情景与扩散", "Scenarios and diffusion"), L("前沿天花板", "Frontier ceiling"), L("创造性假设", "Creative assumptions"), L("校准", "Calibration")];
    Object.keys(groups).sort(function (a, b) { var i = ORDER.indexOf(a), j = ORDER.indexOf(b); return (i < 0 ? 99 : i) - (j < 0 ? 99 : j); }).forEach(function (g) {
      html += '<h3 style="font-size:13px;color:#1F3A5F;margin:14px 0 2px">' + esc(g) + " · " + groups[g].length + "</h3>";
      groups[g].forEach(function (a) {
        var r = asmRange(a), cur = a.id in OV ? OV[a.id] : a.value, step = (r[1] - r[0]) / 200 || 0.001;
        html += '<div class="lab-row' + (a.id in OV ? " changed" : "") + '" data-row="' + esc(a.id) + '"><div><div class="nm"><span class="id">' + esc(a.id) + "</span>" + esc(a.name || "") + " " + (a.kind ? tag(a.kind, lab("kind." + a.kind)) : "") + (a.creative ? " " + tag("creative", L("创造性", "creative")) : "") + '</div><div class="why">' + esc(a.rationale || "") + "</div></div>" +
          '<div class="sl"><input type="range" data-asm="' + esc(a.id) + '" min="' + r[0] + '" max="' + r[1] + '" step="' + step + '" value="' + cur + '"><div class="rng"><span>' + esc(asmFmt(a, r[0])) + "</span><span>" + esc(L("原值 ", "orig ") + asmFmt(a, a.value)) + "</span><span>" + esc(asmFmt(a, r[1])) + "</span></div></div>" +
          '<input type="number" data-asmn="' + esc(a.id) + '" value="' + +cur.toPrecision(6) + '" step="any"></div>';
      });
    });
    var keys = (D.key_outputs || []).filter(has);
    var tk = keys.indexOf(S.tk) >= 0 ? S.tk : keys[0];
    var torn = tk ? tornado(liveTornado(tk), v(tk), num) : "";
    var left = card(L("假设", "Assumptions"), L("拖动或输入数值，全部结果按 Excel 里的同一套公式实时重算。来源数字不在这里改，它们是事实。", "Drag or type; every result recalculates with the workbook's formulas. Source facts are not editable here."),
      '<div class="ctrl"><input type="search" data-set="lq" placeholder="' + esc(L("搜索假设", "Search assumptions")) + '" value="' + esc(S.lq) + '"></div>' + html);
    var right = '<div class="sticky"><div class="card"><h3>' + esc(L("结果", "Results")) + '</h3><div id="lab-out">' + labOutputs() + "</div></div><div style=\"height:12px\"></div>" +
      card(L("敏感性（按当前状态实时计算）", "Sensitivity (live, at current state)"), L("每次只把一个假设拉到低/高端，其余保持现在的值。", "One assumption at a time to its low/high end; others stay as they are now."),
        '<div class="ctrl">' + sel("tk", keys.map(function (k) { return [k, outName(k)]; }), tk) + '</div><div id="lab-torn">' + torn + "</div>") + "</div>";
    return '<div class="grid g21">' + left + right + "</div>";
  }

  // ------------------------------------------------------------------ frontier
  function vFrontier() {
    var F = D.frontier || {}, hy = F.hypothesis || {};
    var hcard = card(L("新市场假设", "New-market hypothesis"), "", '<div class="tw"><table>' + [["who", L("谁", "Who")], ["job", L("做什么事", "Job")], ["replaces", L("替代什么", "Replaces")], ["unlock", L("解锁门槛", "Unlock")]].map(function (k) { return "<tr><th>" + esc(k[1]) + "</th><td>" + esc(hy[k[0]] || "") + "</td></tr>"; }).join("") + "</table></div>");
    var lenses = F.lenses || [];
    var lb = barsH(lenses.map(function (ln, i) { return { label: ln.name || ln.id, value: v("fl." + ln.id + ".value"), color: colorOf(i) }; }), { labelW: 130, rightW: 100 });
    var steps = lenses.map(function (ln) {
      return "<tr><td colspan=\"3\"><b>" + esc(ln.name || ln.id) + "</b>" + (ln.note ? ' <span class="small muted">' + esc(ln.note) + "</span>" : "") + "</td></tr>" + (ln.steps || []).map(function (st, i) {
        return "<tr><td>× " + esc(st.label || "") + '</td><td class="small muted">' + esc(st.expr) + '</td><td class="n">' + num(v("fl." + ln.id + "." + (i + 1))) + "</td></tr>";
      }).join("") + '<tr class="tot"><td>' + esc(L("镜头结果", "Lens result")) + '</td><td></td><td class="n">' + num(v("fl." + ln.id + ".value")) + "</td></tr>";
    }).join("");
    var ce = F.ceiling || {};
    var lcard = card(L("天花板镜头（" + MU + "）", "Ceiling lenses (" + MU + ")"), L("同一个新市场，从多个独立角度估天花板，再选一个并写明理由。", "Several independent views of the same ceiling, then one chosen with a reason."), lb +
      '<div class="note"><b>' + esc(L("选用的天花板：", "Chosen ceiling: ")) + num(v("fr.ceiling")) + " " + esc(MU) + "</b> " + esc(ce.rationale || "") + "</div>" + '<div class="tw" style="margin-top:10px"><table>' + steps + "</table></div>");
    var out = '<div class="grid g12">' + hcard + lcard + "</div>";
    if (D.mode === "frontier" && LAST) {
      var xs = [Y0].concat(FC), ser = CASES.map(function (c) { var s = { name: lab("case." + c), color: CASE_COLOR[c], dash: c !== "base", vals: {} }; xs.forEach(function (t) { s.vals[t] = v("fr." + c + ".m." + t); }); return s; });
      var pser = CASES.map(function (c) { var s = { name: lab("case." + c), color: CASE_COLOR[c], dash: c !== "base", vals: {} }; xs.forEach(function (t) { s.vals[t] = v("fr." + c + ".p." + t); }); return s; });
      var par = CASES.map(function (c) { return "<tr><td>" + esc(lab("case." + c)) + '</td><td class="n">' + num(v("fr." + c + ".ceiling")) + '</td><td class="n">' + num(v("fr." + c + ".k"), 2) + '</td><td class="n">' + (v("fr." + c + ".k") ? num(Math.log(81) / v("fr." + c + ".k"), 1) : "—") + '</td><td class="n">' + (v("fr." + c + ".unlock") === null ? "—" : String(Math.round(v("fr." + c + ".unlock")))) + '</td><td class="n">' + pct(v("fr." + c + ".p." + Y0), 2) + "</td></tr>"; }).join("");
      out += '<div style="height:14px"></div><div class="grid g2">' + card(L("扩散路径：市场规模（" + MU + "）", "Diffusion path: market size (" + MU + ")"), L("起点 = 今天的当前规模 L2；S 曲线逼近天花板。", "Starts at today's L2 and approaches the ceiling along an S-curve."), lineChart({ xs: xs, series: ser, h: 240 })) +
        card(L("渗透率路径", "Penetration path"), L("k 越大爬得越快；10%→90% 所需年数 = ln(81) ÷ k。", "Higher k = faster; years from 10% to 90% = ln(81) / k."), lineChart({ xs: xs, series: pser, pct: true, h: 200 }) +
          '<div class="tw"><table><tr><th>' + esc(L("情景", "Case")) + '</th><th class="n">' + esc(L("天花板", "Ceiling")) + '</th><th class="n">k</th><th class="n">' + esc(L("10%→90% 年数", "Years 10%→90%")) + '</th><th class="n">' + esc(L("解锁年", "Unlock")) + '</th><th class="n">' + esc(L("起点渗透率", "Start penetration")) + "</th></tr>" + par + "</table></div>") + "</div>";
    }
    var cr = D.assumptions.filter(function (a) { return a.creative; });
    if (cr.length) {
      out += '<div style="height:14px"></div>' + card(L("创造性假设", "Creative assumptions"), L("这些数字没有直接证据，靠类比与推理。每条写清必须成立的前提、反证和观察信号。", "No direct evidence; each states what must be true, counter-evidence and a signpost."),
        '<div class="cards3">' + cr.map(function (a) {
          return '<div class="ca"><h4>' + esc(a.name) + ' <span class="muted small">' + esc(a.id) + "</span></h4><div><b>" + esc(asmFmt(a, v(a.id))) + "</b> <span class=\"muted small\">[" + esc(asmFmt(a, a.low)) + " – " + esc(asmFmt(a, a.high)) + "]</span></div><dl><dt>" + esc(L("必须成立", "Must be true")) + "</dt><dd>" + esc(a.must_be_true || "") + "</dd><dt>" +
            esc(L("反证", "Counter-evidence")) + "</dt><dd>" + esc(a.counter_evidence || "") + "</dd><dt>" + esc(L("观察信号", "Signpost")) + "</dt><dd>" + esc(a.signpost || "") + "</dd></dl></div>";
        }).join("") + "</div>");
    }
    if ((F.sanity || []).length) {
      out += '<div style="height:14px"></div>' + card(L("一致性检查", "Sanity checks"), "", '<div class="tw"><table><tr><th>' + esc(L("检查", "Check")) + '</th><th class="n">' + esc(L("隐含值", "Implied")) + '</th><th class="n">' + esc(L("对照值", "Benchmark")) + '</th><th class="n">' + esc(L("比值", "Ratio")) + '</th><th class="n">' + esc(L("上限", "Max")) + "</th><th>" + esc(L("说明", "Note")) + "</th></tr>" +
        F.sanity.map(function (c, i) { var r = v("fs." + (i + 1) + ".ratio"), ok = c.max_ratio === undefined || c.max_ratio === null || r <= c.max_ratio; return "<tr><td>" + esc(c.name) + '</td><td class="n">' + num(v("fs." + (i + 1) + ".value")) + '</td><td class="n">' + num(v("fs." + (i + 1) + ".compare")) + '</td><td class="n"><span class="badge ' + (ok ? "ok" : "warn") + '">' + xx(r) + '</span></td><td class="n">' + (c.max_ratio !== undefined && c.max_ratio !== null ? xx(c.max_ratio) : "—") + '</td><td class="small">' + esc(c.note || "") + "</td></tr>"; }).join("") + "</table></div>");
    }
    return out;
  }

  // ------------------------------------------------------------------ sources
  function vSources() {
    var q = (S.sq || "").toLowerCase();
    function hit(o) { return !q || JSON.stringify(o).toLowerCase().indexOf(q) >= 0; }
    var src = D.sources.filter(hit).map(function (s) {
      var u = safeUrl(s.url);
      return '<tr id="src-' + esc(s.id) + '"><td class="small">' + esc(s.id) + "</td><td>" + esc(s.metric || "") + '</td><td class="n">' + esc(typeof s.value === "number" ? num(s.value) : s.value) + '</td><td class="small">' + esc(s.unit || "") + '</td><td class="small">' + esc(s.period || "") + "</td><td>" + (u ? '<a href="' + esc(u) + '" target="_blank" rel="noopener">' + esc(s.publisher || s.title || u) + "</a>" : esc(s.publisher || "")) + '<div class="small muted">' + esc(s.title || "") + '</div></td><td class="small">' + esc(s.source_type || "") + "</td><td>" + tag(s.confidence === "High" ? "disclosed" : s.confidence === "Low" ? "estimated" : "derived", s.confidence || "") + '</td><td class="small">' + esc(s.retrieved_at || "") + '</td><td class="small">' + esc(s.notes || "") + "</td></tr>";
    }).join("");
    var asm = D.assumptions.filter(hit).map(function (a) {
      return "<tr><td class=\"small\">" + esc(a.id) + "</td><td>" + esc(a.name || "") + '</td><td class="n">' + esc(asmFmt(a, a.value)) + '</td><td class="n small">' + (a.low !== undefined && a.low !== null ? esc(asmFmt(a, a.low) + " – " + asmFmt(a, a.high)) : "—") + "</td><td>" + tag(a.kind, lab("kind." + a.kind)) + (a.creative ? " " + tag("creative", L("创造性", "creative")) : "") + '</td><td class="small">' + esc(a.rationale || "") + '</td><td class="small">' + (a.source_ids || []).map(function (id) { return '<a href="#src-' + esc(id) + '" data-act="gosrc" data-id="' + esc(id) + '">' + esc(id) + "</a>"; }).join(" ") + "</td></tr>";
    }).join("");
    return '<div class="ctrl"><input type="search" data-set="sq" placeholder="' + esc(L("搜索来源或假设", "Search sources or assumptions")) + '" value="' + esc(S.sq) + '"></div>' +
      card(L("来源（每行一个数据点）", "Sources (one data point per row)"), L("所有外部数字都在这里，可点开原文核对。", "Every external number lives here; open the original to verify."),
        '<div class="tw"><table><tr><th>ID</th><th>' + esc(L("指标", "Metric")) + '</th><th class="n">' + esc(L("数值", "Value")) + "</th><th>" + esc(L("单位", "Unit")) + "</th><th>" + esc(L("期间", "Period")) + "</th><th>" + esc(L("出处", "Publisher")) + "</th><th>" + esc(L("类型", "Type")) + "</th><th>" + esc(L("可信度", "Confidence")) + "</th><th>" + esc(L("获取日期", "Retrieved")) + "</th><th>" + esc(L("说明", "Notes")) + "</th></tr>" + src + "</table></div>") +
      '<div style="height:14px"></div>' + card(L("假设（全部判断）", "Assumptions (all judgments)"), "", '<div class="tw"><table><tr><th>ID</th><th>' + esc(L("名称", "Name")) + '</th><th class="n">' + esc(L("点值", "Point")) + '</th><th class="n">' + esc(L("区间", "Range")) + "</th><th>" + esc(L("类型", "Kind")) + "</th><th>" + esc(L("依据", "Rationale")) + "</th><th>" + esc(L("来源", "Sources")) + "</th></tr>" + asm + "</table></div>");
  }

  // ------------------------------------------------------------------ render + events
  var VIEWS = { overview: vOverview, structure: vStructure, demand: vDemand, players: vPlayers, trends: vTrends, macro: vMacro, lab: vLab, frontier: vFrontier, sources: vSources };
  var main = document.getElementById("main");
  function render() {
    header();
    var t0 = Date.now();
    try { main.innerHTML = VIEWS[S.tab](); }
    catch (e) { main.innerHTML = '<div class="card"><h3>' + esc(L("这个视图出错了", "This view failed")) + '</h3><pre class="small">' + esc(e && e.stack || e) + "</pre></div>"; }
    main.setAttribute("data-ms", Date.now() - t0);
  }
  document.getElementById("nav").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-tab]"); if (!b) return;
    S.tab = b.getAttribute("data-tab"); render(); window.scrollTo(0, 0);
    if (history.replaceState) history.replaceState(null, "", "#" + S.tab);
  });
  function setState(k, val) {
    if (k === "year" || k === "py" || k === "my") val = +val;
    if (k === "norm") val = val === "1";
    if (k === "tdc") val = +val;
    S[k] = val;
    if (k === "dimA") S.focus = null;
  }
  main.addEventListener("click", function (e) {
    var b = e.target.closest("[data-set]");
    if (b && b.tagName === "BUTTON") { setState(b.getAttribute("data-set"), b.getAttribute("data-val")); render(); return; }
    var a = e.target.closest("[data-act]"); if (!a) return;
    var act = a.getAttribute("data-act"), id = a.getAttribute("data-id");
    if (act === "tm" || act === "focus") { e.preventDefault(); S.focus = S.focus === id ? null : id; render(); }
    else if (act === "tdc") { e.preventDefault(); S.tdc = +id; render(); }
    else if (act === "reset") { OV = {}; recompute(); render(); }
    else if (act === "gosrc") { e.preventDefault(); var el = document.getElementById("src-" + id); if (el) { el.scrollIntoView({ block: "center" }); el.style.background = "#FFF6D6"; } }
  });
  main.addEventListener("change", function (e) {
    var t = e.target;
    if (t.matches("select[data-set]")) { setState(t.getAttribute("data-set"), t.value); render(); }
    if (t.matches("input[data-asmn]")) { setAsm(t.getAttribute("data-asmn"), parseFloat(t.value), true); }
  });
  var qTimer = null;
  main.addEventListener("input", function (e) {
    var t = e.target;
    if (t.matches("input[type=search][data-set]")) {
      var k = t.getAttribute("data-set"), val = t.value;
      clearTimeout(qTimer);
      qTimer = setTimeout(function () { S[k] = val; render(); var n = main.querySelector('input[data-set="' + k + '"]'); if (n) { n.focus(); n.setSelectionRange(val.length, val.length); } }, 220);
    }
    if (t.matches("input[data-asm]")) setAsm(t.getAttribute("data-asm"), parseFloat(t.value), false);
  });
  var tornTimer = null;
  function setAsm(id, val, rerenderSlider) {
    if (!isFinite(val)) return;
    var a = ASM[id];
    if (Math.abs(val - a.value) <= 1e-12 * Math.max(1, Math.abs(a.value))) delete OV[id]; else OV[id] = val;
    recompute();
    var row = main.querySelector('.lab-row[data-row="' + id + '"]');
    if (row) {
      row.classList.toggle("changed", id in OV);
      var n = row.querySelector("input[data-asmn]"); if (n && !rerenderSlider) n.value = +val.toPrecision(6);
      var s = row.querySelector("input[data-asm]"); if (s && rerenderSlider) s.value = val;
    }
    var out = document.getElementById("lab-out"); if (out) out.innerHTML = labOutputs();
    clearTimeout(tornTimer);
    tornTimer = setTimeout(function () {
      var tk = (D.key_outputs || []).filter(has); tk = tk.indexOf(S.tk) >= 0 ? S.tk : tk[0];
      var el = document.getElementById("lab-torn"); if (el && tk) el.innerHTML = tornado(liveTornado(tk), v(tk), num);
    }, 250);
  }
  var h0 = (location.hash || "").replace("#", "");
  if (VIEWS[h0] && TABS.some(function (t) { return t[0] === h0; })) S.tab = h0;
  window.addEventListener("hashchange", function () { var h = location.hash.replace("#", ""); if (VIEWS[h] && h !== S.tab) { S.tab = h; render(); } });
  window.addEventListener("resize", function () { var n = window.innerWidth < 640; if (n !== NARROW) { NARROW = n; render(); } });
  window.SMApp = { state: S, values: function () { return V; }, selfCheck: selfCheck, render: render, setAsm: setAsm };
  render();
})();
