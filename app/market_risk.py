"""Chỉ số khẩu vị rủi ro của thị trường cổ phiếu Việt Nam (sàn HOSE) theo kỳ Ngày / Tuần / Tháng / Năm.

Thang 0–100 (50 = trung tính; cao = dòng tiền ưa rủi ro, thấp = né rủi ro), bình quân có trọng số của
6 thành phần, mỗi thành phần cũng quy về 0–100:

1. Độ rộng (20%)          — tỷ lệ mã tăng / (tăng + giảm) trong kỳ: 20% -> 0 điểm, 80% -> 100 điểm.
2. Beta cao vs beta thấp (20%) — lợi suất cộng dồn trong kỳ của nhóm 30% mã beta cao nhất trừ nhóm 30%
   beta thấp nhất (bình quân đều). Quy về điểm bằng z = chênh lệch / (độ lệch chuẩn chênh lệch ngày × √n)
   -> 100 × Φ(z): so với dao động bình thường của chính kỳ dài đó.
3. Đầu cơ vs bluechip (15%) — nhóm cổ phiếu giá < 10.000 đ (ngoài nhóm bluechip) trừ 30 mã thanh khoản
   lớn nhất, cách tính như (2).
4. Thanh khoản (15%)      — giá trị khớp lệnh TB/phiên của kỳ so với TB 60 phiên ngay trước kỳ:
   100 × Φ(ln(tỷ lệ) / 0,3). Phiên đang giao dịch được quy đổi theo thời gian đã khớp.
5. Khối ngoại (10%)       — (mua − bán) / (mua + bán) của kỳ so với mức bình quân 1 năm trước kỳ, chuẩn hoá
   theo dao động ngày như (2).
6. Biến động VNINDEX (20%) — biến động thực tế của kỳ (tối thiểu 5 phiên gần nhất) so với 1 năm trước đó:
   càng biến động mạnh càng né rủi ro, 100 × Φ(−ln(tỷ lệ) / 0,35).

Nhóm beta / bluechip / đầu cơ chọn trong các mã có giá trị khớp lệnh TB 60 phiên ≥ 1 tỷ đồng. Dữ liệu
lịch sử: vn_history (VNDirect, giá đã điều chỉnh); phiên đang hiển thị: giá trực tiếp SSI.
"""
import bisect
import math
import threading
from datetime import date, datetime, timedelta
from statistics import mean, pstdev
from typing import Dict, List, Optional

from . import vn_history

WEIGHTS = {"breadth": 20, "beta": 20, "spec": 15, "liq": 15, "foreign": 10, "vol": 20}
NAMES = {"breadth": "Độ rộng thị trường", "beta": "Beta cao so với beta thấp", "spec": "Đầu cơ so với bluechip",
         "liq": "Thanh khoản", "foreign": "Khối ngoại", "vol": "Biến động VNINDEX"}
TIPS = {"breadth": "Tỷ lệ mã HOSE tăng giá trong kỳ: 20% → 0 điểm, 50% → 50, 80% → 100",
        "beta": "Lợi suất nhóm 30% mã beta cao nhất trừ nhóm 30% beta thấp nhất — cổ phiếu nhạy thị trường "
                "thắng thế là dấu hiệu ưa rủi ro",
        "spec": "Lợi suất nhóm cổ phiếu giá dưới 10.000 đ trừ 30 mã bluechip thanh khoản lớn nhất",
        "liq": "Giá trị khớp lệnh trung bình mỗi phiên so với 60 phiên ngay trước kỳ",
        "foreign": "Tỷ lệ mua ròng của khối ngoại so với mức bình quân 1 năm",
        "vol": "Biến động thực tế của VNINDEX so với 1 năm trước — biến động càng cao càng né rủi ro"}
BANDS = [(25, "Né rủi ro mạnh", "#c0303a"), (45, "Thận trọng", "#d9822b"), (55, "Trung tính", "#9a9a3a"),
         (75, "Ưa rủi ro", "#5f9b3e"), (101, "Hưng phấn", "#1f7a5a")]
HIST_N = {"d": 20, "w": 12, "m": 12, "y": 2}

_lock = threading.Lock()
_base: dict = {}   # dữ liệu dựng sẵn theo lần lấy lịch sử (khoá fetched_for)
_hist_cache: Dict[tuple, dict] = {}


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _pct(z: float) -> float:
    return max(0.0, min(100.0, 100 * _phi(z)))


def _lc(s: str) -> str:
    return s[0].lower() + s[1:]


def band(score: float) -> dict:
    for hi, name, color in BANDS:
        if score < hi:
            return {"band": name, "color": color}
    return {"band": BANDS[-1][1], "color": BANDS[-1][2]}


def _build() -> Optional[dict]:
    """Chuỗi theo ngày từ lịch sử: lợi suất các nhóm, giá trị khớp, khối ngoại, VNINDEX."""
    with vn_history._lock:
        fetched = vn_history._data["fetched_for"]
        stocks, foreign, index = vn_history._data["stocks"], vn_history._data["foreign"], vn_history._data["index"]
    if not stocks or not index.get("VNINDEX"):
        return None
    with _lock:
        if _base.get("fetched") == fetched:
            return _base
    idx = [(r[0], r[1], r[3]) for r in index["VNINDEX"] if len(r) > 3 and r[3]]
    days = [d for d, _, _ in idx]
    closes = {s: {r[0]: r[1] for r in rows} for s, rows in stocks.items()}
    # Nhóm: mã có thanh khoản TB 60 phiên ≥ 1 tỷ.
    liq = {s: mean(r[3] for r in rows[-60:]) for s, rows in stocks.items() if len(rows) >= 60}
    univ = [s for s, v in liq.items() if v >= 1e9]
    met = vn_history.risk_metrics()
    betas = sorted((met[s]["beta"], s) for s in univ if s in met and met[s]["beta"] is not None)
    k = max(1, int(len(betas) * 0.3))
    hi_beta, lo_beta = {s for _, s in betas[-k:]}, {s for _, s in betas[:k]}
    blue = set(sorted(univ, key=lambda s: -liq[s])[:30])
    spec = {s for s in univ if s not in blue and stocks[s][-1][1] < 10}

    def grp_ret(group) -> Dict[str, float]:
        acc: Dict[str, List[float]] = {}
        for s in group:
            rows = stocks[s]
            for a, b in zip(rows, rows[1:]):
                if a[1] > 0 and abs(b[1] / a[1] - 1) < 0.5:
                    acc.setdefault(b[0], []).append(b[1] / a[1] - 1)
        return {d: mean(v) for d, v in acc.items()}

    fb: Dict[str, float] = {}
    fs: Dict[str, float] = {}
    for rows in foreign.values():
        for r in rows:
            fb[r[0]] = fb.get(r[0], 0.0) + r[1]
            fs[r[0]] = fs.get(r[0], 0.0) + r[2]
    rh, rl, rs, rb = grp_ret(hi_beta), grp_ret(lo_beta), grp_ret(spec), grp_ret(blue)
    out = {"fetched": fetched, "days": days, "closes": closes,
           "val": {d: v for d, v, _ in idx}, "idx": {d: c for d, _, c in idx},
           "beta": {d: rh.get(d, 0) - rl.get(d, 0) for d in days[1:]},
           "spec": {d: rs.get(d, 0) - rb.get(d, 0) for d in days[1:]},
           "fb": fb, "fs": fs, "groups": {"hi": hi_beta, "lo": lo_beta, "spec": spec, "blue": blue},
           "n_univ": len(univ)}
    with _lock:
        _base.clear()
        _base.update(out)
        _hist_cache.clear()
    return out


def _windows(p: str, session_day: str) -> List[tuple]:
    """Các kỳ từ cũ đến mới, kỳ cuối là kỳ chứa session_day: [(nhãn, đầu kỳ, cuối kỳ)]."""
    d = date.fromisoformat(session_day)
    out = []
    for i in range(HIST_N[p] - 1, -1, -1):
        if p == "w":
            a = d - timedelta(days=d.weekday() + 7 * i)
            b, lb = a + timedelta(days=6), f"{a:%d/%m}"
        elif p == "m":
            y, m = divmod(d.year * 12 + d.month - 1 - i, 12)
            a = date(y, m + 1, 1)
            b, lb = (a + timedelta(days=32)).replace(day=1) - timedelta(days=1), f"T{m + 1}/{str(y)[2:]}"
        elif p == "y":
            a, b, lb = date(d.year - i, 1, 1), date(d.year - i, 12, 31), str(d.year - i)
        else:
            continue
        out.append((lb, a.isoformat(), b.isoformat()))
    return out


def _score(B: dict, start: str, end: str, live: Optional[dict]) -> Optional[dict]:
    """Điểm các thành phần cho các phiên start..end (live = phiên đang hiển thị, chưa có trong lịch sử)."""
    days = B["days"]
    i0, i1 = bisect.bisect_left(days, start), bisect.bisect_right(days, end)
    W = days[i0:i1]
    n = len(W) + (1 if live else 0)
    if n == 0 or i0 < 40:
        return None
    prev = days[max(0, i0 - 250):i0]      # nền 1 năm trước kỳ
    base_day = days[i0 - 1]
    comp, detail = {}, {}

    # 1. Độ rộng
    up = dn = 0
    for s, cl in B["closes"].items():
        b = cl.get(base_day)
        e = (live["px"].get(s) if live else None) or (cl.get(W[-1]) if W else None)
        if b and e:
            up += e > b * 1.0005
            dn += e < b * 0.9995
    if up + dn:
        share = up / (up + dn)
        comp["breadth"] = max(0.0, min(100.0, (share - 0.2) / 0.6 * 100))
        detail["breadth"] = f"{share * 100:.0f}% mã tăng ({up} tăng / {dn} giảm)"

    # 2–3. Chênh lệch lợi suất nhóm
    for key, lv_key, lbl in (("beta", "beta", "beta cao"), ("spec", "spec", "nhóm đầu cơ")):
        series = B[key]
        sd = pstdev([series[d] for d in prev if d in series]) or 1e-9
        tot = sum(series.get(d, 0) for d in W) + (live[lv_key] if live else 0)
        comp[key] = _pct(tot / (sd * math.sqrt(n)))
        detail[key] = f"{lbl} {'hơn' if tot >= 0 else 'kém'} {abs(tot) * 100:.1f} điểm %".replace(".", ",")

    # 4. Thanh khoản
    before = [B["val"][d] for d in days[max(0, i0 - 60):i0]]
    vals = [B["val"][d] for d in W] + ([live["val"]] if live and live["val"] else [])
    if before and vals:
        ratio = mean(vals) / mean(before)
        comp["liq"] = _pct(math.log(ratio) / 0.3)
        detail["liq"] = f"{(ratio - 1) * 100:+.0f}% so với TB 60 phiên trước"

    # 5. Khối ngoại
    def fr(d):
        t = B["fb"].get(d, 0) + B["fs"].get(d, 0)
        return (B["fb"].get(d, 0) - B["fs"].get(d, 0)) / t if t else None
    hist_r = [x for x in map(fr, prev) if x is not None]
    buy = sum(B["fb"].get(d, 0) for d in W) + (live["fb"] if live else 0)
    sell = sum(B["fs"].get(d, 0) for d in W) + (live["fs"] if live else 0)
    if hist_r and buy + sell:
        r = (buy - sell) / (buy + sell)
        comp["foreign"] = _pct((r - mean(hist_r)) / ((pstdev(hist_r) or 1e-9) / math.sqrt(n)))
        detail["foreign"] = (f"ròng {(buy - sell) / 1e9:+,.0f} tỷ".replace(",", ".")
                             + f" · {r * 100:+.1f}% giá trị GD (TB 1 năm {mean(hist_r) * 100:+.1f}%)".replace(".", ","))

    # 6. Biến động VNINDEX
    rets = [B["idx"][days[j]] / B["idx"][days[j - 1]] - 1 for j in range(max(1, i1 - max(5, len(W))), i1)]
    if live and live.get("ir") is not None:
        rets = (rets + [live["ir"]])[-max(5, n):]
    pr = [B["idx"][b] / B["idx"][a] - 1 for a, b in zip(prev, prev[1:])]
    if len(rets) >= 3 and len(pr) > 20:
        v, v0 = pstdev(rets), pstdev(pr)
        comp["vol"] = _pct(-math.log(max(v, 1e-6) / v0) / 0.35)
        detail["vol"] = f"{v * math.sqrt(250) * 100:.0f}%/năm (1 năm trước kỳ: {v0 * math.sqrt(250) * 100:.0f}%)"

    if len(comp) < 4:
        return None
    w = sum(WEIGHTS[k] for k in comp)
    total = sum(comp[k] * WEIGHTS[k] for k in comp) / w
    return {"score": total, "comp": comp, "detail": detail, "n": n}


def _gauge(score: float) -> dict:
    """Đồng hồ nửa vòng (viewBox 0 0 200 112): cung màu theo từng vùng + kim chỉ điểm."""
    cx, cy, r = 100.0, 100.0, 80.0

    def pt(v, rad=r):
        a = math.pi * (1 - v / 100)
        return cx + rad * math.cos(a), cy - rad * math.sin(a)
    arcs, lo = [], 0
    for hi, name, color in BANDS:
        hi = min(hi, 100)
        (x0, y0), (x1, y1) = pt(lo + 0.6), pt(hi - 0.6)
        arcs.append({"d": f"M{x0:.1f} {y0:.1f} A{r:.0f} {r:.0f} 0 0 1 {x1:.1f} {y1:.1f}", "color": color, "name": name})
        lo = hi
    nx, ny = pt(score, 66)
    return {"arcs": arcs, "nx": round(nx, 1), "ny": round(ny, 1)}


def view(p: str, session_day: Optional[str], q: dict, hose_syms: List[str], vn_open: bool) -> Optional[dict]:
    """Dữ liệu thẻ "Khẩu vị rủi ro thị trường" cho kỳ p (d/w/m/y) tính đến phiên session_day."""
    B = _build()
    if not B or not session_day:
        return None
    live = None
    if session_day not in B["idx"]:
        px, rb, rh, rl, rs = {}, [], [], [], []
        g = B["groups"]
        for s in hose_syms:
            x = q.get(f"VN:{s}") or {}
            if not x.get("price") or x.get("chg") is None:
                continue
            px[s] = x["price"] / 1000
            r = x["chg"] / 100
            for grp, acc in (("hi", rh), ("lo", rl), ("spec", rs), ("blue", rb)):
                if s in g[grp]:
                    acc.append(r)
        vni = q.get("VNINDEX") or {}
        val = vni.get("val") or 0
        if vn_open and val:  # quy đổi giá trị cả phiên theo thời gian khớp lệnh đã trôi qua
            now = datetime.now(vn_history._VN_TZ)
            mins = now.hour * 60 + now.minute
            done = max(0, min(mins, 690) - 540) + max(0, min(mins, 885) - 780)
            val = val * 255 / done if done >= 15 else 0
        live = {"px": px, "val": val,
                "beta": (mean(rh) - mean(rl)) if rh and rl else 0, "spec": (mean(rs) - mean(rb)) if rs and rb else 0,
                "fb": sum((q.get(f"VN:{s}") or {}).get("fbv") or 0 for s in hose_syms),
                "fs": sum((q.get(f"VN:{s}") or {}).get("fsv") or 0 for s in hose_syms),
                "ir": vni["chg"] / 100 if vni.get("chg") is not None else None}
        if not px:
            live = None

    if p == "d":
        days = B["days"]
        past = [d for d in days if d < session_day or (not live and d == session_day)]
        past = past[-(HIST_N["d"] - (1 if live else 0)):]
        wins = [(f"{d[8:10]}/{d[5:7]}", d, d) for d in past]
        if live:
            wins.append((f"{session_day[8:10]}/{session_day[5:7]}", session_day, session_day))
    else:
        wins = _windows(p, session_day)
    hist, cur = [], None
    for lb, a, b in wins:
        is_cur = a <= session_day <= b
        if is_cur:
            sc = cur = _score(B, a, min(b, session_day), live)
        else:
            key = (B["fetched"], a, b)
            with _lock:
                sc = _hist_cache.get(key)
            if sc is None:
                sc = _score(B, a, b, None)
                with _lock:
                    _hist_cache[key] = sc or {}
        if sc:
            hist.append({"label": lb, "score": sc["score"], "cur": is_cur, **band(sc["score"])})
    if not cur:
        return None
    prev = [h for h in hist if not h["cur"]]
    comps = [{"key": k, "name": NAMES[k], "tip": TIPS[k], "w": WEIGHTS[k], "score": cur["comp"][k],
              "detail": cur["detail"].get(k, ""), **band(cur["comp"][k])} for k in WEIGHTS if k in cur["comp"]]
    hi = max(comps, key=lambda c: c["score"])
    lo = min(comps, key=lambda c: c["score"])
    b = band(cur["score"])
    lbl = {"d": "phiên", "w": "tuần", "m": "tháng", "y": "năm"}[p]
    delta = cur["score"] - prev[-1]["score"] if prev else None
    if delta is None:
        dtxt = ""
    elif abs(delta) < 0.5:
        dtxt = f", gần như không đổi so với {lbl} trước"
    else:
        dtxt = f", {'tăng' if delta > 0 else 'giảm'} {abs(delta):.0f} điểm so với {lbl} trước"
    summary = (f"Khẩu vị rủi ro {lbl} {'này' if p != 'd' else 'hiện tại'} ở mức {b['band'].lower()} ({cur['score']:.0f}/100)" + dtxt
               + f". Ủng hộ ưa rủi ro nhất: {_lc(hi['name'])} ({hi['score']:.0f}); "
               f"kéo về phía né rủi ro nhất: {_lc(lo['name'])} ({lo['score']:.0f}).")
    return {"score": cur["score"], **b, "gauge": _gauge(cur["score"]), "lbl": lbl, "delta": delta, "comps": comps, "hist": hist, "n": cur["n"],
            "summary": summary, "prev_label": f"{lbl} trước", "bands": [{"hi": h, "name": nm, "color": c} for h, nm, c in BANDS],
            "n_univ": B["n_univ"], "groups_n": {k: len(v) for k, v in B["groups"].items()}}
