# Robinhood Radar — Prototype v2: design system and handoff

The prototype is `prototype/radar-v2.html`: one standalone file (HTML + CSS + JS), no build step and no libraries. The Telegram SDK is optional; the file also runs in a plain browser.

**Status.**
- It is a prototype only. It is not connected to `data.json` or any production pipeline, and it does not replace `miniapp/index.html`.
- Every price, address, wallet, holder count, chart and event in it is **DEMO DATA**, generated in the file from fictional tokens. The UI says so on every screen that shows figures.

---

## 1. Visual design system

### Principles
- **Dark first, light supported.** Deep charcoal backgrounds, one emerald accent, and colour that carries meaning only (up/down, stage, risk).
- **One idea per card.** Each card answers a single question; a dashboard grid is never the first view.
- **Explanation before signal.** A stage pill is always followed by why it was given, how strong the evidence is, and the risks.
- **Calm motion.** One easing curve, short durations, no glow or neon, and `prefers-reduced-motion` is honoured.

### Colour tokens (dark / light)

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg` | `#0b0d0e` | `#f6f7f6` | App background |
| `--s1` | `#141719` | `#ffffff` | Cards, lists |
| `--s2` / `--s3` | `#1a1e20` / `#22272a` | `#f2f4f3` / `#e8ecea` | Inner fills, selected segments |
| `--line` / `--line2` | white 7% / 12% | ink 8% / 14% | Hairlines, outlines |
| `--tx` / `--tx2` / `--tx3` | `#f2f5f4` / `#a3ada9` / `#6f7975` | `#0c1210` / `#4f5a56` / `#7d8783` | Primary, secondary and tertiary text |
| `--em` | `#3ddc97` | `#0f9d63` | Accent, primary button, selection |
| `--up` / `--dn` | `#3ddc97` / `#f2646f` | `#0f9d63` / `#d9404d` | Price direction only |
| `--warn` | `#e9b44c` | `#b07a12` | Risks, DEMO badges |
| `--info` | `#6aa8ff` | `#2f6fd6` | Informational notes, PLANNED badges |

Discovery stages:

| Stage | Dark | Light |
|---|---|---|
| Fresh | `#6aa8ff` | `#2f6fd6` |
| Waking up | `#7ee0b8` | `#16a37a` |
| Building momentum | `#3ddc97` | `#0f9d63` |
| Overheated | `#f0904a` | `#d0661c` |

Soft fills are the token at 12–14 % (`color-mix`).

### Typography
- **Family:** the system UI stack (SF Pro on iOS/macOS, Roboto on Android, Inter or Segoe elsewhere). There are no web fonts to load, so there is no layout shift. Addresses use `ui-monospace`.
- **Numbers** always use tabular figures (`.num`).

| Role | Size / weight |
|---|---|
| Screen title | 28 / 750, −0.02em |
| Token price (detail) | 40 / 740, −0.03em (34 at ≤350 px) |
| Section title | 19 / 720 |
| Card title / symbol | 16.5 / 720 |
| Body | 15 / 400–600 |
| Secondary | 13–13.5 / 500–600 |
| Labels (caps) | 11 / 700, 0.08em tracking |
| Badges | 10–10.5 / 700 |

### Shape, spacing, touch
- **Radii:** cards 22, inner tiles 16, small 12, pills 999.
- **Spacing:** 16 px page gutter; 12 px between cards; 22–26 px between sections.
- **Touch:** every control is at least 38 px tall, and primary actions are 50 px. The tab bar items are 52 px.
- **Safe areas:** padding follows `env(safe-area-inset-*)`. In Telegram the app also reads `safeAreaInset` and `contentSafeAreaInset`, and updates on their change events.

### Motion
- **Easing:** one curve, `cubic-bezier(.32,.72,0,1)`.
- **Pages** push from the right in 360 ms; the page underneath shifts −22 %.
- **Sheets** rise in 340 ms and can be dragged down to close.
- **Cards** rise in a 40 ms stagger, capped at 8 cards.
- **Chart** timeframe changes interpolate the line over 420 ms with `requestAnimationFrame`.
- Only `transform` and `opacity` animate. Long lists use `content-visibility:auto`, and there is no 3D on the default screen.

---

## 2. Screen structure and navigation

```
Tab bar (fixed): Discover · Watchlist · Activity · Profile
│
├─ Discover
│   ├─ Snapshot time + DEMO badge (data freshness)
│   ├─ "Robinhood Chain today" card ─────────────▶ Market intelligence (page)
│   ├─ Discovery feed  [List | Radar]
│   ├─ Chips: Filters ▶ (sheet) · All · Fresh · Waking up · Building · Overheated
│   ├─ Token cards ──────────────────────────────▶ Token detail (page)
│   └─ Search icon ──────────────────────────────▶ Search (page)
│
├─ Watchlist: local-only note · sort chips · rows (Edit → note ▶ sheet, remove)
├─ Activity: shared-feed note · type chips · Today / Yesterday / Earlier
│            · Notification settings ▶ (sheet, disabled, PLANNED)
└─ Profile: guest card · language · appearance · full screen · haptics
            · Data & methodology ▶ · Data freshness ▶ · Risk disclosure ▶
            · Help & FAQ ▶ · Contact (PLANNED) · Sign in (PLANNED) · Radar Pro ▶ (PLANNED)

Token detail (page): hero · price · chart · 1H 24H 7D 30D · contract + Copy
   · section tabs: Overview · Money flow · Holders · Security · History · data timestamps
   · fixed action bar: [Copy] [Swap on Uniswap ↗] ─────▶ Swap (sheet)
```

**Back behaviour.** Pages and sheets share one stack, and Telegram's BackButton follows it: it is shown when the stack is not empty, and a tap pops the stack. On desktop, Esc pops it. Tapping a tab clears the stack, and tapping the current tab again scrolls it to the top.

---

## 3. Interaction behaviour

| Interaction | Behaviour |
|---|---|
| Stage chips | Filter the feed at once. Counts show per stage. |
| Filters sheet | Edits a working copy. "Show N tokens" previews the count live; "Clear" resets the copy. Applying saves it on the device. The chip shows the number of active filters. |
| List / Radar | Radar is a light SVG: quadrant = stage, distance from centre = weaker evidence. The 3D radar stays on the web signal page. |
| Save (star) | Toggles the watchlist with a toast and haptics, and updates every star on screen. |
| Card tap | Opens token detail and records the token in "Recent" for search. |
| Chart | Drag or hover to scrub: the big price and change follow the finger, a tooltip shows time ago, and there is a selection haptic per point. On release it returns to the latest value. |
| Timeframes | 1H, 24H, 7D, 30D. The line morphs, and the colour follows the period's direction. The 24H chart agrees with the card's 24 h change. |
| Section tabs | Swap the panel with a fade. If the user has scrolled past the tabs, the page scrolls back to them. |
| Copy | Uses `navigator.clipboard`, with a textarea fallback. The toast says "Copied · DEMO address". |
| Swap | Opens the sheet described in section 5. The external link goes through `Telegram.WebApp.openLink` in Telegram, or a new tab in a browser. |
| Watchlist Edit | Shows note and remove buttons per row. Notes are saved per token on the device and shown in quotes in the row. |
| Language / theme | Switch live without a reload. "System" follows Telegram's `colorScheme` and `themeChanged`, or the OS outside Telegram. The header, background and bottom-bar colours are set in Telegram. |
| Loading | A 520 ms skeleton stands in for a real fetch; a real loading state would replace this timer. |

---

## 4. Functional feature list

**Works in the prototype (with DEMO data):**
- the four tabs;
- search by name, symbol or contract, with recent tokens;
- stage chips, the filter sheet and sorting;
- list and radar views;
- token detail with all five sections;
- the chart with scrubbing and four timeframes;
- copy contract;
- the Swap sheet and a prefilled Uniswap link (Robinhood Chain, ETH → token);
- watchlist add and remove, sort, and notes;
- activity feed filters;
- language (EN/VI), theme (system/dark/light) and haptics toggles;
- the full-screen toggle (Telegram 8.0+);
- methodology, risk, FAQ and Pro-concept pages;
- the market intelligence page;
- responsive desktop layout: side rail, two-column feed, 480 px detail panel.

**Device-local only (localStorage keys `rr2.*`):** watchlist, notes, filters, view, recent searches and preferences. The app says this on the Watchlist screen.

**Concept only, marked PLANNED and disabled:**
- notification settings;
- sign-in and account sync;
- contact support;
- Radar Pro. It has no price, nothing to buy, and its button is disabled.

---

## 5. Swap, level 1: prefilled Uniswap link (Robinhood Chain only)

Radar supports one chain, Robinhood Chain (chain ID 4663). The network is therefore fixed in the link and is not a user choice.

**The link:**

```
https://app.uniswap.org/swap?chain=robinhood&inputCurrency=ETH&outputCurrency=<token contract>
```

It is built by `swapUrl(addr)` with constants in `UNI`. A contract that is not a well-formed `0x` + 40-hex address is dropped, and the link then opens Robinhood Chain with only ETH filled in.

**What each part rests on** (checked 10 Dec 2026):

| Part | Source |
|---|---|
| Uniswap supports Robinhood Chain, chain ID 4663 | Uniswap blog “Uniswap is Live on Robinhood Chain”; the supported-chains table in the developer docs |
| `inputCurrency`, `outputCurrency` | Uniswap developer docs, “Custom Linking” |
| `chain` parameter | Uniswap developer docs, “Embed the Uniswap App”: “Interface chain name, for example ethereum, base, arbitrum, or unichain”. The page says swap parameters are the same as Custom Linking. |
| The value `robinhood` | Uniswap interface source: `interfaceName: 'robinhood'` in `packages/uniswap/src/features/chains/evm/info/robinhood.ts`. The docs give examples only, so this value comes from the source code, not the docs. |
| It works | Live test on app.uniswap.org with a real Robinhood Chain token from `data.json` (PRISM, `0x2002…7777`). Uniswap opened the swap with ETH → PRISM, and both tokens carried the Robinhood Chain network badge. With a fake (DEMO) address it opened Robinhood Chain with an empty token field: nothing is selected wrongly. |
| `/swap` path | The current app uses `/swap`, which was used in the live test. The older docs show `/#/swap`. |

**What the sheet shows.**
- **Route:** network Robinhood Chain · 4663, you pay ETH, you get the token.
- **Contract:** the address with a copy action.
- **Four steps:** open; check the network badge and the contract; connect the wallet and review the quote in Uniswap; stop if the network or token differ.
- **Safety notes:** the link only fills in the network and tokens; the quote, fees and slippage come from Uniswap; nothing is signed until the user confirms in their own wallet; Radar never asks for a seed phrase or key.
- **The link itself** in small type, so the user can see where they are going.
- **What it does not show:** no quote, gas, slippage, output, amount (`value`/`field` are not used) or fee. No wallet connection happens inside Radar.

**Risks to keep watching.**
- `chain=robinhood` is not on Uniswap's documented example list. Re-test it whenever the link stops prefilling.
- The contract check (step 2) stays in the sheet even with a prefilled link, because the link can only carry the address it was given.

## 6. Needs backend or production data later

| Feature | Needs |
|---|---|
| Real tokens, prices, charts (1H–30D) | An indexer or a DEX data API for chain 4663 (pools, OHLC), plus a `generated_at` per block |
| Discovery stages and the five evidence checks | Codified rules with agreed thresholds. The prototype's definitions are a proposal; they are not today's BUY/WATCH/WAIT signals. |
| Holders, distribution, wallet participation | Holder snapshots per token, with labelled contracts (LP, burn, CEX) excluded |
| Money flow and whales | Swap-level trades with wallet attribution. The production LMI and whale data could feed this. |
| Security checks | Source verification, a mint/owner scan, an LP-lock lookup and a sell simulation, all from a scanner service |
| Historical outcomes | A stored `discoveries[]` log, with outcomes measured after detection (task 6 of the roadmap) |
| Activity feed | Server-side event log of detections, stage changes and market events |
| Personal alerts, notification settings | Accounts plus a sender: a per-user Telegram bot chat and an alert-rule store |
| Watchlist sync | Accounts: Telegram `initData`, validated server-side, plus a database |
| Radar Pro | Pricing, payments, entitlements, and legal and terms review |
| Data freshness warnings | `generated_at` in the feed, plus a staleness rule (task 3 of the roadmap) |

---

## 7. Handoff guide for Claude Code

1. **Keep production separate.** Leave `miniapp/index.html` and `data.json` alone until the user approves a migration. Keep the existing signal definitions (BUY/WATCH/WAIT/HOLD/EXIT), entry and stop logic, the feed schema `ro-signal-feed/1` and the Telegram notifier unchanged.
2. **Map, don't invent.** When wiring real data, the stages (Fresh / Waking up / Building / Overheated) must come from codified rules agreed with the user. Do not relabel current signals as stages. Never fabricate a field to fill a card: hide the block instead, or show "—" with its timestamp.
3. **Remove DEMO where data becomes real.**
   - Replace `RAW`/`TOK` (in the "DEMO dataset" block) with a loader that maps the feed into the same token object shape:
     `{ sym, name, stage, price, ch24, mcap, liq, vol24, holders, top10, age, addr, ev[], risks[], sec{}, flow14[], whales[], hist[] }`
   - Then remove the `demo()` badges only for blocks backed by real data.
4. **Keep the privacy rule.** The public site must not show the owner's portfolio, orders or NAV-derived figures. `tools/ro_public.py` and `TestNoPersonalPortfolio` enforce it; add the new page to `PUBLIC` in `tests/test_feed_contract.py` if it ships.
5. **Language.**
   - The prototype has its own `I.en` / `I.vi` tables and `T()`.
   - When it merges into the Mini App, either move these strings into `tools/i18n_pack.py`, or keep `T()` and extend `test_english_version` so it covers this file.
   - Use the site-wide `cre-lang` key in place of `rr2.prefs.lang`.
6. **Telegram.** Keep the BackButton ↔ stack link, `openLink` for external URLs, the version guards (`isVersionAtLeast`), the safe-area events and the theme sync. Test in the Telegram iOS and Android clients at 320–430 px.
7. **Self-host.** Before launch, serve the Telegram SDK from the repo or pin it, in line with roadmap task 9.
8. **Swap.** Use `swapUrl()` from the prototype with the token's real contract from the feed (`signals[].contract`). Keep the network fixed to Robinhood Chain. Add an automated check that the link opens on Robinhood Chain (section 5).
9. **Tests to add when it ships:**
   - no Vietnamese string outside `T()`;
   - no `demo()` badge next to production-fed blocks, and DEMO present where data is generated;
   - the Swap URL is exactly `chain=robinhood&inputCurrency=ETH&outputCurrency=<address>`, and a malformed address is dropped;
   - no horizontal overflow at 320 px (check in the browser).
10. **No deploy without approval.** Commit and push only when the user says so.

---

## 8. Verification done (10 Dec 2026)

- **Interactions,** in the browser at 375 px:
  - stage chips;
  - filter sheet, with a live count, the badge, clear and apply;
  - radar view;
  - save;
  - token detail: chart morph, all five sections, copy, Swap sheet, external URL `https://app.uniswap.org/swap?chain=robinhood&inputCurrency=ETH&outputCurrency=<address>`;
  - Esc closing the stack;
  - search, with hits and no results;
  - watchlist: save three, sort, note, remove;
  - activity filters and the disabled notification sheet;
  - all five Profile pages;
  - theme and language switching.
- **Console:** no JavaScript errors.
- **Layout:** no horizontal overflow at 320 px on any tab, the detail page or the Swap sheet. The desktop layout was checked at 1280 px.
- **Uniswap link:** tested live, with ETH → PRISM on Robinhood Chain (section 5).
- **Not tested:** inside the Telegram clients (BackButton, haptics, safe areas, full screen). These paths are guarded and are no-ops in a browser.
