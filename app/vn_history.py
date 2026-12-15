"""Lịch sử giao dịch theo ngày cho màn Cổ phiếu Việt Nam xem theo kỳ Tuần / Tháng / Năm.

Nguồn: API dữ liệu công khai của VNDirect (api-finfo.vndirect.com.vn), lấy một lần mỗi ngày
(từ giữa tháng 9 hai năm trước đến hôm qua):
- stock_prices (sàn HOSE): giá đóng cửa đã điều chỉnh (adClose, nghìn đồng), KL và giá trị khớp lệnh.
- foreigns (sàn HOSE): khối ngoại mua / bán (giá trị, KL) và tổng room theo ngày.
- vnmarket_prices: giá trị / KL khớp lệnh của VNINDEX, HNX, UPCOM theo ngày (thanh khoản 3 sàn).

Số liệu kỳ = các phiên đã đóng cửa từ đầu kỳ đến trước phiên đang hiển thị (lấy ở đây) + phiên
đang hiển thị (giá trực tiếp SSI, cộng ở homepage / API). Gốc tính % kỳ = giá đóng cửa điều chỉnh
của phiên cuối TRƯỚC ngày đầu kỳ, nên % năm không bị lệch khi mã chia tách / trả cổ tức bằng CP.
Đầu kỳ tính theo ngày của phiên đang hiển thị (sáng thứ Hai trước phiên vẫn là tuần của thứ Sáu).
"""
import math
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

_API = "https://api-finfo.vndirect.com.vn/v4"
_PAGE = 12000  # đủ cho một tháng sàn HOSE (~410 mã × 23 phiên)
_VN_TZ = timezone(timedelta(hours=7))
PERIODS = ("w", "m", "y")
LABEL = {"d": "phiên", "w": "tuần này", "m": "tháng này", "y": "năm nay"}

_lock = threading.Lock()
# stocks: mã -> [(ngày, adClose nghìn đồng, KL, giá trị)]; foreign: mã -> [(ngày, mua, bán, KL mua,
# KL bán, tổng room)]; index: sàn -> [(ngày, giá trị, KL)]. Danh sách xếp theo ngày tăng dần.
_data: dict = {"fetched_for": None, "stocks": {}, "foreign": {}, "index": {}}
_cache: Dict[Tuple[str, str], dict] = {}
_risk: Dict[str, dict] = {}  # risk_metrics(), tính lại sau mỗi lần lấy lịch sử


def _months(since: date, until: date) -> List[Tuple[str, str]]:
    """Các khoảng [đầu tháng, cuối tháng] từ since đến until."""
    out, d = [], since
    while d <= until:
        nxt = (d.replace(day=1) + timedelta(days=32)).replace(day=1)
        out.append((d.isoformat(), min(nxt - timedelta(days=1), until).isoformat()))
        d = nxt
    return out


def _fetch(client, path: str, q: str, field: str, since: date, until: date) -> List[dict]:
    """Lấy theo từng tháng, mỗi tháng một trang (~9.000 dòng): phân trang của API không ổn định
    (thứ tự trong cùng ngày đổi giữa các trang -> sót / trùng dòng)."""
    out = []
    for a, b in _months(since, until):
        r = client.get(f"{_API}/{path}", params={"q": f"{q}~{field}:gte:{a}~{field}:lte:{b}", "size": _PAGE},
                       headers={"Accept": "application/json"})
        r.raise_for_status()
        d = r.json()
        rows = d.get("data") or []
        if (d.get("totalElements") or 0) > len(rows):
            raise RuntimeError(f"VNDirect {path} {a}: {len(rows)}/{d.get('totalElements')} dòng")
        out += rows
    return out


def refresh(client) -> None:
    """Lấy lại toàn bộ lịch sử một lần mỗi ngày (gọi định kỳ; cùng ngày thì bỏ qua)."""
    today = datetime.now(_VN_TZ).date()
    with _lock:
        if _data["fetched_for"] == today.isoformat():
            return
    # Hơn 2 năm: kỳ Năm so được với năm trước, chỉ số khẩu vị rủi ro có nền trước mỗi kỳ.
    since, until = date(today.year - 2, 9, 15), today - timedelta(days=1)
    stocks: Dict[str, list] = {}
    for x in _fetch(client, "stock_prices", "floor:HOSE~type:STOCK", "date", since, until):
        if x.get("adClose"):
            stocks.setdefault(x["code"], []).append(
                (x["date"], float(x["adClose"]), float(x.get("nmVolume") or 0), float(x.get("nmValue") or 0)))
    foreign: Dict[str, list] = {}
    for x in _fetch(client, "foreigns", "floor:HOSE~type:STOCK", "tradingDate", since, until):
        foreign.setdefault(x["code"], []).append(
            (x["tradingDate"], float(x.get("buyVal") or 0), float(x.get("sellVal") or 0),
             float(x.get("buyVol") or 0), float(x.get("sellVol") or 0), x.get("totalRoom")))
    index: Dict[str, list] = {}
    for x in _fetch(client, "vnmarket_prices", "code:VNINDEX,HNX,UPCOM", "date", since, until):
        if x.get("date", "") < today.isoformat():
            index.setdefault(x["code"], []).append(
                (x["date"], float(x.get("nmValue") or 0), float(x.get("nmVolume") or 0),
                 float(x.get("close") or 0)))
    if len(stocks) < 100:
        raise RuntimeError(f"VNDirect: chỉ lấy được lịch sử {len(stocks)} mã HOSE")
    for d in (stocks, foreign, index):
        for v in d.values():
            v.sort(key=lambda t: t[0])
    with _lock:
        _data.update(fetched_for=today.isoformat(), stocks=stocks, foreign=foreign, index=index)
        _cache.clear()
        _risk.clear()


def risk_metrics(n: int = 250) -> Dict[str, dict]:
    """Chỉ số rủi ro từng mã HOSE trên tối đa n phiên gần nhất (≈ 1 năm, giá đã điều chỉnh):
    {mã: {vol: độ biến động năm %, mdd: sụt giảm tối đa % (đỉnh -> đáy), beta: so với VNINDEX,
          n: số phiên, last: ngày cuối}}. Mã có dưới 60 phiên bị bỏ qua (mới niêm yết)."""
    with _lock:
        if _risk:
            return _risk
        stocks, index = _data["stocks"], _data["index"]
    if not stocks:
        return {}
    idx = {r[0]: r[3] for r in index.get("VNINDEX", []) if len(r) > 3 and r[3]}
    idx_days = sorted(idx)
    idx_ret = {d: idx[d] / idx[p] - 1 for p, d in zip(idx_days, idx_days[1:])}
    out = {}
    for sym, rows in stocks.items():
        rows = rows[-(n + 1):]
        if len(rows) < 61:
            continue
        rets = [(b[0], b[1] / a[1] - 1) for a, b in zip(rows, rows[1:]) if a[1] > 0]
        logs = [math.log(1 + r) for _, r in rets if r > -1]
        m = sum(logs) / len(logs)
        vol = math.sqrt(sum((x - m) ** 2 for x in logs) / (len(logs) - 1)) * math.sqrt(250) * 100
        peak, mdd = rows[0][1], 0.0
        for r in rows:
            peak = max(peak, r[1])
            mdd = max(mdd, 1 - r[1] / peak)
        pairs = [(r, idx_ret[d]) for d, r in rets if d in idx_ret]
        beta = None
        if len(pairs) >= 60:
            ms, mi = (sum(p[0] for p in pairs) / len(pairs), sum(p[1] for p in pairs) / len(pairs))
            var = sum((p[1] - mi) ** 2 for p in pairs)
            beta = sum((p[0] - ms) * (p[1] - mi) for p in pairs) / var if var else None
        out[sym] = {"vol": vol, "mdd": mdd * 100, "beta": beta, "n": len(rets), "last": rows[-1][0]}
    with _lock:
        _risk.clear()
        _risk.update(out)
    return out


def ready() -> bool:
    with _lock:
        return bool(_data["stocks"])


def starts(session_day: str) -> Dict[str, str]:
    d = date.fromisoformat(session_day)
    return {"w": (d - timedelta(days=d.weekday())).isoformat(), "m": d.replace(day=1).isoformat(),
            "y": d.replace(month=1, day=1).isoformat()}


def period(p: str, session_day: Optional[str]) -> Optional[dict]:
    """Tổng hợp các phiên đã đóng cửa của kỳ p (w/m/y) trước phiên session_day:
    {start, base_day, n (số phiên), stocks: {mã: {b (gốc nghìn đồng), vol, val, fb, fs, closes}},
     room: {mã: tổng room}, index: {sàn: {val, vol}}, days: [(ngày, tổng giá trị 3 sàn)]}."""
    if p not in PERIODS or not session_day:
        return None
    key = (p, session_day)
    with _lock:
        if key in _cache:
            return _cache[key]
        stocks, foreign, index = _data["stocks"], _data["foreign"], _data["index"]
    if not stocks:
        return None
    start = starts(session_day)[p]
    out, base_day = {}, None
    for sym, rows in stocks.items():
        before = [r for r in rows if r[0] < start]
        inper = [r for r in rows if start <= r[0] < session_day]
        if not before:
            continue
        base_day = max(base_day or "", before[-1][0])
        out[sym] = {"b": before[-1][1], "vol": sum(r[2] for r in inper), "val": sum(r[3] for r in inper),
                    "fb": 0.0, "fs": 0.0, "closes": [before[-1][1]] + [r[1] for r in inper]}
    room = {}
    for sym, rows in foreign.items():
        if rows and rows[-1][5]:
            room[sym] = float(rows[-1][5])
        if sym in out:
            inper = [r for r in rows if start <= r[0] < session_day]
            out[sym]["fb"] = sum(r[1] for r in inper)
            out[sym]["fs"] = sum(r[2] for r in inper)
    idx, per_day = {}, {}
    for code, rows in index.items():
        inper = [r for r in rows if start <= r[0] < session_day]
        idx[code] = {"val": sum(r[1] for r in inper), "vol": sum(r[2] for r in inper)}
        for r in inper:
            per_day[r[0]] = per_day.get(r[0], 0.0) + r[1]
    res = {"start": start, "base_day": base_day, "n": len(per_day), "stocks": out, "room": room,
           "index": idx, "days": sorted(per_day.items())}
    with _lock:
        _cache[key] = res
    return res
