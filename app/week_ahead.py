"""Lịch dự kiến TUẦN TỚI: sự kiện kinh tế quan trọng + sự kiện quốc tế có thể gây biến động.

- Nguồn lịch: ForexFactory (dùng chung với marketdata, có sẵn mức quan trọng, dự báo, kỳ trước).
  Nguồn này chỉ có "tuần này" và chuyển sang tuần mới vào Chủ nhật (00:00 giờ New York ≈ 12:00 giờ VN),
  nên Thứ Bảy / sáng Chủ nhật chưa có lịch tuần tới — khi đó trang chủ vẫn hiện tuần vừa qua kèm kết quả.
- Mỗi sự kiện được gắn nhóm (Chính sách tiền tệ / Lạm phát / Việc làm / Tăng trưởng / Năng lượng) và
  các thị trường dễ bị ảnh hưởng.
- Sự kiện quốc tế (thượng đỉnh, bầu cử, OPEC+, hạn chót thuế quan, đàm phán, trừng phạt…) lấy từ tin tức
  4 ngày gần nhất có điểm quan trọng cao — là tin tức, không phải lịch chính thức.
- Tối Chủ nhật (19:05–23:05 giờ VN, mỗi giờ thử một lần) làm mới lịch và gửi Telegram "Lịch tuần tới"
  ngay khi nguồn đã có tuần mới; mỗi tuần gửi một lần. Ngoài ra làm mới mỗi 6 giờ cho trang chủ.
Bản gần nhất lưu ở kv `week_ahead`.
"""
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional

from . import marketdata, news_service, notifier, storage
from .collectors.http import now_iso
from .config import DASHBOARD_URL, TELEGRAM_ENABLED
from .enrich import market_importance

VN_TZ = timezone(timedelta(hours=7))
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
_MAJOR = {"USD", "EUR", "GBP", "JPY", "CNY"}

# (nhóm, regex, mức với nền kinh tế lớn, mức với nền kinh tế nhỏ)
_RULES = [
    ("cb", r"interest rate decision|rate decision|fomc|monetary policy (statement|report)|cash rate|"
           r"refinancing rate|deposit (facility )?rate|policy rate|bank rate|loan prime rate", 3, 3),
    ("cb", r"press conference|fed chair|powell|lagarde|ueda|bailey|fomc minutes|meeting minutes|"
           r"economic projections|\bspeaks\b|speech|testimony", 2, 1),
    ("infl", r"\bcpi\b|consumer price|core pce|pce price|personal consumption expenditure", 3, 2),
    ("infl", r"\bppi\b|producer price|import price|inflation expectations", 2, 1),
    ("jobs", r"nonfarm|non-farm|unemployment rate|employment change", 3, 2),
    ("jobs", r"jobless claims|initial claims|adp|jolts|average (hourly )?earnings|claimant count", 2, 1),
    ("growth", r"\bgdp\b|gross domestic product|retail sales", 3, 2),
    ("growth", r"\bpmi\b|\bism\b|industrial production|trade balance|consumer confidence|sentiment|"
               r"durable goods|housing starts|building permits|zew|ifo|tankan|business confidence", 2, 1),
    ("energy", r"crude oil inventor|eia .*crude", 2, 2),
]
_RULES = [(g, re.compile(rx, re.I), hi, lo) for g, rx, hi, lo in _RULES]
GROUP_VI = {"cb": "Chính sách tiền tệ", "infl": "Lạm phát", "jobs": "Việc làm", "growth": "Tăng trưởng",
            "energy": "Năng lượng"}
_AFFECTS = {"USD": "USD, vàng, CK Mỹ, crypto", "EUR": "EUR/USD, CK châu Âu", "GBP": "GBP, FTSE 100",
            "JPY": "JPY, Nikkei, carry trade", "CNY": "CK châu Á, hàng hoá, AUD",
            "CAD": "CAD, dầu", "AUD": "AUD, hàng hoá", "NZD": "NZD", "CHF": "CHF, vàng"}

# Tin về sự kiện quốc tế có lịch hẹn trước (thượng đỉnh, bầu cử, hạn chót…) hoặc diễn biến địa chính trị
# có thể gây biến động mạnh (chiến tranh, trừng phạt, phong toả…).
_INTL_RE = re.compile(
    r"summit|thượng đỉnh|\bg7\b|\bg20\b|\bapec\b|\bbrics\b|\bnato\b|\bopec\b|election|bầu cử|referendum|trưng cầu|"
    r"tariff|thuế quan|deadline|hạn chót|ceasefire|ngừng bắn|peace talks|trade talks|đàm phán|"
    r"shutdown|đóng cửa chính phủ|debt ceiling|trần nợ|sanction|trừng phạt|next week|tuần tới|"
    r"jackson hole|davos|state visit|thăm cấp nhà nước|\bwar\b|chiến tranh|conflict|xung đột|"
    r"invasion|missile|tên lửa|airstrike|không kích|blockade|phong toả|strait of hormuz", re.I)


def target_monday(now: Optional[datetime] = None) -> date:
    """Thứ Bảy / Chủ nhật -> Thứ Hai tuần tới; ngày thường -> Thứ Hai tuần này (giờ VN)."""
    d = (now or datetime.now(VN_TZ)).astimezone(VN_TZ).date()
    if d.weekday() >= 5:
        d += timedelta(days=7)
    return d - timedelta(days=d.weekday())


def classify(title: str, ccy: str) -> tuple:
    """(nhóm, mức 1–3) theo tên chỉ báo; nền kinh tế nhỏ bị hạ mức trừ quyết định lãi suất."""
    for group, rx, hi, lo in _RULES:
        if rx.search(title):
            return group, (hi if ccy in _MAJOR else lo)
    return None, 1


def week_events(monday: date) -> List[dict]:
    """Sự kiện mức Trung bình trở lên, Thứ Hai–Thứ Sáu (giờ VN) của tuần bắt đầu `monday`."""
    lo, hi = monday.isoformat(), (monday + timedelta(days=5)).isoformat()
    out = []
    cal = marketdata.snapshot().get("calendar") or json.loads(storage.kv_get("calendar_last") or "[]")
    for e in cal:
        if not (lo <= e["dt"][:10] < hi) or e["imp"] < 2:
            continue
        group, _ = classify(e["title"], e["country"])
        out.append({**e, "group": group,
                    "affects": "Dầu, CK năng lượng" if group == "energy" else _AFFECTS.get(e["country"], e["country"])})
    out.sort(key=lambda e: e["dt"])
    return out


def intl_events(days: int = 4, limit: int = 8) -> List[dict]:
    """Tin quan trọng gần đây nói về sự kiện quốc tế sắp diễn ra / có thể gây biến động."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = storage.db_query(
        "SELECT source, title, link, published, summary, classes, fetched_at FROM news "
        "WHERE fetched_at >= ? ORDER BY fetched_at DESC", (since,))
    raw, links = [], set()
    for r in rows:
        if r["link"] in links:
            continue
        links.add(r["link"])
        raw.append({"source": r["source"], "title": r["title"], "link": r["link"],
                    "published": r["published"] or r["fetched_at"], "summary": r["summary"] or "",
                    "classes": r["classes"].split(",") if r["classes"] else []})
    news = news_service.build(raw, storage.get_translations(list(links)))
    picks, seen = [], set()
    for block in news.values():
        for n in block["items"]:
            if n["link"] in seen or not _INTL_RE.search(f"{n['title']} {n['vi_title']}"):
                continue
            seen.add(n["link"])
            imp = market_importance(n)
            if imp["score"] < 5:
                continue
            picks.append({"title": n["vi_title"], "orig": n["title"], "link": n["link"],
                          "source": n["source_label"], "published": n["published"],
                          "sources": n["corroboration_count"], "score": imp["score"]})
    picks.sort(key=lambda p: p["published"] or "", reverse=True)       # mới nhất trước…
    picks.sort(key=lambda p: (-p["score"], -p["sources"]))              # …trong cùng mức điểm
    return picks[:limit]


def refresh(force_calendar: bool = False) -> dict:
    monday = target_monday()
    if force_calendar:
        try:
            marketdata.refresh_calendar()
        except Exception as e:  # noqa: BLE001 — lỗi / giới hạn lượt gọi: dùng bản lịch đã lưu
            print(f"[week_ahead] làm mới lịch lỗi: {e}")
    events = week_events(monday)
    try:
        intl = intl_events()
    except Exception as e:  # noqa: BLE001 — phần tin không được làm hỏng phần lịch
        print(f"[week_ahead] sự kiện quốc tế lỗi: {e}")
        intl = []
    data = {"monday": monday.isoformat(), "built": now_iso(), "events": events, "intl": intl,
            "ready": bool(events)}
    storage.kv_set("week_ahead", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return data


def snapshot() -> dict:
    try:
        return json.loads(storage.kv_get("week_ahead") or "{}")
    except ValueError:
        return {}


# ---------- Telegram ----------
def build_message(data: dict) -> str:
    esc = notifier._esc
    monday = date.fromisoformat(data["monday"])
    friday = monday + timedelta(days=4)
    this_monday = datetime.now(VN_TZ).date()
    this_monday -= timedelta(days=this_monday.weekday())
    head = "LỊCH TUẦN TỚI" if monday > this_monday else "LỊCH TUẦN NÀY"
    lines = [f"📅 <b>{head} {monday.strftime('%d/%m')} – {friday.strftime('%d/%m/%Y')}</b>",
             "<i>Sự kiện quan trọng (giờ Việt Nam) · 🔴 cao · 🟠 trung bình</i>"]
    events = data.get("events") or []
    highs = [e for e in events if e["imp"] == 3]
    if highs:
        groups = sorted({GROUP_VI[e["group"]] for e in highs if e.get("group")})
        lines.append(f"Tâm điểm: {len(highs)} sự kiện mức cao — {', '.join(groups)}.")
    for i in range(5):
        day = monday + timedelta(days=i)
        evs = [e for e in events if e["dt"][:10] == day.isoformat()]
        if not evs:
            continue
        evs.sort(key=lambda e: (-e["imp"], e["dt"]))
        shown = sorted(evs[:7], key=lambda e: e["dt"])
        lines.append(f"\n<b>{WEEKDAYS[i]} {day.strftime('%d/%m')}</b>")
        told = set()   # mỗi nước chỉ ghi "ảnh hưởng tới" một lần trong ngày
        for e in shown:
            when = e["dt"][11:16]
            nums = " · ".join(x for x in (f"DB {e['forecast']}" if e["forecast"] else "",
                                          f"trước {e['previous']}" if e["previous"] else "") if x)
            lines.append(f"{'🔴' if e['imp'] == 3 else '🟠'} {when} <b>{esc(e['country'])}</b> {esc(e['vi'])}"
                         + (f" ({esc(nums)})" if nums else "")
                         + (f"\n    ↳ {esc(e['affects'])}" if e["imp"] == 3 and e["affects"] not in told else ""))
            if e["imp"] == 3:
                told.add(e["affects"])
        if len(evs) > len(shown):
            lines.append(f"   +{len(evs) - len(shown)} sự kiện khác")
    if not events:
        lines.append("\nNguồn chưa có lịch kinh tế tuần tới.")
    intl = data.get("intl") or []
    if intl:
        lines.append("\n🌐 <b>Sự kiện quốc tế cần theo dõi</b> <i>(từ tin tức gần đây)</i>")
        for p in intl[:6]:
            lines.append(f"• <a href=\"{esc(p['link'])}\">{esc(p['title'])}</a> — {esc(p['source'])}")
    lines.append(f"\nXem đầy đủ: {esc(DASHBOARD_URL)}")
    return "\n".join(lines)


def send_weekly(force: bool = False) -> dict:
    """Làm mới lịch tuần tới và gửi Telegram (mỗi tuần một lần, khoá `weekahead:<thứ hai>`)."""
    data = refresh(force_calendar=True)
    if not data["ready"]:
        return {"sent": False, "reason": "nguồn lịch chưa có tuần mới"}
    if not TELEGRAM_ENABLED:
        return {"sent": False, "reason": "telegram off", "events": len(data["events"])}
    key = f"weekahead:{data['monday']}"
    if not force and not storage.filter_unsent([key]):
        return {"sent": False, "reason": "đã gửi tuần này"}
    res = notifier.send_message(build_message(data))
    if res.get("ok") or res.get("sent"):
        storage.mark_sent([key], now_iso())
    return res
