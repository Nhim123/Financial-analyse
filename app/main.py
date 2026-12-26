"""FastAPI app: trang chủ hiển thị số liệu, nguồn, kiểm chứng và tin tức; điều khiển Telegram."""
import asyncio
import gzip
import json
import os
from typing import Optional
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Body, FastAPI
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from . import (fedwatch, homepage, live, marketdata, news_service, notifier, recap, risk, risk_history, storage, telegram_bot,
               margin_rates, portfolio, trades, us_market, vn_history, week_ahead)
from .config import (COLLECT_INTERVAL_SECONDS, LIVE_INTERVAL_SECONDS, MARKET_INTERVAL_SECONDS,
                     NEWS_SOURCES, SOURCES, TELEGRAM_BATCH_MINUTES, TELEGRAM_DIGEST_HOURS, TELEGRAM_ENABLED,
                     TELEGRAM_RECAP_HOUR, VN_LIVE_INTERVAL_SECONDS, VN_SECTORS)
from . import config as cfg
from .pipeline import last_summary, run_pipeline

templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))
scheduler = BackgroundScheduler(timezone="UTC")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Thu thập ngay khi khởi động rồi lặp theo chu kỳ.
    # Không truyền next_run_time=None: với APScheduler 3.x giá trị đó tạo job ở trạng thái TẠM DỪNG.
    scheduler.add_job(run_pipeline, "interval", seconds=COLLECT_INTERVAL_SECONDS, id="collect")
    # Giá trực tiếp: lấy ngay một lần cho trang mở đầu tiên, sau đó lặp mỗi LIVE_INTERVAL_SECONDS.
    try:
        live.refresh()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] lấy giá trực tiếp lỗi: {e}")
    scheduler.add_job(live.refresh, "interval", seconds=LIVE_INTERVAL_SECONDS, id="live",
                      max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=LIVE_INTERVAL_SECONDS))
    # Chứng khoán VN: nhịp riêng, dày trong giờ khớp lệnh (refresh_vn tự giãn khi nghỉ trưa/ngoài giờ).
    try:
        live.refresh_vn()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] lấy giá CK Việt Nam lỗi: {e}")
    scheduler.add_job(live.refresh_vn, "interval", seconds=VN_LIVE_INTERVAL_SECONDS, id="live_vn",
                      max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=VN_LIVE_INTERVAL_SECONDS))
    # Dữ liệu chu kỳ chậm (vàng SJC, tỷ giá ngân hàng, lịch sự kiện, sparkline): chạy ngay ở nền.
    scheduler.add_job(marketdata.refresh, "interval", seconds=MARKET_INTERVAL_SECONDS, id="market",
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc))
    # Nhóm ngành chứng khoán Mỹ (Yahoo Finance, trễ ~15 phút): chạy ngay ở nền rồi mỗi 10 phút.
    scheduler.add_job(us_market.refresh, "interval", seconds=600, id="us_market",
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc))
    # Tỷ lệ margin trực tiếp từ Binance (funding mỗi phút, lãi vay margin mỗi 10 phút — tự giãn trong module).
    scheduler.add_job(margin_rates.refresh, "interval", seconds=60, id="margin_rates", max_instances=1,
                      coalesce=True, next_run_time=datetime.now(timezone.utc))
    # Kỳ vọng lãi suất Fed (phương pháp CME FedWatch từ hợp đồng tương lai ZQ): ngay ở nền rồi mỗi 15 phút.
    scheduler.add_job(fedwatch.refresh, "interval", minutes=15, id="fedwatch", max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=20))
    # Danh mục: lưu NAV mỗi 30 phút (ghi đè trong ngày -> mỗi ngày giữ giá trị cuối cùng).
    scheduler.add_job(portfolio.snapshot_nav, "interval", minutes=30, id="portfolio_nav", max_instances=1,
                      coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(minutes=2))
    # Danh mục: ghi điểm rủi ro của vị thế đang mở mỗi 10 phút (biểu đồ diễn biến rủi ro).
    scheduler.add_job(risk_history.record, "interval", minutes=10, id="portfolio_risk", max_instances=1,
                      coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90))
    # Lịch tuần tới (sự kiện quốc tế từ tin tức): sau khi đã có lịch & tin, rồi mỗi 6 giờ.
    scheduler.add_job(week_ahead.refresh, "interval", hours=6, id="week_ahead", max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(minutes=3))
    # Theo dõi lệnh đang mở: đánh giá lại rủi ro, lãi/lỗ, cảnh báo cắt lỗ/chốt lời/tin bất lợi.
    scheduler.add_job(trades.monitor, "interval", seconds=120, id="trades", max_instances=1, coalesce=True)
    if TELEGRAM_ENABLED:  # nhận lệnh /danhgia, /vaolenh… từ chat Telegram của chủ tài khoản
        scheduler.add_job(telegram_bot.poll, "interval", seconds=5, id="tgbot", max_instances=1, coalesce=True)
    if TELEGRAM_ENABLED and TELEGRAM_BATCH_MINUTES > 0:
        # Bản tổng hợp Telegram: mỗi giờ đúng phút 00 (giờ VN); chu kỳ khác 60 phút thì chạy theo khoảng.
        if TELEGRAM_BATCH_MINUTES == 60:
            scheduler.add_job(notifier.send_batch, "cron", minute=0, timezone="Asia/Ho_Chi_Minh", id="tgbatch",
                              max_instances=1, coalesce=True, misfire_grace_time=600)
        else:
            scheduler.add_job(notifier.send_batch, "interval", minutes=TELEGRAM_BATCH_MINUTES, id="tgbatch",
                              max_instances=1, coalesce=True)
    if TELEGRAM_ENABLED and TELEGRAM_RECAP_HOUR is not None:
        # Tóm tắt tin ngày hôm qua lúc 7:00 giờ VN; server bật muộn hơn thì gửi bù (mỗi ngày một lần).
        scheduler.add_job(recap.send_recap, "cron", hour=TELEGRAM_RECAP_HOUR, minute=0,
                          timezone="Asia/Ho_Chi_Minh", id="recap", misfire_grace_time=3 * 3600, coalesce=True)
        scheduler.add_job(recap.catch_up, "date", id="recap_catchup",
                          run_date=datetime.now(timezone.utc) + timedelta(seconds=120))
    if TELEGRAM_ENABLED:
        # Tối Chủ nhật gửi "Lịch tuần tới" ngay khi nguồn lịch đã sang tuần mới (thử 19:05…23:05, mỗi tuần 1 lần).
        scheduler.add_job(week_ahead.send_weekly, "cron", day_of_week="sun", hour="19-23", minute=5,
                          timezone="Asia/Ho_Chi_Minh", id="week_ahead_tg", max_instances=1, coalesce=True,
                          misfire_grace_time=1800)
    if TELEGRAM_ENABLED and TELEGRAM_DIGEST_HOURS:
        scheduler.add_job(notifier.send_digest, "cron", hour=TELEGRAM_DIGEST_HOURS, minute=0,
                          timezone="Asia/Ho_Chi_Minh", id="digest")
    scheduler.start()
    try:
        run_pipeline()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] thu thập lần đầu lỗi: {e}")
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="FinWatch — Thu thập & Kiểm chứng tài chính", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    """Trang chủ theo thiết kế 2A 'Trung tâm Tin tức & Cảnh báo' (4 tab) — dữ liệu thật."""
    run_id = storage.latest_run()
    results = storage.get_run(run_id) if run_id else []
    news = news_service.for_run(run_id)
    vm = homepage.build(results, news, news_service.market_tone(news), live.quotes(),
                        live.groups(), marketdata.snapshot(), trades.recent_alerts(),
                        period=_vn_period(request))
    last_run = None
    if results:
        last_run = (datetime.fromisoformat(max(r["ts"] for r in results))
                    .astimezone(notifier.VN_TZ).strftime("%H:%M %d/%m"))
    html = templates.get_template("home.html").render({
        "request": request,
        "vm": vm,
        "last_run": last_run,
        "interval_min": COLLECT_INTERVAL_SECONDS // 60,
        "telegram": notifier.status(),
        "sources": SOURCES,
        "news_sources": NEWS_SOURCES,
        "summary": last_summary(),
        "run_id": run_id,
        "journal": trades.journal_view(),
        "recap_hour": TELEGRAM_RECAP_HOUR,
        "assets": risk.asset_list(),
        # Màn Cài đặt: các tuỳ chọn đặt trong .env (chỉ hiển thị, sửa ở .env rồi khởi động lại).
        "cfg": {"collect_min": COLLECT_INTERVAL_SECONDS // 60, "live_s": LIVE_INTERVAL_SECONDS,
                "market_s": MARKET_INTERVAL_SECONDS, "vn_live_s": VN_LIVE_INTERVAL_SECONDS,
                "tg_batch": TELEGRAM_BATCH_MINUTES, "tg_digest": TELEGRAM_DIGEST_HOURS,
                "tg_recap": TELEGRAM_RECAP_HOUR, "tg_silent": cfg.TELEGRAM_SILENT_HOURS,
                "tg_move": cfg.TELEGRAM_MOVE_PCT, "tg_mode": cfg.TELEGRAM_NEWS_MODE,
                "tg_groups": cfg.TELEGRAM_NEWS_GROUPS, "tg_verified": cfg.TELEGRAM_NEWS_REQUIRE_VERIFIED,
                "tg_age": cfg.TELEGRAM_NEWS_MAX_AGE_HOURS, "tg_max_news": cfg.TELEGRAM_MAX_NEWS_PER_ALERT},
    })
    # Nén gzip riêng trang chủ (không dùng GZipMiddleware vì nó sẽ gom luồng SSE /stream).
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(gzip.compress(html.encode("utf-8"), 6), media_type="text/html; charset=utf-8",
                        headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return HTMLResponse(html)


@app.get("/api/margin-rates")
def margin_rates_data():
    """Funding Binance Futures + lãi vay Binance Margin hiện tại (Cài đặt quản lý vốn hiển thị trực tiếp)."""
    return {**margin_rates.snapshot(), "auto": risk.get_settings().get("auto_rates", 1) >= 0.5}


@app.get("/api/us-market")
def us_market_data(request: Request):
    """Nhóm ngành CK Mỹ + cổ phiếu thành viên + đánh giá (tab "CK Mỹ" tải khi mở; ~100 KB nên nén gzip)."""
    body = json.dumps(us_market.snapshot(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(gzip.compress(body, 6), media_type="application/json",
                        headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return Response(body, media_type="application/json")


def _vn_period(request: Request) -> str:
    """Kỳ xem màn Cổ phiếu Việt Nam (cookie vnp do giao diện ghi): d / w / m / y."""
    p = request.cookies.get("vnp", "d")
    return p if p in ("d", "w", "m", "y") else "d"


@app.get("/api/fedwatch")
def fedwatch_data():
    """Xác suất biên lãi suất Fed sau từng cuộc họp FOMC sắp tới (tính theo phương pháp CME FedWatch)."""
    return fedwatch.snapshot()


@app.get("/api/candles")
def candles_data():
    """Nến ngày (30 phiên) cho các ô chỉ số ở Tổng quan; nến hôm nay ghép giá trực tiếp."""
    return marketdata.candles(homepage.CARD_KEYS)


@app.get("/api/vn-sectors")
def vn_sectors_data():
    """Cổ phiếu thành viên từng chỉ số ngành HOSE (giá nghìn đồng, % phiên, giá trị khớp lệnh) cho
    heatmap cổ phiếu theo ngành ở tab Cổ phiếu Việt Nam. Theo kỳ: b = gốc tuần/tháng/năm (đóng cửa
    điều chỉnh, nghìn đồng), pv = giá trị khớp lệnh cả kỳ; avg = thanh khoản TB một mã HOSE theo kỳ."""
    q, members = live.quotes(), live.sector_members()
    day = live.vn_data_day()
    hist = {p: vn_history.period(p, day) for p in vn_history.PERIODS}

    def pval(sym: str, p: str) -> Optional[float]:
        x, h = q.get(f"VN:{sym}", {}), (hist[p] or {}).get("stocks", {}).get(sym, {}) if p != "d" else {}
        v = (x.get("val") or 0) + h.get("val", 0)
        return v or None

    # Thanh khoản trung bình một mã HOSE theo kỳ (giá trị khớp lệnh, chỉ tính mã có giao dịch):
    # heatmap cổ phiếu theo ngành chỉ hiện mã từ mức này trở lên.
    hose = live.groups().get("HOSE", [])
    avg = {}
    for p in ("d",) + vn_history.PERIODS:
        vals = [v for v in (pval(s, p) for s in hose) if v]
        avg[p] = sum(vals) / len(vals) if vals else None
    out = {}
    bdays = {p: h["base_day"] for p, h in hist.items() if h and h.get("base_day")}
    for code, _ in VN_SECTORS:
        rows = []
        for sym in members.get(code, []):
            x = q.get(f"VN:{sym}")
            if x:
                rows.append({"sym": sym, "name": x.get("name", sym), "price": x["price"] / 1000,
                             "chg": x.get("chg"), "val": x.get("val"), "vol": x.get("vol"),
                             "b": {p: hist[p]["stocks"][sym]["b"] for p in vn_history.PERIODS
                                   if hist[p] and sym in hist[p]["stocks"]},
                             "pv": {p: pval(sym, p) for p in vn_history.PERIODS}})
        out[code] = rows
    return {"members": out, "names": dict(VN_SECTORS), "prev": live.prev_session_day(),
            "day": live.vn_data_day(), "bdays": bdays,
            "avg": avg}


@app.get("/stream")
async def stream(request: Request):
    """Luồng Server-Sent Events: lần đầu gửi toàn bộ giá, sau đó chỉ gửi các mã vừa đổi; báo khi
    chu kỳ thu thập 10 phút xong (rv đổi) để giao diện làm mới vùng tin & cảnh báo."""
    async def events():
        last = None
        sent_v = 0
        idle = 0
        while not await request.is_disconnected():
            cur = live.versions()
            if cur != last:
                last, idle = cur, 0
                snap = live.snapshot(since=sent_v)
                sent_v = snap["v"]
                yield f"data: {json.dumps(snap, ensure_ascii=False)}\n\n"
            else:
                idle += 1
                if idle >= 15:  # nhịp giữ kết nối để mạng/proxy không tự cắt
                    idle = 0
                    yield ": keepalive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Đánh giá rủi ro lệnh & nhật ký lệnh (tab "Đánh giá lệnh"; cùng bộ chấm điểm với bot Telegram)
# ---------------------------------------------------------------------------
async def _body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _evaluate(data: dict) -> dict:
    key = risk.resolve(data.get("symbol") or data.get("key") or "")
    return risk.evaluate(data, open_same=trades.open_count(key) if key else 0)


@app.post("/risk/evaluate")
async def risk_evaluate(request: Request):
    return _evaluate(await _body(request))


@app.post("/risk/settings")
async def risk_settings(request: Request):
    return {"ok": True, "settings": risk.save_settings(await _body(request))}


@app.post("/trades")
async def trade_create(request: Request):
    data = await _body(request)
    ev = _evaluate(data)
    if not ev.get("ok"):
        return ev
    return {**ev, "id": trades.create(ev, note=str(data.get("note") or ""), source="web")}


@app.post("/trades/{tid}/update")
async def trade_update(tid: int, request: Request):
    """Cập nhật cắt lỗ / chốt lời của lệnh đang mở (vd áp dụng gợi ý dời cắt lỗ)."""
    data = await _body(request)
    return trades.update(tid, data.get("stop"), data.get("target"))


@app.post("/trades/{tid}/close")
async def trade_close(tid: int, request: Request):
    data = await _body(request)
    return trades.close(tid, risk._f(data.get("price")))


# ---------------- Quản lý quỹ / danh mục (nhập tay) ----------------
@app.get("/api/portfolio")
def portfolio_data():
    body = json.dumps(portfolio.overview(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(body, media_type="application/json")


@app.post("/portfolio/funds")
async def portfolio_fund_create(request: Request):
    return portfolio.save_fund(await _body(request))


@app.post("/portfolio/funds/{fid}/update")
async def portfolio_fund_update(fid: int, request: Request):
    return portfolio.save_fund(await _body(request), fid)


@app.post("/portfolio/funds/{fid}/delete")
def portfolio_fund_delete(fid: int):
    return portfolio.delete_fund(fid)


@app.post("/portfolio/funds/{fid}/tx")
async def portfolio_tx_add(fid: int, request: Request):
    return portfolio.add_tx(fid, await _body(request))


@app.post("/portfolio/funds/{fid}/close")
async def portfolio_close(fid: int, request: Request):
    data = await _body(request)
    return portfolio.close_many(fid, data) if data.get("hks") else portfolio.close_position(fid, data)


@app.post("/portfolio/funds/{fid}/risk")
def portfolio_position_risk(fid: int, data: dict = Body(default={})):
    """Rủi ro hiện tại của một vị thế đang mở; save = lưu cắt lỗ / chốt lời theo dõi."""
    ev = portfolio.position_eval(fid, data)
    if ev.get("saved"):   # đổi cắt lỗ / chốt lời: ghi ngay một điểm để biểu đồ thấy thay đổi
        risk_history.record(fid, ev["hk"])
    return ev


@app.get("/portfolio/funds/{fid}/risk-history")
def portfolio_risk_history(fid: int, hk: str):
    """Diễn biến điểm rủi ro của vị thế từ lúc vào lệnh."""
    return risk_history.series(fid, hk)


@app.post("/portfolio/tx/{tid}/delete")
def portfolio_tx_delete(tid: int):
    return portfolio.delete_tx(tid)


@app.post("/portfolio/prices")
async def portfolio_price(request: Request):
    data = await _body(request)
    return portfolio.set_price(str(data.get("symbol") or ""), data.get("price"))


@app.get("/api/notify/chat-id")
def notify_chat_id():
    """Sau khi nhắn /start cho bot, mở URL này để lấy TELEGRAM_CHAT_ID."""
    return notifier.discover_chats()


@app.post("/notify/test")
def notify_test():
    return notifier.send_message("✅ <b>FinWatch</b> đã kết nối Telegram thành công.\n"
                                 "Bạn sẽ nhận cảnh báo mới sau mỗi chu kỳ thu thập và bản tin định kỳ.")


@app.post("/notify/digest")
def notify_digest():
    return notifier.send_digest()


@app.get("/notify/recap/preview")
def notify_recap_preview():
    """Xem trước bản 'Tóm tắt tin hôm qua' (HTML rút gọn của Telegram) — dùng cho nút trên giao diện."""
    return {"ok": True, "html": recap.build_recap(), "telegram": TELEGRAM_ENABLED,
            "hour": TELEGRAM_RECAP_HOUR}


@app.post("/notify/recap")
def notify_recap():
    """Gửi ngay bản tóm tắt tin hôm qua lên Telegram (bấm tay — gửi cả khi hôm nay đã gửi)."""
    return recap.send_recap(force=True)


@app.get("/health")
def health():
    return {"status": "ok"}
