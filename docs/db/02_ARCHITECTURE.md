# Robinhood Radar — Kiến trúc database (Giai đoạn 1 · Thiết kế)

Trạng thái: **đã duyệt 13/12/2026 theo các lựa chọn khuyến nghị ở §11**. Code và migration ở giai đoạn 2 đã xong và đã kiểm trên Postgres cục bộ. Chưa tạo project cloud, production chưa đổi. Các bước tiếp theo nằm trong `04_RUNBOOK.md`.
Đọc kèm: `01_DATA_INVENTORY.md` (audit), `03_SCHEMA.md` (schema + ERD).

## 1. Khuyến nghị tóm tắt

**Supabase PostgreSQL làm hệ thống lưu trữ chính, GitHub Pages tiếp tục phục vụ snapshot tĩnh.**

```
                 ┌─────────── nguồn ───────────┐
 Phiên phân tích │ ro-signals_N.html (đầu ra)  │   API / RPC (dữ liệu thô — giai đoạn 2b)
                 └──────────────┬──────────────┘          │
                                ▼                         ▼
        GitHub Actions (push + cron)  ── role `ingest` (DB URL trong GitHub Secrets) ──►  Supabase Postgres
            │  ro_data.js → JSON → loader.py (idempotent, ghi ops.ingest_runs)               │  schemas: ops, core,
            │                                                                                │  analytics, signals, api
            │  ◄──────────── export.py: đọc view `api.*`, sinh data.json ──────────────────────┘
            ▼
     GitHub Pages: data.json + history/*.json (tĩnh, CDN, không tốn egress DB)
            ▼
     Mini App / ro-signals.html  ── (tuỳ chọn) ──►  Edge Function `history` (phân trang, rate limit)
```

Vì sao lai (hybrid) thay vì để frontend gọi thẳng database:

1. **Rollback rẻ nhất có thể.** Frontend vẫn đọc `data.json` như hôm nay. Chỉ có *ai sinh ra* `data.json`
   là đổi. Quay lại = bật lại bước `ro_data.js` trong workflow.
2. **Không khoá quyền cao ở frontend, và gần như không có khoá nào.** Đọc "hôm nay" là file tĩnh. Chỉ truy
   vấn lịch sử mới cần API, và API đó dùng khoá `anon` (công khai theo thiết kế) + RLS chỉ cho SELECT trên view.
3. **Chi phí và tải.** Mọi người dùng Mini App đọc từ CDN của GitHub; database chỉ phục vụ pipeline và
   các truy vấn lịch sử hiếm.
4. **Chịu lỗi.** Supabase tạm dừng / sập → trang vẫn chạy với snapshot cuối.

## 2. Các phương án đã cân nhắc

| Phương án | Ưu | Nhược | Chi phí ước tính* |
| --- | --- | --- | --- |
| **A. Supabase + Pages tĩnh (khuyến nghị)** | Postgres thật, RLS, Edge Functions, backup; frontend không đổi | Thêm một dịch vụ phải vận hành; gói Free tự tạm dừng khi không hoạt động | Free khi thử (shadow); Pro ~$25/tháng khi lưu trades |
| B. Frontend gọi thẳng PostgREST của Supabase | Ít code nhất | Mọi lượt mở Mini App chạm DB; khó rate limit; sập DB = sập app | như A, egress cao hơn |
| C. SQLite/DuckDB file trong repo hoặc Release | $0, không server, git là audit log | Repo công khai = dữ liệu công khai; không nhiều người ghi; file lớn dần làm nặng repo | $0 |
| D. Cloudflare D1 + Workers | Rẻ, rate limit tốt ở edge | SQLite (không có RLS, kiểu dữ liệu nghèo hơn), ít công cụ phân tích | ~$5/tháng |
| E. Postgres tự host (VPS) | Toàn quyền | Bạn tự lo backup, bảo mật, vá lỗi | ~$5–10/tháng + công vận hành |

\* Giá theo hiểu biết của tôi tới giữa 2026, **phải kiểm lại trên trang giá của nhà cung cấp trước khi chọn**:
Supabase Free ~500 MB DB, ~5 GB egress, tự pause sau ~7 ngày không có request; Pro $25/tháng gồm ~8 GB disk,
backup hằng ngày giữ 7 ngày; PITR là add-on trả thêm.

## 3. Nguyên tắc dữ liệu (áp dụng cho mọi bảng)

- **Bất biến + có phiên bản.** Không UPDATE dữ liệu đã nạp; sửa = chèn bản ghi mới (`revision` / `asof`).
  Ví dụ thật: BTC đang có "UNSTABLE bars" với hai giá trị trên hồ sơ — schema phải giữ được cả hai.
- **UTC ở mọi nơi.** `timestamptz` cho thời điểm; `date` cho ngày giao dịch theo close UTC 00:00.
- **Provenance bắt buộc.** Mỗi bản ghi có `source_id` và `ingest_run_id`; mỗi snapshot đầu ra có
  `report_sha256` (băm file báo cáo) và `git_commit`.
- **Idempotent.** Mọi bảng nạp có khoá tự nhiên + `ON CONFLICT DO NOTHING`. Ingest lại cùng một payload
  không tạo bản ghi mới (kiểm bằng `raw_payloads.sha256` và khoá tự nhiên).
- **Không tự quyết.** DB lưu đầu ra của luật, không tính lại luật. Tính lại = `shadow`, chỉ để kiểm tra.

## 4. Ingest

### 4a. Đầu ra phân tích (giai đoạn 2a — dùng được ngay)

Kích hoạt: cùng workflow `telegram-notify.yml` đang chạy khi push `ro-signals.html`. Thêm một job sau
`ro_data.js`:

1. `loader.py` đọc JSON đầy đủ (không phải `data.json` rút gọn: thêm cờ `--full` cho `ro_data.js` để xuất
   cả `PX`, `FL`, `LMI`, `ENG`, `EVID`, breakout, scan log) và `sha256` của trang.
2. Mở `ops.ingest_runs` (status `running`), ghi `raw_payloads` (payload JSON nén), rồi trong **một
   transaction**: upsert token, snapshot tín hiệu, chuỗi dòng tiền, LMI, BTC context, breakout.
3. Chạy `ops.dq_checks` (xem §6). Lỗi mức `fail` → rollback transaction, run `failed`, workflow báo đỏ;
   Telegram và `data.json` **không bị ảnh hưởng** trong giai đoạn shadow.
4. Sinh sự kiện thay đổi (`signals.signal_events`) bằng đúng khoá mà `ro_notify.py` dùng
   (`2026-12-11|ACTION|prism|Mua|Chốt lời`) để hai hệ thống so được với nhau.

### 4b. Dữ liệu thô (giai đoạn 2b — cần quyết định nguồn)

| Dữ liệu | Nguồn khả dĩ | Giới hạn cần biết |
| --- | --- | --- |
| Trades / swap | **RPC Robinhood Chain `eth_getLogs` (sự kiện Swap)** — đầy đủ, khoá `(tx_hash, log_index)` chống trùng | Cần xác minh RPC công khai và giới hạn của nó; chưa có trong repo |
| Trades (dự phòng) | GeckoTerminal `/pools/{pool}/trades` | Chỉ trả ~300 giao dịch gần nhất trong 24h → pool sôi động sẽ **mất dữ liệu** giữa hai lần poll; không có `log_index` |
| Pool snapshot | GeckoTerminal `/pools/{pool}` | ~30 request/phút gói miễn phí (kiểm lại) |
| Giá ngày / universe | CoinGecko | Gói Demo giới hạn request/tháng; đã thấy lỗi dữ liệu (SHROOM, MOW trong `AVOID`) |

Lịch: GitHub Actions cron (tối thiểu 5 phút, hay trễ; workflow cron bị tắt sau 60 ngày repo không hoạt động)
hoặc `pg_cron` + Edge Function trong Supabase (giữ secret trong Supabase, chạy đúng giờ hơn). Khuyến nghị:
đầu ra phân tích đi theo push (4a); dữ liệu thô dùng `pg_cron` + Edge Function, **poll theo block** và lưu
`ops.ingest_cursors (source, pool, last_block)` để phát hiện khoảng trống.

Phát hiện thiếu / trùng / lỗi:

- Trùng: ràng buộc UNIQUE trên khoá tự nhiên; đếm `rows_skipped_dup` trong `ingest_runs`.
- Thiếu: cursor theo block liên tục; check `gap_blocks`; check "ngày giao dịch có close nhưng 0 trade".
- Lỗi: check giá ≤ 0, nhảy giá > ngưỡng so với close trước (đánh dấu, không xoá — như cách báo cáo đang
  loại SHROOM/MOW), tổng mua/bán âm, ngày tương lai, token không có trong registry.

## 5. API và bảo mật

| Vai trò | Ở đâu | Quyền |
| --- | --- | --- |
| `anon` (khoá công khai) | Mini App / trình duyệt — chỉ khi dùng API lịch sử | `SELECT` trên schema `api` (view), không gì khác |
| `ingest` (role Postgres riêng) | GitHub Secrets / Supabase secrets | `INSERT` vào `ops`, `core`, `analytics`, `signals`; **không** DELETE/UPDATE trên dữ liệu đã nạp, không DDL |
| `migrator` / owner | Máy bạn, qua Supabase CLI | DDL; không dùng trong pipeline |
| `service_role` | **Không dùng** trong pipeline hay frontend | — |

- RLS bật trên mọi bảng; bảng gốc không grant cho `anon`; `api.*` là view `security_invoker` có policy đọc.
- Phân trang: keyset (`?after_day=2026-11-30&limit=200`), `limit` tối đa 500; không cho `offset` lớn.
- Rate limit: Edge Function `history` đặt `Cache-Control` dài cho ngày đã chốt (CDN gánh), và đếm theo
  IP băm trong bảng `ops.api_quota` (cửa sổ 1 phút). PostgREST trực tiếp không có rate limit theo IP — đó là
  lý do không mở nó cho frontend ở phương án A.
- Telegram Mini App: dữ liệu công khai không cần đăng nhập. Nếu sau này có watchlist riêng, Edge Function
  kiểm `initData` bằng HMAC với bot token lưu ở Supabase secrets — token không bao giờ vào frontend, JSON
  hay git (đúng ràng buộc hiện hành).
- Secrets chỉ nằm trong GitHub Secrets / Supabase secrets. Log của Actions trong repo công khai **ai cũng
  đọc được** → loader không in connection string, không in payload thô.

## 6. Kiểm tra chất lượng và đối chiếu

`ops.dq_checks` ghi mọi lần kiểm, kể cả pass. Bộ kiểm tối thiểu cho mỗi lần nạp đầu ra phân tích:

1. Số tín hiệu, số token dòng tiền, số dòng breakout khớp JSON nguồn (hôm nay: 30 / 23 / 4).
2. `asof` của snapshot = `asof_iso` của nguồn; không lùi ngày so với snapshot trước.
3. **Đối chiếu byte**: `export.py` sinh lại `data.json` từ DB; so với `data.json` do `ro_data.js` sinh →
   phải giống hệt (cả hai đều tất định). Đây là tiêu chí chuyển giai đoạn.
4. Mọi `token_id` trong tín hiệu có contract hợp lệ (0x + 40 hex) và nằm trong `core.tokens`.
5. Chuỗi 90 ngày: không có ngày trùng, ngày liên tục, giá > 0.
6. Khoá sự kiện sinh ra = khoá `ro_notify.py` sinh ra cho cùng cặp prev/next.

## 7. Chuyển đổi, backup, rollback

| Bước | Production | Thoát / rollback |
| --- | --- | --- |
| 0. Thiết kế (tài liệu này) | Không đổi | — |
| 1. Tạo project, chạy migration lên DB trống | Không đổi | Xoá project |
| 2. Backfill 20 snapshot từ lịch sử git `ro-signals.html` | Không đổi | `TRUNCATE` schema mới |
| 3. **Shadow**: workflow nạp DB song song mỗi push; DB lỗi không chặn Telegram / Pages | Không đổi | Tắt job (một dòng `if: false`) |
| 4. Đối chiếu 14 close liên tiếp: byte-equal 100%, 0 check `fail` | Không đổi | — |
| 5. `data.json` sinh từ DB (export); `ro_data.js` vẫn chạy để so | Đổi nguồn sinh file | Đổi lại bước sinh file |
| 6. Thêm `history/*.json` + Edge Function `history`; Mini App thêm màn lịch sử sau feature flag | Thêm tính năng | Tắt flag |
| 7. (2b) Collector dữ liệu thô | Thêm dữ liệu | Tắt cron |

Backup: Supabase Pro có backup hằng ngày (7 ngày). Thêm `pg_dump` hằng đêm **vào nơi riêng tư** (bucket
private hoặc repo riêng) — không làm artifact của repo công khai này. Dữ liệu đầu ra đã công khai vốn có
bản gốc trong git, nên kịch bản mất toàn bộ DB vẫn tái dựng được phần đó bằng backfill.

## 8. Khối lượng lưu trữ

| Bảng | Giả định | Dòng / năm | Dung lượng / năm (gồm index, ước lượng) |
| --- | --- | --- | --- |
| Snapshot tín hiệu + sự kiện | 30 token × 365 close | ~11k | < 10 MB (văn bản dài) |
| Dòng tiền + LMI theo ngày | 25–50 token, lưu khi đổi | ~20–40k | < 15 MB |
| `daily_bars` | 50 token theo dõi (hoặc 1.047 nếu cả universe) | 18k (380k) | 3 MB (80 MB) |
| `raw_payloads` (nén) | 1 trang báo cáo / close | 365 | ~40 MB |
| `pool_snapshots` | 50 pool × mỗi giờ | 440k | ~100 MB |
| `trades` | 50 pool × 200 swap/ngày (thấp) → ×10 (sôi động) | 3,7M → 37M | ~0,9 GB → ~9 GB |
| `wallet_daily_activity` | dẫn xuất từ trades | ~1–5M | 0,2–1 GB |

Kết luận: **không có trades thô** thì gói Free đủ nhiều năm. **Có trades thô** thì vượt 500 MB trong vài
tháng → cần Pro, partition theo tháng và (nếu cần) chính sách giữ trades chi tiết N tháng rồi chỉ giữ tổng
hợp ngày. Phải đo lượng swap thật trên Robinhood Chain trước khi chốt.

## 9. Giới hạn và rủi ro

1. **Không có lịch sử trades để chuyển.** Database chỉ có trades từ ngày collector bắt đầu (hoặc xa hơn nếu
   RPC cho phép quét lại block cũ — cần kiểm).
2. **Lệch giữa tổng hợp của báo cáo và tổng hợp tự tính.** Ngưỡng lệnh lớn / cá voi, lọc ví bot hai chiều…
   nằm trong phiên phân tích. Số tự tính sẽ khác; giữ số báo cáo là chuẩn, số tự tính là shadow.
3. **Nguồn on-chain chưa xác minh.** RPC / explorer của Robinhood Chain: chưa biết giới hạn, độ ổn định.
4. **Gói Free tự pause** → collector dừng âm thầm. Cần check "lần ingest cuối > 2h" báo về Telegram.
5. **GitHub cron không chính xác** và có thể bị tắt khi repo im lặng 60 ngày.
6. **Dữ liệu ví.** Địa chỉ ví là dữ liệu on-chain công khai, nhưng hiện trang chỉ hiện dạng rút gọn
   (`0x3216…f17d`). Đề xuất giữ đúng mức đó ở view công khai; địa chỉ đầy đủ chỉ trong bảng nội bộ.
7. **Repo công khai.** Migration, code và log Actions là công khai — không được chứa secret hay dữ liệu desk.

## 10. Việc bạn sẽ cần làm trên Supabase (giai đoạn 2, xem trước)

1. Tạo project (region gần nhất, ví dụ Singapore), đặt mật khẩu DB mạnh, lưu ở trình quản lý mật khẩu.
2. Gửi tôi **project ref** (không phải khoá). Tôi chuẩn bị migration; bạn chạy `supabase link` và
   `supabase db push` trên máy bạn.
3. Tạo role `ingest` bằng script tôi viết (mật khẩu do bạn đặt), rồi thêm GitHub Secret
   `SUPABASE_INGEST_DB_URL`. Không gửi giá trị này cho tôi.
4. Bật Edge Function `history` bằng `supabase functions deploy history` (giai đoạn 6).

## 11. Quyết định (đã chốt 13/12/2026 theo khuyến nghị)

1. Phương án A (lai): frontend vẫn đọc `data.json` tĩnh.
2. 2b (collector trades thô) để sau. Bảng đã có nhưng còn trống.
3. Dữ liệu desk (vị thế, NAV) giữ ngoài database.
4. Chỉ lưu giá ngày cho token đang theo dõi, khi làm 2b.

Câu hỏi gốc:

1. Duyệt phương án A (lai) hay muốn frontend đọc thẳng API (B)?
2. Phạm vi 2b: có xây collector trades thô không, và chấp nhận chi phí gói Pro khi đó?
3. Dữ liệu desk (vị thế, NAV): giữ ngoài database (khuyến nghị) hay schema riêng tư?
4. Universe: lưu giá ngày cho cả ~1.047 token hay chỉ token đang theo dõi?
