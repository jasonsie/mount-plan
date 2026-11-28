#!/usr/bin/env python3
"""山行 — 登山計劃產生工具

檢查一份計劃資料（JSON）是否符合規格，並整理成以里程 K 為主幹的資料。
計劃的本體是「路線」，分天是選填的疊加。

用法：
  python3 build_plan.py plan.json --check                         # 只檢查資料

資料格式見 references/02-spec.md。只需 Python 3.8 以上的標準函式庫。
"""
import argparse, json, sys
from pathlib import Path

VERSION = "2026-11-29"

LEVELS = {1: ("注意", "l1"), 2: ("小心", "l2"), 3: ("高風險", "l3")}
HAZARD_TYPES = ["斷崖", "崩壁", "碎石坡", "瘦稜", "拉繩或攀爬", "渡溪", "落石", "迷途路段"]
WATER_REL = ["穩定", "季節性", "不可靠", "待確認"]
SHELTER_TYPES = {"山屋": "山屋", "營地": "營地", "可緊急紮營處": "緊急紮營"}
TIME_SRC = ["上河", "非上河", "無資料"]

kf = lambda k: f"{k:g}K"
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="version", version=f"build_plan {VERSION}")
    ap.add_argument("plan")
    ap.add_argument("--check", action="store_true", help="只檢查資料，不產出")
    a = ap.parse_args()
    plan = normalize(json.loads(Path(a.plan).read_text(encoding="utf-8")))
    errs = validate(plan)
    if errs:
        sys.exit("資料檢查未通過：\n- " + "\n- ".join(errs))
    print("資料檢查通過")


if __name__ == "__main__":
    main()
