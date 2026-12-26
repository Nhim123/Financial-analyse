"""Quản lý quỹ / danh mục đầu tư — NHẬP TAY để theo dõi, không kết nối tài khoản sàn.

- Nhiều quỹ (vd "CK Việt Nam · SSI" theo VND, "Crypto · Binance" theo USD), mỗi quỹ có tiền mặt riêng.
- Giao dịch: nạp / rút tiền, mua / bán, cổ tức tiền, cổ tức cổ phiếu / thưởng, phí – thuế, thu nhập khác
  (lãi tiền gửi, staking…). Mọi số liệu tính lại từ danh sách giao dịch (xoá giao dịch nhập sai là xong).
- Giá vốn bình quân (gồm phí); bán ra -> lãi/lỗ đã thực hiện. Giá trị theo giá trực tiếp của hệ thống
  (cổ phiếu VN, vàng, dầu, crypto…); tài sản ngoài danh sách (chứng chỉ quỹ, trái phiếu, UPCoM, tiết kiệm…)
  dùng giá cập nhật tay (mặc định = giá giao dịch gần nhất).
- NAV / chứng chỉ quỹ: nạp tiền phát hành thêm chứng chỉ theo NAV/ccq lúc ghi (ban đầu 10.000 ₫ hoặc
  10 USD), rút tiền thì mua lại — hiệu suất quỹ không bị méo bởi việc nạp/rút (như quỹ mở).
- Lịch sử NAV lưu mỗi ngày (bảng pf_nav) kèm chỉ số tham chiếu (VN-Index cho quỹ VND, BTC cho quỹ USD).
Giá giao dịch nhập theo đơn vị hiển thị như phần đánh giá lệnh (cổ phiếu VN: nghìn ₫, SJC: triệu ₫/lượng…).
- Loại giao dịch theo nhóm sản phẩm: crypto = Spot / HĐTL, hàng hoá = Mua luôn / HĐTL (vàng SJC chỉ Mua
  luôn), cổ phiếu VN & tài sản khác = Mua luôn. HĐTL (hợp đồng tương lai): Mua = mở / thêm vị thế
  Long hoặc Short, Bán = đóng; chỉ trừ tiền ký quỹ (giá trị danh nghĩa / đòn bẩy) + phí, giá trị vị thế
  = ký quỹ + lãi/lỗ theo chiều (Short lãi khi giá giảm). Vị thế HĐTL tách riêng với Spot cùng mã.
"""
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from . import live, position_risk, risk, storage

VN_TZ = timezone(timedelta(hours=7))
TX_TYPES = {
    "deposit": "Nạp tiền", "withdraw": "Rút tiền", "buy": "Mua", "sell": "Bán",
    "dividend": "Cổ tức tiền", "bonus": "Cổ tức CP / thưởng", "fee": "Phí · thuế", "income": "Thu nhập khác",
}
_ASSET_TX = {"buy", "sell", "bonus"}
MODES = {"spot": "Spot", "fut": "HĐTL", "own": "Mua luôn"}
SIDES = {"long": "Long", "short": "Short"}
_MAX_LEV = 125.0


def modes_for(cls: Optional[str], key: Optional[str]) -> List[str]:
    """Loại giao dịch hợp lệ theo nhóm sản phẩm (phần tử đầu = mặc định)."""
    if cls == "crypto":
        return ["spot", "fut"]
    if cls == "commodity":
        return ["own"] if key == "SJC" else ["fut", "own"]
    return ["own"]


def _hkey(key: str, mode: Optional[str], side: Optional[str]) -> str:
    """Khoá vị thế: HĐTL tách riêng theo chiều, Spot / Mua luôn dùng chung mã tài sản."""
    return f"{key}|F|{'S' if side == 'short' else 'L'}" if mode == "fut" else key


# Nhóm sản phẩm (tab trong mỗi quỹ): mỗi vị thế / giao dịch thuộc đúng một nhóm.
PRODUCTS = {"vn": "Chứng khoán VN", "spot": "Coin Spot", "fut": "HĐTL", "gold": "Vàng · hàng hoá", "other": "Tài sản khác"}


def product_of(cls: Optional[str], mode: Optional[str]) -> Optional[str]:
    if not cls:
        return None
    if mode == "fut":
        return "fut"
    return {"vn": "vn", "crypto": "spot", "commodity": "gold"}.get(cls, "other")


def mode_label(t: dict) -> str:
    if t.get("mode") == "fut":
        lev = t.get("lev")
        return f"HĐTL {SIDES.get(t.get('side') or 'long', 'Long')}" + (f" x{lev:g}" if lev else "")
    return MODES.get(t.get("mode") or "", "")
_START_UNIT = {"VND": 10000.0, "USD": 10.0}
_DEF_BENCH = {"VND": "VNINDEX", "USD": "BTC"}
BENCH_NAMES = {"VNINDEX": "VN-Index", "VN30": "VN30", "BTC": "Bitcoin", "SPX": "S&P 500", "XAU": "Vàng TG",
               "SJC": "Vàng SJC", "": "Không so sánh"}
CLS_VI = {"vn": "Cổ phiếu VN", "crypto": "Crypto", "commodity": "Hàng hoá · vàng", "custom": "Tài sản khác",
          "cash": "Tiền mặt"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now(VN_TZ).date().isoformat()


def _num(v) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    if re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+", s):  # 500.000.000 -> 500000000 (0.125 vẫn là số thập phân)
        s = s.replace(".", "")
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _fx(a: str, b: str, q: dict) -> float:
    if a == b:
        return 1.0
    r = risk.usdvnd(q)
    return r if (a, b) == ("USD", "VND") else 1 / r


# ---------------------------------------------------------------------------
# Quỹ
# ---------------------------------------------------------------------------
def funds() -> List[dict]:
    return storage.db_query("SELECT * FROM pf_funds ORDER BY id")


def fund(fid: int) -> Optional[dict]:
    rows = storage.db_query("SELECT * FROM pf_funds WHERE id=?", (fid,))
    return rows[0] if rows else None


def save_fund(data: dict, fid: Optional[int] = None) -> dict:
    name = str(data.get("name") or "").strip()[:60]
    if not name:
        return {"ok": False, "error": "Nhập tên quỹ / danh mục."}
    ccy = "USD" if str(data.get("ccy") or "").upper() == "USD" else "VND"
    bench = str(data.get("bench") if data.get("bench") is not None else _DEF_BENCH[ccy]).upper()
    bench = bench if bench in BENCH_NAMES else _DEF_BENCH[ccy]
    broker = str(data.get("broker") or "").strip()[:40]
    note = str(data.get("note") or "").strip()[:300]
    if fid:
        f = fund(fid)
        if not f:
            return {"ok": False, "error": "Không tìm thấy quỹ."}
        has_tx = storage.db_query("SELECT 1 FROM pf_tx WHERE fund_id=? LIMIT 1", (fid,))
        if has_tx and ccy != f["ccy"]:
            return {"ok": False, "error": "Quỹ đã có giao dịch nên không đổi được tiền tệ."}
        storage.db_exec("UPDATE pf_funds SET name=?, ccy=?, broker=?, bench=?, note=? WHERE id=?",
                        (name, ccy, broker, bench, note, fid))
        return {"ok": True, "id": fid}
    fid = storage.db_exec("INSERT INTO pf_funds (name, ccy, broker, bench, note, created_at) VALUES (?,?,?,?,?,?)",
                          (name, ccy, broker, bench, note, _now()))
    return {"ok": True, "id": fid}


def delete_fund(fid: int) -> dict:
    storage.db_exec("DELETE FROM pf_tx WHERE fund_id=?", (fid,))
    storage.db_exec("DELETE FROM pf_nav WHERE fund_id=?", (fid,))
    storage.db_exec("DELETE FROM pf_levels WHERE fund_id=?", (fid,))
    storage.db_exec("DELETE FROM pf_risk WHERE fund_id=?", (fid,))
    storage.db_exec("DELETE FROM pf_funds WHERE id=?", (fid,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Tài sản & giá
# ---------------------------------------------------------------------------
def _asset_meta(symbol: str, fccy: str, q: dict) -> dict:
    """Thông tin tài sản: có trong hệ thống -> giá trực tiếp; không có -> tài sản tự nhập (giá theo tiền quỹ)."""
    key = risk.resolve(symbol, q)
    a = risk.asset_info(key, q) if key else None
    if a:
        return {"key": key, "symbol": a["symbol"], "name": a["name"], "cls": a["cls"], "unit": a["unit"],
                "accy": a["ccy"], "mult": a["mult"]}
    sym = re.sub(r"[^A-Z0-9._\-]", "", (symbol or "").upper())[:20]
    return {"key": f"X:{sym}", "symbol": sym, "name": sym, "cls": "custom",
            "unit": "₫" if fccy == "VND" else "USD", "accy": fccy, "mult": 1.0}


def manual_prices() -> Dict[str, float]:
    return {r["symbol"]: r["price"] for r in storage.db_query("SELECT symbol, price FROM pf_prices")}


def set_price(symbol: str, price) -> dict:
    p = _num(price)
    sym = re.sub(r"[^A-Z0-9._\-]", "", (symbol or "").upper())[:20]
    if not sym or not p or p <= 0:
        return {"ok": False, "error": "Giá không hợp lệ."}
    storage.db_exec("INSERT INTO pf_prices (symbol, price, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(symbol) DO UPDATE SET price=excluded.price, updated_at=excluded.updated_at",
                    (sym, p, _now()))
    return {"ok": True}


def _live_price(key: str, q: dict) -> Tuple[Optional[float], Optional[float]]:
    """(giá theo đơn vị hiển thị, % thay đổi trong ngày) của tài sản có giá trực tiếp."""
    a = risk.asset_info(key, q)
    s = q.get(key) or {}
    if not a or not s.get("price"):
        return None, None
    return s["price"] * a["scale"], s.get("chg")


# ---------------------------------------------------------------------------
# Tính lại danh mục từ giao dịch
# ---------------------------------------------------------------------------
def transactions(fid: int) -> List[dict]:
    return storage.db_query("SELECT * FROM pf_tx WHERE fund_id=? ORDER BY day, id", (fid,))


def _replay(txs: List[dict]) -> dict:
    cash = invested = units = realized = dividends = fees = income = 0.0
    hold: Dict[str, dict] = {}
    flows: Dict[int, float] = {}   # tiền mặt vào (+) / ra (−) của từng giao dịch
    closes: Dict[int, dict] = {}   # lãi/lỗ, giá vào của từng lần bán / đóng vị thế
    for t in txs:
        typ, amt = t["type"], t["amount"] or 0.0
        cash0 = cash
        if typ in _ASSET_TX and t.get("mode") == "fut":
            h = hold.setdefault(_hkey(t["key"], "fut", t.get("side")), _new_hold(t))
            qty, fee, gross = t["qty"] or 0.0, t["fee"] or 0.0, t["gross"] or 0.0
            if typ == "buy":   # mở / thêm vị thế: chỉ khoá ký quỹ
                margin = gross / max(1.0, t.get("lev") or 1.0)
                cash -= margin + fee
                _opened(h, t)
                h["qty"] += qty
                h["cost"] += margin + fee
                h["margin"] += margin
                h["notional"] += gross
                fees += fee
            elif typ == "sell" and h["qty"] > 0:   # đóng (một phần) vị thế
                frac = min(1.0, qty / h["qty"])
                sign = -1.0 if h["side"] == "short" else 1.0
                pnl = sign * (gross - h["notional"] * frac)
                proceeds = h["margin"] * frac + pnl - fee
                cost_part = h["cost"] * frac
                h["realized"] += proceeds - cost_part
                realized += proceeds - cost_part
                closes[t.get("id")] = _closed(h, proceeds, cost_part)
                for k in ("cost", "margin", "notional", "pxq"):
                    h[k] -= h[k] * frac
                h["qty"] -= qty
                cash += proceeds
                fees += fee
            h["last_price"] = t["price"] or h["last_price"]
            flows[t["id"]] = cash - cash0
            continue
        if typ == "deposit":
            cash += amt
            invested += amt
            units += t["units"] or 0
        elif typ == "withdraw":
            cash -= amt
            invested -= amt
            units -= t["units"] or 0
        elif typ == "fee":
            cash -= amt
            fees += amt
        elif typ == "income":
            cash += amt
            income += amt
        elif typ == "dividend":
            cash += amt
            dividends += amt
            if t["key"]:
                hold.setdefault(t["key"], _new_hold(t))["div"] += amt
        elif typ in _ASSET_TX:
            h = hold.setdefault(t["key"], _new_hold(t))
            qty, fee = t["qty"] or 0.0, t["fee"] or 0.0
            if typ == "buy":
                cash -= t["gross"] + fee
                _opened(h, t)
                h["qty"] += qty
                h["cost"] += t["gross"] + fee
                fees += fee
            elif typ == "bonus":
                h["qty"] += qty
            else:  # sell
                part = h["cost"] / h["qty"] * qty if h["qty"] > 0 else 0.0
                proceeds = t["gross"] - fee
                h["realized"] += proceeds - part
                realized += proceeds - part
                closes[t.get("id")] = _closed(h, proceeds, part)
                h["pxq"] -= h["pxq"] * min(1.0, qty / h["qty"]) if h["qty"] > 0 else 0.0
                h["cost"] -= part
                h["qty"] -= qty
                cash += proceeds
                fees += fee
            h["last_price"] = t["price"] or h["last_price"]
        if t.get("id") is not None:
            flows[t["id"]] = cash - cash0
    return {"cash": cash, "invested": invested, "units": units, "realized": realized, "dividends": dividends,
            "fees": fees, "income": income, "hold": hold, "flows": flows, "closes": closes}


def _opened(h: dict, t: dict) -> None:
    """Mua / mở thêm: cộng dồn giá vào (theo đơn vị giá của tài sản) và ngày mở vị thế."""
    if h["qty"] <= 1e-12:
        h["since"], h["pxq"] = t["day"], 0.0
    h["pxq"] += (t["qty"] or 0.0) * (t["price"] or 0.0)


def _closed(h: dict, proceeds: float, cost: float) -> dict:
    return {"pnl": proceeds - cost, "pnl_pct": (proceeds / cost - 1) * 100 if cost > 0 else None,
            "entry": h["pxq"] / h["qty"] if h["qty"] > 0 else None, "since": h["since"]}


def _new_hold(t: dict) -> dict:
    return {"key": t["key"], "symbol": t["symbol"], "name": t["name"], "cls": t["cls"], "unit": t["unit"],
            "accy": t["accy"], "mult": t["mult"] or 1.0, "qty": 0.0, "cost": 0.0, "realized": 0.0, "div": 0.0,
            "last_price": None, "mode": t.get("mode") or (modes_for(t["cls"], t["key"])[0] if t["cls"] else "own"),
            "side": t.get("side") or "long", "margin": 0.0, "notional": 0.0,
            "pxq": 0.0, "since": None}


def _value(f: dict, st: dict, q: dict, manual: Dict[str, float]) -> dict:
    """Định giá danh mục theo giá hiện tại (tiền tệ của quỹ)."""
    fccy, rows = f["ccy"], []
    mv = day_pnl = unreal = 0.0
    for h in st["hold"].values():
        if h["qty"] <= 1e-12:
            continue
        chg, src = None, "live"
        if h["key"].startswith("X:"):
            price, src = manual.get(h["symbol"]) or h["last_price"], "manual"
        else:
            price, chg = _live_price(h["key"], q)
            if price is None:
                price, src = h["last_price"], "last"
        fx = _fx(h["accy"], fccy, q)
        value = h["qty"] * (price or 0) * h["mult"] * fx
        dchg = value * chg / (100 + chg) if chg is not None and chg > -100 else 0.0
        fut = h["mode"] == "fut"
        notional, avg_basis = value, h["cost"]
        if fut:   # HĐTL: giá trị = ký quỹ + lãi/lỗ theo chiều vị thế
            sign = -1.0 if h["side"] == "short" else 1.0
            value = h["margin"] + sign * (notional - h["notional"])
            dchg *= sign
            avg_basis = h["notional"]
        if h["since"] == _today():   # mở trong hôm nay: lãi/lỗ hôm nay tính từ giá vào, không phải từ tham chiếu
            dchg = value - h["cost"]
        mv += value
        day_pnl += dchg
        unreal += value - h["cost"]
        rows.append({"hk": _hkey(h["key"], h["mode"], h["side"]), "since": h["since"],
                     "liq_px": (avg_basis - sign * h["margin"]) / h["qty"] / h["mult"] / fx if fut else None,
                     "key": h["key"], "symbol": h["symbol"], "name": h["name"], "cls": h["cls"],
                     "prod": product_of(h["cls"], h["mode"]),
                     "cls_vi": CLS_VI.get(h["cls"], h["cls"]), "unit": h["unit"], "qty": h["qty"],
                     "mode": h["mode"], "mode_vi": mode_label({**h, "lev": round(h["notional"] / h["margin"], 1)
                                                              if fut and h["margin"] > 0 else None}),
                     "side": h["side"] if fut else None, "notional": notional if fut else None,
                     "entry": h["pxq"] / h["qty"] or avg_basis / h["qty"] / h["mult"] / fx,
                     "entry_notional": h["notional"] if fut else None,
                     "margin": h["margin"] if fut else None, "liq": fut and value <= 0,
                     "avg": avg_basis / h["qty"] / h["mult"] / fx, "price": price, "chg": chg, "src": src,
                     "value": value, "cost": h["cost"], "pnl": value - h["cost"],
                     "pnl_pct": (value / h["cost"] - 1) * 100 if h["cost"] > 0 else None,
                     "realized": h["realized"], "div": h["div"], "day": dchg})
    nav = st["cash"] + mv
    open_pnl = {_hkey(r["key"], r["mode"], r["side"]): r["pnl"] for r in rows}
    contrib = []
    for hk, h in st["hold"].items():
        unr = open_pnl.get(hk, 0.0)
        tot = unr + h["realized"] + h["div"]
        if abs(tot) > 1e-9 or hk in open_pnl:
            sym = h["symbol"] + (f" · HĐTL {SIDES[h['side']]}" if h["mode"] == "fut" else "")
            contrib.append({"symbol": sym, "cls": h["cls"], "unreal": unr, "realized": h["realized"],
                            "div": h["div"], "total": tot, "open": hk in open_pnl})
    contrib.sort(key=lambda c: -c["total"])
    # Tổng hợp theo nhóm sản phẩm: giá trị, vốn, lãi/lỗ chưa / đã thực hiện, cổ tức, hôm nay.
    products = {p: {"value": 0.0, "cost": 0.0, "unreal": 0.0, "realized": 0.0, "div": 0.0, "day": 0.0,
                    "open": 0, "margin": 0.0, "notional": 0.0} for p in PRODUCTS}
    slices: Dict[str, dict] = {}   # "nhóm|hình thức" -> số liệu (giao diện chọn sản phẩm → hình thức)
    for h in st["hold"].values():
        s = slices.setdefault(f"{h['cls']}|{h['mode']}", {"value": 0.0, "cost": 0.0, "unreal": 0.0, "realized": 0.0,
                              "div": 0.0, "day": 0.0, "open": 0, "margin": 0.0, "notional": 0.0})
        s["realized"] += h["realized"]; s["div"] += h["div"]
    for r in rows:
        s = slices[f"{r['cls']}|{r['mode']}"]
        s["value"] += r["value"]; s["cost"] += r["cost"]; s["unreal"] += r["pnl"]; s["day"] += r["day"]
        s["open"] += 1; s["margin"] += r["margin"] or 0.0; s["notional"] += r["notional"] or 0.0
    for r in rows:
        p = products[r["prod"]]
        p["value"] += r["value"]; p["cost"] += r["cost"]; p["unreal"] += r["pnl"]; p["day"] += r["day"]
        p["open"] += 1
        if r["mode"] == "fut":
            p["margin"] += r["margin"] or 0.0; p["notional"] += r["notional"] or 0.0
    for h in st["hold"].values():
        p = products[product_of(h["cls"], h["mode"]) or "other"]
        p["realized"] += h["realized"]; p["div"] += h["div"]
    for p in products.values():
        p["total"] = p["unreal"] + p["realized"] + p["div"]
        p["pnl_pct"] = p["unreal"] / p["cost"] * 100 if p["cost"] > 0 else None
    for r in rows:
        r["weight"] = r["value"] / nav * 100 if nav > 0 else None
    rows.sort(key=lambda r: -r["value"])
    unit_px = nav / st["units"] if st["units"] > 1e-9 else _START_UNIT[fccy]
    return {"nav": nav, "mv": mv, "cash": st["cash"], "invested": st["invested"], "units": st["units"],
            "nav_unit": unit_px, "pnl": nav - st["invested"],
            "pnl_pct": (nav / st["invested"] - 1) * 100 if st["invested"] > 0 else None,
            "unit_ret": (unit_px / _START_UNIT[fccy] - 1) * 100 if st["units"] > 1e-9 else None,
            "unreal": unreal, "realized": st["realized"], "dividends": st["dividends"], "fees": st["fees"],
            "income": st["income"], "day": day_pnl,
            "day_pct": day_pnl / (nav - day_pnl) * 100 if nav - day_pnl > 0 else None, "holdings": rows,
            "contrib": contrib, "products": products, "slices": slices}


def state(fid: int, q: Optional[dict] = None) -> Optional[dict]:
    f = fund(fid)
    if not f:
        return None
    q = q if q is not None else live.quotes()
    s = {"fund": f, **_value(f, _replay(transactions(fid)), q, manual_prices())}
    lv = position_levels(fid)
    for r in s["holdings"]:
        r["stop"], r["target"] = lv.get(r["hk"], (None, None))
    return s


# ---------------------------------------------------------------------------
# Rủi ro vị thế đang mở
# ---------------------------------------------------------------------------
def position_levels(fid: int) -> Dict[str, tuple]:
    return {r["hk"]: (r["stop"], r["target"])
            for r in storage.db_query("SELECT hk, stop, target FROM pf_levels WHERE fund_id=?", (fid,))}


def _prune_levels(fid: int, st: dict) -> None:
    """Vị thế đã đóng hết: bỏ cắt lỗ / chốt lời và diễn biến rủi ro cũ để lần mở sau không dùng nhầm."""
    for r in storage.db_query("SELECT hk FROM pf_levels WHERE fund_id=? UNION SELECT hk FROM pf_risk WHERE fund_id=?",
                              (fid, fid)):
        if st["hold"].get(r["hk"], {}).get("qty", 0.0) <= 1e-12:
            for table in ("pf_levels", "pf_risk"):
                storage.db_exec(f"DELETE FROM {table} WHERE fund_id=? AND hk=?", (fid, r["hk"]))


def risk_params(s: dict, r: dict, q: dict) -> dict:
    """Đầu vào của position_risk.assess cho vị thế r trong trạng thái quỹ s."""
    fut = r["mode"] == "fut"
    return {"key": r["key"], "symbol": r["symbol"], "name": r["name"], "cls": r["cls"], "unit": r["unit"],
            "side": -1 if r["side"] == "short" else 1, "qty": r["qty"], "entry": r["entry"], "price": r["price"],
            "stop": r["stop"], "target": r["target"], "fut": fut,
            "lev": max(1.0, r["entry_notional"] / r["margin"]) if fut and r["margin"] > 0 else 1.0,
            "unit_money": (r["notional"] if fut else r["value"]) / r["qty"] / r["price"],
            "value": r["value"], "cost": r["cost"], "nav": s["nav"], "fx_vnd": _fx(s["fund"]["ccy"], "VND", q),
            "fee_pct": _fee_rate(r["cls"], r["mode"], "sell")}


def position_eval(fid: int, data: dict) -> dict:
    """Đánh giá rủi ro vị thế đang mở theo giá hiện tại.

    data: hk; stop / target (có trong data thì dùng giá trị đó để thử, không có thì lấy mức đã lưu; trống = bỏ);
    save = lưu cắt lỗ / chốt lời để theo dõi (chỉ ghi trong FinWatch, không đặt lệnh trên sàn).
    """
    ctx = risk.context()
    q, s = ctx["q"], state(fid, ctx["q"])
    if not s:
        return {"ok": False, "error": "Không tìm thấy quỹ."}
    r = next((h for h in s["holdings"] if h["hk"] == str(data.get("hk") or "")), None)
    if not r:
        return {"ok": False, "error": "Vị thế này không còn mở."}
    if not r["price"]:
        return {"ok": False, "error": "Chưa có giá hiện tại của tài sản này."}
    side = -1 if r["side"] == "short" else 1
    lv = {}
    for k, name in (("stop", "Cắt lỗ"), ("target", "Chốt lời")):
        lv[k] = _num(data.get(k)) if k in data else r[k]
        if (k in data and data[k] not in (None, "") and lv[k] is None) or (lv[k] is not None and
                                                                          not (0 < lv[k] < math.inf)):
            return {"ok": False, "error": f"{name} phải là số lớn hơn 0."}
    if data.get("save"):
        px = f"giá hiện tại {position_risk._px(r['price'], 2 if r['price'] >= 10 else 4)}"
        if lv["stop"] and side * (r["price"] - lv["stop"]) <= 0:
            return {"ok": False, "error": f"Cắt lỗ phải {'thấp' if side > 0 else 'cao'} hơn {px}."}
        if lv["target"] and side * (lv["target"] - r["price"]) <= 0:
            return {"ok": False, "error": f"Chốt lời phải {'cao' if side > 0 else 'thấp'} hơn {px}."}
        storage.db_exec("INSERT INTO pf_levels (fund_id, hk, stop, target, updated_at) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(fund_id, hk) DO UPDATE SET stop=excluded.stop, target=excluded.target, "
                        "updated_at=excluded.updated_at", (fid, r["hk"], lv["stop"], lv["target"], _now()))
    ev = position_risk.assess({**risk_params(s, r, q), **lv}, ctx)
    return {**ev, "hk": r["hk"], "ccy": s["fund"]["ccy"], "mode": r["mode"], "mode_vi": r["mode_vi"], "since": r["since"],
            "price_src": r["src"], "saved": bool(data.get("save"))}


# ---------------------------------------------------------------------------
# Ghi giao dịch
# ---------------------------------------------------------------------------
def _fee_rate(cls: Optional[str], mode: str, typ: str) -> float:
    """Phí ước tính (%) mỗi chiều theo Cài đặt; bán cổ phiếu cộng thuế TNCN. Vàng / tài sản khác: 0."""
    s = risk.get_settings()
    if cls == "vn":
        return s["fee_vn"] + (risk.VN_SELL_TAX_PCT if typ == "sell" else 0.0)
    if mode == "fut":
        return s["fee_fut"]
    return s["fee_crypto"] if cls == "crypto" else 0.0


def _floor_qty(qty: float, cls: Optional[str]) -> float:
    if cls == "vn":
        return math.floor(qty / 100 + 1e-9) * 100.0
    d = {"crypto": 6, "commodity": 3}.get(cls or "", 2)
    return math.floor(qty * 10 ** d + 1e-6) / 10 ** d


def close_position(fid: int, data: dict) -> dict:
    """Đóng (tắt) một phần hoặc toàn bộ vị thế đang mở: ghi giao dịch Bán / Đóng HĐTL.

    data: hk (khoá vị thế), qty hoặc all, price (trống = giá hiện tại), fee (trống = tự tính), day, note, dry.
    Chỉ ghi sổ trong FinWatch, không gửi lệnh lên sàn.
    """
    if not fund(fid):
        return {"ok": False, "error": "Không tìm thấy quỹ."}
    pos = _replay(transactions(fid))["hold"].get(str(data.get("hk") or ""))
    if not pos or pos["qty"] <= 1e-12:
        return {"ok": False, "error": "Vị thế này không còn mở."}
    price = data.get("price")
    if _num(price) is None:
        price = _live_price(pos["key"], live.quotes())[0] if not pos["key"].startswith("X:") \
            else manual_prices().get(pos["symbol"])
        price = price or pos["last_price"]
    return add_tx(fid, {**data, "type": "sell", "symbol": pos["symbol"], "mode": pos["mode"], "side": pos["side"],
                        "qty": pos["qty"] if data.get("all") else data.get("qty"), "price": price,
                        "auto_fee": True}, pos)


def close_many(fid: int, data: dict) -> dict:
    """Đóng toàn bộ các vị thế trong danh sách hks theo giá hiện tại (dry = chỉ tính trước)."""
    dry, res = bool(data.get("dry")), []
    for hk in dict.fromkeys(str(x) for x in (data.get("hks") or [])):
        res.append({**close_position(fid, {"hk": hk, "all": True, "dry": dry, "note": "Đóng tất cả"}), "hk": hk})
    done = [r for r in res if r["ok"]]
    return {"ok": bool(done), "n": len(done), "pnl": sum(r["pnl"] for r in done), "fee": sum(r["fee"] for r in done),
            "cash_in": sum(-r["need"] for r in done),
            "errors": [r["error"] for r in res if not r["ok"]],
            "error": None if done else (res[0]["error"] if res else "Không có vị thế nào để đóng.")}


def add_tx(fid: int, data: dict, pos_meta: Optional[dict] = None) -> dict:
    """Ghi giao dịch. dry = chỉ kiểm tra và tính trước; auto_fee = phí trống thì tính theo Cài đặt;
    cash_pct = tự tính khối lượng theo % tiền mặt của quỹ; pos_meta = tài sản của vị thế đang đóng."""
    f = fund(fid)
    if not f:
        return {"ok": False, "error": "Không tìm thấy quỹ."}
    typ = str(data.get("type") or "")
    if typ not in TX_TYPES:
        return {"ok": False, "error": "Loại giao dịch không hợp lệ."}
    day = str(data.get("day") or _today())[:10]
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return {"ok": False, "error": "Ngày không hợp lệ (YYYY-MM-DD)."}
    if day > _today():
        return {"ok": False, "error": "Ngày giao dịch không được ở tương lai."}
    q = live.quotes()
    txs = transactions(fid)
    st = _replay(txs)
    row = {"fund_id": fid, "day": day, "created_at": _now(), "type": typ, "key": None, "symbol": None,
           "name": None, "cls": None, "unit": None, "accy": None, "mult": None, "qty": None, "price": None,
           "gross": None, "fee": _num(data.get("fee")) or 0.0, "amount": None, "units": None,
           "mode": None, "side": None, "lev": None,
           "note": str(data.get("note") or "").strip()[:300]}
    if row["fee"] < 0:
        return {"ok": False, "error": "Phí không được âm."}
    sym = str(data.get("symbol") or "").strip()
    if typ in _ASSET_TX or (typ == "dividend" and sym):
        if not sym:
            return {"ok": False, "error": "Nhập mã tài sản."}
        m = pos_meta or _asset_meta(sym, f["ccy"], q)
        # Mã đã có trong quỹ thì dùng lại thông tin cũ (giữ đúng đơn vị đã nhập trước đó).
        prev = next((h for h in st["hold"].values() if h["key"] == m["key"]), None)
        m = {**m, **{k: prev[k] for k in ("name", "cls", "unit", "accy", "mult")}} if prev else m
        row.update({k: m[k] for k in ("key", "symbol", "name", "cls", "unit", "accy", "mult")})
    if typ in _ASSET_TX:
        allowed = modes_for(row["cls"], row["key"])
        mode = str(data.get("mode") or "") or allowed[0]
        if typ == "bonus" and mode == "fut":
            mode = next((x for x in allowed if x != "fut"), "own")
        if mode not in allowed:
            return {"ok": False, "error": f"{CLS_VI.get(row['cls'], 'Tài sản này')} ({row['symbol']}) chỉ ghi được: "
                                          + ", ".join(MODES[x] for x in allowed) + "."}
        row["mode"] = mode
        if mode == "fut":
            row["side"] = "short" if str(data.get("side") or "") == "short" else "long"
            pos = st["hold"].get(_hkey(row["key"], "fut", row["side"]))
            if typ == "sell":
                row["lev"] = round(pos["notional"] / pos["margin"], 2) if pos and pos["margin"] > 0 else None
            else:
                lev = _num(data.get("lev"))
                if not lev or lev < 1 or lev > _MAX_LEV:
                    return {"ok": False, "error": f"Đòn bẩy HĐTL từ 1 đến {_MAX_LEV:g}."}
                row["lev"] = lev
        rate = _fee_rate(row["cls"], mode, typ) / 100 if data.get("auto_fee") and _num(data.get("fee")) is None else 0.0
        qty = _num(data.get("qty"))
        pct = _num(data.get("cash_pct"))
        if pct and typ == "buy":
            px = _num(data.get("price")) or (_live_price(row["key"], q)[0] if not row["key"].startswith("X:") else None)
            if not px or px <= 0:
                return {"ok": False, "error": "Nhập giá trước khi chọn % tiền mặt."}
            unit = px * row["mult"] * _fx(row["accy"], f["ccy"], q)
            qty = _floor_qty(max(0.0, st["cash"]) * min(pct, 100) / 100
                             / (unit * ((1 / row["lev"] if mode == "fut" else 1) + rate)), row["cls"])
            if qty <= 0:
                return {"ok": False, "error": "Tiền mặt của quỹ không đủ cho khối lượng tối thiểu."}
        if not qty or qty <= 0:
            return {"ok": False, "error": "Khối lượng phải lớn hơn 0."}
        row["qty"] = qty
        if typ == "bonus":
            row["price"], row["gross"], row["fee"] = 0.0, 0.0, 0.0
        else:
            price = _num(data.get("price"))
            if price is None and not row["key"].startswith("X:"):
                price = _live_price(row["key"], q)[0]
            if not price or price <= 0:
                return {"ok": False, "error": "Nhập giá giao dịch."}
            row["price"] = price
            row["gross"] = qty * price * row["mult"] * _fx(row["accy"], f["ccy"], q)
            row["fee"] += row["gross"] * rate
        fut = row["mode"] == "fut"
        if typ == "sell":
            have = st["hold"].get(_hkey(row["key"], row["mode"], row["side"]), {}).get("qty", 0.0)
            if qty > have + 1e-9:
                what = f"vị thế HĐTL {SIDES[row['side']]} " if fut else ""
                return {"ok": False, "error": f"Quỹ chỉ đang có {what}{have:g} {row['symbol']}."}
        need = (row["gross"] / row["lev"] if fut else row["gross"]) + row["fee"] if typ == "buy" else 0.0
        if typ == "buy" and need > st["cash"] + 1e-6 and not data.get("allow_negative"):
            if fut:
                return {"ok": False, "need_cash": need - st["cash"],
                        "error": "Tiền mặt không đủ ký quỹ + phí cho vị thế HĐTL — ghi thêm Nạp tiền hoặc giảm khối lượng."}
            return {"ok": False, "need_cash": need - st["cash"],
                    "error": "Tiền mặt của quỹ không đủ — ghi thêm giao dịch Nạp tiền trước (hoặc tích "
                             "'cho phép âm tiền' nếu mua bằng margin)."}
    else:
        amt = _num(data.get("amount"))
        if not amt or amt <= 0:
            return {"ok": False, "error": "Nhập số tiền."}
        row["amount"] = amt
        if typ in ("deposit", "withdraw"):
            if typ == "withdraw" and amt > st["cash"] + 1e-6:
                return {"ok": False, "error": "Số tiền rút lớn hơn tiền mặt của quỹ."}
            unit_px = _value(f, st, q, manual_prices())["nav_unit"]
            if unit_px <= 0:
                unit_px = _START_UNIT[f["ccy"]]
            row["units"] = amt / unit_px
    after = _replay(txs + [{**row, "id": -1}])
    info = {"qty": row["qty"], "price": row["price"], "gross": row["gross"], "fee": row["fee"],
            "need": st["cash"] - after["cash"], "cash_after": after["cash"], "symbol": row["symbol"],
            "unit": row["unit"], **{k: (after["closes"].get(-1) or {}).get(k) for k in ("pnl", "pnl_pct", "entry")}}
    if row["mode"] == "fut" and typ == "buy":
        sign = -1 if row["side"] == "short" else 1
        info.update(margin=row["gross"] / row["lev"], liq_px=row["price"] * (1 - sign / row["lev"]))
    if data.get("dry"):
        return {"ok": True, "dry": True, **info}
    cols = list(row)
    tid = storage.db_exec(f"INSERT INTO pf_tx ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          tuple(row[c] for c in cols))
    if row["key"] and row["key"].startswith("X:") and row["price"]:
        set_price(row["symbol"], row["price"])   # giá tự nhập mới nhất của tài sản ngoài danh sách
    _prune_levels(fid, after)
    snapshot_nav(fid)
    return {"ok": True, "id": tid, **info}


def delete_tx(tid: int) -> dict:
    rows = storage.db_query("SELECT fund_id FROM pf_tx WHERE id=?", (tid,))
    if not rows:
        return {"ok": False, "error": "Không tìm thấy giao dịch."}
    storage.db_exec("DELETE FROM pf_tx WHERE id=?", (tid,))
    st = _replay(transactions(rows[0]["fund_id"]))
    _prune_levels(rows[0]["fund_id"], st)
    bad = [h["symbol"] for h in st["hold"].values() if h["qty"] < -1e-9]
    snapshot_nav(rows[0]["fund_id"])
    if bad:  # xoá lệnh mua làm lệnh bán phía sau vượt số đang có — vẫn xoá nhưng báo để sửa
        return {"ok": True, "warning": f"Khối lượng âm sau khi xoá: {', '.join(bad)} — kiểm tra lại giao dịch bán."}
    return {"ok": True}


# ---------------------------------------------------------------------------
# Lịch sử NAV
# ---------------------------------------------------------------------------
def snapshot_nav(fid: Optional[int] = None) -> None:
    """Lưu NAV hôm nay (ghi đè trong ngày) cho một quỹ hoặc tất cả."""
    q = live.quotes()
    for f in ([fund(fid)] if fid else funds()):
        if not f:
            continue
        s = state(f["id"], q)
        bench = (q.get(f["bench"]) or {}).get("price") if f.get("bench") else None
        storage.db_exec(
            "INSERT INTO pf_nav (fund_id, day, nav, cash, invested, units, bench) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(fund_id, day) DO UPDATE SET nav=excluded.nav, cash=excluded.cash, "
            "invested=excluded.invested, units=excluded.units, bench=excluded.bench",
            (f["id"], _today(), s["nav"], s["cash"], s["invested"], s["units"], bench))


def history(fid: int, days: int = 400) -> List[dict]:
    since = (datetime.now(VN_TZ).date() - timedelta(days=days)).isoformat()
    return storage.db_query("SELECT day, nav, invested, units, bench FROM pf_nav WHERE fund_id=? AND day>=? "
                            "ORDER BY day", (fid, since))


# ---------------------------------------------------------------------------
# Dữ liệu cho giao diện / Telegram
# ---------------------------------------------------------------------------
def _alloc(rows: List[dict], cash: float, nav: float) -> List[dict]:
    by: Dict[str, float] = {}
    for r in rows:
        by[r["cls"]] = by.get(r["cls"], 0) + r["value"]
    if cash > 0:
        by["cash"] = cash
    return [{"cls": k, "label": CLS_VI.get(k, k), "value": v, "pct": v / nav * 100 if nav > 0 else 0}
            for k, v in sorted(by.items(), key=lambda x: -x[1])]


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


def evaluate(s: dict, hist: List[dict], bench_ret: Optional[float]) -> dict:
    """Chỉ số đánh giá danh mục (mô tả dữ liệu quá khứ, không phải khuyến nghị).

    Chuỗi NAV/ccq theo ngày -> lợi nhuận, biến động năm hoá, sụt giảm tối đa, tỷ số lợi nhuận/biến động, beta;
    tỷ trọng nắm giữ -> mức tập trung (số mã hiệu dụng = 1/HHI); giá trị đang lãi -> chất lượng chọn mã.
    Điểm 0–100 cho biểu đồ radar; None = chưa đủ dữ liệu.
    """
    u = [h["units"] and h["nav"] / h["units"] for h in hist]
    pts = [(h["day"], x, h.get("bench")) for h, x in zip(hist, u) if x]
    ret = (pts[-1][1] / pts[0][1] - 1) * 100 if len(pts) >= 2 else s.get("unit_ret")
    rets = [b[1] / a[1] - 1 for a, b in zip(pts, pts[1:])]
    vol = None
    if len(rets) >= 5:
        m = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1) * 252) * 100
    mdd, peak, dd_now = 0.0, None, 0.0
    for _, x, _ in pts:
        peak = x if peak is None or x > peak else peak
        dd_now = (x / peak - 1) * 100
        mdd = min(mdd, dd_now)
    beta = None
    pairs = [(b[1] / a[1] - 1, b[2] / a[2] - 1) for a, b in zip(pts, pts[1:]) if a[2] and b[2]]
    if len(pairs) >= 10:
        mx = sum(p[1] for p in pairs) / len(pairs)
        var = sum((p[1] - mx) ** 2 for p in pairs)
        if var > 0:
            my = sum(p[0] for p in pairs) / len(pairs)
            beta = sum((p[0] - my) * (p[1] - mx) for p in pairs) / var
    days = 0
    if len(pts) >= 2:
        days = (datetime.fromisoformat(pts[-1][0]) - datetime.fromisoformat(pts[0][0])).days
    ann = ((1 + ret / 100) ** (365 / days) - 1) * 100 if ret is not None and days >= 90 and ret > -100 else None
    ratio = (ann if ann is not None else ret) / vol if vol and ret is not None else None
    hs = [h for h in s["holdings"] if h["value"] > 0]
    mv = sum(h["value"] for h in hs)
    hhi = sum((h["value"] / mv) ** 2 for h in hs) if mv > 0 else None
    eff_n = 1 / hhi if hhi else None
    top = max((h["weight"] or 0) for h in hs) if hs else None
    top3 = sum(sorted(((h["weight"] or 0) for h in hs), reverse=True)[:3]) if hs else None
    win_val = sum(h["value"] for h in hs if h["pnl"] > 0)
    win = win_val / mv * 100 if mv > 0 else None
    cash_pct = s["cash"] / s["nav"] * 100 if s["nav"] > 0 else None
    alpha = ret - bench_ret if ret is not None and bench_ret is not None else None
    scores = {
        "perf": _clamp(50 + 2.5 * s["pnl_pct"]) if s.get("pnl_pct") is not None else None,
        "alpha": _clamp(50 + 5 * alpha) if alpha is not None else None,
        "stable": _clamp(100 - 2 * vol) if vol is not None else None,
        "dd": _clamp(100 + 3 * mdd) if len(pts) >= 2 else None,
        "div": _clamp((eff_n - 1) / 9 * 100) if eff_n else None,
        "pick": win,
    }
    return {"ret": ret, "ann": ann, "vol": vol, "mdd": mdd if len(pts) >= 2 else None, "dd_now": dd_now if pts else None,
            "ratio": ratio, "beta": beta, "alpha": alpha, "eff_n": eff_n, "n": len(hs), "top": top, "top3": top3,
            "win": win, "cash_pct": cash_pct, "days": days, "obs": len(pts), "scores": scores}


def overview() -> dict:
    """Tổng quan mọi quỹ (quy đổi VND) + chi tiết từng quỹ."""
    q = live.quotes()
    out, tot = [], {"nav": 0.0, "invested": 0.0, "day": 0.0, "pnl": 0.0}
    for f in funds():
        s = state(f["id"], q)
        to_vnd = _fx(f["ccy"], "VND", q)
        for k in tot:
            tot[k] += (s[k] or 0) * to_vnd
        hist = [h for h in history(f["id"]) if h["day"] != _today()]
        if s["units"] > 1e-9:   # điểm hôm nay luôn theo giá trực tiếp
            hist.append({"day": _today(), "nav": s["nav"], "invested": s["invested"], "units": s["units"],
                         "bench": (q.get(f["bench"]) or {}).get("price") if f.get("bench") else None})
        bench_ret = None
        if f.get("bench") and hist and hist[0]["day"] < _today():
            b0 = next((h["bench"] for h in hist if h["bench"]), None)
            b1 = (q.get(f["bench"]) or {}).get("price")
            bench_ret = (b1 / b0 - 1) * 100 if b0 and b1 else None
        txs = transactions(f["id"])
        rp = _replay(txs)
        flows, closes = rp["flows"], rp["closes"]
        out.append({**s, "eval": evaluate(s, hist, bench_ret), "alloc": _alloc(s["holdings"], s["cash"], s["nav"]), "to_vnd": to_vnd,
                    "bench_name": BENCH_NAMES.get(f.get("bench") or "", f.get("bench")), "bench_ret": bench_ret,
                    "since": hist[0]["day"] if hist else None,
                    "history": [{"d": h["day"], "nav": h["nav"], "inv": h["invested"],
                                 "u": h["nav"] / h["units"] if h["units"] else None, "b": h["bench"]} for h in hist],
                    "tx": [{**t, **(closes.get(t["id"]) or {}), "type_vi": TX_TYPES.get(t["type"], t["type"]), "mode_vi": mode_label(t),
                            "prod": product_of(t["cls"], t.get("mode") or (modes_for(t["cls"], t["key"])[0]
                                                                           if t["cls"] else None)),
                            "m": (t.get("mode") or modes_for(t["cls"], t["key"])[0]) if t["cls"] else None,
                            "cash": flows.get(t["id"])} for t in txs[::-1][:200]]})
    tot["pnl_pct"] = (tot["nav"] / tot["invested"] - 1) * 100 if tot["invested"] > 0 else None
    tot["day_pct"] = tot["day"] / (tot["nav"] - tot["day"]) * 100 if tot["nav"] - tot["day"] > 0 else None
    return {"funds": out, "total": tot, "usdvnd": risk.usdvnd(q), "tx_types": TX_TYPES, "modes": MODES,
            "products": PRODUCTS,
            "benches": BENCH_NAMES, "updated": _now()}


def _fmt(v: Optional[float], ccy: str) -> str:
    if v is None:
        return "—"
    if ccy == "USD":
        return f"{v:,.2f} USD"
    return f"{v:,.0f} ₫".replace(",", ".")


def telegram_summary() -> str:
    from . import notifier  # import muộn
    esc = notifier._esc
    o = overview()
    if not o["funds"]:
        return "Chưa có quỹ nào. Tạo quỹ ở tab <b>Danh mục</b> trên trang web."
    t = o["total"]
    lines = ["💼 <b>DANH MỤC ĐẦU TƯ</b>",
             f"Tổng NAV: <b>{esc(_fmt(t['nav'], 'VND'))}</b> · lãi/lỗ {esc(_fmt(t['pnl'], 'VND'))}"
             + (f" ({t['pnl_pct']:+.2f}%)" if t["pnl_pct"] is not None else "")
             + (f" · hôm nay {t['day_pct']:+.2f}%" if t["day_pct"] is not None else "")]
    for f in o["funds"]:
        c = f["fund"]["ccy"]
        lines.append(f"\n<b>{esc(f['fund']['name'])}</b>" + (f" · {esc(f['fund']['broker'])}" if f['fund']['broker'] else ""))
        lines.append(f"NAV {esc(_fmt(f['nav'], c))} · tiền mặt {esc(_fmt(f['cash'], c))}"
                     + (f" · lãi/lỗ {f['pnl_pct']:+.2f}%" if f["pnl_pct"] is not None else "")
                     + (f" · NAV/ccq {f['unit_ret']:+.2f}%" if f["unit_ret"] is not None else "")
                     + (f" (so {esc(f['bench_name'])} {f['bench_ret']:+.2f}%)" if f["bench_ret"] is not None else ""))
        for h in f["holdings"][:8]:
            pct = f" {h['pnl_pct']:+.1f}%" if h["pnl_pct"] is not None else ""
            lines.append(f"• {esc(h['symbol'])}: {h['weight']:.1f}% · {'🟢' if h['pnl'] >= 0 else '🔴'}{pct}"
                         if h["weight"] is not None else f"• {esc(h['symbol'])}")
    return "\n".join(lines)
