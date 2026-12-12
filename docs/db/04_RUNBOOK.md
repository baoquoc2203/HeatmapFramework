# Robinhood Radar — Vận hành database (Giai đoạn 2)

Trạng thái: **code, migration và test đã xong và chạy được trên Postgres cục bộ. Chưa có project Supabase.
Production không đổi**: Pages, `data.json` và Telegram vẫn chạy như cũ. Workflow shadow mặc định tắt.

## 1. Có gì trong repo

| File | Việc |
| --- | --- |
| `supabase/migrations/20261213000100_radar_core.sql` | Schema `ops`, `core`, `analytics`, `signals`, `api`; provenance, token, snapshot tín hiệu, dòng tiền |
| `supabase/migrations/20261213000200_radar_raw_market.sql` | Bảng dữ liệu thô 2b (pools, trades, daily_bars…), **để trống** |
| `supabase/migrations/20261213000300_radar_access.sql` | Role `radar_ingest` / `radar_reader`, RLS, view `api.*`, bộ đếm rate limit |
| `supabase/rollback/*.down.sql` | Gỡ từng migration, theo thứ tự 300 → 200 → 100 |
| `tools/db_feed.py` | Tách `data.json` thành dòng của từng bảng, ghép lại đúng từng byte (chỉ dùng thư viện chuẩn) |
| `tools/radar_db.py` | `load`, `export`, `backfill`, `reconcile`, `import-state` |
| `tools/db_backup.sh`, `tools/db_restore.sh` | Backup `pg_dump` ra ngoài repo; restore dữ liệu vào DB đã chạy migration |
| `.github/workflows/db-shadow.yml` | Nạp shadow sau mỗi lần workflow Telegram chạy thành công. **Tắt** cho tới khi bạn bật |
| `supabase/functions/history/index.ts` | API lịch sử chỉ đọc (Edge Function), **chưa chạy thử** |
| `tests/test_db_feed.py`, `tests/test_radar_db_pg.py` | Test không cần DB, và test trên Postgres thật |

Không file nào chứa mật khẩu, connection string hay khoá. Có test kiểm điều đó.

## 2. Đã kiểm những gì (Postgres 16.2 cục bộ, DB tạm)

| Kiểm | Kết quả |
| --- | --- |
| Chạy 3 migration lên DB trống | 31 bảng, 5 view `api`, RLS bật trên mọi bảng |
| Backfill 20 phiên bản `ro-signals.html` trong git | 11 snapshot nạp, 6 trùng nội dung (bỏ qua), 3 bỏ qua vì layout trước 24/11 |
| Export lại từng snapshot so với feed gốc | **11/11 giống từng byte**; bản mới nhất = `data.json` hiện tại |
| Khoá sự kiện so với Telegram | **9/9** khoá trong `.github/telegram-state.json` có trong `signals.signal_events` |
| Chạy backfill lần 2 | 17 trùng, 0 dòng mới |
| Feed lùi ngày / thêm trường / giá ≤ 0 / JSON sai định dạng | Bị từ chối, rollback, lần chạy ghi `failed` kèm `dq_checks` |
| Role `radar_ingest` | Không DELETE, UPDATE, TRUNCATE hay tạo bảng được; không sửa được lần chạy đã đóng |
| `anon` | Không đọc được schema nào |
| `radar_reader` | Chỉ đọc view `api.*`; rate limit 60/phút hoạt động |
| Backup → DB mới chạy migration → restore → reconcile | 11/11 khớp; chạy restore lần hai bị từ chối |
| Rollback 300 → 200 → 100 rồi migration lại, rồi backfill lại | Không còn schema hay role nào; lần nạp lại cho kết quả như cũ |
| `python3 -m unittest discover -s tests` | 59 test đạt (7 test Postgres chỉ chạy khi có `RADAR_TEST_ADMIN_URL`) |

**Chưa kiểm được** (cần project thật):
- Supabase thật: Postgres 15/17, đăng nhập role riêng qua pooler (Supavisor), Free plan tự pause.
- Edge Function: máy không có Deno.
- Workflow trên GitHub: chưa push.

## 3. Việc bạn làm trên Supabase, từng bước

Bạn không cần gửi tôi bất kỳ mật khẩu, connection string hay khoá nào. Tất cả nằm trong trình quản lý mật
khẩu của bạn, GitHub Secrets, hoặc Supabase secrets.

### A. Tạo project

1. supabase.com → **New project**.
   - Region: Southeast Asia (Singapore).
   - Database password: bấm *Generate*, lưu vào trình quản lý mật khẩu.
   - Plan: Free là đủ cho giai đoạn shadow.
2. Ghi lại **project ref** (chuỗi trong URL dashboard, hoặc ở Settings → General).

### B. Chạy migration (trên máy bạn)

```bash
brew install supabase/tap/supabase
```

```bash
cd ~/Downloads/HeatmapFramework-GIT && supabase login
```

Nếu `supabase/config.toml` chưa có thì chạy `supabase init` và trả lời *N* cho câu hỏi về VS Code / IntelliJ.
File này chỉ chứa cấu hình chạy cục bộ, không có secret.

```bash
supabase link --project-ref <project-ref>
```

```bash
supabase db push --dry-run
```

`--dry-run` phải liệt kê đúng 3 migration `20261213000100/200/300`. Sau đó:

```bash
supabase db push
```

Kiểm trong SQL Editor:
`select count(*) from pg_tables where schemaname in ('ops','core','analytics','signals');` → **31**.

### C. Bật đăng nhập cho role `radar_ingest`

Migration tạo role ở trạng thái không đăng nhập được, vì repo này công khai. Bạn đặt mật khẩu cho nó:

1. Tạo một mật khẩu mới bằng trình quản lý mật khẩu. Không dùng lại mật khẩu DB chính.
2. Trong SQL Editor, chạy: `alter role radar_ingest with login password '<mật khẩu đó>';`
   Câu lệnh có thể nằm lại trong lịch sử SQL Editor. Nếu không muốn vậy thì dùng `psql` với lệnh
   `\password radar_ingest`: nó hỏi mật khẩu và chỉ gửi bản đã mã hoá.

### D. Connection string cho pipeline

1. Dashboard → **Connect** → **Session pooler** (cổng 5432). Runner của GitHub không đi được IPv6 nên phải dùng pooler.
2. Lấy chuỗi dạng `postgresql://postgres.<ref>:[YOUR-PASSWORD]@aws-…pooler.supabase.com:5432/postgres`.
   - Đổi `postgres.<ref>` thành `radar_ingest.<ref>`.
   - Đổi `[YOUR-PASSWORD]` thành mật khẩu ở bước C.
3. Thử trên máy bạn. Kết quả mong đợi: `0 snapshot(s) checked`. Nếu lỗi đăng nhập qua pooler, báo tôi
   **tên lỗi** (không gửi chuỗi kết nối).

```bash
python3 -m venv ~/.radar-venv && ~/.radar-venv/bin/pip install "psycopg[binary]==3.2.13"
```

```bash
read -rs RADAR_DB_URL && export RADAR_DB_URL && ~/.radar-venv/bin/python tools/radar_db.py reconcile
```

`read -rs` nhận chuỗi mà không hiện ra màn hình và không ghi vào lịch sử shell.

### E. Nạp lịch sử (backfill)

Chạy ngay trên máy (cùng terminal ở bước D):

```bash
~/.radar-venv/bin/python tools/radar_db.py backfill && ~/.radar-venv/bin/python tools/radar_db.py import-state --state .github/telegram-state.json && ~/.radar-venv/bin/python tools/radar_db.py reconcile --feed data.json
```

Kết quả mong đợi: `loaded 11, duplicate 6, skipped 3`, rồi `0 mismatch(es)`.
Cách khác: sau bước F, vào Actions → *Radar DB shadow load* → *backfill*.

### F. Bật shadow trên GitHub (sau khi đã push code này)

1. Settings → Secrets and variables → Actions → **Secrets** → *New repository secret*:
   `SUPABASE_INGEST_DB_URL` = chuỗi ở bước D.
2. Tab **Variables** → *New repository variable*: `RADAR_DB_SHADOW` = `on`.
3. Actions → *Radar DB shadow load* → Run workflow → `dry-run`. Mọi check phải `PASS` hoặc `WARN`.
   Hai `WARN` sẽ thấy là bình thường:
   - `signal_contracts`: 5 tín hiệu tái vào lệnh không có contract.
   - `same_close_revision`: ngày có nhiều bản sửa.
4. Từ đó, mỗi lần bạn push một close, workflow Telegram chạy xong thì workflow shadow tự nạp `data.json`.

### G. Theo dõi

- Gói Free tự pause sau khoảng 7 ngày không có request. Nếu không có close mới trong 7 ngày, vào dashboard bấm *Resume*.
- Xem các check gần đây trong SQL Editor:
  `select status, check_name, count(*) from ops.dq_checks where checked_at > now() - interval '14 days' group by 1, 2;`

## 4. Lộ trình chuyển đổi

| Bước | Trạng thái | Production | Thoát / rollback |
| --- | --- | --- | --- |
| 1. Migration lên project trống | Code sẵn, **chờ bạn (B–D)** | Không đổi | `supabase/rollback/*.down.sql` hoặc xoá project |
| 2. Backfill lịch sử git | Code sẵn, đã thử cục bộ | Không đổi | Rollback 100 rồi migration lại |
| 3. Shadow sau mỗi close | Workflow sẵn, **tắt** | Không đổi | Xoá biến `RADAR_DB_SHADOW` |
| 4. 14 close liên tiếp: `reconcile` 0 lệch, 0 `fail` | — | Không đổi | — |
| 5. `data.json` sinh từ DB | **Chưa làm** | Đổi nguồn sinh file | Đổi lại bước sinh file |
| 6. Edge Function `history` + màn lịch sử trong Mini App | Function đã viết, chưa chạy | Thêm tính năng sau feature flag | Tắt flag / `supabase functions delete history` |
| 7. Collector dữ liệu thô (2b) | Bảng có sẵn, collector chưa làm | Thêm dữ liệu | Tắt lịch |

Bước 5 là bước duy nhất chạm frontend. Theo phương án lai, frontend vẫn đọc `data.json` và chỉ đổi **ai sinh
ra file đó**. Việc này phải sửa `telegram-notify.yml`: thêm bước export từ DB, so với `ro_data.js`, giống
thì dùng. Đó là workflow Telegram nên tôi **không** sửa bây giờ. Nó cần bạn duyệt riêng sau khi bước 4 đạt.

## 5. Rollback

| Tình huống | Làm gì |
| --- | --- |
| Shadow lỗi, cần dừng ngay | Xoá biến `RADAR_DB_SHADOW` (hoặc đặt khác `on`). Telegram / Pages không bị ảnh hưởng |
| Một lần nạp sai | Lần nạp lỗi check đã tự rollback. Nếu nạp nhầm feed hợp lệ thì restore backup gần nhất (mục 6) |
| Gỡ quyền / view API | Chạy `supabase/rollback/20261213000300_radar_access.down.sql` (dữ liệu giữ nguyên) |
| Gỡ toàn bộ | Backup trước, rồi chạy rollback 300 → 200 → 100 bằng psql với kết nối owner. Sau đó chạy `supabase migration repair --status reverted <version>` cho từng version 300, 200, 100 |
| Dựng lại từ đầu | `supabase db push`, rồi `backfill` (dữ liệu công khai luôn dựng lại được từ git) hoặc `db_restore.sh` |

## 6. Backup và restore

- **Supabase:** gói Free không có backup tải về được. Gói Pro có backup hằng ngày giữ 7 ngày (kiểm lại trên trang giá).
- **Backup riêng**, nên chạy trước mỗi migration và mỗi tuần một lần:
  - `RADAR_ADMIN_DB_URL` là chuỗi kết nối **owner** (`postgres.<ref>`, session pooler). Nạp bằng `read -rs` như bước D.
  - Script tự từ chối nếu thư mục đích nằm trong repo công khai này.
  - `pg_dump` phải cùng major version với server hoặc mới hơn: `brew install libpq`, hoặc `postgresql@17`.

```bash
read -rs RADAR_ADMIN_DB_URL && export RADAR_ADMIN_DB_URL && tools/db_backup.sh ~/Backups/radar-db
```

- **Restore** vào project đã chạy migration và còn trống:
  1. Kiểm sha256.
  2. Nạp dữ liệu trong một transaction, theo thứ tự khoá ngoại.
  3. Chạy `reconcile`.

```bash
tools/db_restore.sh ~/Backups/radar-db/radar_<thời điểm>.dump
```

## 7. Khi cần đổi sau này

- **Feed thêm hoặc đổi trường:**
  - `db_feed.split()` từ chối (`feed_shape`). Lần nạp shadow báo đỏ, Telegram không ảnh hưởng.
  - Cách xử lý: thêm cột bằng migration mới (kèm file `.down.sql`, có test bắt buộc), rồi cập nhật `db_feed.py`.
- **Bảng mới trong migration mới:**
  - Policy của migration 300 chỉ phủ các bảng có lúc nó chạy.
  - Migration mới phải tự `enable row level security`, tạo policy và grant cho `radar_ingest`.
- **Không bao giờ** đưa connection string vào file, issue, log, hay gửi qua chat.

## 8. Giới hạn đã biết

1. **3 phiên bản đầu không đọc được.** Đó là `ro-signals.html` ngày 31/10, 05/11 và 12/11. Layout lúc đó chưa có
   `SIG` / `BTCV` / breakout nên `ro_data.js` không đọc được. Chúng được ghi là lần chạy `skipped` và vẫn còn nguyên trong git.
   Muốn đưa vào database thì cần một bộ đọc riêng.
2. **Sự kiện trong DB có thể khác Telegram.** DB tính sự kiện giữa hai snapshot liên tiếp đã nạp, kể cả bản
   sửa trong ngày. Telegram tính so với lần gửi thành công cuối. Ngày có nhiều lần push thì hai tập có thể khác
   nhau, nên DB có check cảnh báo nếu một khoá đã gửi không có trong DB. Hiện 9/9 khớp.
3. **`signal_outcomes`, `backtest_runs` còn trống.** Feed không chứa `ENG` / `EVID` chi tiết. Tính kết quả
   tín hiệu là việc đánh giá, làm sau, và không bao giờ nuôi ngược vào luật.
4. **Lưu ví ở dạng rút gọn.** `wallet_rank_snapshots` chỉ có ví dạng rút gọn như trang công bố. Địa chỉ đầy
   đủ không có trong feed nên không lưu.
5. **Edge Function chưa chạy thử.** Cần `supabase functions serve history` trước khi deploy.
