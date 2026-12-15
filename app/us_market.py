"""Nhóm ngành thị trường chứng khoán Mỹ (S&P 500 Sector SPDR) — nguồn Yahoo Finance (trễ ~15 phút),
lấy mỗi 10 phút. (Trước đây lấy từ StockCharts; trang này đã chặn truy cập tự động từ 11/2026.)

- 11 quỹ ngành (XLK, XLF…): giá, khối lượng, tổng tài sản quỹ và % thay đổi theo 8 kỳ (hôm nay,
  phiên gần nhất, 1 tuần, 1/3/6 tháng, 1 năm, từ đầu năm) tính từ chuỗi giá đóng cửa 1 năm.
- Cổ phiếu lớn nhất của từng ngành (danh sách cố định bên dưới) cho heatmap cổ phiếu, kích thước
  theo vốn hoá.
- Điểm kỹ thuật kiểu SCTR (0–99): công thức StockCharts Technical Rank (so với EMA200/EMA50,
  ROC 125/20 phiên, độ dốc PPO, RSI 14) rồi xếp phần trăm — quỹ so với quỹ, cổ phiếu so với cổ phiếu.
- Đánh giá nhóm: xếp hạng theo kỳ, so với trung bình 11 ngành, trạng thái luân chuyển kiểu RRG
  (xu hướng 3 tháng × động lượng 1 tuần, cùng so với trung bình), khẩu vị rủi ro (nhóm tấn công
  so với phòng thủ), độ rộng (số ngành tăng/giảm).
Bản gần nhất lưu ở kv `us_sectors` để hiển thị ngay sau khi khởi động lại.
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import storage
from .collectors.http import get_client, now_iso

_SPARK = "https://query1.finance.yahoo.com/v7/finance/spark?symbols={syms}&range=1y&interval=1d"
_QUOTE = ("https://query1.finance.yahoo.com/v7/finance/quote?symbols={syms}&crumb={crumb}"
          "&fields=shortName,longName,quoteType,regularMarketPrice,regularMarketChangePercent,"
          "regularMarketVolume,regularMarketTime,marketCap,totalAssets")
_SPARK_MAX = 20   # Yahoo giới hạn 20 mã mỗi lần gọi spark
_QUOTE_MAX = 50

PERIODS = ["i", "d", "w", "m", "q", "h", "y", "ytd"]
PERIOD_LABELS = {"i": "Hôm nay", "d": "Phiên gần nhất", "w": "1 tuần", "m": "1 tháng",
                 "q": "3 tháng", "h": "6 tháng", "ytd": "Từ đầu năm", "y": "1 năm"}
# Số phiên lùi lại cho từng kỳ (y: điểm đầu chuỗi 1 năm; ytd: phiên cuối năm trước).
_BACK = {"d": 1, "w": 5, "m": 21, "q": 63, "h": 126}

SECTOR_VI = {
    "XLK": "Công nghệ", "XLF": "Tài chính", "XLV": "Y tế", "XLY": "Tiêu dùng không thiết yếu",
    "XLP": "Tiêu dùng thiết yếu", "XLE": "Năng lượng", "XLI": "Công nghiệp", "XLB": "Nguyên vật liệu",
    "XLU": "Tiện ích", "XLRE": "Bất động sản", "XLC": "Dịch vụ truyền thông",
}
# Cổ phiếu S&P 500 vốn hoá lớn nhất mỗi ngành (GICS). Mã không còn giao dịch sẽ tự bị bỏ qua.
MEMBERS: Dict[str, List[str]] = {
    "XLK": ["NVDA", "AAPL", "MSFT", "AVGO", "ORCL", "PLTR", "AMD", "CSCO", "IBM", "CRM", "MU", "AMAT",
            "LRCX", "INTU", "NOW", "QCOM", "TXN", "KLAC", "APH", "ANET", "ADI", "ADBE", "INTC", "PANW", "CRWD"],
    "XLF": ["BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "AXP", "C", "SCHW", "BLK", "SPGI", "PGR",
            "COF", "CB", "ICE", "CME", "BX", "KKR", "PNC", "USB", "AON"],
    "XLV": ["LLY", "JNJ", "ABBV", "UNH", "MRK", "ABT", "TMO", "ISRG", "AMGN", "BSX", "DHR", "PFE", "GILD",
            "SYK", "VRTX", "MDT", "BMY", "CVS", "ELV", "CI", "MCK", "HCA", "REGN", "ZTS"],
    "XLY": ["AMZN", "TSLA", "HD", "MCD", "BKNG", "TJX", "LOW", "SBUX", "NKE", "ORLY", "CMG", "ABNB", "MAR",
            "GM", "HLT", "AZO", "RCL", "ROST", "F", "DHI", "LULU", "YUM"],
    "XLP": ["WMT", "COST", "PG", "KO", "PM", "PEP", "MDLZ", "MO", "CL", "TGT", "KMB", "KDP", "KHC", "GIS",
            "SYY", "STZ", "MNST", "KR", "HSY", "ADM", "CHD", "EL"],
    "XLE": ["XOM", "CVX", "COP", "EOG", "WMB", "KMI", "PSX", "MPC", "OKE", "SLB", "VLO", "OXY", "BKR",
            "FANG", "HAL", "TRGP", "EQT", "DVN", "EXE"],
    "XLI": ["GE", "CAT", "RTX", "UBER", "BA", "HON", "UNP", "ETN", "DE", "LMT", "ADP", "GEV", "PH", "TT",
            "WM", "UPS", "CTAS", "GD", "NOC", "MMM", "CSX", "FDX", "EMR", "ITW"],
    "XLB": ["LIN", "SHW", "ECL", "APD", "NEM", "FCX", "CTVA", "MLM", "VMC", "NUE", "DD", "PPG", "DOW", "IP",
            "SW", "STLD", "PKG", "LYB", "IFF", "BALL"],
    "XLU": ["NEE", "SO", "DUK", "CEG", "VST", "AEP", "SRE", "D", "EXC", "XEL", "PCG", "PEG", "ED", "ETR",
            "WEC", "NRG", "DTE", "AEE", "PPL", "EIX"],
    "XLRE": ["PLD", "WELL", "AMT", "EQIX", "SPG", "O", "PSA", "DLR", "CCI", "CBRE", "VICI", "EXR", "IRM", "VTR", "SBAC", "WY", "ARE", "INVH"],
    "XLC": ["META", "GOOGL", "NFLX", "TMUS", "DIS", "T", "VZ", "CMCSA", "TTWO", "CHTR", "OMC",
            "LYV", "TKO", "FOXA", "NWSA", "MTCH"],
}
# Nhóm tấn công (chu kỳ, tăng trưởng) và phòng thủ — so sánh để đo khẩu vị rủi ro.
OFFENSIVE = ("XLK", "XLY", "XLC")
DEFENSIVE = ("XLP", "XLU", "XLV")

_lock = threading.Lock()
_data: dict = {}


def _f(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _chunks(seq: list, n: int):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


# ---------- lấy dữ liệu ----------
def _spark(client, syms: List[str]) -> Dict[str, dict]:
    """Chuỗi đóng cửa ngày 1 năm + thông tin phiên hiện tại cho tối đa 20 mã."""
    r = client.get(_SPARK.format(syms=",".join(syms)))
    r.raise_for_status()
    out = {}
    for res in (r.json().get("spark") or {}).get("result") or []:
        try:
            resp = res["response"][0]
            closes = resp["indicators"]["quote"][0]["close"]
            ts = resp["timestamp"]
        except (KeyError, IndexError, TypeError):
            continue
        bars = [(t, _f(c)) for t, c in zip(ts, closes) if _f(c) is not None]
        if len(bars) >= 2:
            out[res["symbol"]] = {"bars": bars, "meta": resp.get("meta") or {}}
    return out


def _crumb(client) -> Optional[str]:
    """Yahoo cần cookie + crumb cho endpoint quote (vốn hoá). Lỗi thì trả None — vẫn chạy được."""
    try:
        client.get("https://fc.yahoo.com")
    except Exception:  # noqa: BLE001 — trang này thường trả 404 nhưng vẫn đặt cookie
        pass
    try:
        r = client.get("https://query1.finance.yahoo.com/v1/test/getcrumb")
        c = r.text.strip()
        return c if r.status_code == 200 and c and "<" not in c and len(c) < 40 else None
    except Exception:  # noqa: BLE001
        return None


def _quotes(client, syms: List[str], crumb: str) -> Dict[str, dict]:
    r = client.get(_QUOTE.format(syms=",".join(syms), crumb=crumb))
    r.raise_for_status()
    return {q["symbol"]: q for q in (r.json().get("quoteResponse") or {}).get("result") or []}


# ---------- tính toán ----------
def _ema(vals: List[float], n: int) -> List[float]:
    k, out = 2 / (n + 1), []
    for v in vals:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def _rsi(vals: List[float], n: int = 14) -> Optional[float]:
    if len(vals) <= n:
        return None
    gains = [max(0.0, vals[i] - vals[i - 1]) for i in range(1, len(vals))]
    losses = [max(0.0, vals[i - 1] - vals[i]) for i in range(1, len(vals))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def _sctr_raw(closes: List[float]) -> Optional[float]:
    """Điểm thô theo công thức SCTR: dài hạn 60%, trung hạn 30%, ngắn hạn 10%. Cần ≥ 200 phiên."""
    if len(closes) < 200:
        return None
    c = closes[-1]
    ema200, ema50 = _ema(closes, 200)[-1], _ema(closes, 50)[-1]
    roc125 = (c / closes[-126] - 1) * 100
    roc20 = (c / closes[-21] - 1) * 100
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    ppo = [(a - b) / b * 100 for a, b in zip(e12, e26)]
    hist = [p - s for p, s in zip(ppo, _ema(ppo, 9))]
    slope = (hist[-1] - hist[-4]) / 3
    slope_pts = 0.0 if slope < -1 else 100.0 if slope > 1 else (slope + 1) * 50
    rsi = _rsi(closes[-100:]) or 50.0
    return (0.30 * (c / ema200 - 1) * 100 + 0.30 * roc125
            + 0.15 * (c / ema50 - 1) * 100 + 0.15 * roc20
            + 0.05 * slope_pts + 0.05 * rsi)


def _rank_sctr(items: List[dict]) -> None:
    """Đổi điểm thô thành xếp hạng phần trăm 0–99.9 trong cùng nhóm."""
    scored = sorted((x for x in items if x.get("_raw") is not None), key=lambda x: x["_raw"])
    n = len(scored)
    for i, x in enumerate(scored):
        x["sctr"] = round(i / (n - 1) * 99.9, 1) if n > 1 else 50.0
    for x in items:
        x.pop("_raw", None)
        x.setdefault("sctr", None)


def _perf(bars: list, meta: dict) -> Dict[str, Optional[float]]:
    closes = [c for _, c in bars]
    last = closes[-1]

    def chg(base):
        return (last / base - 1) * 100 if base else None

    out = {p: (chg(closes[-1 - k]) if len(closes) > k else None) for p, k in _BACK.items()}
    out["y"] = chg(closes[0])
    year = datetime.fromtimestamp(bars[-1][0], timezone.utc).year
    prev = [c for t, c in bars if datetime.fromtimestamp(t, timezone.utc).year < year]
    out["ytd"] = chg(prev[-1]) if prev else None
    out["i"] = _f(meta.get("regularMarketChangePercent"))
    if out["i"] is None:
        out["i"] = out["d"]
    return out


def _item(sym: str, sp: dict, q: dict, old: dict) -> dict:
    meta, closes = sp["meta"], [c for _, c in sp["bars"]]
    is_fund = q.get("quoteType") == "ETF" or meta.get("instrumentType") == "ETF"
    mcap = _f(q.get("totalAssets") if is_fund else q.get("marketCap"))
    if mcap is None:
        mcap = old.get("mcap")   # giữ vốn hoá lần trước nếu lần này không lấy được
    return {
        "sym": sym,
        "name": q.get("shortName") or q.get("longName") or meta.get("shortName") or old.get("name") or sym,
        "price": _f(q.get("regularMarketPrice")) or _f(meta.get("regularMarketPrice")) or closes[-1],
        "vol": _f(q.get("regularMarketVolume")) or _f(meta.get("regularMarketVolume")),
        "mcap": mcap,
        "perf": _perf(sp["bars"], {**meta, **{k: v for k, v in q.items() if k == "regularMarketChangePercent"}}),
        "_raw": _sctr_raw(closes),
        "_t": _f(q.get("regularMarketTime")) or _f(meta.get("regularMarketTime")),
    }


def _dollar_vol(x: dict) -> Optional[float]:
    """Giá trị giao dịch phiên gần nhất (USD) = giá × khối lượng."""
    return x["price"] * x["vol"] if x.get("price") and x.get("vol") else None


def _quadrant(trend: float, momentum: float) -> str:
    if trend >= 0:
        return "leading" if momentum >= 0 else "weakening"
    return "improving" if momentum >= 0 else "lagging"


def _evaluate(sectors: List[dict]) -> dict:
    """Thêm đánh giá vào từng ngành và tóm tắt toàn thị trường cho mọi kỳ."""
    avg = {}
    for p in PERIODS:
        vals = [s["perf"][p] for s in sectors if s["perf"][p] is not None]
        avg[p] = sum(vals) / len(vals) if vals else None
    for p in PERIODS:
        ranked = sorted((s for s in sectors if s["perf"][p] is not None), key=lambda s: -s["perf"][p])
        for i, s in enumerate(ranked, 1):
            s.setdefault("rank", {})[p] = i
    for s in sectors:
        s["vi"] = SECTOR_VI.get(s["sym"], s["name"])
        s["rel"] = {p: (s["perf"][p] - avg[p]) if s["perf"][p] is not None and avg[p] is not None else None
                    for p in PERIODS}
        t, m = s["rel"]["q"], s["rel"]["w"]
        s["quad"] = _quadrant(t, m) if t is not None and m is not None else None

    def group_avg(syms, p):
        vals = [s["perf"][p] for s in sectors if s["sym"] in syms and s["perf"][p] is not None]
        return sum(vals) / len(vals) if vals else None

    summary = {}
    for p in PERIODS:
        off, dfn = group_avg(OFFENSIVE, p), group_avg(DEFENSIVE, p)
        summary[p] = {
            "avg": avg[p],
            "up": sum(1 for s in sectors if (s["perf"][p] or 0) > 0),
            "down": sum(1 for s in sectors if (s["perf"][p] or 0) < 0),
            "off": off, "def": dfn, "risk": (off - dfn) if off is not None and dfn is not None else None,
        }
    return summary


def _iso(ts: Optional[float]) -> Optional[str]:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds") if ts else None


def refresh() -> None:
    """Lấy 11 quỹ ngành + cổ phiếu thành viên. Mã nào lỗi thì giữ số liệu cũ của mã đó."""
    etfs = list(SECTOR_VI)
    stocks = list(dict.fromkeys(s for syms in MEMBERS.values() for s in syms))
    with _lock:
        old = {x["sym"]: x for x in _data.get("sectors", [])}
        old_members = dict(_data.get("members", {}))
    old_stock = {m["sym"]: m for ms in old_members.values() for m in ms}

    with get_client(keepalive_s=30) as client:
        with ThreadPoolExecutor(max_workers=4) as pool:
            spark_jobs = [pool.submit(_spark, client, part) for part in _chunks(etfs + stocks, _SPARK_MAX)]
            crumb = _crumb(client)
            quote_jobs = ([pool.submit(_quotes, client, part, crumb) for part in _chunks(etfs + stocks, _QUOTE_MAX)]
                          if crumb else [])
            spark: Dict[str, dict] = {}
            for j in spark_jobs:
                try:
                    spark.update(j.result())
                except Exception:  # noqa: BLE001
                    pass
            quotes: Dict[str, dict] = {}
            for j in quote_jobs:
                try:
                    quotes.update(j.result())
                except Exception:  # noqa: BLE001
                    pass

    sectors = [_item(s, spark[s], quotes.get(s, {}), old.get(s, {})) for s in etfs if s in spark]
    if len(sectors) < 6:
        raise RuntimeError(f"Yahoo: chỉ lấy được {len(sectors)}/11 quỹ ngành")
    _rank_sctr(sectors)
    all_stocks = {s: _item(s, spark[s], quotes.get(s, {}), old_stock.get(s, {})) for s in stocks if s in spark}
    _rank_sctr(list(all_stocks.values()))

    members = {}
    for etf, syms in MEMBERS.items():
        ms = [{**{k: all_stocks[s][k] for k in ("sym", "name", "price", "sctr", "mcap", "perf")},
               "dv": _dollar_vol(all_stocks[s])} for s in syms if s in all_stocks]
        members[etf] = ms or old_members.get(etf, [])
    last_t = max((x.pop("_t", None) or 0 for x in sectors), default=0) or None
    for x in all_stocks.values():
        x.pop("_t", None)

    gmtoff = _f(spark[sectors[0]["sym"]]["meta"].get("gmtoffset")) or -18000
    asof = (datetime.fromtimestamp(last_t + gmtoff, timezone.utc).strftime("%d/%m/%Y %H:%M") + " giờ New York"
            if last_t else None)
    summary = _evaluate(sectors)
    # Thanh khoản trung bình toàn bộ cổ phiếu đang theo dõi (giá × KL phiên gần nhất, USD):
    # heatmap cổ phiếu chỉ hiện mã có thanh khoản từ mức này trở lên.
    dvs = [v for v in map(_dollar_vol, all_stocks.values()) if v]
    data = {"sectors": sectors, "members": members, "summary": summary,
            "avg_dv": sum(dvs) / len(dvs) if dvs else None,
            "asof": asof, "lastdate": _iso(last_t), "fetched": now_iso(),
            "source": "Yahoo Finance", "mcap_ok": bool(quotes)}
    with _lock:
        _data.clear()
        _data.update(data)
    storage.kv_set("us_sectors", json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def snapshot() -> dict:
    with _lock:
        if not _data:
            raw = storage.kv_get("us_sectors")
            if raw:
                try:
                    _data.update(json.loads(raw))
                except ValueError:
                    pass
        return dict(_data)
