"""Diễn biến điểm rủi ro của vị thế từ lúc vào lệnh tới hiện tại (biểu đồ ở màn Danh mục).

Hai loại điểm, luôn tách rõ khi hiển thị:
  - Đã ghi: điểm thật do FinWatch chấm mỗi 10 phút (bảng pf_risk), xoá khi vị thế đóng hết.
  - Ước tính: đoạn trước khi có ghi chép (hoặc lúc máy chủ tắt) dựng lại từ nến giá: khối lượng, giá vốn, ký quỹ
    đúng theo giao dịch tại từng thời điểm; nhịp giá theo nến; các yếu tố không có dữ liệu quá khứ (tin tức,
    chính sách, xu hướng chung…) và cắt lỗ / chốt lời lấy theo lần ghi gần nhất.
Tài sản tự nhập không có dữ liệu thị trường nên không có biểu đồ.
"""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import levels, portfolio, position_risk, risk, storage

VN_TZ = timezone(timedelta(hours=7))
_GAP_S = 45 * 60      # khoảng trống dài hơn mức này giữa hai lần ghi thì dùng điểm ước tính
_MAX_POINTS = 240


# ---------------------------------------------------------------------------
# Ghi điểm thật
# ---------------------------------------------------------------------------
def record(fid: Optional[int] = None, hk: Optional[str] = None) -> int:
    """Chấm và lưu điểm của các vị thế đang mở (một vị thế, một quỹ hoặc tất cả)."""
    ctx, n = risk.context(), 0
    ts = int(ctx["now"].timestamp())
    for f in ([portfolio.fund(fid)] if fid else portfolio.funds()):
        s = portfolio.state(f["id"], ctx["q"]) if f else None
        for r in (s or {}).get("holdings", []):
            if (hk and r["hk"] != hk) or r["key"].startswith("X:") or not r["price"]:
                continue
            ev = position_risk.assess(portfolio.risk_params(s, r, ctx["q"]), ctx)
            if ev["score"] is None:
                continue
            storage.db_exec(
                "INSERT OR REPLACE INTO pf_risk (fund_id, hk, ts, score, price, mkt_sum, mkt_w, stop, target) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (f["id"], r["hk"], ts, ev["score"], ev["price"], *ev["mkt_other"], r["stop"], r["target"]))
            n += 1
    return n


# ---------------------------------------------------------------------------
# Dựng lại quá khứ
# ---------------------------------------------------------------------------
def _tx_ts(t: dict) -> int:
    """Thời điểm giao dịch: giờ ghi nếu ghi đúng ngày, ngược lại 09:00 của ngày giao dịch."""
    made = datetime.fromisoformat(t["created_at"])
    if made.astimezone(VN_TZ).date().isoformat() == t["day"]:
        return int(made.timestamp())
    return int(datetime.fromisoformat(t["day"]).replace(hour=9, tzinfo=VN_TZ).timestamp())


def _stages(txs: List[dict], hk: str) -> List[dict]:
    """Trạng thái vị thế sau từng giao dịch, kể từ lần mở hiện tại: [{ts, hold, label}]."""
    out: List[dict] = []
    for i, t in enumerate(txs):
        if not t["key"] or t["type"] not in ("buy", "sell", "bonus") \
                or portfolio._hkey(t["key"], t.get("mode"), t.get("side")) != hk:
            continue
        h = portfolio._replay(txs[:i + 1])["hold"].get(hk)
        if not h or h["qty"] <= 1e-12:
            out = []   # đã đóng hết: vị thế hiện tại tính từ lần mở sau đó
            continue
        label = "Vào lệnh" if not out else {"buy": "Mua / mở thêm", "sell": "Đóng một phần"}.get(t["type"], "Cổ phiếu thưởng")
        ts = _tx_ts(t)
        out.append({"ts": max(ts, out[-1]["ts"]) if out else ts, "hold": h, "label": label, "price": t["price"]})
    return out


def _day_change(bars: List[dict], i: int, times: List[int], crypto: bool) -> float:
    """% thay đổi như giá trực tiếp hiển thị: crypto so với 24h trước, còn lại so với phiên trước."""
    if crypto:
        j = bisect_right(times, bars[i]["t"] - 86400) - 1
    else:
        day = datetime.fromtimestamp(bars[i]["t"], VN_TZ).date()
        j = i - 1
        while j >= 0 and datetime.fromtimestamp(bars[j]["t"], VN_TZ).date() == day:
            j -= 1
    return (bars[i]["c"] / bars[j]["c"] - 1) * 100 if j >= 0 and bars[j]["c"] else 0.0


def series(fid: int, hk: str) -> dict:
    """Chuỗi điểm rủi ro của một vị thế đang mở: points [{t, s, p, est}], events [{t, label}], tóm tắt."""
    ctx = risk.context()
    q, s = ctx["q"], portfolio.state(fid, ctx["q"])
    r = next((h for h in (s or {}).get("holdings", []) if h["hk"] == hk), None)
    if not r:
        return {"ok": False, "error": "Vị thế này không còn mở."}
    if r["key"].startswith("X:") or not (q.get(r["key"]) or {}).get("price"):
        return {"ok": True, "points": [], "events": [], "note": "Tài sản không có dữ liệu thị trường nên không có biểu đồ rủi ro."}
    base = portfolio.risk_params(s, r, q)
    now_ev = position_risk.assess(base, ctx)
    now = int(ctx["now"].timestamp())
    stages = _stages(portfolio.transactions(fid), hk)
    if not stages:
        return {"ok": False, "error": "Không tìm thấy giao dịch mở vị thế."}
    start, stage_ts = min(stages[0]["ts"], now), [x["ts"] for x in stages]
    recs = [x for x in storage.db_query("SELECT * FROM pf_risk WHERE fund_id=? AND hk=? ORDER BY ts", (fid, hk))
            if start <= x["ts"] <= now]
    rec_ts = [x["ts"] for x in recs]
    settings, a = risk.get_settings(), risk.asset_info(r["key"], q)
    pnl_now, um, side = r["value"] - r["cost"], base["unit_money"], base["side"]

    def estimate(t: int, price: float, chg: float) -> Optional[dict]:
        h = stages[max(0, bisect_right(stage_ts, t) - 1)]["hold"]
        gross = price * h["qty"] * um
        value = max(0.0, h["margin"] + side * (gross - h["notional"])) if base["fut"] else gross
        near = min(recs, key=lambda x: abs(x["ts"] - t)) if recs else None
        fixed = {"chg": chg, "settings": settings,
                 "other": (near["mkt_sum"], near["mkt_w"]) if near else now_ev["mkt_other"]}
        p = {**base, "qty": h["qty"], "entry": h["pxq"] / h["qty"] or base["entry"], "price": price, "value": value,
             "cost": h["cost"], "nav": s["nav"] - pnl_now + value - h["cost"],
             "lev": max(1.0, h["notional"] / h["margin"]) if base["fut"] and h["margin"] > 0 else 1.0,
             "stop": near["stop"] if near else r["stop"], "target": near["target"] if near else r["target"]}
        ev = position_risk.assess(p, {"q": {**q, r["key"]: {**q[r["key"]], "live": True, "floor": None}}}, fixed)
        return {"t": t, "s": ev["score"], "p": price, "est": True}

    # Điểm ước tính ở những chỗ chưa có ghi chép.
    pts: List[dict] = [{"t": x["ts"], "s": x["score"], "p": x["price"], "est": False} for x in recs]
    bars = levels.history(r["key"], start, now)
    times = [b["t"] for b in bars]
    step = max(1, (sum(start < t < now for t in times) - 1) // _MAX_POINTS + 1)
    for i, b in enumerate(bars):
        if not start < b["t"] < now or i % step:
            continue
        k = bisect_right(rec_ts, b["t"])
        covered = 0 < k < len(rec_ts) and rec_ts[k] - rec_ts[k - 1] <= _GAP_S or \
            (k == len(rec_ts) and k and now - rec_ts[-1] <= _GAP_S)
        if not covered:
            pts.append(estimate(b["t"], b["c"], _day_change(bars, i, times, a["cls"] == "crypto")))
    if not rec_ts or rec_ts[0] > start:
        k = next((i for i, b in enumerate(bars) if b["t"] >= start), None)
        first = estimate(start, stages[0]["price"] or base["entry"],
                         _day_change(bars, k, times, a["cls"] == "crypto") if k is not None else 0.0)
        pts.append(first)
    pts = sorted((p for p in pts if p["s"] is not None and p["t"] < now), key=lambda p: p["t"])
    if len(pts) > _MAX_POINTS:   # thưa bớt điểm cũ, giữ điểm đầu và cao / thấp nhất
        keep = {0, max(range(len(pts)), key=lambda i: pts[i]["s"]), min(range(len(pts)), key=lambda i: pts[i]["s"])}
        n = len(pts) // _MAX_POINTS + 1
        pts = [p for i, p in enumerate(pts) if i % n == 0 or i in keep]
    pts.append({"t": now, "s": now_ev["score"], "p": r["price"], "est": False})
    hi, lo = max(pts, key=lambda p: p["s"]), min(pts, key=lambda p: p["s"])
    return {"ok": True, "points": pts, "events": [{"t": x["ts"], "label": x["label"]} for x in stages],
            "first": pts[0]["s"], "last": pts[-1]["s"], "change": pts[-1]["s"] - pts[0]["s"], "hi": hi, "lo": lo,
            "recorded_from": rec_ts[0] if rec_ts else None, "has_est": any(p["est"] for p in pts),
            "no_bars": not any(start < t < now for t in times)}
