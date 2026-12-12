# Robinhood Radar — Schema và ERD (Giai đoạn 1 · Thiết kế)

Trạng thái: **đã duyệt (13/12/2026) và đã triển khai thành migration**. Ba file trong `supabase/migrations/`
(kèm `supabase/rollback/*.down.sql`) chạy được trên Postgres 16 cục bộ. Chưa có trên Supabase. Vận hành:
`04_RUNBOOK.md`.

## 1. Ánh xạ nhóm entity yêu cầu → thiết kế

| Yêu cầu | Thiết kế | Lý do |
| --- | --- | --- |
| tokens | `core.tokens` | Một dòng / (chain, contract) |
| token_registry | `core.token_external_ids` + `core.universe_membership` | Registry thực chất là hai thứ: ID ở từng nguồn, và tư cách thành viên universe theo thời gian |
| pools | `core.pools` | |
| pool_snapshots | `core.pool_snapshots` (partition tháng) | |
| trades | `core.trades` (partition tháng) | Khoá `(chain, tx_hash, log_index)` chống trùng |
| wallet_activity | `core.wallets` + `analytics.wallet_daily_activity` | Hoạt động ví là dẫn xuất của trades; lưu tổng hợp ngày thay vì nhân bản trades |
| daily_price_history | `core.assets` + `core.daily_bars` (có `revision`) | BTC/ADA không phải token on-chain; bar có thể bị sửa (UNSTABLE) |
| money_flow_snapshots | `analytics.flow_daily` (+ `analytics.wallet_rank_snapshots`) | Chuỗi theo ngày, có vintage `asof_day` vì báo cáo tính lại cửa sổ 90 ngày mỗi close |
| flow_signals | `signals.signal_snapshots` + `signals.signal_states` + `signals.signal_events` | Trạng thái tại mỗi close, và sự kiện thay đổi (khớp khoá Telegram) |
| signal_outcomes | `signals.signal_outcomes` | Chỉ đánh giá |
| backtest_runs | `signals.rule_sets` + `signals.backtest_runs` + `signals.backtest_results` | `ENG` / `EVID` hôm nay = backtest nhập từ ngoài |
| data_source_logs | `ops.data_sources` + `ops.ingest_runs` + `ops.raw_payloads` + `ops.ingest_cursors` | |
| data_quality_checks | `ops.dq_checks` | |
| (thêm) | `signals.btc_context`, `signals.breakout_events`, `signals.scan_notes`, `ops.notifications_sent`, `ops.api_quota` | Có trong dữ liệu hiện hành / cần cho vận hành |

## 2. ERD

```mermaid
erDiagram
  data_sources ||--o{ ingest_runs : "chạy"
  ingest_runs ||--o{ raw_payloads : "lưu"
  ingest_runs ||--o{ dq_checks : "kiểm"
  data_sources ||--o{ ingest_cursors : "vị trí"

  chains ||--o{ tokens : ""
  chains ||--o{ pools : ""
  chains ||--o{ wallets : ""
  tokens ||--o{ token_external_ids : "id ở nguồn"
  data_sources ||--o{ token_external_ids : ""
  tokens ||--o{ universe_membership : "thuộc"
  tokens ||--o{ pools : "base / quote"
  pools ||--o{ pool_snapshots : ""
  pools ||--o{ trades : ""
  wallets ||--o{ trades : "trader"
  wallets ||--o{ wallet_daily_activity : ""
  tokens ||--o{ wallet_daily_activity : ""
  assets ||--o{ daily_bars : ""
  tokens |o--o| assets : "nếu là token"

  signal_snapshots ||--o{ flow_basket : "vintage"
  tokens |o--o{ flow_basket : ""
  flow_basket ||--o{ flow_daily : "90 ngày"
  flow_basket ||--o{ wallet_rank_snapshots : ""

  rule_sets ||--o{ signal_snapshots : "luật áp dụng"
  signal_snapshots ||--o{ signal_states : "mỗi token"
  tokens |o--o{ signal_states : "0..1 contract"
  signal_snapshots ||--o{ signal_events : "thay đổi"
  signal_events ||--o{ signal_outcomes : "kết quả theo horizon"
  signal_events ||--o| notifications_sent : "đã gửi"
  signal_snapshots ||--o| btc_context : ""
  signal_snapshots ||--o{ breakout_events : ""
  tokens |o--o{ breakout_events : ""
  signal_snapshots ||--o{ scan_notes : ""
  rule_sets ||--o{ backtest_runs : ""
  backtest_runs ||--o{ backtest_results : ""
  ingest_runs ||--o{ signal_snapshots : "provenance"
```

## 3. Quy ước chung

- Khoá chính số: `bigint generated always as identity`. Khoá tự nhiên luôn có `UNIQUE`.
- Địa chỉ EVM lưu `text` chữ thường, `CHECK (addr ~ '^0x[0-9a-f]{40}$')`; tx hash `^0x[0-9a-f]{64}$`.
- Tiền / giá: `numeric` (không dùng `float` — giá meme tới 1e-9, số lượng token tới 1e27).
- Mọi bảng nạp có `source_id smallint` và `ingest_run_id bigint` (FK `ops.ingest_runs`), `inserted_at timestamptz default now()`.
- Ngày giao dịch `trade_day date` = ngày UTC của close.
- RLS bật trên mọi bảng; không policy nào cho `anon` trên bảng gốc.

## 4. DDL

DDL thật nằm ở migration; bản nháp từng ở đây đã bỏ để không có hai bản khác nhau.

| File | Nội dung |
| --- | --- |
| `20261213000100_radar_core.sql` | `ops.*`, `core.chains/tokens/token_external_ids/universe_membership`, `signals.*`, `analytics.flow_basket/flow_daily/wallet_rank_snapshots` |
| `20261213000200_radar_raw_market.sql` | `core.pools/pool_snapshots/wallets/trades/assets/daily_bars`, `analytics.wallet_daily_activity`, hàm `ops.ensure_month_partitions` |
| `20261213000300_radar_access.sql` | Role, grant, RLS + policy, view `api.*`, hàm `ops.take_quota` |

### Thay đổi so với bản nháp, do dữ liệu thật đòi hỏi

Kiểm 17 feed dựng lại từ lịch sử git cho thấy các điểm sau. Bản nháp sẽ làm mất hoặc từ chối dữ liệu thật ở những điểm này.

1. **Tín hiệu khoá theo `signal_id`, không theo token.**
   - Có nhiều tín hiệu dùng chung một contract, ví dụ `hmm` và `hmm-new`.
   - 5 tín hiệu tái vào lệnh không có contract.
   - Vì vậy `signal_states` có PK `(snapshot_id, signal_id)`, `token_id` để trống được, `core.tokens` bỏ cột `slug`.
2. **Snapshot có `revision`.**
   - Cùng một close có tới 3 bản nội dung khác nhau (25/11).
   - Snapshot có `unique (asof_day, revision)` và `feed_sha256` unique. Nạp lại đúng feed cũ thì không làm gì.
   - View `signal_snapshots_current` lấy bản mới nhất mỗi ngày.
3. **Dòng tiền gắn với snapshot (vintage) thay vì `asof_day` + `origin`.**
   - `analytics.flow_basket` lưu mỗi token một dòng cho mỗi close.
   - `analytics.flow_daily` lưu mỗi ngày trong cửa sổ 90 ngày một dòng, có `trade_day`.
   - LMI nằm trong `flow_basket` (mã, lý do, `lmi_metrics`) và trong `flow_daily.lmi_day`. Bảng `lmi_assessments` riêng bị bỏ.
4. **Những phần trang công bố nguyên văn dùng kiểu `json` thay cho `jsonb`.**
   - Áp dụng cho levels, details, odds, labels, cells….
   - `json` giữ đúng văn bản và thứ tự khoá, nên `data.json` dựng lại được **từng byte**.
   - Các con số cần truy vấn được tách thành cột sinh tự động: `level_kill`, `level_cost`, `level_tp`, `lv_alarm`….
5. **`breakout_events.token_id` để trống được.** Khoá là `(snapshot_id, position)`.
6. **`signal_events` thêm `prev_snapshot_id` và `signal_id`.** Hai cột này cho biết sự kiện được tính so với snapshot nào.
7. **Số lưu dạng `numeric` từ chữ số ngắn nhất của số thực.** Không đi qua `float8`, vì `float8` làm tròn về 15 chữ số.
8. **Hai giá trị enum đổi.** `ops.run_status` có `skipped` (phiên bản trang cũ không đọc được) thay cho `partial`.
   `ops.ingest_runs.job` bị ràng buộc trong 4 giá trị.

## 5. Index và truy vấn chính

| Truy vấn | Đường đi |
| --- | --- |
| Tín hiệu mới nhất | `signal_snapshots` theo `asof_day desc limit 1` → `signal_states` PK |
| Lịch sử một token (90–365 ngày) | `analytics.flow_daily (token_id, trade_day)` với `asof_day` = vintage mới nhất (view) |
| Mọi sự kiện của token | index `signal_events (token_id, snapshot_id)` |
| Trades của pool theo thời gian | partition pruning + `(pool_id, block_time)` |
| Hoạt động một ví | `(wallet_id, block_time)` |
| DQ thất bại gần đây | `dq_checks (status, checked_at desc)` |

## 6. View công khai (`api`) và RLS (bản thiết kế — bản thật ở migration 300)

```sql
-- ví dụ: anon chỉ thấy view, không thấy bảng
create view api.signal_latest with (security_invoker = true) as
  select s.asof_day, t.slug, t.symbol, t.address, st.* 
  from signals.signal_snapshots s
  join signals.signal_states st using (snapshot_id)
  join core.tokens t using (token_id)
  where s.asof_day = (select max(asof_day) from signals.signal_snapshots);

alter table signals.signal_states enable row level security;
create policy public_read on signals.signal_states for select to anon using (true);
grant usage on schema api to anon;
grant select on api.signal_latest to anon;
-- bảng gốc: chỉ grant SELECT ở mức cần cho view security_invoker; KHÔNG grant INSERT/UPDATE/DELETE cho anon.
-- core.trades, core.wallets (địa chỉ đầy đủ), ops.*: không có view công khai trong giai đoạn 2a.
```

## 7. Backfill từ hệ thống cũ (thiết kế)

1. `git log --format=%H -- ro-signals.html` (20 commit) → với mỗi commit: `git show <sha>:ro-signals.html`,
   chạy `ro_data.js --full --in <file>`, nạp như một `ingest_run` job `backfill_git`, `git_commit = <sha>`.
2. Snapshot trùng `asof_day` (sửa trong ngày) → giữ bản commit sau, ghi bản trước vào `raw_payloads`
   để audit; `dq_checks` ghi `warn`.
3. `signal_events` của backfill được tính lại bằng cùng hàm của `ro_notify.py`; đối chiếu với khoá trong
   `.github/telegram-state.json` → phải chứa đủ (thử cục bộ: 9/9).
4. Đối chiếu: đếm dòng / snapshot, `asof`, và `export.py` sinh lại `data.json` của từng commit có
   `data.json` (8 commit) → byte-equal.
