# FinWatch — Thu thập & Kiểm chứng thông tin tài chính

Hệ thống chạy bằng **Docker**, tự động thu thập số liệu tài chính thế giới từ nhiều
nguồn, **đối chiếu chéo và kiểm chứng**, rồi hiển thị trên một dashboard có **ghi rõ
từng nguồn thông tin**.

## Lĩnh vực theo dõi
- **Chứng khoán thế giới**: S&P 500, Dow Jones, Nasdaq, FTSE 100, Nikkei 225, DAX
- **Vàng**: XAU/USD
- **Dầu**: WTI, Brent
- **Crypto**: BTC, ETH, BNB, SOL, XRP
- **FX**: USD↔EUR/GBP/JPY/CNY/VND

## Nguồn dữ liệu (đều miễn phí, không cần API key)
| Nguồn | Dùng cho | Vai trò |
|-------|----------|---------|
| Frankfurter (ECB) | FX | Tham chiếu chính thức (ECB) |
| ExchangeRate-API | FX | Đối chiếu chéo |
| CoinGecko | Crypto | Tổng hợp |
| Binance | Crypto | Sàn giao dịch (đối chiếu) |
| CNBC | Chỉ số, hàng hoá | Dữ liệu thị trường |
| Yahoo Finance | Chỉ số, hàng hoá | Đối chiếu chéo |

## Thu thập tin tức (theo lĩnh vực)
Tự động lấy tin qua RSS của các hãng uy tín, phân loại vào đúng lĩnh vực, dịch tiếng Việt và kiểm chứng:
- **Nguồn:** Financial Times, MarketWatch, Seeking Alpha (thị trường); CoinDesk, Cointelegraph (crypto); OilPrice (dầu); Investing News (vàng).
- **Dịch & tóm tắt tiếng Việt:** tiêu đề + tóm tắt được dịch qua Google Translate (miễn phí, dự phòng MyMemory), có **cache** để không dịch lại.
- **Đánh giá ảnh hưởng thị trường:** mỗi tin được chấm **mức độ** (🔴 Cao / 🟠 Trung bình / ⚪ Thấp) và **chiều tác động** (🟢 Tích cực / 🔴 Tiêu cực / Trung lập) bằng heuristic từ khoá (khớp nguyên từ), có tính số nguồn đối chiếu; hiển thị kèm từ khoá tín hiệu để minh bạch.
- **Kiểm chứng tin:** ① gộp trùng theo độ tương đồng tiêu đề · ② **đối chiếu chéo** — tin có ≥2 hãng độc lập cùng đưa được gắn nhãn *"✓ Đã xác nhận"* · ③ độ mới (đánh dấu tin cũ) · ④ lưu vết link + thời gian.
- **Chỉ số Dovish/Hawkish:** đo giọng điệu chính sách tiền tệ của dòng tin — biểu đồ % (🕊️ Dovish / Trung lập / 🦅 Hawkish), điểm nghiêng ròng −100…+100 kèm kim chỉ, độ tin cậy theo số tin có tín hiệu. Trọng số = mức ảnh hưởng + xác nhận đa nguồn. Chi tiết trong `app/market_tone.py`.
- Tin FX được lọc theo từ khoá từ các feed thị trường chung.

## 4 phương thức kiểm chứng (số liệu)
1. **Đối chiếu đa nguồn** — cùng một chỉ số lấy từ ≥2 nguồn, cảnh báo nếu chênh lệch vượt ngưỡng.
2. **Độ tin cậy nguồn** — gắn mức tin cậy + cờ "chính thức", kiểm tra HTTPS.
3. **Phát hiện bất thường** — cảnh báo khi biến động vượt ngưỡng so với lần thu thập trước.
4. **Lưu vết (audit trail)** — mỗi số liệu lưu kèm URL, thời gian, dữ liệu thô và mã hash.

## Chạy

### Cách 1 — Docker (khuyến nghị)
> ⚠️ Docker Desktop trên Windows cần **WSL2**. Nếu `docker compose` báo lỗi
> *"cannot find pipe dockerDesktopLinuxEngine"* nghĩa là WSL2 chưa bật — xem mục
> [Bật WSL2](#bật-wsl2-cho-docker-windows) bên dưới.
```bash
docker compose up --build
```

### Cách 2 — Python local (không cần Docker/WSL2)
Nhấp đúp **`run-local.bat`** (hoặc chạy trong terminal). Script tự tạo `.venv`,
cài thư viện và khởi động server.

### Cách 3 — Chạy 24/7 trên VPS (không cần bật máy)
Xem **[deploy/README.md](deploy/README.md)**: một lệnh `setup-vps.sh` cài Docker + Tailscale, tự khởi
động lại khi lỗi/khởi động lại VPS, kiểm tra sức khoẻ mỗi 5 phút và sao lưu database mỗi ngày.

Sau khi chạy (cách nào cũng được), mở trình duyệt: **http://localhost:8000**

- **Giao diện duy nhất: trang chủ `/`** — "Trung tâm tin tức & cảnh báo" theo thiết kế màn 2A
  (`docs/design/`), trải kín màn hình, **4 tab** (nhớ tab đang xem; đường dẫn `#tong-quan`,
  `#co-phieu`, `#hang-hoa`, `#fx`):
  - **Tổng quan** — 6 thẻ (VN-Index, VN30, HNX-Index, S&P 500, BTC, Vàng SJC) kèm **nến ngày nhỏ 30 phiên**
    (SSI / Yahoo / Binance; vàng SJC tự ghi nến từ giá trực tiếp; nến hôm nay chạy theo giá, rê chuột xem
    mở / cao / thấp / đóng), **Lãi suất Fed · kỳ vọng thị trường** (xác suất biên lãi suất sau từng kỳ họp
    FOMC, đường lãi suất kỳ vọng, Hawkish/Dovish — tự tính theo phương pháp CME FedWatch từ hợp đồng tương lai
    Fed Funds 30 ngày ZQ qua Yahoo, EFFR của NY Fed, lịch họp của Fed; trang CME cấm lấy dữ liệu tự động nên
    chỉ đặt link sang), **tin tức theo
    4 lĩnh vực** (Chứng khoán thế giới · Vàng & Dầu · Tiền mã hoá · CK Việt Nam — mỗi nhóm 3 tin mới
    nhất kèm nhãn Dovish/Hawkish của nhóm, nút **"Xem thêm"** mở trang tin riêng của lĩnh vực; **bấm vào tin mở pop-up** xem tiêu đề dịch +
    tiêu đề gốc, tóm tắt, mức ảnh hưởng, Dovish/Hawkish và tác động ước tính lên từng thị trường, nút "Đọc bài gốc" —
    Ctrl/⌘-click hoặc chuột giữa vẫn mở thẳng bài gốc ở tab mới; trang tin lĩnh vực cũng vậy),
    Tăng/Giảm mạnh nhất (Thế giới · VN30 · HNX30, nút xem bảng xếp hạng đầy đủ), cảnh báo quan
    trọng, heatmap 12 chỉ số ngành HOSE (chọn kỳ **Ngày / Tuần / Tháng / Năm**: % so với tham chiếu, hoặc so với đóng cửa phiên cuối trước đầu tuần / tháng / năm — cập nhật theo giá trực tiếp), lịch sự kiện kinh tế trong tuần.
  - **Trang tin theo lĩnh vực** (`#tin-the-gioi`, `#tin-hang-hoa`, `#tin-crypto`, `#tin-viet-nam`) —
    toàn bộ tin của lĩnh vực (tối đa `NEWS_MAX_PER_CLASS` = 20), mỗi tin có mức ảnh hưởng, số nguồn
    xác nhận, giọng điệu Dovish/Hawkish (kèm từ khoá tín hiệu, có xử lý phủ định như "rate hike
    odds fall") và tác động ước tính tới 6 nhóm thị trường (CK thế giới, CK Việt Nam, Vàng, Dầu,
    Crypto, USD/tỷ giá). Cột phải: chỉ số Dovish/Hawkish của lĩnh vực + bảng tác động tới từng
    nhóm thị trường (điểm nghiêng co lại khi ít tin mang tín hiệu). Nút Quay lại của trình duyệt
    đưa về Tổng quan.
  - **Cổ phiếu Việt Nam** — bảng giá rổ VN30 (xếp theo giá trị khớp lệnh), độ rộng thị trường,
    thanh khoản phiên so với TB20, dòng tiền chủ động, khối ngoại ròng, chỉ số ngành (xếp hạng theo %, đường giá của kỳ + thanh % hai phía quanh 0) → bấm ngành
    (hoặc chọn tên ngành) để xem heatmap cổ phiếu thành viên (ô theo giá trị khớp lệnh, màu theo %
    phiên), tin VN. Ngoài giờ: khi SSI đã xoá số liệu để chuẩn bị phiên mới, hiển thị **kết quả phiên
    trước** (lưu lúc đóng cửa ở kv `vn_last_session`; máy tắt lúc đóng cửa thì dựng lại từ nến ngày SSI
    cho chỉ số, chỉ số ngành và các mã thuộc ngành — độ rộng đếm từ các mã đó, không có dòng tiền/khối ngoại).
    Bảng giá có cột NN mua / NN bán / Room ngoại; thẻ Giao dịch khối ngoại (top mua/bán ròng HOSE). Nút
    **Ngày / Tuần / Tháng / Năm** ở đầu màn đổi toàn bộ số liệu theo kỳ (cookie `vnp`, tính ở server):
    % so với đóng cửa điều chỉnh phiên cuối trước kỳ, KL / giá trị / khối ngoại cộng dồn cả kỳ, độ rộng,
    thanh khoản 3 sàn. Lịch sử các phiên đã đóng cửa lấy một lần mỗi ngày từ API công khai VNDirect
    (`app/vn_history.py`); phiên hiện tại lấy trực tiếp từ SSI. Mua/bán chủ động chỉ có số liệu phiên.
    Heatmap cổ phiếu (VN và Mỹ) chỉ hiện mã có thanh khoản từ mức trung bình thị trường trở lên.
    Thẻ **Khẩu vị rủi ro thị trường** (`app/market_risk.py`): thang 0–100 theo kỳ đang chọn, gộp 6 chỉ báo
    của HOSE — độ rộng, beta cao vs beta thấp, đầu cơ (giá < 10.000 đ) vs 30 bluechip, thanh khoản so với
    60 phiên trước kỳ, khối ngoại so với bình quân 1 năm, biến động VNINDEX so với 1 năm trước; kèm điểm
    các kỳ trước (20 phiên / 12 tuần / 12 tháng / 2 năm). Lịch sử VNDirect lấy từ tháng 9 hai năm trước.
  - **CK Mỹ** — 11 nhóm ngành S&P 500 (quỹ Sector SPDR) và ~230 cổ phiếu lớn nhất các ngành, dữ liệu
    Yahoo Finance (trễ ~15 phút, lấy mỗi 10 phút): chọn kỳ Hôm nay / 1 tuần / 1, 3, 6 tháng / YTD / 1 năm;
    heatmap ngành (ô theo tổng tài sản quỹ) → bấm ngành để xem heatmap cổ phiếu (ô theo vốn hoá); bảng
    đánh giá (xếp hạng, so với trung bình 11 ngành, điểm kỹ thuật kiểu SCTR tự tính, luân chuyển kiểu
    RRG: Dẫn dắt / Cải thiện / Suy yếu / Tụt hậu); độ rộng, khẩu vị rủi ro (nhóm tấn công XLK·XLY·XLC
    so với phòng thủ XLP·XLU·XLV), ngành dẫn đầu / tụt hậu. Danh sách cổ phiếu mỗi ngành nằm trong
    `app/us_market.py` (`MEMBERS`). Yahoo không có API chính thức nên nguồn có thể thay đổi.
  - **Cài đặt** (nút ⚙ trên thanh công cụ) — gom mọi tuỳ chọn: Quản lý vốn & margin (quy mô vốn, rủi ro
    tối đa, phí, tỷ lệ margin SSI / Binance + tỷ lệ trực tiếp từ sàn), Thông báo Telegram (trạng thái, cấu hình
    đang dùng từ .env, gửi tin thử / bản tin / xem tóm tắt hôm qua), Quỹ · danh mục (sửa / tạo quỹ), Giao diện
    (màn mở mặc định, kỳ thống kê Cổ phiếu VN / CK Mỹ, toàn màn hình, đặt lại tuỳ chọn hiển thị) và Hệ thống
    (chu kỳ cập nhật, số nguồn, /health).
  - **Danh mục** — quản lý quỹ / danh mục đầu tư **nhập tay** (không kết nối tài khoản sàn): nhiều quỹ
    (vd CK Việt Nam · SSI theo VND, Crypto · Binance theo USD), giao dịch Nạp / Rút tiền, Mua / Bán, Cổ tức
    tiền, Cổ tức cổ phiếu / thưởng, Phí · thuế, Thu nhập khác. Giá vốn bình quân (gồm phí), lãi/lỗ chưa / đã
    thực hiện, cổ tức, lãi/lỗ hôm nay, tỷ trọng và phân bổ theo loại tài sản; định giá theo giá trực tiếp
    (cổ phiếu VN, vàng, dầu, crypto…), tài sản ngoài danh sách (chứng chỉ quỹ, trái phiếu, tiết kiệm…) cập nhật
    giá tay. NAV / chứng chỉ quỹ (nạp/rút không làm méo hiệu suất) và biểu đồ so với VN-Index / BTC… — NAV
    lưu tự động mỗi ngày. Xoá giao dịch nhập sai là số liệu tự tính lại. 
    **Đặt lệnh kiểu sàn** trong mỗi quỹ: ① chọn sản phẩm (Chứng khoán VN · Coin · Vàng, hàng hoá · Tài sản
    khác · Tiền mặt) → ② chọn hình thức (Spot / HĐTL / Mua luôn) → ③ phiếu lệnh Mua/Bán hoặc Long/Short, xem
    trước phí, ký quỹ, giá thanh lý, tiền còn lại. **Đóng lệnh** ngay ở bảng vị thế: 25/50/75/100 %, giá thị
    trường hoặc tự nhập; màn đóng chỉ liệt kê vị thế đang mở, chọn một, nhiều hoặc tất cả; tab Lệnh đã đóng có giá vào, giá đóng, lãi/lỗ từng lệnh và tỷ lệ
    lãi. Phí trống thì tự tính theo Cài đặt. Chỉ ghi sổ, không gửi lệnh lên sàn.
    **Rủi ro vị thế đang mở**: nút mắt ở mỗi vị thế (và lệnh mua/mở còn hiệu lực trong lịch sử) mở đánh giá rủi ro
    theo giá hiện tại, tự cập nhật mỗi 30 giây. Biểu đồ điểm rủi ro từ lúc vào lệnh tới nay: nét liền là điểm đã ghi
    (mỗi 10 phút), nét đứt là ước tính từ giá quá khứ. Điểm 0–100 = thị trường theo chiều vị thế + 8 điểm mỗi vi phạm + 3 điểm
    mỗi chú ý + đòn bẩy thực tế; kèm số tiền còn có thể mất so với NAV quỹ, khoảng cách tới giá thanh lý, thang giá
    lãi/lỗ (cắt lỗ, chốt lời, hoà vốn, ±1/±2 ATR). Đặt cắt lỗ / chốt lời ngay tại đó để theo dõi (không gửi lên sàn,
    không tự đóng vị thế). Tài sản tự nhập không có dữ liệu thị trường nên không chấm điểm.
    **Loại giao dịch** theo nhóm sản phẩm: crypto = Spot / HĐTL, hàng hoá = HĐTL / Mua luôn (vàng SJC chỉ
    Mua luôn), cổ phiếu VN & tài sản khác = Mua luôn. HĐTL ghi chiều Long / Short và đòn bẩy: mở vị thế chỉ
    trừ ký quỹ (danh nghĩa / đòn bẩy) + phí, giá trị vị thế = ký quỹ ± lãi/lỗ theo chiều, đóng vị thế trả lại
    ký quỹ ± lãi/lỗ; form hiện giá trị danh nghĩa, ký quỹ và giá thanh lý ước tính. Lệnh có đòn bẩy từ
    Đánh giá lệnh được điền sẵn thành HĐTL.
    **Biểu đồ chỉ số của quỹ**: NAV so với vốn ròng hoặc hiệu suất % so với chỉ số tham chiếu (chọn khoảng thời gian),
    lãi/lỗ từng ngày đã loại tiền nạp/rút, lãi/lỗ đến từ đâu, quỹ so với chỉ số (lợi nhuận, sụt giảm, biến động)
    và tỷ trọng theo mã.
    **Đánh giá danh mục**: biểu đồ radar so sánh các quỹ theo 6 tiêu chí (hiệu suất, vượt chỉ số, ổn định,
    chống sụt giảm, đa dạng hoá, chọn mã · điểm 0–100), bảng chỉ số (biến động năm hoá, sụt giảm tối đa,
    lợi nhuận / biến động, beta, số mã hiệu dụng, tỷ trọng mã lớn nhất…), nhận xét mô tả, biểu đồ đóng góp
    lãi/lỗ theo mã và sụt giảm từ đỉnh. Telegram: `/danhmuc`.
  - **Giá vàng, dầu, crypto** — Bitcoin (biểu đồ 24h, vốn hoá), 8 đồng tiền mã hoá, vàng SJC /
    thế giới, dầu WTI / Brent, bạc, đồng, khí tự nhiên, cà phê.
  - **FX** — 8 cặp tiền kèm giá mua/bán Vietcombank, chỉ số Dovish/Hawkish, tin ngoại hối.
  - **Đánh giá lệnh** (`#lenh`) — nhập lệnh (cổ phiếu VN, vàng SJC/thế giới, bạc, dầu, khí, đồng,
    cà phê, crypto; Mua/Bán, giá vào, cắt lỗ, chốt lời, khối lượng) → **điểm rủi ro 0–100** từ 8 yếu tố
    cơ bản: xu hướng thị trường chung, chính sách tiền tệ (Dovish/Hawkish), tin tức liên quan tới mã,
    sự kiện kinh tế 48 giờ tới, biến động & đuổi giá/sát trần sàn, thanh khoản, khối ngoại trên mã,
    độ tin cậy dữ liệu; cộng **kiểm tra quản lý vốn** (có cắt lỗ, R:R, % vốn rủi ro, tỷ trọng, lô chẵn,
    khối lượng tối đa theo cài đặt). **Nhật ký lệnh** lưu điểm rủi ro lúc vào, lãi/lỗ theo giá trực
    tiếp; cứ 2 phút đánh giá lại lệnh đang mở và **cảnh báo** (giao diện + Telegram) khi chạm/tiến sát
    cắt lỗ, đạt chốt lời, rủi ro tăng mạnh hoặc có tin bất lợi mới. Vốn & giới hạn rủi ro lưu trong
    database cục bộ. Cùng bộ chấm điểm dùng cho bot Telegram:
    `/danhgia MUA FPT 58.2 SL 56 TP 62 KL 1000` (chỉ đánh giá), `/vaolenh …` (đánh giá + lưu),
    `/lenhmo`, `/dong 12 [giá]`, `/caidat 500000000 2 20`, `/lichtuan`, `/danhmuc`, `/trogiup` — bot chỉ nhận lệnh từ đúng
    `TELEGRAM_CHAT_ID`. Kết quả là đánh giá định lượng để tham khảo, không phải khuyến nghị mua/bán.
  - **Nếu vào lệnh này — tiền mất / được**: ngay dưới điểm rủi ro, hai ô số tiền **thực nhận** khi chạm cắt
    lỗ và khi chạm chốt lời (₫, kèm % tổng vốn và % vốn tự có khi dùng margin), đã trừ phí giao dịch hai
    chiều, thuế bán 0,1% (cổ phiếu VN) và lãi vay margin / funding Futures theo số ngày giữ lệnh (chỉnh được,
    mặc định 3 ngày cổ phiếu, 1 ngày coin). Bảng chi tiết từng khoản, giá hoà vốn sau phí & thuế, tỷ lệ
    lời/lỗ thực và tỷ lệ thắng tối thiểu để không lỗ. Chưa nhập khối lượng thì tính theo khối lượng tối đa
    theo cài đặt. Phí %/chiều (cổ phiếu VN 0,15%, Binance Spot 0,1%, Futures 0,05%) chỉnh ở Cài đặt → Quản lý vốn & margin.
  - **Gợi ý cắt lỗ / chốt lời tham chiếu** (`app/levels.py`, nến ngày SSI / Binance / Yahoo; SJC theo
    biến động % vàng thế giới): ATR(14), hỗ trợ/kháng cự fractal 60 phiên. Lệnh mới — cắt lỗ dưới hỗ trợ gần
    nhất 0,25×ATR (hoặc 1,5×ATR), chốt lời 2R hoặc ngay trước kháng cự trong 1,5–3R, mốc 1,5R/2R/3R, khối
    lượng tối đa theo ngân sách rủi ro; nút **✨ Gợi ý** trên form, bấm **Dùng** để điền. Vị thế **đang giữ**
    (tick "Vị thế đang giữ" hoặc `VITHE` trên Telegram, cho phép giá vào cũ): lãi ≥1R → dời cắt lỗ về hoà vốn,
    ≥2R → Chandelier (đỉnh từ khi vào lệnh − 3×ATR, 2×ATR khi rủi ro thị trường Cao), cắt lỗ chỉ dời theo
    hướng có lợi, giá vượt chốt lời → mục tiêu kế tiếp. Nhật ký lệnh có cột **Gợi ý** + nút **Áp dụng**,
    cảnh báo (giao diện/Telegram) khi có gợi ý dời cắt lỗ; Telegram `/goiy MUA FPT [giá] [KL]`,
    `/capnhat 12 SL 57 TP 63`. Chỉ là mức tham chiếu kỹ thuật, không phải khuyến nghị đầu tư.
  - **Margin theo từng lệnh & rủi ro đòn bẩy** — ô **Margin · đòn bẩy** trên form (chọn nhanh: cổ phiếu vay
    30/40/50%, coin 2–20x). Khi dùng margin, mỗi lệnh chọn **sàn** và thông số riêng (điền sẵn từ Cài đặt):
    • **SSI** (cổ phiếu): tỷ lệ call / tỷ lệ xử lý (tỷ lệ ký quỹ = (giá trị CK − nợ) / giá trị CK), lãi vay %/năm;
    • **Binance Futures** USDⓈ-M: MMR (mặc định BTC 0,4%, ETH 0,5%, coin khác 1%), mốc cảnh báo margin ratio
      (thanh lý ở 100%), funding %/8h trên giá trị danh nghĩa;
    • **Binance Margin** cross/isolated: Margin Level (tài sản / nợ) call 1,3 và thanh lý 1,1, lãi vay %/năm;
    • **Tuỳ chỉnh** (hàng hoá): ký quỹ duy trì, tỷ lệ call tuỳ chọn.
    **Tự cập nhật theo sàn** (bật mặc định trong Cài đặt): funding Binance Futures (mỗi phút, quy về %/8h, kèm
    đếm ngược tới kỳ funding) và lãi vay Binance Margin VIP 0 (mỗi 10 phút, %/năm — mua vay USDT, bán khống vay
    coin) lấy trực tiếp từ API công khai của Binance; mất kết nối quá 30 phút thì dùng giá trị nhập tay. SSI không
    công bố tỷ lệ margin trực tuyến nên vẫn nhập theo hợp đồng.
    Kết quả: vốn tự có/ký quỹ, tiền vay (hoặc giá trị danh nghĩa), **giá call / cảnh báo** và **giá bán giải
    chấp / thanh lý**, chỉ số ký quỹ hiện tại theo cách sàn hiển thị, chi phí margin mỗi ngày. Kiểm tra: vượt 2x
    (cổ phiếu, tỷ lệ ký quỹ ban đầu tối thiểu 50%), vượt 10x (Binance Margin) hoặc giới hạn tự đặt, cắt lỗ nằm
    sau ngưỡng call/xử lý, khoảng cách tới ngưỡng xử lý theo số lần biến động ngày, kịch bản 2 phiên giảm sàn
    khi hàng chưa về (T+2) hoặc biến động ngược 3×, % vốn tự có mất khi chạm cắt lỗ, đủ vốn ký quỹ, chi phí
    margin so với mục tiêu. Các kiểm tra cộng vào điểm rủi ro, thêm tối đa +20 điểm theo đòn bẩy (10×log₂).
    Cấu hình margin lưu cùng lệnh; nhật ký có cột **Margin** (chỉ số ký quỹ theo giá trực tiếp, ngưỡng, lãi
    vay/funding tích luỹ — lãi/lỗ đã trừ chi phí, kèm % trên vốn tự có) và cảnh báo khi còn ≤ 3% tới ngưỡng
    call, bị call margin hoặc chạm ngưỡng xử lý/thanh lý. Telegram: `VAY 50` / `DB 10`, sàn `FUT` / `MG`,
    thông số `CALL`, `XL` (hoặc `MMR`), `LAI` (hoặc `FUND`) — vd `/danhgia MUA BTC SL 78000 KL 0.05 DB 10 FUT`.
  - Ô tìm kiếm trên thanh công cụ lọc nhanh mã/tên. Nút **⛶** vào chế độ toàn màn hình;
    trên điện thoại các vùng tự xếp 1–2 cột.
- **Thời gian thực** (không cần tải lại trang, không có nút cập nhật thủ công):
  - **Chứng khoán Việt Nam trong giờ khớp lệnh** (9:00–11:30, 13:00–14:45) có nhịp riêng: giá toàn sàn
    HOSE (gồm VN30; kèm khối lượng, độ rộng, thanh khoản, dòng tiền, khối ngoại), HNX30 và chỉ số sàn mỗi
    3 giây (`VN_LIVE_INTERVAL_SECONDS`) — lệch so với bảng giá SSI iBoard chỉ vài giây; chỉ số ngành và
    danh sách rổ VN30 mỗi 15 giây (`VN_BOARD_INTERVAL_SECONDS`).
    Tab Cổ phiếu / Tổng quan tự làm mới bảng giá, độ rộng, thanh khoản, top tăng/giảm mỗi ~10 giây
    (chỉ khi đang mở tab đó). Nghỉ trưa / sau ATC: mỗi phút; ngoài giờ: mỗi 10 phút.
  - **Giá trực tiếp** lấy mỗi 15 giây (`LIVE_INTERVAL_SECONDS`) từ Binance (crypto), CNBC
    (chỉ số, hàng hoá, tỷ giá) và SSI iBoard (chỉ số sàn, chỉ số ngành, cổ phiếu VN) rồi **đẩy ngay**
    lên giao diện qua luồng `/stream` (Server-Sent Events — lần đầu gửi toàn bộ, sau đó chỉ các mã
    vừa đổi giá). Ô số nháy xanh khi tăng, đỏ khi giảm; % hiển thị là **% trong phiên**
    (crypto: 24h). Đèn trên thẻ chỉ số: xanh nhấp nháy = đang giao dịch, xám = thị trường đóng cửa.
  - Dữ liệu chu kỳ chậm mỗi 5 phút (`MARKET_INTERVAL_SECONDS`): vàng SJC (PNJ), tỷ giá
    Vietcombank, vốn hoá crypto (CoinGecko), sparkline, lịch sự kiện (ForexFactory, mỗi giờ).
  - **Tin tức & kiểm chứng đa nguồn** chạy tự động mỗi 10 phút (`COLLECT_INTERVAL_SECONDS`);
    xong chu kỳ, vùng tin / cảnh báo / Tăng-Giảm / Dovish-Hawkish tự thay nội dung tại chỗ.
  - Thanh công cụ: "● TRỰC TIẾP · giá HH:MM:SS · tin HH:MM". Mất kết nối sẽ chuyển đỏ và
    tự kết nối lại.
  - Lưu ý: giá trực tiếp lấy từ một nguồn mỗi mã để đủ nhanh; đối chiếu chéo nhiều nguồn
    vẫn thực hiện ở chu kỳ 10 phút.
- Dữ liệu lưu tại `./data/finwatch.db` (SQLite).

### Xem trên điện thoại
- **Cùng Wi-Fi nhà:** `http://<IP-LAN-của-máy>:8000` — xem IP bằng lệnh `ipconfig` (dòng IPv4,
  dạng `192.168.x.x`); IP có thể đổi khi router khởi động lại.
- **Ở bất cứ đâu (4G) qua Tailscale** — riêng tư, chỉ thiết bị đăng nhập tài khoản Tailscale của
  chủ máy mới vào được: bật app Tailscale trên điện thoại rồi mở
  **`https://<tên-máy>.<tailnet>.ts.net`** (xem đúng địa chỉ bằng `tailscale serve status`).
  Cài đặt: `tailscale serve --bg --https=443 http://127.0.0.1:8000`.
  - Cơ chế: *Tailscale Serve* chuyển cổng HTTPS 443 trong mạng Tailscale vào `127.0.0.1:8000`, nên không
    cần mở thêm cổng tường lửa Windows. Địa chỉ không cần ghi số cổng.
  - Xem cấu hình: `tailscale serve status` · Tắt: `tailscale serve --https=443 off`.
  - Tailscale tự chạy cùng Windows; cấu hình Serve được giữ lại sau khi khởi động lại máy.
  - `DASHBOARD_URL` trong `.env` đã trỏ tới địa chỉ này để link trong tin Telegram mở được từ điện thoại.

### Bật WSL2 cho Docker (Windows)
Mở **PowerShell với quyền Administrator** rồi chạy:
```powershell
wsl --install
```
Khởi động lại máy, mở Docker Desktop, đợi báo *Engine running*, sau đó
`docker compose up --build`.

## Thông báo Telegram
Luồng hoàn chỉnh: **thu thập → kiểm chứng → hiển thị giao diện → gửi Telegram**.

**Hệ thống gửi gì?**
- **⏰ Tổng hợp mỗi giờ** (mặc định, `TELEGRAM_BATCH_MINUTES=60`, đúng phút 00 giờ VN) — KHÔNG gửi liên tục
  sau từng chu kỳ 10 phút; mỗi giờ một tin nhắn, chỉ gồm thông tin quan trọng, giờ nào không có gì thì không gửi:
  - 📈📉 Biến động **≥ ±`TELEGRAM_MOVE_PCT`% (mặc định 1,5%)** của VN-Index, VN30, HNX, S&P 500, Nasdaq, Dow,
    Nikkei, FTSE, DAX, vàng thế giới/SJC, bạc, dầu WTI/Brent, khí tự nhiên, BTC, ETH, USD/VND, EUR/USD,
    USD/JPY, USD/CNY (crypto & tỷ giá: 24h); mỗi mã chỉ báo lại khi vượt thêm một bậc (1,5% → 3% → 4,5%…).
  - ⭐ Tin quan trọng ảnh hưởng thị trường (`market_importance` ≥ `REPORT_MIN_IMPORTANCE`), chưa gửi lần nào.
  - 🦅🕊️ Giọng điệu chính sách tiền tệ đổi chiều; 📌 cảnh báo lệnh đang mở (riêng chạm cắt lỗ vẫn gửi ngay).
  - Đặt `TELEGRAM_BATCH_MINUTES=0` để quay lại chế độ gửi ngay bên dưới.
- **🚨 Biến động & cảnh báo** (chỉ khi `TELEGRAM_BATCH_MINUTES=0`) — sau mỗi chu kỳ thu thập, chỉ gửi khi có điều MỚI:
  - 🚀📉 **Biến động mạnh trong phiên** (crypto, tỷ giá: 24h) vượt ngưỡng — chứng khoán ±1.5%,
    hàng hoá ±2.5%, crypto ±5%, tỷ giá ±0.8%. Nếu biến động tăng lên gấp 2, gấp 3 ngưỡng sẽ báo
    thêm (mỗi bậc 1 lần/ngày). % trong phiên lấy từ nguồn (CNBC, Yahoo, CoinGecko, Binance).
  - ⚡ **Đột biến trong ~1 giờ** — chứng khoán ±1%, hàng hoá ±1.5%, crypto ±3%, tỷ giá ±0.5%.
  - 🦅🕊️ Giọng điệu chính sách tiền tệ đổi chiều (Dovish ↔ Hawkish).
  - 🛡️ Sự cố dữ liệu: chỉ số mất toàn bộ nguồn, các nguồn lệch nhau vượt ngưỡng.
- **📅 Lịch tuần tới** — tối Chủ nhật (thử 19:05–23:05 giờ VN, ngay khi ForexFactory đã sang tuần mới;
  mỗi tuần gửi một lần): sự kiện kinh tế mức Cao / Trung bình từng ngày Thứ Hai–Thứ Sáu kèm dự báo, kỳ
  trước và thị trường dễ bị ảnh hưởng (vd lãi suất Fed → USD, vàng, CK Mỹ, crypto), cùng mục **Diễn biến
  quốc tế cần theo dõi** (thượng đỉnh, bầu cử, OPEC+, thuế quan, trừng phạt, xung đột… lọc từ tin quan trọng
  4 ngày qua). Gõ `/lichtuan` để xem bất cứ lúc nào. Trên trang chủ, khung lịch tự chuyển sang tuần tới vào
  cuối tuần khi nguồn đã có (trước đó hiện tuần vừa qua kèm ghi chú) và có thêm mục diễn biến quốc tế.
- **🗞 Tóm tắt tin ngày hôm qua** — mỗi sáng lúc `TELEGRAM_RECAP_HOUR` (mặc định 7:00 giờ VN): mọi tin có
  giờ đăng trong ngày hôm qua (gom từ các lần thu thập, kể cả tin sáng nay mới lấy được), số tin / nguồn /
  tin ảnh hưởng cao, giọng điệu Dovish/Hawkish cả ngày + tác động ước tính tới CK, vàng, dầu, crypto, USD,
  giá chốt các chỉ số chính, rồi theo từng lĩnh vực tối đa 5 tin quan trọng nhất (link bài gốc), cuối cùng
  là lịch sự kiện kinh tế hôm nay. **Chỉ gồm tin quan trọng, ảnh hưởng lớn tới thị trường**: mỗi tin được chấm
  điểm `market_importance` (vĩ mô – chính sách trong tiêu đề +3, toàn thị trường +2, mức ảnh hưởng Cao +3,
  tín hiệu Dovish/Hawkish +2, ≥2 nguồn xác nhận +2…, tin mềm như giải thưởng/khai trương −4); chỉ tin đạt
  `REPORT_MIN_IMPORTANCE` (mặc định 5) được đưa vào — áp dụng cho cả mục tin của bản tin 8h/20h. Phần tác
  động thị trường chỉ hiện khi có ≥2 tin mang tín hiệu. Mỗi ngày gửi một lần; server tắt lúc 7:00 thì tự gửi bù khi bật lại
  (trước 23:00). Báo rõ nếu hôm qua server chỉ chạy một phần ngày. Nút **"🗞 Tóm tắt hôm qua"** ở tab Tổng
  quan để xem trước và gửi ngay.
- **📰 Tin tức mới** — tin nhắn RIÊNG, chia theo 4 nhóm như màn hình chính (📈 Chứng khoán thế giới ·
  🛢️ Vàng & Dầu · 🪙 Tiền mã hoá · 🇻🇳 CK & Doanh nghiệp VN). Mỗi tin: mức ảnh hưởng (🔴/🟠/⚪), tiêu đề
  (link bài gốc), giờ đăng (giờ VN), nguồn, ✓ số nguồn xác nhận, chiều tác động, tóm tắt.
  - `TELEGRAM_NEWS_MODE`: `important` (mặc định — chỉ tin ảnh hưởng Cao) hoặc `all` (mọi tin mới).
    Đo thực tế: ~1,2 tin mới mỗi 10 phút (~170 tin/ngày); chế độ `important` khoảng một nửa.
  - `TELEGRAM_NEWS_GROUPS`: chỉ nhận một số nhóm, vd `vn,crypto` (để trống = tất cả).
  - Chỉ tin đăng trong `TELEGRAM_NEWS_MAX_AGE_HOURS` giờ (mặc định 6); tối đa
    `TELEGRAM_MAX_NEWS_PER_ALERT` tin/tin nhắn (mặc định 8), tin dư sang chu kỳ sau.
  - **Lần đầu bật** chỉ gửi các tin ưu tiên nhất, phần tồn đọng được bỏ qua (không gửi dồn).
  - **Giờ yên lặng** `TELEGRAM_SILENT_HOURS=23-6`: tin vẫn tới nhưng không reo chuông.
  - Tin Việt Nam được chấm mức ảnh hưởng bằng từ khoá tiếng Việt (giảm sàn, lao dốc, khởi tố,
    huỷ niêm yết, lãi kỷ lục…) trong `app/enrich.py`.
- **Bản tin định kỳ** (mặc định 8h & 20h giờ VN): biến động đáng chú ý nhất, giá + % trong phiên
  của mọi chỉ số, kết quả kiểm chứng, chỉ số Dovish/Hawkish, 5 tin nổi bật.

Ngưỡng biến động chỉnh trong `app/config.py` (`MOVE_ALERT_PCT`, `SPIKE_ALERT_PCT`). Nếu thấy
quá nhiều tin, đặt `TELEGRAM_NEWS_REQUIRE_VERIFIED=1` trong `.env` để chỉ nhận tin đã được ≥2 hãng xác nhận.

Mỗi cảnh báo chỉ gửi **một lần** (lưu ở bảng `notifications`). Nếu gửi lỗi, chu kỳ sau tự thử lại.

**Cài đặt (5 phút):**
1. Trên Telegram, chat với **@BotFather** → gõ `/newbot` → đặt tên → nhận **token**.
2. Sao chép `.env.example` thành `.env`, dán token vào `TELEGRAM_BOT_TOKEN=`.
3. Khởi động lại server, mở Telegram và nhắn **`/start`** cho bot của bạn
   (muốn gửi vào nhóm: thêm bot vào nhóm rồi nhắn một tin trong nhóm).
4. Mở **http://localhost:8000/api/notify/chat-id** → copy số `chat_id` vào `TELEGRAM_CHAT_ID=` trong `.env`.
5. Khởi động lại server. Trang chủ hiện **✈ Telegram · BẬT**; bấm **✈ Gửi bản tin** để thử.

Tuỳ chọn khác trong `.env`: giờ gửi bản tin, chỉ gửi tin đã xác nhận hay mọi tin ảnh hưởng cao,
proxy (khi mạng chặn Telegram), `DASHBOARD_URL` (đổi thành IP máy để bấm link từ điện thoại).

## Đường dẫn hệ thống
Không có API dữ liệu công khai; chỉ giữ các đường dẫn phục vụ giao diện và cài đặt:
- `GET /stream` — luồng giá trực tiếp cho trang chủ (Server-Sent Events)
- `POST /notify/digest` — nút "✈ Gửi bản tin" · `POST /notify/test` — gửi tin thử
- `GET /api/notify/chat-id` — liệt kê chat đã nhắn cho bot (bước 4 cài Telegram)
- `GET /api/us-market` — nhóm ngành CK Mỹ + cổ phiếu thành viên + đánh giá (JSON)
- `GET /health` — kiểm tra server còn chạy

## Cấu trúc
```
app/
  config.py          # nguồn, danh mục, ngưỡng kiểm chứng, từ khoá tin
  collectors/        # crypto / fx / market (cnbc, yahoo) / news (RSS)
  verify.py          # 4 phương thức kiểm chứng số liệu
  news_service.py    # gộp trùng + đối chiếu chéo + đánh giá ảnh hưởng
  enrich.py          # dịch tiếng Việt + chấm mức ảnh hưởng thị trường
  market_tone.py     # chỉ số Dovish/Hawkish
  live.py            # giá trực tiếp 15 giây (Binance, CNBC, SSI) + luồng /stream
  marketdata.py      # dữ liệu chu kỳ chậm: vàng SJC, tỷ giá VCB, lịch sự kiện, sparkline
  homepage.py        # view-model trang chủ (các tab)
  risk.py            # chấm điểm rủi ro lệnh theo fundamental + kiểm tra quản lý vốn
  trades.py          # nhật ký lệnh, lãi/lỗ, theo dõi & cảnh báo lệnh đang mở
  levels.py          # gợi ý cắt lỗ / chốt lời tham chiếu (ATR, hỗ trợ/kháng cự, R, Chandelier)
  telegram_bot.py    # nhận lệnh /danhgia, /vaolenh, /lenhmo, /dong qua Telegram
  recap.py           # tóm tắt tin ngày hôm qua, gửi Telegram 7:00 mỗi sáng
  fedwatch.py        # kỳ vọng lãi suất Fed theo phương pháp CME FedWatch (ZQ futures, EFFR, lịch FOMC)
  position_risk.py   # rủi ro vị thế đang mở theo giá hiện tại: điểm, kiểm tra, thang giá
  risk_history.py    # ghi và dựng lại diễn biến điểm rủi ro của vị thế từ lúc vào lệnh
  portfolio.py       # quản lý quỹ / danh mục nhập tay: giao dịch, giá vốn, NAV/ccq, lịch sử NAV
  week_ahead.py      # lịch tuần tới + diễn biến quốc tế, gửi Telegram tối Chủ nhật, lệnh /lichtuan
  margin_rates.py    # funding Binance Futures + lãi vay Binance Margin trực tiếp (Cài đặt → Quản lý vốn & margin)
  storage.py         # SQLite + audit trail (readings / verifications / news)
  notifier.py        # gửi Telegram: cảnh báo tức thời + bản tin định kỳ
  pipeline.py        # thu thập -> kiểm chứng -> lưu -> dịch -> thông báo
  main.py            # FastAPI + scheduler + routes
  templates/         # home.html (trang chủ — giao diện duy nhất)
```

> Số liệu chỉ mang tính tham khảo, không phải khuyến nghị đầu tư.
