#!/usr/bin/env python3
"""山行 — 登山計劃產生工具（里程軸路條版型）

把一份計劃資料（JSON）轉成：
  1. 離線單檔 HTML（手機優先、無外部資源、無 JavaScript）
  2. 手機直式 PDF（由同一份 HTML 轉出）

版面以里程 K 為主幹，計劃的本體是「路線」，分天是選填的疊加：
  - 頂端：一屏全程總覽圖（橫向等比 K 軸：主要節點、危險地形色段、水源、迫降點、海拔剖面）
  - 主體：直式里程軸路條（節點、水源、迫降點依 K 排列；危險地形是主幹上的色段；
          右側「去程」「回程」兩條時間軌）
  - 有提供 days 時，才加上日程條與 D1／D2 標示

用法：
  python3 build_plan.py plan.json --check                         # 只檢查資料
  python3 build_plan.py plan.json --out out/路線名                 # 產生 .html 與 .pdf
  python3 build_plan.py plan.json --out out/路線名 --density dense # 字級密度：compact（預設）或 dense
  python3 build_plan.py plan.json --out out/路線名 --full-names    # 不套用簡寫
  python3 build_plan.py plan.json --out out/路線名 --no-pdf        # 只產生 HTML
  python3 build_plan.py plan.json --out out/路線名 --shots         # 另外截圖並檢查版面
  python3 build_plan.py plan.json --out out/路線名 --gpx a.gpx     # 用 GPX 補上節點海拔

資料格式見 references/02-spec.md。只需 Python 3.8 以上的標準函式庫；
PDF 依序使用 playwright 或系統的 Chrome／Chromium，都沒有時只產出 HTML。
"""
import argparse, html, json, math, re, sys
import xml.etree.ElementTree as ET
from pathlib import Path

VERSION = "2026-11-29"

LEVELS = {1: ("注意", "l1"), 2: ("小心", "l2"), 3: ("高風險", "l3")}
HAZARD_TYPES = ["斷崖", "崩壁", "碎石坡", "瘦稜", "拉繩或攀爬", "渡溪", "落石", "迷途路段"]
WATER_REL = ["穩定", "季節性", "不可靠", "待確認"]
SHELTER_TYPES = {"山屋": "山屋", "營地": "營地", "可緊急紮營處": "緊急紮營"}
TIME_SRC = ["上河", "非上河", "無資料"]
BANNER = {"draft": "草稿：分段資料尚未經過審核，請勿帶上山使用。",
          "sample": "範例：資料未經審核，僅供檢視版型，請勿直接帶上山使用。"}

e = lambda s: html.escape(str(s), quote=True)
kf = lambda k: f"{k:g}K"
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
kid = lambda k: "k" + f"{k:g}".replace(".", "-")
asof_txt = lambda a: "（無資料日期）" if not a or a == "無資料" else f"（{e(a)}）"


# ---------- 讀入與檢查 ----------
def normalize(plan):
    """舊格式（days 內含 segments）轉成新格式（route.segments ＋ 選填的 days.path）。"""
    if "route" in plan:
        return plan
    segs, days = [], []
    for d in plan.get("days", []):
        path = []
        for s in d["segments"]:
            segs.append(s)
            if not path: path.append(s["k_from"])
            if len(path) >= 2 and (path[-1] - path[-2]) * (s["k_to"] - path[-1]) > 0: path[-1] = s["k_to"]
            else: path.append(s["k_to"])
        days.append({**{k: v for k, v in d.items() if k != "segments"}, "path": path})
    return {**plan, "route": {"segments": segs}, "days": days}


def validate(plan):
    errs = []
    segs = plan.get("route", {}).get("segments", [])
    if not segs:
        errs.append("route.segments 不可為空")
    for si, s in enumerate(segs, 1):
        tag = f"第{si}段"
        for k in ("from", "to", "k_from", "k_to", "time_src", "hazards", "water", "shelter"):
            if k not in s:
                errs.append(f"{tag} 缺少欄位 {k}（沒有資料請填空陣列或「無資料」，不可省略）")
        if s.get("time_src") not in TIME_SRC:
            errs.append(f"{tag} time_src 必須是 {TIME_SRC}")
        if s.get("time_src") != "無資料" and not num(s.get("time_min")):
            errs.append(f"{tag} 有時間來源但沒有 time_min")
        for h in s.get("hazards", []):
            if h.get("type") not in HAZARD_TYPES:
                errs.append(f"{tag} 危險地形類型「{h.get('type')}」不在固定清單 {HAZARD_TYPES}")
            if h.get("level") not in LEVELS:
                errs.append(f"{tag} 危險地形程度必須是 1、2、3")
            if not (isinstance(h.get("k"), list) and len(h["k"]) == 2 and all(num(v) for v in h["k"])):
                errs.append(f"{tag} 危險地形必須有 k 起訖兩個里程數")
            for k in ("tip", "asof"):
                if not h.get(k):
                    errs.append(f"{tag} 危險地形缺少 {k}")
        for w in s.get("water", []):
            if w.get("reliability") not in WATER_REL:
                errs.append(f"{tag} 水源可靠度必須是 {WATER_REL}")
            if not num(w.get("k")):
                errs.append(f"{tag} 水源必須有里程數 k")
        for sh in s.get("shelter", []):
            if sh.get("type") not in SHELTER_TYPES:
                errs.append(f"{tag} 迫降點類型必須是 {list(SHELTER_TYPES)}")
            if not num(sh.get("k")):
                errs.append(f"{tag} 迫降點必須有里程數 k")
    total = sum(abs(s["k_to"] - s["k_from"]) for s in segs if num(s.get("k_to")) and num(s.get("k_from")))
    dsum = sum(abs(b - a) for d in plan.get("days", []) for a, b in zip(d.get("path", []), d.get("path", [])[1:]))
    if plan.get("days") and abs(dsum - total) > 0.05:
        errs.append(f"days 的 path 合計 {dsum:g} 公里，與路線各段合計 {total:g} 公里不符；分天的切點必須落在段的起訖點上，且涵蓋整條路線")
    return errs


def apply_abbr(plan):
    """依 plan["abbr"]（全名 → 簡寫）替換節點、地標、水源、迫降點名稱。"""
    ab = plan.get("abbr") or {}
    if not ab:
        return plan
    f = lambda n: ab.get(n, n)
    for s in plan["route"]["segments"]:
        s["from"], s["to"] = f(s["from"]), f(s["to"])
        for x in s["water"] + s["shelter"]:
            x["name"] = f(x["name"])
    for p in plan.get("points", []):
        p["name"] = f(p["name"])
    return plan


# ---------- GPX：補節點海拔 ----------
def read_gpx(path):
    """回傳 [(累計公里, 海拔)]"""
    pts = []
    for el in ET.parse(path).getroot().iter():
        if el.tag.endswith("trkpt"):
            ele = next((c.text for c in el if c.tag.endswith("ele")), None)
            if ele is not None:
                pts.append((float(el.get("lat")), float(el.get("lon")), float(ele)))
    out, d = [], 0.0
    for i, (la, lo, el) in enumerate(pts):
        if i:
            la0, lo0, _ = pts[i - 1]
            p1, p2 = math.radians(la0), math.radians(la)
            a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo - lo0) / 2) ** 2
            d += 2 * 6371.0088 * math.asin(math.sqrt(a))
        out.append((d, el))
    return out


def apply_gpx(plan, track):
    """軌跡需與路線各段的行進順序一致（含回程）。依各段長度切分軌跡，替沒有海拔的節點補上海拔。"""
    segs = plan["route"]["segments"]
    total = sum(abs(s["k_to"] - s["k_from"]) for s in segs)
    scale = track[-1][0] / total if total else 1
    at = lambda dist: min(track, key=lambda p: abs(p[0] - dist))[1]
    cur = 0.0
    for s in segs:
        if not num(s.get("ele_from")): s["ele_from"] = round(at(cur))
        cur += abs(s["k_to"] - s["k_from"]) * scale
        if not num(s.get("ele_to")): s["ele_to"] = round(at(cur))
    plan["data_basis"] = "節點里程為查表值；缺少的節點海拔由 GPX 補上"
    return plan


# ---------- 整理成以 K 為主幹的資料 ----------
def fmt_min(m):
    m = int(round(m)); h, r = divmod(m, 60)
    return f"{h}:{r:02d}" if h else f"{r}分"


def tfmt(s):
    return "無資料" if s["src"] == "無資料" else fmt_min(s["t"]) + ("" if s["src"] == "上河" else "*")


def tsum(legs):
    known = [l for l in legs if l["src"] != "無資料"]
    if not known: return "時間無資料"
    return fmt_min(sum(l["t"] for l in known)) + ("" if all(l["src"] == "上河" for l in known) else "*") + ("" if len(known) == len(legs) else "＋")


def derive(plan):
    segs = plan["route"]["segments"]
    stops, legs, hz, wt, sh = {}, [], {}, {}, {}
    key = lambda k: round(k, 2)
    for s in segs:
        for k, n, el in ((s["k_from"], s["from"], s.get("ele_from")), (s["k_to"], s["to"], s.get("ele_to"))):
            st = stops.setdefault(key(k), dict(k=k, name=n, ele=None, kind="node"))
            if num(el) and st["ele"] is None: st["ele"] = int(el)
        fwd = s["k_to"] > s["k_from"]
        legs.append(dict(a=min(s["k_from"], s["k_to"]), b=max(s["k_from"], s["k_to"]), fwd=fwd,
                         t=s.get("time_min"), src=s["time_src"], day=None))
        for h in s["hazards"]:
            hk = (h["type"], tuple(sorted(h["k"])))
            if hk in hz:
                if h["tip"] != hz[hk]["tip"] and not fwd: hz[hk]["tip_back"] = h["tip"]
            else: hz[hk] = dict(h, a=min(h["k"]), b=max(h["k"]))
        for w in s["water"]: wt.setdefault((w["name"], key(w["k"])), w)
        for x in s["shelter"]: sh.setdefault((x["name"], key(x["k"])), x)
    days, i = [], 0
    for di, d in enumerate(plan.get("days") or [], 1):
        want = sum(abs(b - a) for a, b in zip(d["path"], d["path"][1:])); got, mine = 0.0, []
        while i < len(legs) and got < want - 0.05:
            legs[i]["day"] = di; mine.append(legs[i]); got += legs[i]["b"] - legs[i]["a"]; i += 1
        t = d.get("turnaround") or {}
        days.append(dict(n=di, label=d.get("label", f"D{di}"), path=" → ".join(kf(k) for k in d["path"]), km=got, time=tsum(mine),
                         raw=sum(l["t"] for l in mine if l["src"] != "無資料"),
                         start=d.get("start", "未設定"), turn=t.get("time", "未設定"), rule=t.get("rule", "未設定折返規則")))
    near = lambda k: any(abs(v["k"] - k) < 0.05 for v in stops.values())
    for p in plan.get("points", []):
        if not near(p["k"]): stops[key(p["k"])] = dict(k=p["k"], name=p["name"], ele=int(p["ele"]) if num(p.get("ele")) else None, kind="point")
        elif num(p.get("ele")):
            st = min(stops.values(), key=lambda v: abs(v["k"] - p["k"]))
            if st["ele"] is None: st["ele"] = int(p["ele"])
    for f in list(wt.values()) + list(sh.values()):
        if not near(f["k"]): stops[key(f["k"])] = dict(k=f["k"], name=f["name"], ele=None, kind="feature")
    S = [stops[k] for k in sorted(stops)]
    nodes = [s for s in S if s["kind"] == "node"]
    with_ele = [s for s in S if s["ele"] is not None]
    profile = len(with_ele) >= 3 and sum(1 for n in nodes if n["ele"] is not None) >= 0.6 * len(nodes)
    return dict(stops=S, nodes=nodes, legs=legs, outs=[l for l in legs if l["fwd"]], backs=[l for l in legs if not l["fwd"]],
                hz=sorted(hz.values(), key=lambda h: (h["a"], -h["b"])), wt=list(wt.values()), sh=list(sh.values()),
                days=days, kmin=S[0]["k"], kmax=S[-1]["k"], profile=profile, n_ele=len(with_ele))


# ---------- 全程總覽圖 ----------
def short(name, n=8):
    return re.split(r"[・（(]", name)[0][:n]


def overview(D):
    W, L, R = 360, 12, 12
    X = lambda k: L + (k - D["kmin"]) / (D["kmax"] - D["kmin"]) * (W - L - R)
    o, ay = [], 16
    if D["profile"]:
        P = [(s["k"], s["ele"]) for s in D["stops"] if s["ele"] is not None]
        lo, hi = min(v for _, v in P), max(v for _, v in P)
        Y = lambda v: 60 - (v - lo) / ((hi - lo) or 1) * 44
        ay = 74
        pts = " ".join(f"{X(k):.1f},{Y(v):.1f}" for k, v in P)
        o.append(f'<polygon points="{X(P[0][0]):.1f},{ay} {pts} {X(P[-1][0]):.1f},{ay}" fill="var(--area)"/><polyline points="{pts}" fill="none" stroke="var(--acc)" stroke-width="1.8" stroke-linejoin="round"/>')
        (kh, vh), (kl, vl) = max(P, key=lambda p: p[1]), min(P, key=lambda p: p[1])
        for k, v, dy in ((kh, vh, -3), (kl, vl, -4)):
            anc = "end" if X(k) > W - 50 else ("start" if X(k) < 50 else "middle")
            o.append(f'<text class="mu" x="{X(k):.1f}" y="{Y(v) + dy:.1f}" font-size="8.5" text-anchor="{anc}">{v} m</text>')
    span = D["kmax"] - D["kmin"]; step = 1 if span <= 15 else (5 if span <= 60 else 10)
    k = math.ceil(D["kmin"] / step) * step
    while k <= D["kmax"] + 1e-6:
        o.append(f'<line x1="{X(k):.1f}" x2="{X(k):.1f}" y1="{ay}" y2="{ay + 6}" stroke="var(--mute)" stroke-width="1"/>'); k += step
    o.append(f'<line x1="{L}" x2="{W - R}" y1="{ay}" y2="{ay}" stroke="var(--ink)" stroke-width="4" stroke-linecap="round"/>')
    for h in sorted(D["hz"], key=lambda h: (h["level"], h["a"] - h["b"])):
        hh = {1: 9, 2: 12, 3: 16}[h["level"]]
        o.append(f'<rect x="{X(h["a"]):.1f}" y="{ay - hh / 2}" width="{max(X(h["b"]) - X(h["a"]), 5):.1f}" height="{hh}" rx="2" fill="var(--{LEVELS[h["level"]][1]})"/>')
    for w in D["wt"]:
        o.append(f'<circle cx="{X(w["k"]):.1f}" cy="{ay + 13}" r="3.2" fill="var(--w)"/>')
    for x in D["sh"]:
        cx = X(x["k"]); o.append(f'<path d="M{cx - 3.6:.1f},{ay + 24.5} L{cx + 3.6:.1f},{ay + 24.5} L{cx:.1f},{ay + 18} Z" fill="var(--s)"/>')
    N = D["nodes"]; maxlen = 0; rows = [[], []]; named = []; parts = {}
    order = [0, len(N) - 1] + list(range(1, len(N) - 1))          # 起點與終點優先佔位，其餘依序放得下才放
    for i in dict.fromkeys(order):
        n = N[i]; x = X(n["k"]); lab = f'{n["k"]:g}'; wd = len(lab) * 5.6
        anc = "start" if i == 0 else ("end" if i == len(N) - 1 else "middle")
        x0 = x if anc == "start" else (x - wd if anc == "end" else x - wd / 2)
        g = []
        r = next((ri for ri, used in enumerate(rows) if all(x0 > b + 3 or x0 + wd < a - 3 for a, b in used)), None)
        if r is not None:
            rows[r].append((x0, x0 + wd))
            g.append(f'<text x="{x:.1f}" y="{ay + 37 + r * 10}" font-size="9.5" font-weight="800" text-anchor="{anc}">{lab}</text>')
        tx = min(max(x, 7), W - 7)
        if all(abs(tx - p) >= 12 for p in named):
            named.append(tx); nm = short(n["name"]); maxlen = max(maxlen, len(nm))
            g.append('<text font-size="10.5" text-anchor="middle">' + "".join(f'<tspan x="{tx:.1f}" y="{ay + 62 + j * 11.5:.1f}">{e(c)}</tspan>' for j, c in enumerate(nm)) + "</text>")
        parts[i] = (f'<a href="#{kid(n["k"])}"><circle cx="{x:.1f}" cy="{ay}" r="4.2" fill="var(--card)" stroke="var(--ink)" stroke-width="2.2"/>' + "".join(g) + "</a>")
    o.extend(parts[i] for i in sorted(parts))
    H = ay + 56 + maxlen * 11.5
    cap = "" if D["profile"] else f'海拔資料不足（僅 {D["n_ele"]} 處有海拔），未畫剖面。'
    return (f'<div class="g ov"><svg viewBox="0 0 {W} {H:.0f}" width="100%" role="img" aria-label="全程總覽圖">{"".join(o)}</svg>'
            f'<p class="cap"><span class="dot w"></span>水源 <span class="tri"></span>迫降點 <span class="bar l1"></span><span class="bar l2"></span><span class="bar l3"></span>危險地形 數字為 K，點節點跳至路條。{cap}</p></div>')


# ---------- HTML ----------
CSS = r"""
:root{--bg:#f3f1ea;--card:#fffdf8;--ink:#17201b;--mute:#58635c;--line:#d8d4c7;--acc:#1c5a43;--area:#1c5a4324;--d1:#1c5a43;--d2:#6a3fa0;--d3:#a35a00;--d4:#005f8a;--d5:#9c2f5f;--d6:#3d5a00;
--l1:#f4c531;--l1i:#3a2c00;--l2:#e9772a;--l3:#c22f1e;--w:#1c6bb0;--s:#6a4a2b;--unk:#77807a;--warnbg:#fff3c9;--warnink:#4a3900}
@media (prefers-color-scheme:dark){:root{--bg:#0f1512;--card:#18201c;--ink:#ecebe4;--mute:#a3ada6;--line:#2c3731;--acc:#5fc79d;--area:#5fc79d2b;--d1:#5fc79d;--d2:#c3a2f2;--d3:#f0b35a;--d4:#6cc4ea;--d5:#f29cc0;--d6:#b9d86a;
--l2:#f08a41;--l3:#e5533f;--w:#62aeea;--s:#cf9f6c;--unk:#8b958e;--warnbg:#3a3210;--warnink:#f6e7a6}}
.compact{--n:14.5px;--b:12.5px;--u:11.5px;--k:13px;--km:11px;--bdg:10.5px;--t:11px;--gap:5px;--h1:21px;--kc:38px;--tc:38px;--dot:13px}
.dense{--n:13px;--b:11.5px;--u:10.5px;--k:12px;--km:10px;--bdg:9.5px;--t:10.5px;--gap:3px;--h1:19px;--kc:36px;--tc:36px;--dot:11px}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:var(--b)/1.4 -apple-system,"PingFang TC","Noto Sans TC","Noto Sans CJK TC","Microsoft JhengHei",system-ui,sans-serif;font-variant-numeric:tabular-nums}
.wrap{max-width:560px;margin:0 auto;padding:0 10px 32px}
.eyebrow{margin:10px 0 0;font-size:10.5px;letter-spacing:.12em;color:var(--acc);font-weight:700}
h1{margin:8px 0 0;font-size:var(--h1);line-height:1.2}h1 small{font-size:10.5px;color:var(--acc);margin-left:6px;letter-spacing:.1em}.meta{margin:0 0 6px;color:var(--mute);font-size:var(--u)}
.draft{margin:0 0 6px;padding:4px 8px;border-radius:6px;background:var(--warnbg);color:var(--warnink);font-weight:700;font-size:var(--u)}
.g{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:0 0 8px}
.ov{padding:6px 6px 4px}.ov svg{display:block}svg text{font-family:inherit;fill:var(--ink)}svg .mu{fill:var(--mute)}svg a{cursor:pointer}
.cap{margin:2px 2px 0;font-size:10px;color:var(--mute);line-height:1.5}
.dot,.tri,.bar{display:inline-block;vertical-align:middle;margin-right:3px}.dot{width:7px;height:7px;border-radius:50%;background:var(--w)}
.tri{width:0;height:0;border:4px solid transparent;border-bottom:7px solid var(--s);border-top:0}.bar{width:9px;height:6px;border-radius:2px;margin-right:1px}.bar.l1{background:var(--l1)}.bar.l2{background:var(--l2)}.bar.l3{background:var(--l3);margin-right:3px}
.sumr{display:flex;flex-wrap:wrap;gap:0 12px;margin:0 2px 6px;font-size:var(--b);font-weight:700}.sumr span{font-weight:400;color:var(--mute)}.sumr em{font-style:normal;font-weight:400;font-size:10px;color:var(--mute);align-self:center}
.dayb{display:grid;gap:4px;margin:0 0 8px}
.dc{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--dc);border-radius:8px;padding:4px 8px;break-inside:avoid;font-size:var(--b)}
.dc .r1{display:flex;flex-wrap:wrap;gap:0 6px;align-items:baseline;font-weight:800}.dc .r1 b{color:var(--dc)}.dc .r1 span{margin-left:auto;font-size:var(--u);color:var(--mute);font-weight:600}
.dc .r2 strong{color:var(--l3)}.dc .r3{font-size:var(--u);color:var(--mute)}
.ra{display:grid;padding:4px 4px 8px 0}
.hd{font-size:10px;font-weight:800;color:var(--mute);text-align:center;padding:1px 0 4px}
.kk{grid-column:1;text-align:right;font-weight:800;font-size:var(--k);padding-right:3px;line-height:20px;white-space:nowrap;scroll-margin-top:8px}.kk.minor{font-size:var(--km);color:var(--mute)}
.sp{grid-column:2;position:relative;background:linear-gradient(var(--ink),var(--ink)) center/4px 100% no-repeat}
.sp.first{background-size:4px calc(100% - 10px);background-position:center bottom}.sp.last{background-size:4px 10px;background-position:center top}
.sp.nd i{position:absolute;left:50%;top:calc(10px - var(--dot)/2);width:var(--dot);height:var(--dot);margin-left:calc(var(--dot)/-2);border-radius:50%;background:var(--card);border:3px solid var(--ink)}
.sp.nd.minor i{top:6px;width:8px;height:8px;margin-left:-4px;border-width:2px}
.ct{grid-column:3;padding:0 4px 0 5px;min-width:0}.ct.nd{padding-bottom:3px}.ct.nd>b{font-size:var(--n);line-height:20px}.ct.nd.minor>b{font-size:var(--b);font-weight:700}
.el{color:var(--mute);font-size:var(--u);margin-left:5px;white-space:nowrap}
.ft{margin:1px 0 0;font-size:var(--b);line-height:1.35}.sub{color:var(--mute);font-size:var(--u)}
.ct.iv{padding-top:2px;padding-bottom:var(--gap);border-top:1px dashed var(--line)}
.ct.iv p{margin:0 0 2px;line-height:1.35}.dist{font-weight:700}.dist span{font-weight:400;color:var(--mute)}.tip{color:var(--mute);font-size:var(--u)}
.dense .ct br{display:none}.dense .sub{display:inline}
.bd{display:inline-block;border-radius:4px;padding:0 5px;font-size:var(--bdg);font-weight:800;margin-right:4px;white-space:nowrap;line-height:1.45}
.bd.l1{background:var(--l1);color:var(--l1i)}.bd.l2{background:var(--l2);color:#fff}.bd.l3{background:var(--l3);color:#fff}.bd.w{background:var(--w);color:#fff}.bd.s{background:var(--s);color:#fff}
.tl{position:relative;margin:10px 0 2px 2px;border:2.5px solid var(--dc);border-right:0;width:6px;justify-self:start}
.tl span{position:absolute;left:4px;top:50%;transform:translateY(-50%);font-weight:800;font-size:var(--t);color:var(--dc);white-space:nowrap;line-height:1.1}.tl small{display:block;font-size:8.5px}
h2{font-size:var(--b);margin:8px 0 3px}h2 small{font-weight:400;color:var(--mute);font-size:10px;margin-left:6px}
.box{margin:0;padding:5px 8px 5px 20px;background:var(--card);border:1px solid var(--line);border-radius:10px;font-size:10.5px;line-height:1.35}.box li{margin:0 0 2px}
.lg{display:grid;grid-template-columns:auto 1fr;gap:3px 8px;font-size:var(--u);padding:6px 8px;background:var(--card);border:1px solid var(--line);border-radius:10px;break-inside:avoid}
.foot{font-size:10px;color:var(--mute);margin:8px 2px 0}
@page{size:100mm 216mm;margin:4mm 3mm}
@media print{:root{--bg:#fff;--card:#fff;--ink:#111;--mute:#444;--line:#bbb;--acc:#1c5a43;--area:#1c5a4324;--d1:#1c5a43;--d2:#6a3fa0;--d3:#a35a00;--d4:#005f8a;--d5:#9c2f5f;--d6:#3d5a00;--l2:#e9772a;--l3:#c22f1e;--w:#1c6bb0;--s:#6a4a2b;--unk:#666;--warnbg:#fff3c9;--warnink:#4a3900}
.wrap{padding:0;max-width:none}.ra{border:0}h2{break-after:avoid}body{line-height:1.32}.ct.iv p,.ft{line-height:1.3}.ct.iv{padding-bottom:3px}.ct.nd{padding-bottom:1px}.ov,.ct.iv p,.ft,.dc{break-inside:avoid}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def render(plan, density="compact"):
    D = derive(plan)
    factor = float(plan.get("team", {}).get("factor", 1.0))
    S = D["stops"]
    row = {round(s["k"], 2): 2 * i + 2 for i, s in enumerate(S)}
    cols = "var(--kc) 18px 1fr var(--tc)" + (" var(--tc)" if D["backs"] else "")
    meta = "・".join(x for x in (plan.get("subtitle"), plan.get("dates"), plan.get("team", {}).get("desc"),
                                 f"係數 ×{factor:g}" if factor != 1 else None, f'{kf(D["kmin"])}–{kf(D["kmax"])}') if x)
    o = ['<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">',
         f'<title>{e(plan["title"])}｜登山計劃</title><style>{CSS}</style></head><body class="{density}"><div class="wrap">',
         f'<h1>{e(plan["title"])}<small>登山計劃</small></h1><p class="meta">{e(meta)}</p>']
    if plan.get("status") in BANNER:
        o.append(f'<p class="draft">{BANNER[plan["status"]]}</p>')
    o.append(overview(D))
    okm = sum(l["b"] - l["a"] for l in D["outs"]); bkm = sum(l["b"] - l["a"] for l in D["backs"])
    marks = "　".join(x for x in ("* 非上河" if any(l["src"] == "非上河" for l in D["legs"]) else "",
                                  "＋ 部分無時間" if any(l["src"] == "無資料" for l in D["legs"]) else "") if x)
    o.append(f'<p class="sumr">去程 {okm:.1f} km <span>{tsum(D["outs"])}</span>' + (f'　回程 {bkm:.1f} km <span>{tsum(D["backs"])}</span>' if D["backs"] else "")
             + (f'<em>{marks}・不含休息</em>' if marks else '<em>不含休息</em>') + "</p>")
    if D["days"]:
        o.append('<div class="dayb">')
        for d in D["days"]:
            t = d["time"] + (f'（×{factor:g} 約 {fmt_min(d["raw"] * factor)}）' if factor != 1 and d["raw"] else "")
            o.append(f'<div class="dc" style="--dc:var(--d{(d["n"] - 1) % 6 + 1})"><div class="r1"><b>{e(d["label"])}</b>{e(d["path"])}<span>{d["km"]:.1f} km・{t}</span></div>'
                     f'<div class="r2">出發 {e(d["start"])}｜最晚折返 <strong>{e(d["turn"])}</strong> <span class="r3">{e(d["rule"])}</span></div></div>')
        o.append("</div>")
    o.append(f'<div class="g ra" style="grid-template-columns:{cols}">'
             '<div class="hd" style="grid-row:1;grid-column:1">K</div><div class="hd" style="grid-row:1;grid-column:4">去程</div>'
             + ('<div class="hd" style="grid-row:1;grid-column:5">回程</div>' if D["backs"] else ""))
    for i, n in enumerate(S):
        r = row[round(n["k"], 2)]
        minor = "" if n["kind"] == "node" else " minor"
        pos = " first" if i == 0 else (" last" if i == len(S) - 1 else "")
        ele = f'<span class="el">{n["ele"]} m</span>' if n["ele"] is not None else ('<span class="el">海拔無資料</span>' if n["kind"] == "node" and D["profile"] else "")
        feats = ""
        for w in D["wt"]:
            if abs(w["k"] - n["k"]) < .05:
                nm = "" if w["name"] == n["name"] else e(w["name"]) + " "
                bits = "；".join(x for x in (None if w.get("filter", True) else "可直接取用", w.get("note")) if x)
                feats += f'<p class="ft"><span class="bd w">水・{e(w["reliability"])}</span>{nm}<span class="sub">{e(bits)}{asof_txt(w.get("asof"))}</span></p>'
        for x in D["sh"]:
            if abs(x["k"] - n["k"]) < .05:
                nm = "" if x["name"] == n["name"] else e(x["name"]) + " "
                feats += (f'<p class="ft"><span class="bd s">宿・{SHELTER_TYPES[x["type"]]}</span>{nm}'
                          f'<span class="sub">水 {e(x.get("water", "無資料"))}・遮蔽 {e(x.get("cover", "無資料"))}{"；" + e(x["note"]) if x.get("note") else ""}</span></p>')
        title = f'<b>{e(n["name"])}</b>{ele}' if not (n["kind"] == "feature" and feats) else ""
        o.append(f'<div class="kk{minor}" id="{kid(n["k"])}" style="grid-row:{r}">{kf(n["k"])}</div><div class="sp nd{minor}{pos}" style="grid-row:{r}"><i></i></div>'
                 f'<div class="ct nd{minor}" style="grid-row:{r}">{title}{feats}</div>')
        if i == len(S) - 1:
            break
        m = S[i + 1]; r += 1; span = m["k"] - n["k"]
        hs = [h for h in D["hz"] if h["a"] < m["k"] - 1e-6 and h["b"] > n["k"] + 1e-6]
        new = [h for h in D["hz"] if n["k"] - 1e-6 <= h["a"] < m["k"] - 1e-6]
        cuts = sorted({0.0, 1.0, *(min(1, max(0, (v - n["k"]) / span)) for h in hs for v in (h["a"], h["b"]))})
        grad = []
        for c0, c1 in zip(cuts, cuts[1:]):
            mid = n["k"] + (c0 + c1) / 2 * span
            lvl = max((h["level"] for h in hs if h["a"] <= mid <= h["b"]), default=0)
            col = f'var(--{LEVELS[lvl][1]})' if lvl else "transparent"
            grad.append(f"{col} {c0 * 100:.0f}%, {col} {c1 * 100:.0f}%")
        bg = (f'background:linear-gradient(var(--ink),var(--ink)) center/4px 100% no-repeat,'
              f'linear-gradient(to bottom,{",".join(grad)}) center/11px 100% no-repeat;') if hs else ""
        dv = f'・{"↑" if m["ele"] >= n["ele"] else "↓"}{abs(m["ele"] - n["ele"])} m' if n["ele"] is not None and m["ele"] is not None else ""
        cont = [h for h in hs if h not in new]
        tail = "" if new and not cont else ("　<span>無危險地形</span>" if not hs else "　<span>延續 " + "、".join(f'{LEVELS[h["level"]][0]}・{e(h["type"])}' for h in cont) + "</span>")
        body = f'<p class="dist">{span:.1f} km{dv}{tail}</p>'
        for h in new:
            back = f' 回程：{e(h["tip_back"])}' if h.get("tip_back") else ""
            body += (f'<p><span class="bd {LEVELS[h["level"]][1]}">{LEVELS[h["level"]][0]}</span><b>{e(h["type"])}</b> {h["a"]:g}–{kf(h["b"])}'
                     f' <span class="tip">{e(h["tip"])}{back}{asof_txt(h.get("asof"))}</span></p>')
        o.append(f'<div class="sp iv" style="grid-row:{r};{bg}"></div><div class="ct iv" style="grid-row:{r}">{body}</div>')
    for col, legs in ((4, D["outs"]), (5, D["backs"])):
        for s in legs:
            r0, r1 = row[round(s["a"], 2)], row[round(s["b"], 2)] + 1
            dc = f'var(--d{(s["day"] - 1) % 6 + 1})' if s["day"] else "var(--acc)"
            lab = (f'<small>D{s["day"]}</small>' if s["day"] else "") + tfmt(s)
            o.append(f'<div class="tl" style="grid-column:{col};grid-row:{r0}/{r1};--dc:{dc}"><span>{lab}</span></div>')
    o.append("</div>")
    pend = "".join(f"<li>{e(p)}</li>" for p in plan.get("pending", [])) or "<li>無</li>"
    gen = f'<small>{e(plan["generated"])} 製表</small>' if plan.get("generated") else ""
    o.append(f'<h2>待確認事項{gen}</h2><ul class="box">{pend}</ul>')
    o.append('</div></body></html>')
    return "".join(o)


def _chrome_bin():
    import os, shutil
    cands = [os.environ.get("SHANXING_CHROME", ""), "chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
             r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
    for c in cands:
        if c and (shutil.which(c) or Path(c).is_file()):
            return shutil.which(c) or c
    return None


def to_pdf(html_path, pdf_path):
    """依序嘗試 playwright → 系統 Chrome／Chromium。成功回傳所用引擎名稱，全部失敗回傳 None。
    環境變數 SHANXING_PDF_ENGINE=playwright|chrome 可強制指定。"""
    import os, subprocess
    force = os.environ.get("SHANXING_PDF_ENGINE", "")
    uri = Path(html_path).resolve().as_uri()
    if force in ("", "playwright"):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page(); pg.goto(uri)
                pg.pdf(path=str(pdf_path), prefer_css_page_size=True, print_background=True)
                b.close()
            return "playwright"
        except Exception as ex:
            if force: print("playwright 失敗：", ex, file=sys.stderr)
    if force in ("", "chrome"):
        exe = _chrome_bin()
        if exe:
            for flag in ("--no-pdf-header-footer", "--print-to-pdf-no-header"):
                try:
                    subprocess.run([exe, "--headless", "--disable-gpu", "--no-sandbox", flag,
                                    f"--print-to-pdf={Path(pdf_path).resolve()}", uri],
                                   check=True, capture_output=True, timeout=120)
                    if Path(pdf_path).is_file() and Path(pdf_path).stat().st_size > 0:
                        return "chrome"
                except Exception:
                    continue
    return None


def shots(html_path):
    """用 playwright 截 390／360 寬與深色模式，並檢查橫向捲動與時間文字是否超出。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("截圖：略過（需要 playwright）", file=sys.stderr); return
    uri = Path(html_path).resolve().as_uri(); base = Path(html_path).with_suffix("")
    js_over = "document.documentElement.scrollWidth>document.documentElement.clientWidth"
    js_clip = "[...document.querySelectorAll('.tl span')].filter(s=>s.getBoundingClientRect().right>document.documentElement.clientWidth-1).length"
    with sync_playwright() as p:
        b = p.chromium.launch()
        for w, scheme, tag in ((390, "light", "390"), (360, "light", "360"), (390, "dark", "390-dark")):
            c = b.new_context(viewport={"width": w, "height": 844}, device_scale_factor=2, color_scheme=scheme)
            pg = c.new_page(); pg.goto(uri)
            out = f"{base}-{tag}.png"; pg.screenshot(path=out, full_page=True)
            over, clip = pg.evaluate(js_over), pg.evaluate(js_clip)
            screens = pg.evaluate("document.documentElement.scrollHeight") / 844
            print(f"截圖：{out}（約 {screens:.1f} 個螢幕；橫向捲動 {'有' if over else '無'}；時間文字超出 {clip} 處）")
            c.close()
        b.close()


def pdf_pages(pdf_path):
    return len(re.findall(rb"/Type\s*/Page[^s]", Path(pdf_path).read_bytes()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version", version=f"build_plan {VERSION}")
    ap.add_argument("plan"); ap.add_argument("--out")
    ap.add_argument("--shots", action="store_true", help="產出後截圖檢查（390、360 寬與深色模式），需要 playwright")
    ap.add_argument("--check", action="store_true", help="只檢查資料，不產出")
    ap.add_argument("--gpx"); ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--density", choices=["compact", "dense"], default="compact")
    ap.add_argument("--full-names", action="store_true", help="不套用 abbr 簡寫，顯示全名")
    a = ap.parse_args()
    plan = normalize(json.loads(Path(a.plan).read_text(encoding="utf-8")))
    errs = validate(plan)
    if errs:
        sys.exit("資料檢查未通過：\n- " + "\n- ".join(errs))
    if a.check:
        print("資料檢查通過"); return
    if not a.out:
        sys.exit("請用 --out 指定輸出路徑（不含副檔名）")
    if a.gpx:
        plan = apply_gpx(plan, read_gpx(a.gpx))
    if not a.full_names:
        plan = apply_abbr(plan)
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    h = out.with_suffix(".html"); h.write_text(render(plan, a.density), encoding="utf-8")
    print("HTML:", h, f"({h.stat().st_size / 1024:.0f} KB)")
    if a.shots:
        shots(h)
    if not a.no_pdf:
        p = out.with_suffix(".pdf"); eng = to_pdf(h, p)
        if eng:
            n = pdf_pages(p)
            print("PDF :", p, f"（{n} 頁，引擎 {eng}）" + ("　⚠ 超過兩頁，建議加簡寫或精簡措辭" if n > 2 else ""))
        else:
            print("PDF ：未產生。找不到 playwright 或 Chrome／Chromium；請用瀏覽器開啟 HTML 後「列印成 PDF」，"
                  "或安裝：pip install playwright && playwright install chromium", file=sys.stderr)


if __name__ == "__main__":
    main()
