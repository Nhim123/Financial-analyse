"""Tỷ lệ margin trực tiếp từ sàn — dùng thay giá trị nhập tay trong Cài đặt khi bật "tự cập nhật".

Nguồn công khai, không cần API key:
  - Binance Futures USDⓈ-M: funding rate hiện tại (ước tính cho kỳ thanh toán tới) + chu kỳ funding
    (fapi /premiumIndex, /fundingInfo). Quy về %/8h để so sánh được giữa các cặp chu kỳ 4h/8h.
  - Binance Margin: lãi vay theo ngày cấp VIP 0 của từng coin (bảng lãi suất công khai trên
    binance.com), quy ra %/năm. Mua (long) vay USDT, bán khống vay chính coin đó.

Không tự cập nhật được (không có dữ liệu công khai, phụ thuộc hợp đồng từng khách hàng):
  - SSI: tỷ lệ call / xử lý / lãi vay margin -> vẫn lấy từ Cài đặt.
  - MMR theo bậc của Binance Futures (cần API key ký) và ngưỡng Margin Level (quy tắc cố định).
"""
import json
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import httpx

from . import storage
from .config import CRYPTO, EXTRA_CRYPTO

log = logging.getLogger(__name__)

_FAPI = "https://fapi.binance.com/fapi/v1"
_MARGIN_SPEC = "https://www.binance.com/bapi/margin/v1/public/margin/vip/spec/list-all"
_HEADERS = {"User-Agent": "FinWatch/1.0"}

COINS = [c["key"] for c in CRYPTO + EXTRA_CRYPTO if c.get("binance")]
_PAIR = {c["key"]: c["binance"] for c in CRYPTO + EXTRA_CRYPTO if c.get("binance")}
BORROW_ASSETS = ["USDT"] + COINS

# Funding đổi liên tục -> mỗi phút; lãi vay margin Binance đổi theo giờ -> 10 phút; chu kỳ funding -> 6 giờ.
_EVERY = {"funding": 60, "margin": 600, "interval": 6 * 3600}
STALE_S = 30 * 60   # dữ liệu cũ hơn mức này coi như mất kết nối -> dùng giá trị dự phòng trong Cài đặt

_state = {"futures": {}, "margin": {}, "intervals": {}, "ts": {}, "errors": {}}
_loaded = False


def _load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        saved = json.loads(storage.kv_get("margin_rates") or "{}")
        for k in ("futures", "margin", "intervals", "ts"):
            if isinstance(saved.get(k), dict):
                _state[k] = saved[k]
    except (ValueError, TypeError):
        pass


def _due(part: str, force: bool) -> bool:
    return force or time.time() - _state["ts"].get(part, 0) >= _EVERY[part]


def refresh(force: bool = False) -> dict:
    """Cập nhật phần nào đến hạn. Lỗi một nguồn không ảnh hưởng nguồn khác (giữ dữ liệu cũ)."""
    _load()
    with httpx.Client(timeout=15, headers=_HEADERS) as c:
        if _due("interval", force):
            try:
                rows = c.get(f"{_FAPI}/fundingInfo").raise_for_status().json()
                _state["intervals"] = {r["symbol"]: int(r.get("fundingIntervalHours") or 8) for r in rows}
                _state["ts"]["interval"] = time.time()
                _state["errors"].pop("interval", None)
            except Exception as e:  # noqa: BLE001
                _state["errors"]["interval"] = str(e)[:200]
        if _due("funding", force):
            try:
                rows = {r["symbol"]: r for r in c.get(f"{_FAPI}/premiumIndex").raise_for_status().json()}
                fut = {}
                for k, pair in _PAIR.items():
                    r = rows.get(pair)
                    if not r or r.get("lastFundingRate") in (None, ""):
                        continue
                    hours = _state["intervals"].get(pair, 8)
                    rate = float(r["lastFundingRate"]) * 100           # % mỗi kỳ
                    fut[k] = {"pair": pair, "rate": round(rate, 6), "hours": hours,
                              "f8": round(rate * 8 / hours, 6),            # quy về %/8h
                              "next": int(r.get("nextFundingTime") or 0), "mark": float(r.get("markPrice") or 0)}
                if fut:
                    _state["futures"] = fut
                    _state["ts"]["funding"] = time.time()
                _state["errors"].pop("funding", None)
            except Exception as e:  # noqa: BLE001
                _state["errors"]["funding"] = str(e)[:200]
        if _due("margin", force):
            try:
                data = c.get(_MARGIN_SPEC).raise_for_status().json().get("data") or []
                want, mg = set(BORROW_ASSETS), {}
                for row in data:
                    if row.get("assetName") not in want:
                        continue
                    spec = next((s for s in row.get("specs") or [] if str(s.get("vipLevel")) == "0"), None)
                    if spec and spec.get("dailyInterestRate") not in (None, ""):
                        daily = float(spec["dailyInterestRate"]) * 100
                        mg[row["assetName"]] = {"daily": round(daily, 6), "apr": round(daily * 365, 4)}
                if mg:
                    _state["margin"] = mg
                    _state["ts"]["margin"] = time.time()
                _state["errors"].pop("margin", None)
            except Exception as e:  # noqa: BLE001
                _state["errors"]["margin"] = str(e)[:200]
    storage.kv_set("margin_rates", json.dumps({k: _state[k] for k in ("futures", "margin", "intervals", "ts")}))
    if _state["errors"]:
        log.warning("margin_rates: %s", _state["errors"])
    return snapshot()


def _fresh(part: str) -> bool:
    return time.time() - _state["ts"].get(part, 0) < STALE_S


def _iso(ts: Optional[float]) -> Optional[str]:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


def snapshot() -> dict:
    _load()
    return {"futures": _state["futures"] if _fresh("funding") else {},
            "margin": _state["margin"] if _fresh("margin") else {},
            "updated": {"funding": _iso(_state["ts"].get("funding")), "margin": _iso(_state["ts"].get("margin"))},
            "errors": dict(_state["errors"]), "coins": COINS, "stale_s": STALE_S}


def funding_8h(symbol: str) -> Optional[float]:
    """Funding hiện tại của cặp USDT perpetual, %/8h (None nếu không có / dữ liệu cũ)."""
    _load()
    if not _fresh("funding"):
        return None
    f = _state["futures"].get((symbol or "").upper())
    return f["f8"] if f else None


def borrow_apr(asset: str) -> Optional[float]:
    """Lãi vay Binance Margin (VIP 0) của coin, %/năm (None nếu không có / dữ liệu cũ)."""
    _load()
    if not _fresh("margin"):
        return None
    m = _state["margin"].get((asset or "").upper())
    return m["apr"] if m else None


def live_rate(venue: str, symbol: str, side: int = 1) -> Optional[float]:
    """Tham số `rate` của cấu hình margin lấy trực tiếp từ sàn (None = dùng Cài đặt)."""
    if venue == "binance_futures":
        return funding_8h(symbol)
    if venue == "binance_margin":
        return borrow_apr("USDT" if side > 0 else symbol)
    return None
