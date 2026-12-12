# Robinhood Radar — Kiểm kê dữ liệu hiện hành (Giai đoạn 1 · Audit)

Trạng thái: **bản thiết kế, chưa triển khai**. Không file production nào thay đổi vì tài liệu này.
Ngày audit: 13/12/2026, trên commit `c7958ec` (close 11/12/2026).

## 1. Luồng dữ liệu hôm nay

```
 Phiên phân tích (ngoài repo)                       Repo công khai (GitHub Pages)
 ─────────────────────────────                      ─────────────────────────────────────────────
 ro-signals_N.html  ──copy──►  ro-signals.html ──ro_signals_skin.py──► ro_public.py ──► i18n_pack.py
 ro-desk_N.html  ──► repo desk RIÊNG (local)                 │
                                                           ro_data.js (eval inline JS, chỉ CHỌN field)
                                                              ▼
                                                           data.json  ──► miniapp/index.html
                                                              │            (Telegram Mini App)
                                          GitHub Actions ◄────┘
                                          telegram-notify.yml ──ro_notify.py──► Telegram
                                          (.github/telegram-state.json = khoá đã gửi)
```

Điểm quan trọng nhất của audit: **repo không có dữ liệu thô**. Mọi con số về giao dịch, ví và dòng tiền
đến từ phiên phân tích dưới dạng **tổng hợp đã tính sẵn**, nhúng vào HTML như hằng số JavaScript. Repo chỉ
chọn lọc và hiển thị. Vì vậy:

- Không thể "chuyển" dữ liệu trades / wallet_activity cũ vào database — chúng không tồn tại ở dạng thô.
  Lịch sử đó chỉ có thể nạp lại từ nguồn (API / RPC) nếu nguồn còn giữ.
- Thứ chuyển được là **các snapshot đầu ra** (tín hiệu, dòng tiền 90 ngày, LMI, breakout, bối cảnh BTC)
  của mỗi close, và lịch sử của chúng qua git.

## 2. Dữ liệu đang nhúng trong `ro-signals.html` (close 11/12)

| Hằng số | Kích thước | Nội dung | Phân loại |
| --- | --- | --- | --- |
| `SIG` | 30 dòng, ~18 KB | Tín hiệu theo token: nhóm (`gy/dm/td`), hành động (`buy/add/tp/exit/rebuy/event`), giá, % thay đổi, trigger, mức `kill/cost/tp`, văn bản trạng thái, chi tiết, contract | Kết quả phân tích (đầu ra luật) |
| `PX` | 23 token × 90 ngày, ~28 KB | `[close, MFI]` theo ngày | Đã xử lý (giá đóng cửa ngày + chỉ báo) |
| `FL` | 23 token, ~39 KB | Ngưỡng lệnh lớn `th` / cá voi `W` (USD); `r[i] = [mua lớn, bán lớn, mua cá voi, bán cá voi]` theo ngày, đơn vị $k; `partial`, `from`; danh sách ví top / bottom | Đã xử lý (tổng hợp từ trades) |
| `LMI` | ~30 KB | Nhãn LMI theo token theo ngày (`GEN/ABS/DIS/TRAP/NC/NA`), lý do, metrics (`gross, net, nr, n, r1, r4`, ví bot hai chiều…) | Kết quả phân tích |
| `MFX.SIG` (tính trong trang) | 23 × 90 | Trạng thái dòng tiền −1/0/1 theo ngày | Kết quả phân tích |
| `BTCV` | ~2.5 KB | Mức cảnh báo BTC, ngưỡng, bộ đếm, 20 close gần nhất, lý do | Kết quả phân tích + giá |
| `ENG` | ~3 KB | Bộ odds (as of 13/11): lớp token, xác suất chạm `be/t0/tp/t5/kill` | Kết quả backtest (nhập từ ngoài) |
| `EVID` | ~7 KB | Bằng chứng kiểm định: vũ trụ 190 token / 435 category, các biến thể luật V0–V6 và kết quả | Kết quả backtest (nhập từ ngoài) |
| `AVOID` | 48 dòng, ~14 KB | Nhật ký quét mỗi close (token loại bỏ, lỗi dữ liệu CoinGecko…) | Nhật ký phân tích |
| `LOGO` | ~2.7 KB | URL logo CoinGecko | Tham chiếu |
| Breakout BR-001 | 4 dòng | Sự kiện token mới phá đỉnh (giá, %, volume ×, thanh khoản, holder) | Kết quả phân tích |

`data.json` (296 KB, schema `ro-signal-feed/1`) là bản chiếu có chọn lọc của các hằng số trên, sinh lại
byte-identical khi dữ liệu không đổi. Hợp đồng của nó được kiểm bởi `tests/test_feed_contract.py`.

## 3. Dữ liệu ở nơi khác

| Nơi | Nội dung | Ghi chú |
| --- | --- | --- |
| Lịch sử git `ro-signals.html` | 20 phiên bản từ 31/10/2026 | Backfill được 20 snapshot, provenance = commit SHA |
| Lịch sử git `data.json` | 8 phiên bản | Đối chiếu cho backfill |
| `.github/telegram-state.json` | Khoá sự kiện đã gửi, `last_asof`, `last_digest` | Trạng thái chống gửi trùng — phải giữ ngữ nghĩa |
| `btc-dashboard.html`, `ada-dashboard.html` | Giá tháng, F&G, Wyckoff, mức giá, vùng, cone | Ngoài phạm vi Robinhood Radar; giữ nguyên |
| Báo cáo `BTC_report_*`, `ADA_*` | CSV archive nhúng (`<pre id="archive-csv">`), state JSON | Nguồn tốt cho `daily_price_history` BTC/ADA nếu muốn |
| Repo desk riêng (`HeatmapFramework-desk`) | Vị thế, NAV, lịch sử NAV, lệnh giấy, điểm số | **Dữ liệu cá nhân — không được vào database công khai** (xem §5) |

## 4. Nguồn bên ngoài được nhắc tới

CoinGecko (giá, category, logo — 66 lần nhắc), GeckoTerminal (pool, 4 lần), Crypto.com (BTC/ADA 1D).
Repo **không gọi API nào** lúc chạy; mọi lần gọi xảy ra trong phiên phân tích. Chưa có nguồn on-chain
(RPC / explorer) nào cho Robinhood Chain trong repo — đây là khoảng trống lớn nhất nếu muốn lưu trades
đầy đủ (xem `02_ARCHITECTURE.md` §4).

## 5. Phân loại và quyết định chuyển

| Lớp | Ví dụ | Vào database? | Ai được đọc |
| --- | --- | --- | --- |
| **Raw** — y nguyên từ nguồn | payload API, swap log, bar 1D như nhận | Có (`ops.raw_payloads`, `core.trades`, `core.pool_snapshots`) | Chỉ pipeline |
| **Processed** — tính lại được, tất định | close ngày đã chốt, tổng hợp mua/bán theo ngày, hoạt động ví theo ngày | Có (`core.daily_bars`, `analytics.*`) | Công khai (qua view) |
| **Analysis** — đầu ra của khung phân tích | tín hiệu, LMI, trạng thái dòng tiền, odds, mức BTC, breakout | Có, **nhập nguyên văn** từ báo cáo, gắn provenance | Công khai (qua view) |
| **Evaluation** — đo lường sau tín hiệu | signal_outcomes, backtest_runs | Có, chỉ để đánh giá, **không bao giờ nuôi ngược vào luật** | Công khai (qua view) |
| **Private book** | vị thế, NAV, lệnh giấy của bạn | **Không** trong giai đoạn 2 (khuyến nghị). Nếu cần: schema riêng, không grant cho `anon` | Chỉ bạn |
| **Trình bày** | CSS, i18n, văn bản UI | Không | — |

Nguyên tắc giữ nguyên luật giao dịch: database **không tính lại** tín hiệu, nhóm, hành động, trigger, mức
kill/TP, LMI hay odds. Nó lưu đúng những gì báo cáo công bố. Mọi phép tính lại của chính database (ví dụ
dòng tiền từ trades thô) được lưu ở cột / bảng riêng, đánh dấu `shadow`, và chỉ dùng để kiểm tra chất lượng.
