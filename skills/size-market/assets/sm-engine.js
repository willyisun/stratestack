/* size-market v3 browser engine: same expression language and evaluation rules as scripts/sm_expr.py + sm_model.Engine.evaluate.
   No network, no eval. Exposes window.SMEngine.create(data) -> {evaluate(overrides, subset, base), downstream(id), order}. */
(function (root) {
  "use strict";
  var FUNCS = { SUM: 1, MIN: 1, MAX: 1, AVERAGE: 1, MEDIAN: 1, ABS: 1, EXP: 1, LN: 1, IF: 1, DIV0: 1, SUMPRODUCT: 1, SUMSQ: 1, LARGESUM: 1 };
  var CMP = { "<": 1, "<=": 1, ">": 1, ">=": 1, "=": 1, "<>": 1 };
  var TOK = /\s*(?:(\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|([A-Za-z_][A-Za-z0-9_.]*)|(<=|>=|<>|[-+*/^(),\[\]<>=]))/y;

  function tokenize(text) {
    var out = [], pos = 0, m;
    text = String(text);
    while (pos < text.length) {
      if (text.slice(pos).trim() === "") break;
      TOK.lastIndex = pos;
      m = TOK.exec(text);
      if (!m || TOK.lastIndex === pos) throw new Error("cannot parse near '" + text.slice(pos, pos + 12) + "' in '" + text + "'");
      pos = TOK.lastIndex;
      if (m[1] !== undefined) out.push(["num", m[1]]);
      else if (m[2] !== undefined) out.push(["id", m[2]]);
      else out.push(["op", m[3]]);
    }
    return out;
  }

  function parse(text) {
    if (typeof text === "number") return ["num", text];
    var toks = tokenize(text), i = 0;
    function peek() { return toks[i] || [null, null]; }
    function isOp(v) { var t = peek(); return t[0] === "op" && t[1] === v; }
    function take(v) {
      var t = peek();
      if (t[0] === null) throw new Error("unexpected end of '" + text + "'");
      if (v !== undefined && t[1] !== v) throw new Error("expected '" + v + "' in '" + text + "'");
      i++; return t;
    }
    function expr() {
      var left = add(), t = peek();
      if (t[0] === "op" && CMP[t[1]]) { take(); return ["bin", t[1], left, add()]; }
      return left;
    }
    function add() {
      var n = mul();
      while (peek()[0] === "op" && (peek()[1] === "+" || peek()[1] === "-")) { var op = take()[1]; n = ["bin", op, n, mul()]; }
      return n;
    }
    function mul() {
      var n = unary();
      while (peek()[0] === "op" && (peek()[1] === "*" || peek()[1] === "/")) { var op = take()[1]; n = ["bin", op, n, unary()]; }
      return n;
    }
    function unary() {
      if (isOp("-")) { take(); return ["neg", unary()]; }
      if (isOp("+")) { take(); return unary(); }
      return power();
    }
    function power() {
      var b = primary();
      if (isOp("^")) { take(); return ["bin", "^", b, unary()]; }
      return b;
    }
    function args(close) {
      var items = [];
      if (isOp(close)) { take(); return items; }
      for (;;) {
        items.push(expr());
        if (isOp(",")) { take(); continue; }
        take(close); return items;
      }
    }
    function primary() {
      var t = take();
      if (t[0] === "num") return ["num", parseFloat(t[1])];
      if (t[0] === "id") {
        if (isOp("(")) {
          if (!FUNCS[t[1]]) throw new Error("unknown function " + t[1]);
          take(); return ["call", t[1], args(")")];
        }
        return ["ref", t[1]];
      }
      if (t[1] === "(") { var n = expr(); take(")"); return n; }
      if (t[1] === "[") return ["vec", args("]")];
      throw new Error("unexpected '" + t[1] + "' in '" + text + "'");
    }
    var node = expr();
    if (i !== toks.length) throw new Error("unexpected '" + peek()[1] + "' in '" + text + "'");
    return node;
  }

  function refs(ast, out) {
    out = out || [];
    var t = ast[0];
    if (t === "ref") out.push(ast[1]);
    else if (t === "bin") { refs(ast[2], out); refs(ast[3], out); }
    else if (t === "neg") refs(ast[1], out);
    else if (t === "call") ast[2].forEach(function (a) { refs(a, out); });
    else if (t === "vec") ast[1].forEach(function (a) { refs(a, out); });
    return out;
  }

  function flat(vals) {
    var out = [];
    vals.forEach(function (v) { if (Array.isArray(v)) out.push.apply(out, v); else out.push(v); });
    return out;
  }
  function fail(msg) { var e = new Error(msg); e.smEval = true; throw e; }
  function near(a, b) { return Math.abs(a - b) <= 1e-12 * Math.max(1, Math.abs(a), Math.abs(b)); }

  function ev(ast, get) {
    var t = ast[0], a, b, vals, i;
    if (t === "num") return ast[1];
    if (t === "ref") return get(ast[1]);
    if (t === "neg") return -ev(ast[1], get);
    if (t === "vec") return ast[1].map(function (x) { return ev(x, get); });
    if (t === "bin") {
      a = ev(ast[2], get); b = ev(ast[3], get);
      switch (ast[1]) {
        case "+": return a + b;
        case "-": return a - b;
        case "*": return a * b;
        case "/": if (b === 0) fail("division by zero"); return a / b;
        case "^": var p = Math.pow(a, b); if (!isFinite(p)) fail("power out of range"); return p;
        case "<": return a < b ? 1 : 0;
        case "<=": return a <= b ? 1 : 0;
        case ">": return a > b ? 1 : 0;
        case ">=": return a >= b ? 1 : 0;
        case "=": return near(a, b) ? 1 : 0;
        case "<>": return near(a, b) ? 0 : 1;
      }
    }
    if (t === "call") {
      var name = ast[1], args = ast[2];
      if (name === "IF") { if (args.length !== 3) fail("IF needs 3 arguments"); return ev(args[0], get) !== 0 ? ev(args[1], get) : ev(args[2], get); }
      if (name === "DIV0") { a = ev(args[0], get); b = ev(args[1], get); return b === 0 ? 0 : a / b; }
      vals = args.map(function (x) { return ev(x, get); });
      var f;
      switch (name) {
        case "SUM": return flat(vals).reduce(function (s, x) { return s + x; }, 0);
        case "MIN": f = flat(vals); if (!f.length) fail("MIN of nothing"); return Math.min.apply(null, f);
        case "MAX": f = flat(vals); if (!f.length) fail("MAX of nothing"); return Math.max.apply(null, f);
        case "ABS": return Math.abs(vals[0]);
        case "EXP": var e = Math.exp(vals[0]); if (!isFinite(e)) fail("EXP overflow"); return e;
        case "LN": if (vals[0] <= 0) fail("LN of non-positive value"); return Math.log(vals[0]);
        case "SUMSQ": return flat(vals).reduce(function (s, x) { return s + x * x; }, 0);
        case "AVERAGE": f = flat(vals); if (!f.length) fail("AVERAGE of nothing"); return f.reduce(function (s, x) { return s + x; }, 0) / f.length;
        case "MEDIAN":
          f = flat(vals).slice().sort(function (x, y) { return x - y; }); if (!f.length) fail("MEDIAN of nothing");
          var md = Math.floor(f.length / 2); return f.length % 2 ? f[md] : (f[md - 1] + f[md]) / 2;
        case "SUMPRODUCT":
          var vecs = vals.map(function (v) { return Array.isArray(v) ? v : [v]; }), n = vecs[0].length, tot = 0;
          vecs.forEach(function (v) { if (v.length !== n) fail("SUMPRODUCT vectors differ in length"); });
          for (i = 0; i < n; i++) { var pr = 1; vecs.forEach(function (v) { pr *= v[i]; }); tot += pr; }
          return tot;
        case "LARGESUM":
          var srt = flat([vals[0]]).slice().sort(function (x, y) { return y - x; }), k = Math.trunc(vals[1]), s = 0;
          for (i = 0; i < Math.min(k, srt.length); i++) s += srt[i];
          return s;
      }
    }
    fail("cannot evaluate node");
  }

  function create(D) {
    var ast = {}, deps = {}, kind = {}, id;
    Object.keys(D.inputs).forEach(function (k) { kind[k] = "input"; ast[k] = ["num", D.inputs[k]]; deps[k] = []; });
    (D.blank || []).forEach(function (k) { kind[k] = "blank"; deps[k] = []; });
    Object.keys(D.calc).forEach(function (k) {
      kind[k] = "calc"; ast[k] = parse(D.calc[k]);
      var seen = {}; deps[k] = refs(ast[k]).filter(function (r) { if (seen[r]) return false; seen[r] = 1; return true; });
    });
    // topological order (iterative DFS, same as Python)
    var order = [], state = {};
    Object.keys(kind).forEach(function (start) {
      if (state[start]) return;
      var stack = [[start, 0]]; state[start] = 1;
      while (stack.length) {
        var top = stack[stack.length - 1], ds = deps[top[0]] || [];
        if (top[1] < ds.length) {
          var nx = ds[top[1]++];
          if (!(nx in kind)) throw new Error("unknown reference " + nx + " in " + top[0]);
          if (state[nx] === 1) throw new Error("circular reference at " + nx);
          if (!state[nx]) { state[nx] = 1; stack.push([nx, 0]); }
        } else { state[top[0]] = 2; order.push(top[0]); stack.pop(); }
      }
    });
    var rdeps = {};
    Object.keys(deps).forEach(function (k) { deps[k].forEach(function (d) { (rdeps[d] = rdeps[d] || []).push(k); }); });
    var pos = {}; order.forEach(function (k, i) { pos[k] = i; });

    function downstream(nid) {
      var seen = {}, stack = [nid], out = [];
      while (stack.length) {
        var cur = stack.pop();
        (rdeps[cur] || []).forEach(function (n) { if (!seen[n]) { seen[n] = 1; out.push(n); stack.push(n); } });
      }
      return out.sort(function (a, b) { return pos[a] - pos[b]; });
    }

    function evaluate(overrides, subset, base) {
      overrides = overrides || {};
      var vals = base ? Object.assign({}, base) : {}, errors = [];
      var get = function (k) { var v = vals[k]; return (v === null || v === undefined || v === 0) ? 0 : v; };
      var list = subset || order;
      for (var i = 0; i < list.length; i++) {
        var k = list[i];
        if (k in overrides) { vals[k] = +overrides[k]; continue; }
        if (kind[k] === "blank") { vals[k] = null; continue; }
        try {
          var v = ev(ast[k], get);
          if (typeof v !== "number" || isNaN(v)) fail("not a number");
          vals[k] = v;
        } catch (e) {
          if (!e.smEval) throw e;
          vals[k] = null; errors.push(k + ": " + e.message);
        }
      }
      Object.defineProperty(vals, "__errors", { value: errors, enumerable: false });
      return vals;
    }

    return { evaluate: evaluate, downstream: downstream, order: order, kind: kind, deps: deps, parse: parse, refs: refs };
  }

  root.SMEngine = { create: create, parse: parse, refs: refs };
})(typeof window !== "undefined" ? window : this);
