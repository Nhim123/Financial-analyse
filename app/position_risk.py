"""Rủi ro của một vị thế ĐANG MỞ tại thời điểm hiện tại (bấm vào vị thế ở màn Danh mục).

Khác với risk.evaluate (chấm một lệnh sắp vào, tính từ giá vào), phần này tính từ GIÁ HIỆN TẠI:
  - Điểm 0–100 = yếu tố thị trường theo chiều vị thế (cùng bộ yếu tố với Đánh giá lệnh)
    + 8 điểm mỗi kiểm tra vi phạm, + 3 điểm mỗi kiểm tra cần chú ý + phần cộng theo đòn bẩy thực tế.
  - Kiểm tra vị thế: cắt lỗ / chốt lời, số tiền còn có thể mất so với NAV quỹ, tỷ trọng, khoảng cách tới
    giá thanh lý. Giới hạn % lấy từ Cài đặt, quy mô vốn là NAV của quỹ.
  - Thang giá: tại mỗi mốc (cắt lỗ, chốt lời, hoà vốn, thanh lý, ±1/±2 ATR) còn lãi / lỗ bao nhiêu sau phí đóng.
Mô tả số liệu để tham khảo, KHÔNG phải khuyến nghị mua / bán hay giữ / đóng vị thế.
"""
import math
from typing import List, Optional

from . import levels, risk

DISCLAIMER = "Đánh giá định lượng từ dữ liệu hiện có để tham khảo, không phải khuyến nghị đầu tư."


_MOMENTUM = "Nhịp giá hiện tại"


def _px(v: float, dec: int) -> str:
    """Giá kiểu Việt Nam như bảng danh mục: 1.950,5"""
    return f"{v:,.{dec}f}".translate(str.maketrans(",.", ".,"))


def _momentum(a: dict, side: int, q: dict) -> dict:
    """Nhịp giá trong ngày so với chiều vị thế."""
    c, vol = q.get("chg") or 0.0, a["vol"]
    fit = side * c / vol
    score = 45 - risk._clamp(fit, -1.5, 1.0) * 22 + risk._clamp(abs(c) / vol - 1, 0, 2) * 10
    notes = [f"{'24h' if a['cls'] == 'crypto' else 'Trong phiên'} {c:+.2f}% (biến động ngày điển hình ~{vol:g}%)",
             "đi ngược chiều vị thế" if fit < -0.15 else ("thuận chiều vị thế" if fit > 0.15 else "gần như đi ngang")]
    if a["cls"] == "vn" and q.get("floor") and q["price"] <= q["floor"] * 1.005:
        score += 20
        notes.append("giá ở vùng sàn, khó bán ra")
    if not q.get("live"):
        notes.append("thị trường đang nghỉ, dùng giá phiên gần nhất")
    return risk._factor(_MOMENTUM, score, 15, "; ".join(notes))


def _references(a: dict, side: int, entry: float, price: float, atr: float, lv: Optional[dict],
                breakeven: float) -> dict:
    """Mức cắt lỗ / chốt lời tham chiếu còn hợp lệ so với giá hiện tại."""
    dec = a["dec"]

    def rnd(v):
        return levels.tick_round(a["key"], v, dec, side > 0)

    stops = [(f"{m:g}×ATR".replace(".", ","), rnd(price - side * m * atr)) for m in (1.5, 2.5)]
    if side * (price - breakeven) > 0.5 * atr:
        stops.append(("Hoà vốn", levels.tick_round(a["key"], breakeven, dec, side < 0)))
    for x in ((lv or {}).get("supports" if side > 0 else "resistances") or [])[:3]:
        p = rnd(x - side * 0.25 * atr)
        if 0.5 * atr < side * (price - p) < 6 * atr:
            stops.append((f"{'Dưới hỗ trợ' if side > 0 else 'Trên kháng cự'} {_px(x, dec)}", p))
            break
    targets = [(f"+{m}×ATR" if side > 0 else f"−{m}×ATR", rnd(price + side * m * atr)) for m in (2, 4)]
    for x in ((lv or {}).get("resistances" if side > 0 else "supports") or [])[:3]:
        p = rnd(x - side * 0.1 * atr)
        if 0.5 * atr < side * (p - price) < 8 * atr:
            targets.append((f"{'Trước kháng cự' if side > 0 else 'Trước hỗ trợ'} {_px(x, dec)}", p))
            break
    return {"stops": [{"label": lb, "value": v} for lb, v in stops if v > 0],
            "targets": [{"label": lb, "value": v} for lb, v in targets if v > 0]}


def assess(p: dict, ctx: Optional[dict] = None, fixed: Optional[dict] = None) -> dict:
    """p: key, symbol, name, cls, unit, side (1/-1), qty, entry, price, stop, target, lev (ban đầu, 1 = không vay),
    unit_money (tiền quỹ cho 1 đơn vị giá × 1 đơn vị khối lượng), value, cost, nav, fee_pct (phí đóng),
    fx_vnd (tiền quỹ -> VND).
    fixed (dựng lại quá khứ, xem risk_history): {chg, other: (tổng điểm × trọng số, tổng trọng số) của các yếu tố
    ngoài nhịp giá, settings} -> chỉ trả về {score}."""
    side, qty, price, um = p["side"], p["qty"], p["price"], p["unit_money"]
    stop, target, value, cost, nav = p.get("stop"), p.get("target"), p["value"], p["cost"], p["nav"]
    fut = p["lev"] > 1 or p.get("fut")
    fee = p["fee_pct"] / 100
    settings = fixed["settings"] if fixed else risk.get_settings()
    ctx = ctx or risk.context()
    q = ctx["q"].get(p["key"]) or {}
    a = risk.asset_info(p["key"], ctx["q"]) if q.get("price") else None
    market = a is not None
    notional = price * qty * um
    vol = a["vol"] if a else 2.0
    dec = a["dec"] if a else 2
    checks: List[tuple] = []

    # ---- Giá thanh lý (HĐTL) ----
    margin = force = call = None
    # Short 1x vẫn bị thanh lý khi giá tăng gần gấp đôi (Long 1x thì không): risk chỉ tính khi đòn bẩy > 1.
    lev0 = max(p["lev"], 1 + 1e-6) if fut and side < 0 else p["lev"]
    if lev0 > 1 and a:
        cfg, _ = risk.margin_cfg({"side": "buy" if side > 0 else "sell"}, a, settings)
        call, force = risk.margin_levels(p["entry"], side, lev0, cfg)
        cost_day = risk.margin_cost_day(cfg, notional, lev0)
        margin = {"force": force, "call": call, "lev0": p["lev"], "lev_now": notional / value if value > 0 else None,
                  "ratio": risk.margin_ratio(p["entry"], side, lev0, cfg, price), "cost_day": cost_day,
                  "force_dist": side * (price - force) / price * 100, **risk.margin_desc(cfg)}
    liquidated = bool(fut and value <= 0) or bool(margin and margin["force_dist"] <= 0)

    def at(px: float) -> dict:
        """Kết quả nếu giá tới px: tiền thay đổi so với bây giờ, lãi/lỗ cuối cùng sau phí đóng."""
        v = value + side * (px - price) * qty * um
        if fut:
            v = max(0.0, v)   # HĐTL ký quỹ tách biệt: mất tối đa phần ký quỹ
        fees = px * qty * um * fee if v > 0 else 0.0
        return {"price": px, "move_pct": (px / price - 1) * 100, "delta": v - value, "pnl": v - fees - cost,
                "pnl_pct": (v - fees - cost) / cost * 100 if cost > 0 else None,
                "nav_pct": (v - value) / nav * 100 if nav > 0 else None}

    # Giá hoà vốn: value(p) − phí đóng = cost
    be = (cost - value + side * price * qty * um) / (qty * um * (side - fee)) if qty and um else p["entry"]

    # ---- Cắt lỗ / chốt lời ----
    stop_hit = bool(stop) and side * (price - stop) <= 0
    target_hit = bool(target) and side * (target - price) <= 0
    stop_after_liq = bool(stop and force) and side * (stop - force) <= 0
    at_stop = at(stop) if stop else None
    if liquidated:
        checks.append(("bad", "Đã chạm vùng thanh lý", "Ký quỹ còn lại không đủ duy trì vị thế theo giá hiện tại"))
    if not stop:
        checks.append(("bad" if fut else "warn", "Chưa đặt cắt lỗ",
                       "Lỗ chỉ dừng khi bị thanh lý" if fut else "Chưa có mức giới hạn lỗ cho vị thế này"))
    elif stop_hit:
        checks.append(("bad", "Giá đã qua mức cắt lỗ",
                       f"Giá {_px(price, dec)}, cắt lỗ {_px(stop, dec)}, vị thế vẫn đang mở"))
    elif stop_after_liq:
        checks.append(("bad", "Cắt lỗ nằm sau giá thanh lý",
                       f"Vị thế bị thanh lý ở {_px(force, dec)} trước khi chạm cắt lỗ {_px(stop, dec)}"))
    else:
        d = abs(price - stop) / price * 100
        if d < 0.5 * vol:
            checks.append(("warn", f"Cắt lỗ chỉ còn cách {d:.2f}%",
                           f"Nhỏ hơn một nửa biến động ngày điển hình (~{vol:g}%)"))
        elif at_stop["pnl"] >= 0:
            checks.append(("ok", "Cắt lỗ đang khoá lãi", f"Cách giá hiện tại {d:.2f}%, chạm cắt lỗ vẫn không lỗ vốn"))
        else:
            checks.append(("ok", f"Cắt lỗ cách {d:.2f}%", f"≈ {d / vol:.1f} lần biến động ngày điển hình"))
    if target_hit:
        checks.append(("warn", "Giá đã tới mức chốt lời", f"Chốt lời {_px(target, dec)}, vị thế vẫn đang mở"))
    rr = None
    if stop and target and not stop_hit and not target_hit:
        rr = abs(target - price) / abs(price - stop)
        checks.append(("ok" if rr >= 2 else ("warn" if rr >= 1 else "bad"), f"Lời/lỗ còn lại 1:{rr:.2f}",
                       "Quãng tới chốt lời so với quãng tới cắt lỗ, tính từ giá hiện tại"))

    # ---- So với NAV quỹ ----
    risk_money = None if stop_hit else (max(0.0, -at_stop["delta"]) if at_stop else (max(0.0, value) if fut else None))
    risk_pct = risk_money / nav * 100 if risk_money is not None and nav > 0 else None
    if risk_pct is not None:
        lim = settings["max_risk_pct"]
        checks.append(("ok" if risk_pct <= lim else ("warn" if risk_pct <= lim * 1.5 else "bad"),
                       f"Còn có thể mất {risk_pct:.2f}% NAV",
                       ("Từ giá hiện tại tới cắt lỗ" if stop else "Toàn bộ ký quỹ còn lại, vì chưa đặt cắt lỗ")
                       + f" · giới hạn {lim:g}%/lệnh"))
    expo_pct = notional / nav * 100 if nav > 0 else None
    if expo_pct is not None:
        lim = settings["max_pos_pct"]
        checks.append(("ok" if expo_pct <= lim else ("warn" if expo_pct <= lim * 1.5 else "bad"),
                       f"Quy mô {expo_pct:.1f}% NAV",
                       ("Giá trị danh nghĩa (gồm đòn bẩy)" if fut else "Giá trị vị thế") + f" · giới hạn {lim:g}%/mã"))

    # ---- Đòn bẩy ----
    lev_add = 0.0
    if margin and not liquidated:
        n = margin["force_dist"] / vol
        checks.append(("bad" if n < 3 else ("warn" if n < 6 else "ok"),
                       f"Cách giá thanh lý {margin['force_dist']:.1f}%",
                       f"≈ {n:.1f} lần biến động ngày điển hình (~{vol:g}%)"))
        lim, lev = settings["max_lev_crypto"], margin["lev_now"] or margin["lev0"]
        if margin["lev0"] > lim + 1e-9:
            checks.append(("bad" if margin["lev0"] > lim * 1.5 else "warn", f"Đòn bẩy {margin['lev0']:g}x",
                           f"Vượt giới hạn tự đặt {lim:g}x"))
        if call is not None and side * (price - call) <= 0:
            checks.append(("warn", f"Đã qua ngưỡng {margin['call_label'].lower()}",
                           f"{margin['call_desc']} ở giá {_px(call, dec)}"))
        lev_add = round(min(20.0, 10 * math.log2(max(1.0, lev))), 1)

    # ---- Yếu tố thị trường theo chiều vị thế ----
    factors, news, events, lv, market_score = [], [], [], None, None
    atr = price * vol / 100
    other = (0.0, 0.0)
    if fixed and market:
        m, other = _momentum(a, side, {**q, "chg": fixed["chg"]}), fixed["other"]
        market_score = (other[0] + m["score"] * m["weight"]) / (other[1] + m["weight"])
    elif market:
        related = risk._related_news(a, ctx)
        ev_factor, events = risk._events(a, ctx)
        factors = [risk._market_trend(a, side, ctx), risk._policy(a, side, ctx), risk._news(a, side, related),
                   ev_factor, _momentum(a, side, q)]
        if a["cls"] == "vn":
            factors += [risk._liquidity(q, notional * p["fx_vnd"]), risk._foreign(side, q)]
        factors.append(risk._data_quality(a, ctx))
        used = [f for f in factors if f["kind"] != "na"]
        market_score = sum(f["score"] * f["weight"] for f in used) / sum(f["weight"] for f in used)
        rest = [f for f in used if f["name"] != _MOMENTUM]
        other = (sum(f["score"] * f["weight"] for f in rest), sum(f["weight"] for f in rest))
        news = [{"title": n["vi_title"], "link": n["link"], "source": n["source_label"], "age": n["age_hours"],
                 "direction": n["impact"].get("direction"), "impact": n["impact"].get("level_label")} for n in related[:4]]
        try:   # hỗ trợ / kháng cự và ATR quanh giá hiện tại; lỗi mạng thì dùng biến động điển hình
            lv = levels.suggest(a, "buy" if side > 0 else "sell", price)
            atr = lv["atr"]
        except Exception:  # noqa: BLE001
            lv = None
    n_bad, n_warn = (sum(c[0] == s for c in checks) for s in ("bad", "warn"))
    score = 100.0 if liquidated else (min(100.0, market_score + 8 * n_bad + 3 * n_warn + lev_add)
                                      if market_score is not None else None)   # tài sản tự nhập: không chấm điểm
    if fixed:
        return {"score": round(score) if score is not None else None}
    level, cls = risk.level_of(score) if score is not None else (None, None)

    # ---- Thang giá ----
    marks = [("now", "Giá hiện tại", price), ("be", "Hoà vốn sau phí", be), ("stop", "Cắt lỗ", stop),
             ("target", "Chốt lời", target), ("liq", "Thanh lý", force)]
    if market:
        step = "ATR" if lv else "biến động ngày"
        marks += [("atr", f"{'+' if m > 0 else '−'}{abs(m)}×{step}", price + m * atr) for m in (2, 1, -1, -2)]
    else:
        marks += [("atr", f"{'+' if m > 0 else '−'}{abs(m)}%", price * (1 + m / 100)) for m in (10, 5, -5, -10)]
    ladder = [] if liquidated else sorted(({"k": k, "label": lb, **at(px)} for k, lb, px in marks if px and px > 0), key=lambda r: -r["price"])
    order = {"bad": 0, "warn": 1, "ok": 2}
    checks.sort(key=lambda c: order[c[0]])
    return {
        "ok": True, "symbol": p["symbol"], "name": p["name"], "cls": p["cls"], "unit": p["unit"], "dec": dec,
        "side": side, "price": price, "price_live": bool(q.get("live")), "entry": p["entry"], "breakeven": be,
        "stop": stop, "target": target, "qty": qty, "market": market,
        "score": round(score) if score is not None else None, "level": level, "level_class": cls,
        "market_score": round(market_score) if market_score is not None else None, "lev_add": lev_add,
        "mkt_other": other, "n_bad": n_bad, "n_warn": n_warn, "factors": factors,
        "checks": [{"status": s, "label": lb, "detail": dt} for s, lb, dt in checks],
        "value": value, "pnl": value - cost, "pnl_pct": (value / cost - 1) * 100 if cost > 0 else None,
        "exposure": notional, "exposure_pct": expo_pct, "risk_money": risk_money, "risk_pct": risk_pct, "rr": rr,
        "margin": margin, "liquidated": liquidated, "ladder": ladder, "atr": atr, "atr_pct": atr / price * 100,
        "refs": _references(a, side, p["entry"], price, atr, lv, be) if a else {"stops": [], "targets": []},
        "news": news, "events": [{"dt": e["dt"], "title": e["vi"], "country": e["country"], "imp": e["imp"]}
                                 for e in events],
        "ts": ctx["now"].isoformat(timespec="seconds"), "disclaimer": DISCLAIMER,
    }
