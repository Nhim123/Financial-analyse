"""Kỳ vọng lãi suất Fed theo phương pháp CME FedWatch.

CME FedWatch (cmegroup.com) cấm lấy dữ liệu tự động, nên module này KHÔNG đọc trang đó mà tự tính lại
theo đúng phương pháp công bố của FedWatch từ dữ liệu công khai:
- Giá hợp đồng tương lai Fed Funds 30 ngày (CME/CBOT, mã ZQ) qua Yahoo Finance (trễ ~10 phút):
  lãi suất bình quân tháng kỳ vọng = 100 − giá.
- Lãi suất EFFR và biên lãi suất mục tiêu hiện tại: NY Fed (markets.newyorkfed.org).
- Lịch họp FOMC: federalreserve.gov.
Mỗi cuộc họp: từ lãi suất bình quân của tháng có cuộc họp tách ra lãi suất trước/sau ngày quyết định
(tháng kế tiếp không có họp thì dùng luôn hợp đồng tháng đó), mức thay đổi kỳ vọng / 25 điểm cơ bản
chia thành hai bước liền kề, nhân dồn qua các cuộc họp -> xác suất từng biên lãi suất mục tiêu.
Kết quả gần với FedWatch nhưng không phải số liệu chính thức của CME.
"""
import calendar
import json
import math
import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from . import storage
from .collectors.http import get_client, now_iso

CME_URL = "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"
_FED_CAL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
_EFFR = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
_SPARK = "https://query1.finance.yahoo.com/v7/finance/spark?symbols={syms}&range=5d&interval=1d"
_MCODE = "FGHJKMNQUVXZ"
_MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
_KV = "fedwatch"
_STEP = 0.25

_lock = threading.Lock()
_data: dict = {}


def _ny_today() -> date:
    now = datetime.now(timezone.utc)
    return (now + timedelta(hours=-4 if 4 <= now.month <= 10 else -5)).date()


# ---------------------------------------------------------------------------
def _meetings(client) -> List[date]:
    """Ngày công bố quyết định (ngày cuối của mỗi cuộc họp FOMC) các năm có trên trang Fed."""
    html = client.get(_FED_CAL).text
    out = []
    parts = re.split(r"(\d{4}) FOMC Meetings", html)
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "|", parts[i + 1]))
        for m in re.finditer(r"\|((?:January|February|March|April|May|June|July|August|September|October|"
                             r"November|December)(?:/(?:[A-Z][a-z]+))?)\|[ |]*(\d{1,2})(?:-(\d{1,2}))?\*?\|", body):
            months = m.group(1).split("/")
            last_month = _MONTHS[months[-1]]
            day = int(m.group(3) or m.group(2))
            try:
                out.append(date(year, last_month, day))
            except ValueError:
                continue
    return sorted(set(out))


def _effr(client) -> dict:
    r = client.get(_EFFR)
    r.raise_for_status()
    x = r.json()["refRates"][0]
    return {"effr": float(x["percentRate"]), "lo": float(x["targetRateFrom"]), "hi": float(x["targetRateTo"]),
            "day": x["effectiveDate"]}


def _sym(y: int, m: int) -> str:
    return f"ZQ{_MCODE[m - 1]}{y % 100:02d}.CBT"


def _futures(client, months: List[Tuple[int, int]]) -> Dict[Tuple[int, int], float]:
    """Lãi suất bình quân tháng kỳ vọng (%) = 100 − giá hợp đồng ZQ của tháng đó."""
    syms = {_sym(y, m): (y, m) for y, m in months}
    r = client.get(_SPARK.format(syms=",".join(syms)))
    r.raise_for_status()
    out = {}
    for res in (r.json().get("spark") or {}).get("result") or []:
        try:
            p = res["response"][0]["meta"]["regularMarketPrice"]
        except (KeyError, IndexError, TypeError):
            continue
        if p and 80 < p < 100 and res["symbol"] in syms:
            out[syms[res["symbol"]]] = 100 - float(p)
    return out


def _next_month(y: int, m: int) -> Tuple[int, int]:
    return (y + 1, 1) if m == 12 else (y, m + 1)


def _prev_month(y: int, m: int) -> Tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def compute(meetings: List[date], rates: Dict[Tuple[int, int], float], base: dict, today: date) -> dict:
    """Xác suất biên lãi suất mục tiêu sau từng cuộc họp sắp tới (thuật toán FedWatch)."""
    upcoming = [d for d in meetings if d >= today][:10]
    mmonths = {(d.year, d.month) for d in meetings}
    rows, dist = [], {0: 1.0}
    start = None
    for d in upcoming:
        ym = (d.year, d.month)
        if ym not in rates:
            break
        n = calendar.monthrange(*ym)[1]
        if start is None:   # lãi suất trước cuộc họp đầu tiên: tháng trước không họp -> hợp đồng tháng trước
            pm = _prev_month(*ym)
            start = rates[pm] if pm not in mmonths and pm in rates and pm >= (today.year, today.month) else base["effr"]
        nm = _next_month(*ym)
        if nm not in mmonths and nm in rates:
            end = rates[nm]
        else:
            after = n - d.day   # lãi suất mới có hiệu lực từ ngày sau ngày công bố
            end = (rates[ym] * n - start * d.day) / after if after > 0 else rates[nm] if nm in rates else start
        move = (end - start) / _STEP
        lo = math.floor(move)
        f = move - lo
        new = {}
        for k, p in dist.items():
            for step, q in ((lo, 1 - f), (lo + 1, f)):
                if q > 1e-9:
                    new[k + step] = new.get(k + step, 0.0) + p * q
        dist = {k: v for k, v in new.items() if v > 0.0005}
        tot = sum(dist.values())
        dist = {k: v / tot for k, v in dist.items()}
        exp_steps = sum(k * p for k, p in dist.items())
        probs = [{"steps": k, "lo": round(base["lo"] + k * _STEP, 2), "hi": round(base["hi"] + k * _STEP, 2),
                  "p": round(p * 100, 1)} for k, p in sorted(dist.items())]
        top = max(probs, key=lambda x: x["p"])
        rows.append({"date": d.isoformat(), "end_rate": round(end, 3), "exp_bp": round(exp_steps * 25, 1),
                     "exp_mid": round((base["lo"] + base["hi"]) / 2 + exp_steps * _STEP, 3),
                     "probs": probs, "top": top,
                     "p_cut": round(sum(x["p"] for x in probs if x["steps"] < 0), 1),
                     "p_hold": round(sum(x["p"] for x in probs if x["steps"] == 0), 1),
                     "p_hike": round(sum(x["p"] for x in probs if x["steps"] > 0), 1)})
        start = end
    return {"meetings": rows}


def _assess(rows: List[dict]) -> dict:
    """Tóm tắt kỳ vọng (mô tả theo giá thị trường, không phải dự báo của hệ thống)."""
    if not rows:
        return {}
    nxt, last = rows[0], rows[-1]
    yr_end = [r for r in rows if r["date"][:4] == nxt["date"][:4]]
    tone = "dovish" if last["exp_bp"] <= -12.5 else "hawkish" if last["exp_bp"] >= 12.5 else "neutral"
    act = ("giảm" if nxt["p_cut"] > max(nxt["p_hold"], nxt["p_hike"]) else
           "tăng" if nxt["p_hike"] > max(nxt["p_hold"], nxt["p_cut"]) else "giữ nguyên")
    return {"next_action": act, "tone": tone, "total_bp": last["exp_bp"], "until": last["date"],
            "n_moves": round(last["exp_bp"] / 25, 1), "year_end_bp": yr_end[-1]["exp_bp"] if yr_end else None}


def refresh() -> None:
    with get_client() as client:
        meetings = _meetings(client)
        base = _effr(client)
        today = _ny_today()
        months, ym = [], (today.year, today.month)
        months.append(_prev_month(*ym))
        for _ in range(16):
            months.append(ym)
            ym = _next_month(*ym)
        rates = _futures(client, months)
    if not meetings or not rates:
        raise RuntimeError("FedWatch: thiếu lịch FOMC hoặc giá hợp đồng ZQ")
    res = compute(meetings, rates, base, today)
    snap = {**res, "base": base, "assess": _assess(res["meetings"]), "updated": now_iso(),
            "futures": [{"m": f"{y}-{m:02d}", "rate": round(r, 3)} for (y, m), r in sorted(rates.items())],
            "source": CME_URL}
    with _lock:
        _data.clear()
        _data.update(snap)
    storage.kv_set(_KV, json.dumps(snap))


def snapshot() -> dict:
    with _lock:
        if _data:
            return dict(_data)
    try:
        d = json.loads(storage.kv_get(_KV) or "{}")
    except ValueError:
        d = {}
    with _lock:
        if not _data and d:
            _data.update(d)
    return d
