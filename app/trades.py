"""Nhật ký lệnh + theo dõi lệnh đang mở.

- Lưu mỗi lệnh kèm điểm rủi ro lúc vào (bảng `trades`).
- Mỗi chu kỳ (mặc định 2 phút) đánh giá lại rủi ro các lệnh đang mở theo dữ liệu mới nhất, tính
  lãi/lỗ theo giá trực tiếp và phát cảnh báo khi:
    • giá chạm cắt lỗ / chốt lời, hoặc tiến sát cắt lỗ (còn ≤ 25% khoảng cắt lỗ);
    • điểm rủi ro thị trường vào vùng Cao (≥ 60) hoặc tăng ≥ 15 điểm so với lần báo trước;
    • có tin ảnh hưởng Cao, đi ngược chiều lệnh, đăng trong 3 giờ gần nhất;
    • lệnh dùng margin: giá còn ≤ 3% tới ngưỡng call, đã bị call margin, hoặc chạm ngưỡng bán giải chấp /
      thanh lý (lãi/lỗ đã trừ lãi vay margin tích luỹ).
- Cảnh báo hiện trên giao diện (nhật ký lệnh + ô Cảnh báo quan trọng) và gửi Telegram nếu đã cấu hình
  (chống trùng qua bảng `notifications`).
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from . import live, notifier, risk, storage
from .config import DASHBOARD_URL, TELEGRAM_BATCH_MINUTES

VN_TZ = timezone(timedelta(hours=7))
_MAX_ALERTS = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fmt(v: Optional[float], dec: int) -> str:
    return "—" if v is None else f"{v:,.{dec}f}"


def _vn(ts: Optional[str]) -> str:
    if not ts:
        return "—"
    return datetime.fromisoformat(ts).astimezone(VN_TZ).strftime("%H:%M %d/%m")


# ---------------------------------------------------------------------------
# Lưu / đọc
# ---------------------------------------------------------------------------
def create(ev: dict, note: str = "", source: str = "web") -> int:
    """Lưu lệnh vừa đánh giá (ev = kết quả risk.evaluate đã ok)."""
    return storage.db_exec(
        """INSERT INTO trades (created_at, source, key, symbol, name, cls, side, entry, stop, target, qty, note,
                               status, risk_entry, risk_now, level_now, eval_json, alerts, alert_score, leverage,
                               margin_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'open', ?,?,?,?, '[]', ?, ?, ?)""",
        (_now(), source, ev["key"], ev["symbol"], ev["name"], ev["cls"], ev["side"], ev["entry"], ev["stop"],
         ev["target"], ev["qty"], (note or "")[:300], ev["score"], ev["score"], ev["level"],
         json.dumps(ev, ensure_ascii=False), ev["market_score"], ev.get("leverage") or 1.0,
         json.dumps(ev["margin"]["cfg"]) if ev.get("margin") else None))


def get(tid: int) -> Optional[dict]:
    rows = storage.db_query("SELECT * FROM trades WHERE id=?", (tid,))
    return rows[0] if rows else None


def list_trades(status: str, limit: int = 50) -> List[dict]:
    order = "created_at DESC" if status == "open" else "closed_at DESC"
    return storage.db_query(f"SELECT * FROM trades WHERE status=? ORDER BY {order} LIMIT ?", (status, limit))


def open_count(key: str) -> int:
    return storage.db_query("SELECT COUNT(*) AS n FROM trades WHERE status='open' AND key=?", (key,))[0]["n"]


def close(tid: int, price: Optional[float] = None) -> dict:
    t = get(tid)
    if not t:
        return {"ok": False, "error": f"Không có lệnh #{tid}"}
    if t["status"] != "open":
        return {"ok": False, "error": f"Lệnh #{tid} đã đóng"}
    if price is None:
        q = live.quotes()
        a = risk.asset_info(t["key"], q)
        p = (q.get(t["key"]) or {}).get("price")
        if not p or not a:
            return {"ok": False, "error": "Chưa có giá hiện tại — hãy nhập giá đóng lệnh"}
        price = p * a["scale"]
    if price <= 0:
        return {"ok": False, "error": "Giá đóng lệnh phải lớn hơn 0"}
    storage.db_exec("UPDATE trades SET status='closed', close_price=?, closed_at=? WHERE id=?", (price, _now(), tid))
    return {"ok": True, "id": tid, "price": price}


def update(tid: int, stop=None, target=None) -> dict:
    """Cập nhật cắt lỗ / chốt lời của lệnh đang mở (vd áp dụng gợi ý dời cắt lỗ).
    Kiểm tra theo GIÁ HIỆN TẠI: lệnh MUA — cắt lỗ < giá hiện tại < chốt lời (BÁN ngược lại)."""
    t = get(tid)
    if not t:
        return {"ok": False, "error": f"Không có lệnh #{tid}"}
    if t["status"] != "open":
        return {"ok": False, "error": f"Lệnh #{tid} đã đóng"}
    stop, target = risk._f(stop), risk._f(target)
    if stop is None and target is None:
        return {"ok": False, "error": "Nhập cắt lỗ và/hoặc chốt lời mới"}
    q = live.quotes()
    a = risk.asset_info(t["key"], q)
    p = (q.get(t["key"]) or {}).get("price")
    price = p * a["scale"] if (p and a) else None
    s = 1 if t["side"] == "buy" else -1
    if price is not None:
        if stop is not None and (stop <= 0 or s * (price - stop) <= 0):
            return {"ok": False, "error": f"Cắt lỗ phải {'thấp' if s > 0 else 'cao'} hơn giá hiện tại "
                                          f"{_fmt(price, a['dec'])}"}
        if target is not None and (target <= 0 or s * (target - price) <= 0):
            return {"ok": False, "error": f"Chốt lời phải {'cao' if s > 0 else 'thấp'} hơn giá hiện tại "
                                          f"{_fmt(price, a['dec'])}"}
    new_stop = stop if stop is not None else t["stop"]
    new_target = target if target is not None else t["target"]
    note = []
    if stop is not None:
        note.append(f"cắt lỗ {_fmt(t['stop'], a['dec'] if a else 2)} → {_fmt(stop, a['dec'] if a else 2)}")
    if target is not None:
        note.append(f"chốt lời {_fmt(t['target'], a['dec'] if a else 2)} → {_fmt(target, a['dec'] if a else 2)}")
    alerts = json.loads(t["alerts"] or "[]")
    alerts.append({"key": f"trade:{tid}:edit:{_now()}", "ts": _now(), "level": "TIN",
                   "text": "Đã cập nhật " + ", ".join(note)})
    storage.db_exec("UPDATE trades SET stop=?, target=?, alerts=? WHERE id=?",
                    (new_stop, new_target, json.dumps(alerts[-_MAX_ALERTS:], ensure_ascii=False), tid))
    return {"ok": True, "id": tid, "stop": new_stop, "target": new_target}


def suggestion(t: dict) -> Optional[dict]:
    """Gợi ý dời cắt lỗ / chốt lời của lệnh đang mở từ lần đánh giá gần nhất (trades.monitor)."""
    try:
        ev = json.loads(t.get("eval_json") or "{}")
    except ValueError:
        return None
    pos = (ev.get("levels") or {}).get("position")
    if pos:  # so với cắt lỗ / chốt lời HIỆN TẠI (người dùng có thể vừa áp dụng gợi ý)
        s = 1 if t["side"] == "buy" else -1
        pos = {**pos, "changed": t["stop"] is None or s * (pos["stop"] - t["stop"]) > 1e-9,
               "target_changed": bool(pos.get("target_changed")) and abs((t["target"] or 0) - pos["target"]) > 1e-9}
    return pos


# ---------------------------------------------------------------------------
# Lãi / lỗ
# ---------------------------------------------------------------------------
def _to_vnd(t: dict, q: dict) -> float:
    a = risk.asset_info(t["key"], q) or {"mult": 1, "ccy": "VND"}
    return a["mult"] * (risk.usdvnd(q) if a["ccy"] == "USD" else 1.0)


def _lev(t: dict) -> float:
    return t.get("leverage") or 1.0


def margin_cfg(t: dict, settings: Optional[dict] = None) -> Optional[dict]:
    """Cấu hình margin đã lưu cùng lệnh (sàn + thông số); lệnh cũ chỉ có đòn bẩy -> mặc định của sàn."""
    if _lev(t) <= 1:
        return None
    try:
        cfg = json.loads(t.get("margin_json") or "null")
    except ValueError:
        cfg = None
    if not cfg:
        venue = "ssi" if t["cls"] == "vn" else ("binance_futures" if t["cls"] == "crypto" else "custom")
        cfg = {"venue": venue, **risk.venue_defaults(venue, t["symbol"], settings or risk.get_settings(),
                                                    1 if t["side"] == "buy" else -1)}
    return cfg


def _interest(t: dict, to_vnd: float, cfg: Optional[dict]) -> float:
    """Chi phí margin tích luỹ (₫: lãi vay, hoặc funding với Binance Futures) từ lúc vào tới lúc đóng
    (hoặc hiện tại)."""
    if not cfg or not t["qty"]:
        return 0.0
    end = datetime.fromisoformat(t["closed_at"]) if t.get("closed_at") else datetime.now(timezone.utc)
    days = max(0.0, (end - datetime.fromisoformat(t["created_at"])).total_seconds() / 86400)
    return (risk.margin_cost_day(cfg, t["entry"] * to_vnd * t["qty"], _lev(t)) or 0.0) * days


def _pnl(t: dict, price: Optional[float], to_vnd: float, cfg: Optional[dict] = None) -> dict:
    """Lãi/lỗ: pct theo giá; roe = % trên vốn tự có (× đòn bẩy); vnd đã trừ chi phí margin."""
    if price is None or not t["entry"]:
        return {"pct": None, "vnd": None, "roe": None, "interest": 0.0}
    s = 1 if t["side"] == "buy" else -1
    pct = s * (price - t["entry"]) / t["entry"] * 100
    interest = _interest(t, to_vnd, cfg)
    gross = s * (price - t["entry"]) * to_vnd * t["qty"] if t["qty"] else None
    equity = t["entry"] * to_vnd * t["qty"] / _lev(t) if t["qty"] else None
    vnd = gross - interest if gross is not None else None
    return {"pct": pct, "vnd": vnd, "interest": interest,
            "roe": vnd / equity * 100 if (vnd is not None and equity) else pct * _lev(t)}


def journal_view() -> dict:
    """Dữ liệu nhật ký cho giao diện: lệnh mở (lãi/lỗ theo giá hiện tại) + lệnh đã đóng gần đây."""
    q = live.quotes()
    settings = risk.get_settings()
    out_open, out_closed = [], []
    for t in list_trades("open"):
        a = risk.asset_info(t["key"], q)
        scale, dec = (a["scale"], a["dec"]) if a else (1, 2)
        p = (q.get(t["key"]) or {}).get("price")
        price = p * scale if p else None
        to_vnd = _to_vnd(t, q)
        cfg = margin_cfg(t, settings)
        out_open.append({**t, "dec": dec, "scale": scale, "to_vnd": to_vnd, "price": price, "lev": _lev(t),
                         "mcfg": cfg, "pnl": _pnl(t, price, to_vnd, cfg), "unit": a["unit"] if a else "",
                         "now_class": risk.level_of(t["risk_now"] or 0)[1],
                         "entry_class": risk.level_of(t["risk_entry"] or 0)[1],
                         "alerts": json.loads(t["alerts"] or "[]")[-3:][::-1], "created_vn": _vn(t["created_at"]),
                         "sugg": suggestion(t), "margin": margin_view(t, price, cfg, to_vnd)})
    for t in list_trades("closed", 20):
        a = risk.asset_info(t["key"], q)
        out_closed.append({**t, "dec": a["dec"] if a else 2, "lev": _lev(t),
                           "pnl": _pnl(t, t["close_price"], _to_vnd(t, q), margin_cfg(t, settings)),
                           "created_vn": _vn(t["created_at"]), "closed_vn": _vn(t["closed_at"]),
                           "entry_class": risk.level_of(t["risk_entry"] or 0)[1]})
    loans = [t["margin"] for t in out_open if t["margin"]]
    return {"open": out_open, "closed": out_closed,
            "realized": sum(t["pnl"]["vnd"] or 0 for t in out_closed),
            "floating": sum(t["pnl"]["vnd"] or 0 for t in out_open),
            "loan_total": sum(m["loan"] or 0 for m in loans),
            "interest_total": sum(t["pnl"]["interest"] for t in out_open),
            "n_call": sum(1 for m in loans if m["state"] in ("call", "force")),
            "settings": settings}


def margin_view(t: dict, price: Optional[float], cfg: Optional[dict], to_vnd: float) -> Optional[dict]:
    """Margin của lệnh đang mở cho nhật ký (theo sàn của lệnh): ngưỡng call / xử lý, chỉ số ký quỹ theo
    giá hiện tại và trạng thái (ok / near / call / force)."""
    lev = _lev(t)
    if not cfg:
        return None
    s = 1 if t["side"] == "buy" else -1
    ratio = risk.margin_ratio(t["entry"], s, lev, cfg, price) if price else None
    call, force = risk.margin_levels(t["entry"], s, lev, cfg)
    loan = t["entry"] * to_vnd * t["qty"] * (1 - 1 / lev) if (t["qty"] and cfg["venue"] != "binance_futures") else None
    state = "ok"
    if price and force is not None and s * (price - force) <= 0:
        state = "force"
    elif price and call is not None and s * (price - call) <= 0:
        state = "call"
    elif price and call is not None and abs(price - call) / price * 100 <= 3:
        state = "near"
    return {"lev": lev, "ratio": ratio, "call": call, "force": force, "loan": loan, "state": state,
            "venue": cfg["venue"], "venue_label": risk.VENUES[cfg["venue"]], **risk.margin_desc(cfg)}


def recent_alerts(hours: float = 24) -> List[dict]:
    """Cảnh báo của các lệnh đang mở trong N giờ gần nhất (cho ô Cảnh báo quan trọng ở Tổng quan)."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for t in list_trades("open"):
        for al in json.loads(t["alerts"] or "[]"):
            if datetime.fromisoformat(al["ts"]) >= since:
                out.append({**al, "trade_id": t["id"], "symbol": t["symbol"], "side": t["side"]})
    return sorted(out, key=lambda x: x["ts"], reverse=True)


# ---------------------------------------------------------------------------
# Theo dõi lệnh đang mở
# ---------------------------------------------------------------------------
def _alert_key(tid: int, kind: str, extra: str = "") -> str:
    return f"trade:{tid}:{kind}:{hashlib.sha1(extra.encode()).hexdigest()[:10] if extra else ''}"


def monitor() -> dict:
    opened = list_trades("open", 200)
    if not opened:
        return {"checked": 0, "alerts": 0}
    ctx = risk.context()
    q = ctx["q"]
    new_alerts = 0
    settings = risk.get_settings()
    for t in opened:
        cfg = margin_cfg(t, settings) or {}
        ev = risk.evaluate({"key": t["key"], "side": t["side"], "entry": t["entry"], "stop": t["stop"],
                            "target": t["target"], "qty": t["qty"], "position": True, "leverage": _lev(t),
                            "venue": cfg.get("venue"), "m_call": cfg.get("call"), "m_force": cfg.get("force"),
                            "m_rate": cfg.get("rate"), "opened_at": t["created_at"]}, ctx)
        if not ev.get("ok"):
            continue
        a = risk.asset_info(t["key"], q)
        price = ev["price"]
        pnl = _pnl(t, price, _to_vnd(t, q), cfg or None)
        s = 1 if t["side"] == "buy" else -1
        found = []  # (khoá chống trùng, mức, nội dung)
        if t["stop"]:
            if s * (price - t["stop"]) <= 0:
                found.append((_alert_key(t["id"], "stop"), "KHẨN",
                              f"Giá {_fmt(price, a['dec'])} đã chạm cắt lỗ {_fmt(t['stop'], a['dec'])}"))
            elif abs(price - t["stop"]) <= 0.25 * abs(t["entry"] - t["stop"]):
                day = datetime.now(VN_TZ).strftime("%Y%m%d")
                found.append((_alert_key(t["id"], "near", day), "CHÚ Ý",
                              f"Giá {_fmt(price, a['dec'])} tiến sát cắt lỗ {_fmt(t['stop'], a['dec'])}"))
        if t["target"] and s * (price - t["target"]) >= 0:
            found.append((_alert_key(t["id"], "target"), "TIN",
                          f"Giá {_fmt(price, a['dec'])} đã đạt chốt lời {_fmt(t['target'], a['dec'])}"))
        m = ev.get("margin")
        if m:
            day = datetime.now(VN_TZ).strftime("%Y%m%d")
            ratio = (f" ({m['ratio_label']} {m['ratio_now']:.2f}{m['ratio_unit']})"
                     if m["ratio_now"] is not None else "")
            if m["force_price"] is not None and s * (price - m["force_price"]) <= 0:
                found.append((_alert_key(t["id"], "force", day), "KHẨN",
                              f"Giá {_fmt(price, a['dec'])} chạm ngưỡng {m['force_label'].lower()} "
                              f"{_fmt(m['force_price'], a['dec'])}{ratio} — vị thế có thể bị xử lý"))
            elif m["call_price"] is not None and s * (price - m["call_price"]) <= 0:
                found.append((_alert_key(t["id"], "call", day), "KHẨN",
                              f"{m['call_label']}: giá {_fmt(price, a['dec'])} đã qua ngưỡng "
                              f"{_fmt(m['call_price'], a['dec'])}{ratio} — nộp thêm tiền hoặc giảm vị thế"))
            elif m["call_dist_pct"] is not None and m["call_dist_pct"] <= 3:
                found.append((_alert_key(t["id"], "mnear", day), "CHÚ Ý",
                              f"Giá {_fmt(price, a['dec'])} còn {m['call_dist_pct']:.1f}% tới ngưỡng "
                              f"{m['call_label'].lower()} {_fmt(m['call_price'], a['dec'])}{ratio}"))
        base = t["alert_score"] if t["alert_score"] is not None else (t["risk_entry"] or 0)
        new_base = base
        if (ev["market_score"] >= 60 > base) or ev["market_score"] - base >= 15:
            found.append((_alert_key(t["id"], "risk", str(ev["market_score"])), "CHÚ Ý",
                          f"Rủi ro thị trường tăng {base} → {ev['market_score']} ({ev['market_level']}): "
                          + ", ".join(ev["top_risks"] or ["nhiều yếu tố"])))
            new_base = ev["market_score"]
        elif ev["market_score"] < base - 15:
            new_base = ev["market_score"]  # rủi ro đã giảm hẳn -> hạ mốc để lần tăng sau vẫn được báo
        pos = (ev.get("levels") or {}).get("position")
        if pos and pos["changed"] and pos["stop_action"] != "Giữ nguyên cắt lỗ":
            found.append((_alert_key(t["id"], "trail", f"{pos['stop']:.6f}"), "TIN",
                          f"Gợi ý: {pos['stop_action'][:1].lower() + pos['stop_action'][1:]} → "
                          f"{_fmt(pos['stop'], a['dec'])} "
                          f"({pos['stop_reason']})"))
        if pos and pos.get("target_changed") and t["target"] and s * (price - t["target"]) >= 0:
            found.append((_alert_key(t["id"], "tgt", f"{pos['target']:.6f}"), "TIN",
                          f"Gợi ý mục tiêu chốt lời kế tiếp {_fmt(pos['target'], a['dec'])} ({pos['target_reason']})"))
        for n in ev["news"]:
            against = {"Tích cực": -1, "Tiêu cực": 1}.get(n["direction"], 0) * s > 0
            if against and n["impact"] == "Cao" and n["age"] is not None and n["age"] <= 3:
                found.append((_alert_key(t["id"], "news", n["link"]), "CHÚ Ý", f"Tin bất lợi: {n['title']}"))

        alerts = json.loads(t["alerts"] or "[]")
        have = {al["key"] for al in alerts}
        fresh = [f for f in found if f[0] not in have]
        for key, level, text in fresh:
            alerts.append({"key": key, "ts": _now(), "level": level, "text": text})
        storage.db_exec("UPDATE trades SET risk_now=?, level_now=?, eval_json=?, alerts=?, alert_score=? WHERE id=?",
                        (ev["score"], ev["level"], json.dumps(ev, ensure_ascii=False),
                         json.dumps(alerts[-_MAX_ALERTS:], ensure_ascii=False), new_base, t["id"]))
        if fresh:
            new_alerts += len(fresh)
            _notify(t, a, price, pnl, ev, fresh)
    return {"checked": len(opened), "alerts": new_alerts}


def _notify(t: dict, a: dict, price: float, pnl: dict, ev: dict, fresh: List[tuple]) -> None:
    if not notifier.status().get("enabled"):
        return
    keys = set(storage.filter_unsent([k for k, _, _ in fresh]))
    items = [f for f in fresh if f[0] in keys]
    if TELEGRAM_BATCH_MINUTES > 0:
        # Chế độ gom theo giờ: chỉ cảnh báo KHẨN (chạm cắt lỗ) gửi ngay; còn lại vào bản tổng hợp giờ.
        items = [f for f in items if f[1] == "KHẨN"]
    if not items:
        return
    icon = {"KHẨN": "🚨", "CHÚ Ý": "⚠️", "TIN": "🎯"}
    lines = [f"<b>Lệnh #{t['id']} · {'MUA' if t['side'] == 'buy' else 'BÁN'} {notifier._esc(t['symbol'])}</b>"]
    lines += [f"{icon.get(lv, '•')} {notifier._esc(text)}" for _, lv, text in items]
    pl = ""
    if pnl["pct"] is not None:
        pl = f" · lãi/lỗ {pnl['pct']:+.2f}%" + (f" ({pnl['vnd']:+,.0f} ₫)" if pnl["vnd"] is not None else "")
    lines.append(f"Giá {_fmt(price, a['dec'])} {notifier._esc(a['unit'])}{pl}")
    if ev.get("margin"):
        m = ev["margin"]
        lines.append(f"{notifier._esc(m['venue_label'])} {m['leverage']:.2f}x · {notifier._esc(m['call_label'])} {_fmt(m['call_price'], a['dec'])}"
                     f" · {notifier._esc(m['force_label'])} {_fmt(m['force_price'], a['dec'])}")
    lines.append(f"Rủi ro hiện tại: <b>{ev['score']}/100 ({ev['level']})</b>")
    lines.append(f"{DASHBOARD_URL}/#lenh")
    if notifier.send_message("\n".join(lines)).get("ok"):
        storage.mark_sent([k for k, _, _ in items], _now())
