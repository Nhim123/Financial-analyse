"""View-model cho trang chủ theo thiết kế màn 2A "Trung tâm Tin tức & Cảnh báo" (4 tab:
Tổng quan · Cổ phiếu Việt Nam · Giá vàng, dầu, crypto · FX — docs/design/README.md).

Khác prototype (dữ liệu mô phỏng), toàn bộ số liệu ở đây là dữ liệu THẬT: giá trực tiếp
(live.py), dữ liệu chu kỳ chậm (marketdata.py), kết quả kiểm chứng đa nguồn và tin tức đã dịch.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import live, market_risk, storage, vn_history
from .market_tone import aggregate as tone_aggregate, item_effects, market_effects
from .config import (ANOMALY_THRESHOLD_PCT, COMMODITIES, CRYPTO, EXTRA_COMMODITIES, EXTRA_CRYPTO,
                     FX_PAIRS, MOVE_ALERT_PCT, STOCKS, VN_SECTORS)

ACCENT = "#d81e2c"  # đỏ SSI — chỉ dùng cho nhãn/branding, không dùng cho tăng/giảm giá
UP, DN = "#12a150", "#e5484d"

# Chip danh mục tin theo nhóm (dùng chung với Telegram): [nhãn, màu chữ, màu nền]
TAG_MAP = {
    "stock":     ("Toàn cầu",  "#0e7490", "#e2f4f7"),
    "commodity": ("Hàng hóa",  "#be123c", "#fdeaef"),
    "crypto":    ("Crypto",    "#b45309", "#fbf0df"),
    "vn":        ("Cổ phiếu",  ACCENT,    "#e6f2f0"),
}
TAG_MACRO = ("Vĩ mô", "#7c3aed", "#f1ebfd")

_SHORT_NAMES = {
    "SPX": "S&P 500", "DJI": "Dow Jones", "NDQ": "Nasdaq", "FTSE": "FTSE 100",
    "N225": "Nikkei 225", "DAX": "DAX", "XAU": "Vàng TG", "WTI": "Dầu WTI",
    "BRENT": "Dầu Brent", "BTC": "BTC/USD", "ETH": "ETH/USD", "BNB": "BNB/USD",
    "SOL": "SOL/USD", "XRP": "XRP/USD", "USDEUR": "USD/EUR", "USDGBP": "USD/GBP",
    "USDJPY": "USD/JPY", "USDCNY": "USD/CNY", "USDVND": "USD/VND", "SJC": "Vàng SJC",
    "VNINDEX": "VN-Index", "VN30": "VN30", "HNX": "HNX-Index", "HNX30": "HNX30", "UPCOM": "UPCOM",
}

# Vùng tin (thứ tự & tiêu đề) — Telegram dùng để chia nhóm tin nhắn "Tin tức mới".
ZONE_ORDER = ["stock", "commodity", "crypto", "vn"]
ZONE_META = {
    "stock":     ("📈", "Chứng khoán thế giới"),
    "commodity": ("🛢️", "Vàng & Dầu"),
    "crypto":    ("🪙", "Tiền mã hoá"),
    "vn":        ("🇻🇳", "Chứng khoán & Doanh nghiệp Việt Nam"),
}
# Đường dẫn (hash) trang tin riêng của từng lĩnh vực.
FIELD_SLUG = {"stock": "tin-the-gioi", "commodity": "tin-hang-hoa", "crypto": "tin-crypto", "vn": "tin-viet-nam"}
FIELD_SHORT = {"stock": "chứng khoán thế giới", "commodity": "vàng & dầu", "crypto": "tiền mã hoá",
               "vn": "chứng khoán Việt Nam"}

# Crypto được đưa vào bảng Tăng/Giảm mạnh nhất nhóm Thế giới (altcoin bị loại).
MOVER_CRYPTO = {"BTC", "ETH"}

CARD_KEYS = ["VNINDEX", "VN30", "HNX", "SPX", "BTC", "SJC"]
TICKER = [("VNINDEX", "VN-INDEX"), ("VN30", "VN30"), ("HNX", "HNX"), ("UPCOM", "UPCOM"),
          ("SPX", "S&P500"), ("NDQ", "NASDAQ"), ("DJI", "DJIA"), ("N225", "NIKKEI"),
          ("FTSE", "FTSE"), ("DAX", "DAX"), ("BTC", "BTC"), ("ETH", "ETH"), ("SJC", "VÀNG SJC"),
          ("XAU", "VÀNG TG"), ("WTI", "DẦU WTI"), ("BRENT", "BRENT"), ("USDVND", "USD/VND"),
          ("EURUSD", "EUR/USD")]
# Số chữ số thập phân khi hiển thị (mặc định 2). Cổ phiếu VN: giá /1000 (nghìn đồng), 2 số lẻ.
DEC = {"BTC": 0, "ETH": 1, "BNB": 1, "SOL": 2, "XRP": 4, "ADA": 4, "DOGE": 4, "AVAX": 2,
       "XAU": 1, "HG": 3, "NG": 3, "USDEUR": 4, "USDGBP": 4, **{p["key"]: p["dec"] for p in FX_PAIRS}}
COMMOD_TAB = [("SJC", "Vàng SJC", "triệu ₫/lượng"), ("XAU", "Vàng thế giới", "USD/oz"),
              ("WTI", "Dầu WTI", "USD/thùng"), ("BRENT", "Dầu Brent", "USD/thùng")] + \
             [(c["key"], c["name"], c["unit"]) for c in EXTRA_COMMODITIES]
_PIPELINE_KEYS = {i["key"] for i in STOCKS + COMMODITIES + CRYPTO} | {
    "USDEUR", "USDGBP", "USDJPY", "USDCNY", "USDVND"}
_ASSET_CLASS = {**{i["key"]: "stock" for i in STOCKS}, **{i["key"]: "commodity" for i in COMMODITIES},
                **{i["key"]: "crypto" for i in CRYPTO + EXTRA_CRYPTO},
                **{p["key"]: "fx" for p in FX_PAIRS}}
_FX_NEWS = re.compile(r"\b(greenback|forex|currenc(y|ies)|yen|yuan|sterling|fed|federal reserve|"
                      r"ecb|boj|central bank|interest rates?|rate (cut|hike)s?|treasur(y|ies)|yields?|"
                      r"tỷ giá|ngoại tệ|lãi suất|ngân hàng nhà nước|nhnn)\b", re.I)

_VN_TZ = timezone(timedelta(hours=7))
_WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def _vn_time(published: Optional[str], age: Optional[float]) -> str:
    """Giờ đăng theo giờ Việt Nam: 'HH:MM' nếu trong ngày, 'dd/mm' nếu cũ hơn."""
    if not published:
        return "--:--"
    try:
        dt = datetime.fromisoformat(published).astimezone(_VN_TZ)
    except ValueError:
        return "--:--"
    return dt.strftime("%H:%M") if age is not None and age < 20 else dt.strftime("%d/%m")


def _fmt(v: Optional[float]) -> str:
    """Định dạng tự động (dùng cho Telegram)."""
    if v is None:
        return "—"
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 10:
        return f"{v:,.2f}"
    return f"{v:,.4f}"


def _num(v: Optional[float], dec: int) -> str:
    return "—" if v is None else f"{v:,.{dec}f}"


def _bil(v: Optional[float], signed: bool = False) -> str:
    """VND -> 'x.xxx tỷ'."""
    if v is None:
        return "—"
    return f"{v / 1e9:{'+' if signed else ''},.0f} tỷ"


def _bil1(v: Optional[float], signed: bool = False) -> str:
    """VND -> 'x,x tỷ' (một số lẻ, cho giá trị từng mã)."""
    if v is None:
        return "—"
    return f"{v / 1e9:{'+' if signed else ''},.1f}"


def _bilc(v: Optional[float]) -> str:
    """VND -> tỷ gọn cho ô bảng giá: dưới 100 tỷ một số lẻ, từ 100 tỷ bỏ số lẻ."""
    if v is None:
        return "—"
    return f"{v / 1e9:,.1f}" if abs(v) < 100e9 else f"{v / 1e9:,.0f}"


def _shares(v: float) -> str:
    """Số cổ phiếu -> 'x,xx tr' / 'x,x nghìn'."""
    return f"{v / 1e6:,.2f} tr" if v >= 1e6 else f"{v / 1e3:,.1f} nghìn"


def _pts(values: List[float], w: float = 100, h: float = 30) -> str:
    """Toạ độ <polyline> cho sparkline (viewBox 0 0 w h), theo công thức của thiết kế."""
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return ""
    mn, mx = min(vals), max(vals)
    r = (mx - mn) or 1.0
    n = len(vals)
    return " ".join(f"{i / (n - 1) * w:.1f},{h - 3 - (v - mn) / r * (h - 6):.1f}" for i, v in enumerate(vals))


def _area(values: List[float], w: float = 700, h: float = 180) -> Dict[str, str]:
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return {"line": "", "area": ""}
    mn, mx = min(vals), max(vals)
    r = (mx - mn) or 1.0
    n = len(vals)
    pts = [(i / (n - 1) * w, h - 6 - (v - mn) / r * (h - 20)) for i, v in enumerate(vals)]
    line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f} {y:.1f}" for i, (x, y) in enumerate(pts))
    return {"line": line, "area": f"{line} L{w} {h} L0 {h} Z"}


_RE_TAG = re.compile(r"<[^>]*>|[^\s>]*(?:href|target|rel|class|src)=\"[^\"]*\"[^\s>]*>?|https?://[^\s\"]+\"?")


def _clean(text: Optional[str]) -> str:
    """Bỏ mảnh HTML / đường dẫn lẫn trong tóm tắt RSS (vd 'target="_blank" rel="nofollow">')."""
    return re.sub(r"\s{2,}", " ", _RE_TAG.sub(" ", text or "")).strip()


def _ev_result(e: dict) -> dict:
    """Nhãn kết quả sự kiện kinh tế so với kỳ vọng (rỗng nếu chưa công bố)."""
    ev = e.get("eval")
    if not ev:
        return {}
    # Màu theo MỨC BẤT NGỜ (không theo chiều số: thất nghiệp "cao hơn" không phải tin tốt);
    # xanh/đỏ dành cho chiều tác động tới từng thị trường.
    fg, bg = (("#4a5a53", "#eef1ec") if ev["status"] == "inline"
              else ("#c0303a", "#fdeaef") if ev["strong"] else ("#b45309", "#fbf0df"))
    tone = {"hawkish": "🦅 Hawkish", "dovish": "🕊️ Dovish"}.get(ev["tone"] or "", "")
    return {"label": ev["label"], "arrow": {"above": "▲", "below": "▼"}.get(ev["status"], "="),
            "strength": ev["strength"], "dev": ev["dev"], "fg": fg, "bg": bg,
            "tone": tone, "meaning": ev["meaning"],
            "effects": [{"name": x["name"], "arrow": x["arrow"], "why": x.get("why", ""),
                         "col": UP if x["dir"] > 0 else DN} for x in ev["effects"]]}


def _lean(agg: Optional[dict]) -> Optional[float]:
    """Độ nghiêng dùng để suy ra tác động: điểm net co lại khi có ít tin mang tín hiệu
    (1 tin -> 1/5, 2 tin -> 2/5 … ≥5 tin -> giữ nguyên) để vài tiêu đề đơn lẻ không thành 'tác động mạnh'."""
    if not agg or agg.get("net") is None:
        return None
    return agg["net"] * min(1.0, agg.get("n_signal_items", 0) / 5)


def _heat(chg: Optional[float]) -> Dict[str, str]:
    """Nền ô heatmap xanh/đỏ, độ đậm theo |%| (kẹp ±3%), chữ trắng khi nền đậm."""
    t = max(-3.0, min(3.0, chg or 0.0)) / 3
    rgb = "18,161,80" if t >= 0 else "229,72,77"
    return {"bg": f"rgba({rgb},{0.1 + 0.62 * abs(t):.2f})", "txt": "#ffffff" if abs(t) > 0.5 else "#0f1b17"}


def build(results: List[dict], news: Dict[str, dict], tone: Optional[dict],
          live_quotes: Optional[Dict[str, dict]] = None, groups: Optional[Dict[str, list]] = None,
          market: Optional[dict] = None, trade_alerts: Optional[list] = None, period: str = "d") -> dict:
    q = live_quotes or {}
    groups = groups or {}
    market = market or {}
    by_key = {r["key"]: r for r in results}
    now = datetime.now(timezone.utc)
    now_vn = now.astimezone(_VN_TZ)

    def price(k):
        """(giá, %, đang giao dịch) — ưu tiên giá trực tiếp, thiếu thì dùng kết quả kiểm chứng."""
        if k in q:
            return q[k]["price"], q[k].get("chg"), q[k].get("live", False)
        r = by_key.get(k)
        return (r["consensus"], r.get("day_chg_pct"), False) if r else (None, None, False)

    _hist_cache: Dict[str, List[float]] = {}

    def hist(k: str) -> List[float]:
        if k not in _hist_cache:
            _hist_cache[k] = storage.consensus_history(k, 36) if k in _PIPELINE_KEYS else []
        return _hist_cache[k]

    def spark(k: str) -> str:
        """Sparkline: nến (crypto, VN) -> lịch sử kiểm chứng -> mẫu giá trực tiếp; nối giá hiện tại."""
        vals = list(market.get("spark", {}).get(k, []))
        same_source = bool(vals)  # nến cùng nguồn với giá trực tiếp -> nối được điểm hiện tại
        if not vals:
            # Mẫu giá trực tiếp (cùng nguồn) ưu tiên khi đã đủ dài; không thì lịch sử kiểm chứng
            # (giá đồng thuận đa nguồn — KHÔNG nối giá trực tiếp vì lệch nguồn tạo bước nhảy giả).
            samples = market.get("samples", {}).get(k, [])
            if len(samples) >= 12:
                vals, same_source = list(samples), True
            elif k in ("EURUSD", "GBPUSD"):
                vals = [1 / v for v in hist("USD" + k[:3]) if v]
            elif k == "EURVND":
                vals = [a / b for a, b in zip(hist("USDVND")[-36:], hist("USDEUR")[-36:]) if b]
            else:
                vals = hist(k)
            if len(vals) < 3:
                vals, same_source = list(samples), True
        p = price(k)[0]
        if k.startswith("VN:") and p is not None:
            p /= 1000  # nến SSI của cổ phiếu tính theo nghìn đồng
        if same_source and p is not None and vals:
            vals = vals + [p]
        return _pts(vals)

    def item(k: str, name: Optional[str] = None, dec: Optional[int] = None) -> dict:
        p, c, lv = price(k)
        d = DEC.get(k, 2) if dec is None else dec
        return {"key": k, "name": name or _SHORT_NAMES.get(k, k), "value": _num(p, d), "chg": c,
                "dec": d, "live": lv}

    vn_open = any(q.get(k, {}).get("live") for k in ("VNINDEX", "VN30"))
    # Ngoài giờ: số liệu đang hiển thị thuộc phiên nào (SSI đã xoá thì là bản lưu phiên trước).
    vn_day = live.vn_data_day()
    vn_session = None
    if vn_day and not vn_open:
        d = datetime.strptime(vn_day, "%Y-%m-%d")
        vn_session = f"{_WEEKDAYS[d.weekday()]} {d:%d/%m}"

    # ---------------- Tổng quan ----------------
    cards = [item(k) for k in CARD_KEYS if price(k)[0] is not None]
    try:
        from . import marketdata  # import muộn (marketdata import ngược nhiều module)
        cdl = marketdata.candles([c["key"] for c in cards])
    except Exception:  # noqa: BLE001 — thiếu nến vẫn hiển thị số
        cdl = {}
    for c in cards:
        c["candles"] = cdl.get(c["key"], [])
    ticker = [{**item(k), "label": lb} for k, lb in TICKER if price(k)[0] is not None]

    # Chỉ số ngành: % ngày lấy thẳng từ SSI; tuần/tháng/năm = giá hiện tại / đóng cửa phiên cuối
    # trước kỳ − 1 (giao diện tự tính lại khi giá đổi và khi chuyển kỳ). line = đường giá: d = giá
    # đóng nến 15 phút trong phiên, h = đóng cửa ngày ~1 năm (giao diện cắt theo kỳ đang xem).
    sector_base = market.get("sector_base", {})
    sector_line, sparks = market.get("sector_line", {}), market.get("spark", {})
    sectors = []
    for code, name in VN_SECTORS:
        s = q.get(f"SEC:{code}")
        if s:
            sectors.append({"key": f"SEC:{code}", "name": name, "code": code, "chg": s.get("chg"),
                            "price": s["price"], "base": sector_base.get(code, {}), **_heat(s.get("chg")),
                            "line": {"d": [round(v, 2) for v in sparks.get(f"SEC:{code}", [])],
                                     "h": sector_line.get(code, [])}})

    # Top movers: Thế giới | VN30 | HNX30 (+ HOSE trong pop-up "Xem tất cả")
    def vn_row(sym: str) -> Optional[dict]:
        s = q.get(f"VN:{sym}")
        if not s:
            return None
        return {"key": f"VN:{sym}", "sym": sym, "name": s.get("name", sym), "value": _num(s["price"] / 1000, 2),
                "chg": s.get("chg"), "vn": True, "vol": s.get("vol"), "val": s.get("val")}

    world = []
    for r in results:
        if r["asset_class"] == "crypto" and r["key"] not in MOVER_CRYPTO:
            continue  # bỏ altcoin, chỉ giữ BTC & ETH
        if r["asset_class"] == "fx":
            continue
        world.append({**item(r["key"]), "sym": r["key"], "vn": False})
    mover_groups = [{"id": "world", "label": "Thế giới", "rows": world}]
    for g in ("VN30", "HNX30", "HOSE"):
        mover_groups.append({"id": g, "label": g, "rows": [x for x in map(vn_row, groups.get(g, [])) if x]})
    for mg in mover_groups:
        rows = mg.pop("rows")
        withc = [x for x in rows if x["chg"] is not None]
        mg["gainers"] = sorted((x for x in withc if x["chg"] > 0), key=lambda x: -x["chg"])[:5]
        mg["losers"] = sorted((x for x in withc if x["chg"] < 0), key=lambda x: x["chg"])[:5]
        for x in mg["gainers"] + mg["losers"]:
            x["spark"] = spark(x["key"])
        mg["all"] = sorted(rows, key=lambda x: (x["chg"] is None, -(x["chg"] or 0)))
        mg["in_tabs"] = mg["id"] != "HOSE"

    # ---------------- Cổ phiếu Việt Nam ----------------
    # Kỳ xem (Ngày / Tuần / Tháng / Năm, chọn ở đầu màn): ngoài "d", số liệu = các phiên đã đóng
    # cửa trong kỳ (vn_history, VNDirect) + phiên đang hiển thị (SSI trực tiếp).
    ph = vn_history.period(period, vn_day) if period != "d" else None
    vp = period if ph else "d"
    phs = ph["stocks"] if ph else {}

    def per(sym: str) -> dict:
        """Số liệu một mã theo kỳ: chg (%), vol, val, fb, fs (khối ngoại mua / bán), base (đồng)."""
        s = q.get(f"VN:{sym}", {})
        cur = {"chg": s.get("chg"), "vol": s.get("vol"), "val": s.get("val"), "fb": s.get("fbv"),
               "fs": s.get("fsv"), "base": None, "closes": None}
        if vp == "d":
            return cur
        h = phs.get(sym)
        if not h:  # mã mới niêm yết trong kỳ: không có gốc so sánh
            return {**cur, "chg": None}
        base = h["b"] * 1000
        return {"chg": (s["price"] / base - 1) * 100 if s.get("price") else None,
                "vol": h["vol"] + (s.get("vol") or 0), "val": h["val"] + (s.get("val") or 0),
                "fb": h["fb"] + (s.get("fbv") or 0), "fs": h["fs"] + (s.get("fsv") or 0), "base": base,
                "closes": h["closes"] + ([s["price"] / 1000] if s.get("price") else [])}

    vp_note = None
    if vp != "d":
        bd = ph.get("base_day")
        vp_note = (f"{vn_history.LABEL[vp]} · {ph['n'] + 1} phiên"
                   + (f" · so với đóng cửa {bd[8:10]}/{bd[5:7]}/{bd[:4]}" if bd else ""))

    # Bảng giá: rổ VN30, xếp theo giá trị khớp lệnh.
    vn30_rows = [x for x in map(vn_row, groups.get("VN30", [])) if x]
    for x in vn30_rows:
        p = per(x["sym"])
        x.update(chg=p["chg"], vol=p["vol"], val=p["val"], base=p["base"], pfb=p["fb"], pfs=p["fs"],
                 closes=p["closes"])
    board = sorted(vn30_rows, key=lambda x: (-(x["val"] or 0), x["sym"]))
    for x in board:
        x["spark"] = _pts(x["closes"]) if x["closes"] else spark(x["key"])
        v = x["vol"] or 0
        x["vol_str"] = (f"{v / 1e9:,.2f}B" if v >= 1e9 else f"{v / 1e6:,.1f}M" if v >= 1e6
                        else f"{v / 1e3:,.0f}K")
        s = q.get(x["key"], {})
        fb, fs = x.pop("pfb"), x.pop("pfs")
        room = s.get("room")
        x.update(fb=fb, fs=fs, room=room, fb_str=_bilc(fb), fs_str=_bilc(fs),
                 room_str="—" if room is None else "Hết" if room <= 0 else
                 (f"{room / 1e6:,.0f}M" if room >= 1e8 else f"{room / 1e6:,.1f}M" if room >= 1e6
                  else f"{room / 1e3:,.0f}K"))
        net = None if fb is None and fs is None else (fb or 0) - (fs or 0)
        x["fn_tip"] = (f"Khối ngoại {vn_history.LABEL[vp]}"
                       + ("" if net is None else f" · ròng {_bil1(net, signed=True)} tỷ")
                       + " · room còn " + ("—" if room is None else "hết" if room <= 0 else _shares(room) + " CP"))

    hose_syms = groups.get("HOSE", [])
    hose_per = {x: per(x) for x in hose_syms}
    vni = q.get("VNINDEX", {})
    bu, bf, bd = vni.get("adv") or 0, vni.get("flat") or 0, vni.get("dec") or 0
    breadth_note = None
    if vp != "d" or (vni.get("price") and vni.get("adv") is None):
        # Theo kỳ, hoặc kết quả phiên dựng lại từ nến ngày (không có độ rộng của SSI): đếm từ các mã.
        chgs = [c for c in (p["chg"] for p in hose_per.values()) if c is not None]
        bu, bd = sum(c > 0 for c in chgs), sum(c < 0 for c in chgs)
        bf = len(chgs) - bu - bd
        breadth_note = (f"{vn_history.LABEL[vp]} · " if vp != "d" else "") + f"tính từ {len(chgs)} mã có số liệu"
    bt = (bu + bf + bd) or 1
    breadth = {"up": bu, "flat": bf, "down": bd, "upPct": f"{bu / bt * 100:.1f}%",
               "flatPct": f"{bf / bt * 100:.1f}%", "downPct": f"{bd / bt * 100:.1f}%", "note": breadth_note}

    ex = [("HOSE", "VNINDEX"), ("HNX", "HNX"), ("UPCOM", "UPCOM")]
    ex_val = {n: (q.get(k, {}).get("val") or 0) + (ph["index"].get(k, {}).get("val", 0) if ph else 0)
              for n, k in ex}
    tot_val = sum(ex_val.values())
    tot_qty = sum((q.get(k, {}).get("qty") or 0) + (ph["index"].get(k, {}).get("vol", 0) if ph else 0)
                  for _, k in ex)
    today_val = sum(q.get(k, {}).get("val") or 0 for _, k in ex)
    if vp == "d":
        session_day = None
        if vni.get("qt"):
            session_day = datetime.fromisoformat(vni["qt"]).astimezone(_VN_TZ).strftime("%Y-%m-%d")
        days = [d for d in market.get("vn_days", []) if session_day is None or d["d"] < session_day]
        prev20 = [d["v"] for d in days[-20:]]
        avg = sum(prev20) / len(prev20) if prev20 else None
        delta = (tot_qty / avg - 1) * 100 if avg and tot_qty else None
        bars_src = [d["v"] for d in days[-15:]] + ([tot_qty] if tot_qty else [])
        liq_sub = f"{tot_qty / 1e6:,.1f} triệu CP · TB{len(prev20)}: " + (f"{avg / 1e6:,.1f} triệu CP" if avg else "—")
        delta_str = None if delta is None else f"{delta:+.1f}% KL so với TB{len(prev20)}"
        bars_tip = "Khối lượng khớp lệnh các phiên gần nhất (cột cuối = phiên hiện tại)"
    else:
        n = ph["n"] + (1 if today_val else 0)
        per_day = list(ph["days"]) + ([(vn_day, today_val)] if today_val else [])
        if vp == "y":  # năm: gộp theo tháng
            months: Dict[str, float] = {}
            for d, v in per_day:
                months[d[:7]] = months.get(d[:7], 0.0) + v
            bars_src = list(months.values())
            bars_tip = "Giá trị khớp lệnh 3 sàn theo từng tháng trong năm (cột cuối = tháng này)"
        else:
            bars_src = [v for _, v in per_day]
            bars_tip = f"Giá trị khớp lệnh 3 sàn từng phiên {vn_history.LABEL[vp]} (cột cuối = phiên hiện tại)"
        liq_sub = f"{tot_qty / 1e9:,.2f} tỷ CP · {n} phiên · TB {_bil(tot_val / n) if n else '—'}/phiên"
        delta_str = None
        delta = None
    bmax = max(bars_src) if bars_src else 1
    liquidity = {
        "total": _bil(tot_val), "sub": liq_sub, "delta": delta_str, "delta_up": (delta or 0) >= 0,
        "bars": [round(v / bmax * 100) for v in bars_src], "bars_tip": bars_tip,
        "title": "Thanh khoản phiên" if vp == "d" else f"Thanh khoản {vn_history.LABEL[vp]}",
        "split": [{"name": n, "val": _bil(ex_val[n]),
                   "pct": f"{ex_val[n] / tot_val * 100:.0f}%" if tot_val else "—"} for n, _ in ex],
    }

    hose_q = [q.get(f"VN:{x}", {}) for x in hose_syms]
    buy = sum((s.get("bu") or 0) * (s.get("avg") or 0) for s in hose_q)
    sell = sum((s.get("sd") or 0) * (s.get("avg") or 0) for s in hose_q)
    fbuy = sum(p["fb"] or 0 for p in hose_per.values())
    fsell = sum(p["fs"] or 0 for p in hose_per.values())
    fnet = fbuy - fsell
    flow = {"buy": _bil(buy), "sell": _bil(sell),
            "buyPct": f"{buy / (buy + sell) * 100:.1f}%" if buy + sell else "50%",
            "sellPct": f"{sell / (buy + sell) * 100:.1f}%" if buy + sell else "50%",
            "fnet": _bil(fnet, signed=True), "fnet_up": fnet >= 0, "has": bool(hose_q),
            "note": None if vp == "d" else "mua / bán chủ động: chỉ có số liệu phiên hiện tại",
            "fnet_label": "Khối ngoại ròng (HOSE)" if vp == "d" else f"Khối ngoại ròng {vn_history.LABEL[vp]} (HOSE)"}

    # Giao dịch khối ngoại HOSE theo kỳ: tổng mua/bán + top mua ròng / bán ròng kèm room còn lại.
    def frow(sym: str) -> dict:
        s, p = q.get(f"VN:{sym}", {}), hose_per[sym]
        net = (p["fb"] or 0) - (p["fs"] or 0)
        room = s.get("room")
        return {"sym": sym, "name": s.get("name", sym), "chg": p["chg"],
                "buy": _bil1(p["fb"]), "sell": _bil1(p["fs"]), "net": _bil1(net, signed=True),
                "net_up": net >= 0, "netv": net,
                "room": "—" if room is None else ("Hết room" if room <= 0 else _shares(room)),
                "room0": room is not None and room <= 0}

    # Khẩu vị rủi ro toàn thị trường theo kỳ (market_risk: 6 thành phần, thang 0–100).
    try:
        mrisk = market_risk.view(period, vn_day, q, hose_syms, vn_open)
    except Exception as e:  # không để lỗi chỉ số làm hỏng cả trang
        print(f"[market_risk] {e!r}")
        mrisk = None

    frows = [frow(x) for x in hose_syms if (hose_per[x]["fb"] or 0) or (hose_per[x]["fs"] or 0)]
    frows.sort(key=lambda r: r["netv"])
    foreign = {"buy": _bil(fbuy), "sell": _bil(fsell), "net": _bil(fnet, signed=True),
               "net_up": fbuy >= fsell, "n": len(frows),
               "buyPct": f"{fbuy / (fbuy + fsell) * 100:.1f}%" if fbuy + fsell else "50%",
               "sellPct": f"{fsell / (fbuy + fsell) * 100:.1f}%" if fbuy + fsell else "50%",
               "top_buy": [r for r in reversed(frows) if r["netv"] > 0][:10],
               "top_sell": [r for r in frows if r["netv"] < 0][:10]}

    # ---------------- Vàng, dầu, crypto ----------------
    caps = market.get("caps", {})

    def cap_str(v):
        if not v:
            return "—"
        return f"${v / 1e12:,.2f} nghìn tỷ" if v >= 1e12 else f"${v / 1e9:,.1f} tỷ"

    crypto = []
    for c in CRYPTO + EXTRA_CRYPTO:
        if price(c["key"])[0] is None:
            continue
        crypto.append({**item(c["key"], c["name"]), "sym": c["key"], "spark": spark(c["key"]),
                       "cap": cap_str(caps.get(c["key"], {}).get("cap"))})
    btc_hero = {**item("BTC", "Bitcoin"), **_area(market.get("btc", [])),
                "cap": cap_str(caps.get("BTC", {}).get("cap")),
                "vol": cap_str(caps.get("BTC", {}).get("vol"))}
    commod = [{**item(k, name), "unit": unit, "spark": spark(k)}
              for k, name, unit in COMMOD_TAB if price(k)[0] is not None]

    # ---------------- FX ----------------
    bank = market.get("bank", {})
    fx = []
    for p in FX_PAIRS:
        if price(p["key"])[0] is None:
            continue
        b = bank.get(p["vcb"], {})
        fx.append({**item(p["key"], p["name"]), "pair": p["pair"], "spark": spark(p["key"]),
                   "ccy": p["vcb"], "bid": _num(b.get("buy"), 2 if (b.get("buy") or 0) < 1000 else 0),
                   "ask": _num(b.get("sell"), 2 if (b.get("sell") or 0) < 1000 else 0)})

    # ---------------- Tin tức ----------------
    def news_item(n: dict, cls: str) -> dict:
        tone = n.get("tone") or {}
        tag = TAG_MACRO if tone.get("tone") in ("hawkish", "dovish") else TAG_MAP[cls]
        age = n["age_hours"]
        return {"time": _vn_time(n["published"], age), "is_new": age is not None and age < 3,
                "age": age if age is not None else 9999, "tag": tag[0], "tag_fg": tag[1], "tag_bg": tag[2],
                "source": n["source_label"], "title": _clean(n["vi_title"]), "orig": _clean(n["title"]),
                "summary": _clean(n["vi_summary"] or n["summary"]),
                "link": n["link"], "verified": n["verified"], "impact": n["impact"]["level"],
                "impact_label": n["impact"].get("level_label", ""), "direction": n["impact"].get("direction", ""),
                "n_sources": n.get("corroboration_count", 1),
                "tone": tone.get("tone", "neutral"), "tone_label": tone.get("label", "Trung lập"),
                "tone_sym": tone.get("sym", "⚪"),
                "signals": tone.get("hawkish_signals", []) + tone.get("dovish_signals", []),
                "effects": item_effects(tone),
                "raw": f"{n['title']} {n.get('summary', '')} {n['vi_title']}"}

    all_news: Dict[str, dict] = {}
    by_cls: Dict[str, List[dict]] = {c: [] for c in ZONE_ORDER}
    for cls in ZONE_ORDER:
        for n in news.get(cls, {}).get("items", []):
            it = news_item(n, cls)
            by_cls[cls].append(it)
            all_news.setdefault(it["link"], it)

    def newest(items: List[dict], k: int) -> List[dict]:
        return sorted(items, key=lambda x: x["age"])[:k]

    # Tin theo lĩnh vực: trang chủ hiện 3 tin mới nhất/nhóm, "Xem thêm" mở trang riêng của lĩnh vực
    # (toàn bộ tin + chỉ số Dovish/Hawkish của nhóm + tác động ước tính tới từng nhóm thị trường).
    news_fields = []
    for cls in ZONE_ORDER:
        raw_items = news.get(cls, {}).get("items", [])
        agg = tone_aggregate(raw_items) if raw_items else None
        items = newest(by_cls[cls], 99)
        icon, title = ZONE_META[cls]
        news_fields.append({
            "id": cls, "slug": FIELD_SLUG[cls], "icon": icon, "title": title, "short": FIELD_SHORT[cls],
            "fg": TAG_MAP[cls][1], "bg": TAG_MAP[cls][2], "total": len(items),
            "verified": sum(1 for x in items if x["verified"]), "high": sum(1 for x in items if x["impact"] == 3),
            "items": items, "top": items[:3], "tone": agg,
            "effects": market_effects(_lean(agg))})
    stock_news = newest(by_cls["vn"], 4)
    commod_news = newest(by_cls["commodity"] + by_cls["crypto"], 4)
    crypto_links = {x["link"] for x in by_cls["crypto"]}
    fx_pool = [x for x in all_news.values() if x["link"] not in crypto_links and _FX_NEWS.search(x["raw"])]
    fx_news = newest(fx_pool or [x for x in all_news.values() if x["tag"] == TAG_MACRO[0]], 4)

    # ---------------- Cảnh báo ----------------
    clock = now_vn.strftime("%H:%M")
    sev = {"KHẨN": (DN, "#fdeaef", 3), "CHÚ Ý": ("#b45309", "#fbf0df", 2), "TIN": (ACCENT, "rgba(216,30,44,.1)", 1)}
    alerts = []

    def alert(level, icon, icon_col, title, detail, time=clock):
        c, bg, rank = sev[level]
        alerts.append({"level": level, "sev_col": c, "sev_bg": bg, "rank": rank, "icon": icon,
                       "icon_col": icon_col, "title": title, "detail": detail, "time": time})

    # Cảnh báo của lệnh đang mở (nhật ký lệnh) — đặt lên đầu trong cùng mức độ.
    for al in (trade_alerts or [])[:5]:
        when = datetime.fromisoformat(al["ts"]).astimezone(_VN_TZ).strftime("%H:%M")
        alert(al["level"], "📌", ACCENT, f"Lệnh #{al['trade_id']} {'MUA' if al['side'] == 'buy' else 'BÁN'} "
              f"{al['symbol']}", al["text"], when)
    for g in ("VN30", "HNX30"):
        for sym in groups.get(g, []):
            s = q.get(f"VN:{sym}", {})
            a = abs(s.get("chg") or 0)
            if a >= 3.2:
                upm = s["chg"] > 0
                alert("KHẨN" if a >= 4.5 else "CHÚ Ý", "▲" if upm else "▼", UP if upm else DN,
                      f"{sym} {'tăng' if upm else 'giảm'} {s['chg']:+.2f}%",
                      f"{s.get('name', sym)} · giá {s['price'] / 1000:,.2f} · rổ {g}")
    if flow["has"] and abs(fnet) > 500e9:
        alert("KHẨN" if abs(fnet) > 2000e9 else "TIN", "⚡", UP if fnet >= 0 else DN,
              f"Khối ngoại {'mua' if fnet >= 0 else 'bán'} ròng mạnh", f"{_bil(fnet, True)} trên sàn HOSE")
    for s in sectors:
        if abs(s["chg"] or 0) >= 2.2:
            alert("CHÚ Ý", "◉", UP if s["chg"] > 0 else DN,
                  f"Ngành {s['name']} {'bứt phá' if s['chg'] > 0 else 'lao dốc'}",
                  f"Chỉ số {s['code']} {s['chg']:+.2f}%")
    for k, cls in _ASSET_CLASS.items():
        c = price(k)[1]
        thr = MOVE_ALERT_PCT.get(cls)
        if c is not None and thr and abs(c) >= thr:
            alert("KHẨN" if abs(c) >= 2 * thr else "CHÚ Ý", "▲" if c > 0 else "▼", UP if c > 0 else DN,
                  f"{_SHORT_NAMES.get(k, k)} biến động {c:+.2f}%", f"Vượt ngưỡng ±{thr}% trong phiên")
    for r in results:
        thr = ANOMALY_THRESHOLD_PCT.get(r["asset_class"], 10.0)
        name = _SHORT_NAMES.get(r["key"], r["name"])
        if r["status"] == "ERROR":
            alert("KHẨN", "⛔", DN, f"{name}: không nguồn nào trả dữ liệu", r["notes"])
        elif r["change_pct"] is not None and abs(r["change_pct"]) >= thr:
            alert("KHẨN", "⚡", DN, f"{name} biến động {r['change_pct']:+.2f}%",
                  f"Vượt ngưỡng bất thường ±{thr}% so với kỳ trước.")
        elif r["status"] == "WARN" and r["num_sources"] >= 2:
            alert("CHÚ Ý", "⚠", "#b45309", f"{name}: nguồn lệch {r['max_diff_pct']:.2f}%", r["notes"])
    for it in all_news.values():
        if it["impact"] == 3 and it["verified"]:
            alert("CHÚ Ý", "📰", "#b45309", it["title"][:90], f"Tin ảnh hưởng cao · {it['source']}", it["time"])
    alerts.sort(key=lambda a: -a["rank"])

    # ---------------- Lịch sự kiện trong tuần (cuối tuần -> tuần kế tiếp) ----------------
    # Thứ Bảy / Chủ nhật hiện tuần tới — nếu nguồn lịch chưa sang tuần mới thì giữ tuần vừa qua (kèm kết quả).
    from . import week_ahead  # import muộn: week_ahead -> notifier -> homepage
    this_monday = now_vn.date() - timedelta(days=now_vn.weekday())
    monday = week_ahead.target_monday(now_vn)
    imp_col = {3: DN, 2: "#b45309", 1: "#7d8f86"}
    events = market.get("calendar", [])
    week_note = None
    if monday != this_monday and not any(e["dt"][:10] >= monday.isoformat() for e in events):
        monday = this_monday
        week_note = "Đang hiện tuần vừa qua — lịch tuần tới có sau khi nguồn cập nhật (chiều tối Chủ nhật)."
    week_title = ("Lịch sự kiện dự kiến tuần tới" if monday > this_monday else "Lịch sự kiện dự kiến trong tuần")
    week_range = f"{monday.strftime('%d/%m')} – {(monday + timedelta(days=4)).strftime('%d/%m')}"
    affects = {e["dt"] + e["title"]: e["affects"] for e in week_ahead.week_events(monday)}
    wa = week_ahead.snapshot()
    week = []
    for i in range(5):
        day = monday + timedelta(days=i)
        evs = [e for e in events if e["dt"][:10] == day.isoformat() and e["imp"] >= 2]
        evs.sort(key=lambda e: (-e["imp"], e["dt"]))
        shown = sorted(evs[:3], key=lambda e: e["dt"])
        week.append({
            "day": _WEEKDAYS[i], "date": day.strftime("%d/%m"), "today": day == now_vn.date(),
            "more": len(evs) - len(shown),
            "events": [{"time": e["dt"][11:16], "title": e["vi"], "orig": e["title"], "country": e["country"],
                        "dot": imp_col[e["imp"]], "actual": e.get("actual"), "res": _ev_result(e),
                        "detail": " · ".join(x for x in (f"Thực tế {e['actual']}" if e.get("actual") else "",
                                                           f"Dự báo {e['forecast']}" if e["forecast"] else "",
                                                           f"Kỳ trước {e['previous']}" if e["previous"] else "",
                                                           f"Ảnh hưởng: {affects[e['dt'] + e['title']]}"
                                                           if e["dt"] + e["title"] in affects else "") if x)}
                       for e in shown]})
    # Kết quả đã công bố (ảnh hưởng trung bình trở lên), mới nhất trước.
    results = [{"when": f"{_WEEKDAYS[datetime.fromisoformat(e['dt']).weekday()]} {e['dt'][11:16]}",
                "title": e["vi"], "orig": e["title"], "country": e["country"], "dot": imp_col[e["imp"]],
                "actual": e["actual"], "forecast": e["forecast"], "previous": e["previous"], **_ev_result(e)}
               for e in sorted(events, key=lambda e: e["dt"], reverse=True)
               if e.get("eval") and e["imp"] >= 2][:8]

    return {
        "accent": ACCENT, "vn_open": vn_open, "cards": cards, "ticker": ticker,
        "sectors": sectors, "mover_groups": mover_groups, "alerts": alerts[:6], "alert_count": len(alerts),
        "news_fields": news_fields, "week": week, "has_calendar": bool(events), "ev_results": results,
        "week_title": week_title, "week_range": week_range, "week_note": week_note,
        "week_intl": (wa.get("intl") or [])[:6],
        "tone_effects": market_effects(_lean(tone)),
        "board": board, "vn_session": vn_session, "vn_prev": live.prev_session_day(), "breadth": breadth, "liquidity": liquidity, "flow": flow,
        "foreign": foreign, "vp": vp, "vp_note": vp_note, "mrisk": mrisk,
        "vp_wait": period != "d" and vp == "d",  # chọn kỳ nhưng lịch sử chưa tải xong
        "stock_news": stock_news, "commod_news": commod_news, "fx_news": fx_news,
        "btc": btc_hero, "crypto": crypto, "commod": commod, "fx": fx,
        "bank_ts": market.get("bank_ts"), "tone": tone,
        "generated": now.isoformat(timespec="seconds"),
    }
