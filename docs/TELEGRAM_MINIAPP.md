# Robinhood Signal — Telegram Mini App & thông báo

Tài liệu vận hành cho phiên bản 1.0 (MVP). Mini App chỉ **đọc** dữ liệu thị trường công khai; không có
đăng nhập, watchlist hay cảnh báo riêng.

| | |
| --- | --- |
| Mini App | `https://baoquoc2203.github.io/HeatmapFramework/miniapp/` |
| Dữ liệu | `https://baoquoc2203.github.io/HeatmapFramework/data.json` |
| Trang web gốc | `https://baoquoc2203.github.io/HeatmapFramework/ro-signals.html` (không đổi) |

## 1. Kiến trúc

```
ro-signals.html  ──(tools/ro_data.js: chạy script của trang, chỉ CHỌN field)──▶  data.json
   (nguồn duy nhất,                                                              │
    không bị sửa)                                                                 ├──▶ miniapp/index.html  (GitHub Pages, HTTPS)
                                                                                  │        ▲ nút Menu "Robinhood Radar" của bot
                                                                                  └──▶ tools/ro_notify.py ──▶ Telegram Bot API
                                                                                        (GitHub Actions, so trước/sau mỗi push)
```

- **Không có `data.json` trước đây.** Dữ liệu tín hiệu nằm trong các hằng JS của `ro-signals.html`
  (`SIG`, `BTCV`, `LEAD`, `ENG`, khối dòng tiền `PX`/`LMI`, bảng breakout). `tools/ro_data.js` chạy
  đúng các script đó trên một DOM giả rồi ghi ra `data.json`. Nó không tính hay phân loại lại tín hiệu nào.
- **Signal engine không đổi.** Không file nào của trang cũ bị sửa.
- **Trạng thái dùng đúng từ vựng của hệ thống**, không ánh xạ sang BUY/WATCH/WAIT:
  - Nhóm: `gy` *Có thể mua* · `dm` *Đang nắm* · `td` *Theo dõi*
  - Hành động: *Mua* (`buy`) · *Mua thêm* (`add`) · *Chốt lời* (`tp`) · *Thoát* (`exit`) · *Mua lại* (`rebuy`) · *Chờ* (`event`)
  - `now: true` = trang đánh dấu lệnh kích hoạt ở close hôm nay
  - Mức giá: `levels.kill` (bán hết khi 2 close ≤), `cost` (giá vốn/giá vào), `add`, `tp`
  - Lớp phủ: kết luận xác suất (*Cửa xấu / Kém thuận lợi / Trung tính*), dòng tiền XANH/ĐỎ, LMI 2.0, mức BTC
- `data.json` không có timestamp riêng: dữ liệu không đổi → file giống hệt từng byte (không commit thừa).

### data.json (schema `ro-signal-feed/1`)

| Field | Nguồn trong `ro-signals.html` |
| --- | --- |
| `asof`, `asof_iso`, `lead`, `disclaimer` | `DATE`, `LEAD`, `FOOT` |
| `signals[]` | `SIG` sau khi trang tự tính `dist`, odds, thanh khoản; `ACT`/`SHORT`/`G` cho nhãn |
| `signals[].flow`, `.lmi` | `window.MFSIG` (cờ dòng tiền trang công bố), `LMI.T[ticker]` |
| `order` | `ORDER` (gần mức kích hoạt nhất trước, như danh sách trên trang) |
| `btc` | `BTCV` + nhãn của `renderBTC()` |
| `flow.basket[]` | `ORDER`/`PX`/`LMI`/`FL` của khối dòng tiền: 90 phiên giá + MFI; `money_k[ngày]` = [lệnh lớn mua, lệnh lớn bán, cá voi mua, cá voi bán] (nghìn $), `large_min_usd`, `whale_min_usd`, `partial_days`, `from_day`; do trang tính: `flow_days` (cờ XANH 1 / ĐỎ −1 từng ngày), `whale_marks` (dấu cá voi theo khung 30/90); LMI 2.0: `lmi_days`, `lmi_metrics`, `whales_top`, `whales_bot`; `flow.lmi_asof` |
| `breakout` | bảng HTML `#brk` |
| `scan_log` | `AVOID` |
| `odds_engine` | `ENG.asof`, `ENG.win` |

## 2. Mini App (`miniapp/index.html`)

Một file HTML tự chứa (không build, không CDN ngoài SDK Telegram), mobile-first, dark/light. Bản 3.1 (Intelligence Radar, EN / VI).

- **RADAR** — radar tròn SVG dựng từ dữ liệu thật, theo đúng hình học của trang `ro-signals.html`:
  góc = nhóm (Có thể mua / Đang nắm / Theo dõi), khoảng cách tới tâm = % giá còn phải đi tới mức hành
  động (thang log, vòng 5 · 20 · 60%). Tín hiệu "hôm nay" ở tâm (vàng), tín hiệu chỉ chờ sự kiện là
  vòng rỗng ở mép. Tia quét chỉ để trang trí (tắt khi
  bật giảm chuyển động). Chạm một điểm → khung tóm tắt; chạm lại hoặc BackButton → bỏ chọn. Ô đếm
  theo nhóm/hôm nay vừa là số liệu vừa là bộ lọc. Bên dưới: bối cảnh BTC và 5 tín hiệu gần hành động
  nhất (thứ tự `order` của trang gốc).
- **MARKET** — BTC Context (mức, giá, 4 nấc, biểu đồ, các ngưỡng) và Breakout.
- **SIGNALS** — toàn bộ tín hiệu, lọc theo nhóm. Bấm → **chi tiết**: nhóm + hành động, giá, giá vào /
  giá vốn, bán hết, chốt 50%, mua thêm, dòng tiền lệnh lớn + LMI; còn lại (thang mức giá, tình trạng,
  xác suất lịch sử, giá 90 phiên, thanh khoản, kiểm tra & contract) trong mục mở rộng.
- **DÒNG TIỀN** — như mục "Dòng tiền lệnh lớn & cá voi" của trang gốc, cho token đang chọn: cờ hôm
  nay (Trung tính / XANH · cân nhắc mua lướt / ĐỎ · đang mua đuổi), LMI, XANH gần nhất và giá 3 phiên
  sau; biểu đồ 30N/90N gồm giá, ◆ XANH, nền đỏ ngày ĐỎ, ▲▼ dấu cá voi, cột lệnh lớn mua/bán + ròng,
  dải kết luận LMI từng ngày, MFI 14N (chạm để xem từng ngày); lệnh lớn ròng (khung, 7N), số ngày cá voi
  mua/bán ròng + cá voi ròng, MFI; 4 trụ LMI 2.0; ví cá voi mua ròng / bán ròng nhiều nhất 30N.

**Ngôn ngữ (EN / VI).** Nút ở góc phải header đổi ngôn ngữ (tải lại với `?lang=en|vi` và lưu khoá
`cre-lang`, dùng chung với các trang web). Lần mở đầu chưa có lựa chọn: máy để tiếng Việt → VI, còn
lại → EN. Chữ của app đi qua `T('vi', 'en')`; nhãn đến từ `data.json` (nhóm, hành động, LMI, mức BTC,
thanh khoản, tiêu đề mục chi tiết) được dịch một lần lúc tải bằng từ điển chung của site
(`tools/i18n_pack.py`, khối `cre-i18n`). Ghi chú viết theo từng phiên (dòng trạng thái, lead, lý do BTC,
ghi chú breakout) giữ nguyên ngôn ngữ đã xuất bản, như các trang web. Thêm nhãn mới vào từ điển rồi chạy
`python3 tools/i18n_pack.py`. Test `test_english_version` báo lỗi nếu script của app có chuỗi tiếng Việt
nằm ngoài `T()`.

Header có chấm trạng thái + ngày close và nút ngôn ngữ (xanh: mới; vàng: close cũ hơn 2 ngày hoặc lần tải gần nhất
lỗi; đỏ: không có dữ liệu). Chạm chấm → bảng trạng thái dữ liệu (close, lần tải, lỗi gần nhất, phiên
bản, nút tải lại). Một dòng cảnh báo ngắn hiện khi dữ liệu cũ, đang dùng bản lưu, hoặc không tải được.

Hành vi dữ liệu: `fetch('../data.json?t=…', {cache:'no-store'})`; bản tải tốt gần nhất lưu
`localStorage` để mở tức thì và để hiện khi mạng lỗi (có cảnh báo "bản lưu"); làm mới khi mở lại
app/tab (tối đa 1 lần/phút), mỗi 10 phút khi đang mở, hoặc nút tải lại trong bảng trạng thái.

Telegram: `ready()`, `expand()`, sáng/tối theo `colorScheme` + `themeChanged`, safe area, `BackButton`
(đóng chi tiết trước, rồi bỏ chọn trên radar), haptic, `disableVerticalSwipes` (7.7+). Ngoài Telegram
hoặc khi SDK không tải được, app vẫn chạy như trang web bình thường và ghi chú ở bảng trạng thái. App **không dùng** `initData`/`initDataUnsafe`:
không có chức năng nào cần danh tính. Khi sau này thêm chức năng riêng tư, phải xác minh `initData`
ở backend (HMAC với bot token), không tin `initDataUnsafe`.

## 3. Cập nhật dữ liệu (mỗi phiên)

Quy trình cũ giữ nguyên. Thêm một bước trước khi commit:

```bash
osascript -l JavaScript tools/ro_data.js
```

(hoặc `node tools/ro_data.js` nếu máy có Node). Commit `ro-signals.html` cùng `data.json`.
Nếu quên, workflow tự dựng lại `data.json`, commit nó và yêu cầu Pages build lại.

## 4. Kết nối Telegram Bot

### 4.1 Thêm GitHub Secrets

GitHub → repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Tên | Giá trị |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | token BotFather đưa (`123456:ABC…`). Chỉ để ở đây, không đưa vào file nào. |
| `TELEGRAM_CHAT_ID` | chat nhận thông báo (xem 4.2) |

Tuỳ chọn, tab **Variables**: `MINIAPP_URL` nếu muốn URL khác URL mặc định ở trên.

### 4.2 Lấy `TELEGRAM_CHAT_ID`

1. **Chat riêng với bot:** mở `https://t.me/<BotUsername>` → bấm **Start** (hoặc gửi `/start`).
   **Nhóm:** thêm bot vào nhóm (Thêm thành viên → tìm bot) rồi gửi một tin bất kỳ có nhắc bot, ví dụ `/start@<BotUsername>`.
   **Kênh:** thêm bot làm admin kênh có quyền đăng bài, rồi đăng một bài.
2. Trên máy của bạn (token chỉ nằm trong terminal, không lưu vào repo):

   ```bash
   read -s TOKEN && curl -s "https://api.telegram.org/bot$TOKEN/getUpdates" | python3 -m json.tool | grep -A3 '"chat"'
   ```

   Dán token khi được hỏi (không hiện ra màn hình). Lấy số `"id"` trong khối `"chat"`:
   chat riêng là số dương, nhóm là số âm (siêu nhóm dạng `-100…`), kênh dạng `-100…` hoặc `@tenkenh`.
3. Nếu `result` rỗng: gửi thêm một tin cho bot rồi chạy lại. Nếu bot đang dùng webhook, `getUpdates`
   không trả gì — dùng bot khác (ví dụ @userinfobot) để xem ID, hoặc tạm `deleteWebhook`.

### 4.3 Nút Menu "Robinhood Radar"

**Cách A — bằng workflow (khuyên dùng, không phải gõ token):** sau khi thêm secret,
**Actions → Telegram bot setup → Run workflow** (giữ mặc định). Log in ra `@BotUsername` và nút mới.

**Cách B — BotFather:** `/mybots` → chọn bot → **Bot Settings → Menu Button → Configure menu button**
(hoặc lệnh `/setmenubutton`) → gửi URL `https://baoquoc2203.github.io/HeatmapFramework/miniapp/`
→ gửi tên nút `Robinhood Radar`.

**Cách C — Bot API từ terminal:**

```bash
read -s TOKEN && curl -s -X POST "https://api.telegram.org/bot$TOKEN/setChatMenuButton" -H 'Content-Type: application/json' -d '{"menu_button":{"type":"web_app","text":"Robinhood Radar","web_app":{"url":"https://baoquoc2203.github.io/HeatmapFramework/miniapp/"}}}'
```

Mở Mini App: vào chat với bot → nút **Robinhood Radar** cạnh ô nhập tin. Nếu chưa thấy, đóng và mở lại
chat (Telegram cache nút Menu). Tuỳ chọn: BotFather `/newapp` để có link `t.me/<bot>/<app>` mở thẳng app.

## 5. Thông báo tự động (`.github/workflows/telegram-notify.yml`)

Chạy khi push lên `main` có thay đổi `ro-signals.html`, `data.json`, `tools/ro_data.js`, `tools/ro_notify.py` hoặc chính workflow:

1. Dựng `data.json` mới từ `ro-signals.html`.
2. Dựng feed **mốc so sánh** từ `ro-signals.html` tại commit của **lần chạy thành công gần nhất** (tên run `notify: push` hoặc `notify: notify`); nếu chưa có thì dùng commit `before` của push. Vì vậy một lần gửi lỗi (hoặc bị huỷ) không làm mất tín hiệu: lần push sau hoặc chạy lại vẫn gửi phần còn treo.
3. `tools/ro_notify.py` so sánh theo `id` tín hiệu và gửi **một** tin tổng hợp.
4. **Chỉ khi mọi bước trên thành công** (và không phải `test`/`dry-run`): commit `data.json` (nếu đã cũ) và `.github/telegram-state.json` (khoá các sự kiện đã gửi).

| Sự kiện | Điều kiện |
| --- | --- |
| 🆕 Mới | `id` mới xuất hiện |
| ✖️ Rời bảng | `id` biến mất |
| 🔁 Đổi nhóm | ví dụ *Theo dõi → Có thể mua*, *Có thể mua → Đang nắm* |
| ➡️ Đổi hành động | ví dụ *Chờ → Chốt lời*, *Mua → Chốt lời*, *… → Thoát* |
| ⚡ Kích hoạt | trang đặt `now: true` |
| 🛑 Chạm mức bán hết | close ≤ `levels.kill` (lần đầu) |
| 🔷 Dòng tiền XANH | cờ dòng tiền của token chuyển sang XANH |
| ₿ BTC | mức ủng hộ BTC đổi |
| 🚀 Breakout | dòng mới trong bảng BR-001 |

Không gửi gì khi chỉ đổi giá, câu chữ, xác suất hay metadata. Mọi chữ và số trong tin lấy từ hai bản
`data.json`. Ví dụ thật (feed 25/11 → 02/12):

```
ROBINHOOD SIGNAL RADAR · close 02/12/2026
• 🆕 DELTA microcap · mới: mới · Có thể mua · Chốt lời
• ➡️ HYDX: Mua → Chốt lời
• 🚀 STRATEGY · Strategy Coin: breakout mới (30/11) · chỉ theo dõi
…
9 signal changes detected. Cập nhật: close 02/12/2026.
```

**Chống trùng:** mỗi sự kiện có khoá `ngày close|loại|id|từ|thành`; khoá đã gửi lưu trong
`.github/telegram-state.json` (600 khoá gần nhất) và không gửi lại — chạy lại workflow cùng commit sẽ im lặng.
Chỉ ghi state khi Telegram trả `ok`.

**Không lặp vô hạn:** commit của workflow dùng `GITHUB_TOKEN` (GitHub không khởi động workflow từ
push của token này), có `[skip ci]`, và job bỏ qua actor `github-actions[bot]`.

**Chạy tay:** Actions → *Telegram signal notify* → Run workflow:
- `test` — gửi một tin kiểm tra kết nối (số liệu từ `data.json` hiện tại). **Chạy cái này đầu tiên.**
- `dry-run` — in đúng nội dung tin cho phần đang treo kể từ lần thành công gần nhất (không có gì treo → xem HEAD~1 → HEAD), kèm danh sách NEW/SKIP. Không gửi, không ghi state, không commit.
- `notify` — gửi phần đang treo kể từ lần thành công gần nhất (vẫn chống trùng), rồi commit state. Dùng sau khi sửa secret để gửi lại tin bị lỗi.

Lỗi: tin gửi hỏng hoặc thiếu secret khi có thay đổi → run đỏ, log ghi mã HTTP / lý do của Telegram / tên secret thiếu (không bao giờ in token), **không commit gì**, state giữ nguyên, thay đổi vẫn treo để gửi lần sau. Thiếu secret khi không có gì để gửi → run xanh kèm cảnh báo.

## 6. Bảo mật

- Token chỉ ở GitHub Secrets; frontend, `data.json` và lịch sử git không có token.
- `data.json` công khai: chỉ chứa dữ liệu thị trường đã có trên trang web.
- Workflow quyền tối thiểu: notify `contents: write` + `pages: write`; setup `contents: read`.
- Chat ID không in ra log (repo công khai).

## 7. Kiểm thử cục bộ

```bash
python3 -m unittest discover -s tests -v
```

`tests/test_ro_notify.py` (phát hiện thay đổi, dry-run, chống trùng, lỗi Telegram / thiếu secret, nút Mini App) và `tests/test_feed_contract.py` (schema data.json ↔ Mini App, data.json khớp extractor, URL dữ liệu, SDK Telegram). Không gửi gì tới Telegram.

```bash
osascript -l JavaScript tools/ro_data.js --out /tmp/data.json
python3 tools/ro_notify.py --next data.json --test --dry-run
git show HEAD~1:ro-signals.html > /tmp/old.html && osascript -l JavaScript tools/ro_data.js --in /tmp/old.html --out /tmp/prev.json && python3 tools/ro_notify.py --prev /tmp/prev.json --next data.json --state /tmp/state.json --dry-run
```

## 8. Để sau (chưa làm)

Watchlist riêng, cảnh báo BUY/EXIT riêng, portfolio/P&L cá nhân, phân quyền, thành viên trả phí. Khi
làm: thêm backend nhỏ xác minh `initData` và lưu theo `user.id`; frontend đã tách lớp dữ liệu (`load()`)
khỏi lớp hiển thị nên có thể thêm nguồn thứ hai mà không đổi `data.json`.
