#!/usr/bin/env python3
"""Robinhood Signal -> Telegram notifier. Standard library only.

    python3 tools/ro_notify.py --prev prev.json --next data.json [--state .github/telegram-state.json] [--dry-run]
    python3 tools/ro_notify.py --next data.json --test          # one message proving the bot + chat work

Compares two data.json feeds (as built by tools/ro_data.js) and sends ONE short Telegram message listing
the signal changes that matter. Every word and number in the message comes from the two feeds: the
groups, actions and labels are the page's own (ro-signals.html); nothing is re-classified here.

What counts as a change (by signal id):
  NEW       a signal id that was not in the previous feed
  REMOVED   a signal id that is gone from the new feed
  GROUP     group changed            (e.g. Theo dõi -> Có thể mua, Có thể mua -> Đang nắm)
  ACTION    next action changed      (e.g. Chờ -> Chốt lời, Mua thêm -> Thoát)
  NOW       the page flags the action as triggered at today's close (now: false -> true)
  KILL      close fell to / below the signal's own sell-all level (levels.kill) since the last feed
  FLOW      the page's money-flow flag turned XANH (1) on the token
Market:
  BTC       the BTC support level changed (Ủng hộ / Trung lập / Rủi ro / Báo động)
  BREAKOUT  a new row in the breakout layer (BR-001)
Price moves, text edits, odds refreshes and LMI wording alone never send anything.

Duplicate guard: each event has a key (close date + type + id + from + to). Keys already sent are kept in
the state file and never sent again, so re-running the workflow on the same commit is silent.

Secrets come from the environment only: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID. Optional: MINIAPP_URL
(adds a "Robinhood Radar" button that opens the Mini App). The token is never printed.
"""
import argparse, hashlib, json, os, sys, urllib.error, urllib.request
from html import escape

MAX_KEYS = 600
BUTTON_TEXT = 'Robinhood Radar'
TG_LIMIT = 3900  # Telegram caps a message at 4096 chars; keep a margin for the footer


def load(path):
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def fp(v):
    """4 significant digits, like the page's fp()."""
    if v is None:
        return '—'
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    s = f'{v:.4g}'
    if 'e' in s:
        s = f'{v:.10f}'.rstrip('0').rstrip('.')
    return s


def pct(v):
    if v is None:
        return ''
    return f'{"+" if v > 0 else "−" if v < 0 else ""}{abs(v):.1f}%'


def diff(prev, nxt):
    ev = []
    asof = nxt.get('asof_iso') or nxt.get('asof')
    P = {s['id']: s for s in prev.get('signals', [])}
    N = {s['id']: s for s in nxt.get('signals', [])}
    flow_lab = (nxt.get('labels') or {}).get('flow', {})

    for sid, s in N.items():
        p = P.get(sid)
        if p is None:
            ev.append(dict(type='NEW', id=sid, s=s, frm=None, to=s['group_label']))
            continue
        if p.get('group') != s.get('group'):
            ev.append(dict(type='GROUP', id=sid, s=s, frm=p.get('group_label'), to=s.get('group_label')))
        if p.get('action') != s.get('action'):
            ev.append(dict(type='ACTION', id=sid, s=s, frm=p.get('action_label'), to=s.get('action_label')))
        if s.get('now') and not p.get('now'):
            ev.append(dict(type='NOW', id=sid, s=s, frm=None, to=s.get('action_label')))
        k = (s.get('levels') or {}).get('kill')
        pk = (p.get('levels') or {}).get('kill')
        if k is not None and s.get('price') is not None and s['price'] <= k:
            was_above = p.get('price') is None or pk is None or p['price'] > pk
            if was_above:
                ev.append(dict(type='KILL', id=sid, s=s, frm=None, to=fp(k)))
        if s.get('flow') == 1 and p.get('flow') != 1:
            ev.append(dict(type='FLOW', id=sid, s=s, frm=flow_lab.get(str(p.get('flow')), p.get('flow')),
                           to=flow_lab.get('1', 'XANH')))
    for sid, p in P.items():
        if sid not in N:
            ev.append(dict(type='REMOVED', id=sid, s=p, frm=p.get('group_label'), to=None))

    pb, nb = prev.get('btc') or {}, nxt.get('btc') or {}
    if pb.get('level') is not None and nb.get('level') is not None and pb['level'] != nb['level']:
        ev.append(dict(type='BTC', id='BTC', s=None, frm=pb.get('level_label'), to=nb.get('level_label')))

    seen = {(r.get('ticker'), r.get('date')) for r in (prev.get('breakout') or {}).get('rows', [])}
    for r in (nxt.get('breakout') or {}).get('rows', []):
        if (r.get('ticker'), r.get('date')) not in seen:
            ev.append(dict(type='BREAKOUT', id=r.get('ticker'), s=None, frm=None, to=r.get('date'), row=r))

    for e in ev:
        e['key'] = '|'.join(str(x) for x in (asof, e['type'], e['id'], e['frm'], e['to']))
    return ev


def line(e):
    s = e.get('s') or {}
    t = escape(str(s.get('ticker') or e['id']))
    sub = f' <i>{escape(s["sub"])}</i>' if s.get('sub') and e['type'] in ('NEW', 'REMOVED') else ''
    a = lambda x: escape(str(x)) if x is not None else '—'
    T = e['type']
    if T == 'NEW':
        return f'🆕 <b>{t}</b>{sub}: mới · {a(s.get("group_label"))} · {a(s.get("action_label"))}'
    if T == 'REMOVED':
        return f'✖️ <b>{t}</b>{sub}: rời bảng tín hiệu (trước: {a(e["frm"])})'
    if T == 'GROUP':
        return f'🔁 <b>{t}</b>: {a(e["frm"])} → {a(e["to"])}'
    if T == 'ACTION':
        return f'➡️ <b>{t}</b>: {a(e["frm"])} → {a(e["to"])}'
    if T == 'NOW':
        return f'⚡ <b>{t}</b>: kích hoạt ở close hôm nay · {a(s.get("action_text") or s.get("action_label"))}'
    if T == 'KILL':
        return f'🛑 <b>{t}</b>: close {fp(s.get("price"))} ≤ mức bán hết {a(e["to"])}'
    if T == 'FLOW':
        return f'🔷 <b>{t}</b>: {a(e["frm"])} → {a(e["to"])}'
    if T == 'BTC':
        return f'₿ <b>BTC</b>: {a(e["frm"])} → {a(e["to"])}'
    if T == 'BREAKOUT':
        r = e.get('row') or {}
        name = f' · {escape(r["name"])}' if r.get('name') else ''
        return f'🚀 <b>{t}</b>{name}: breakout mới ({a(r.get("date"))}) · chỉ theo dõi'
    return f'{T} {t}'


def detail(e):
    """The 'NEW SIGNAL' block: only fields the feed actually has."""
    s = e['s']
    lv = s.get('levels') or {}
    rows = [f'<b>NEW SIGNAL: {escape(s["ticker"])}</b>' + (f' <i>{escape(s["sub"])}</i>' if s.get('sub') else ''),
            f'Nhóm: {escape(s["group_label"])} · Hành động: {escape(s["action_label"])}']
    if lv.get('cost') is not None:
        rows.append(f'Giá vào / vốn: {fp(lv["cost"])}')
    rows.append(f'Giá hiện tại: {fp(s.get("price"))}' + (f' ({pct(s.get("change_pct"))})' if s.get('change_pct') is not None else ''))
    if s.get('action_text'):
        rows.append(escape(s['action_text']))
    if lv.get('kill') is not None:
        rows.append(f'Mức bán hết: {fp(lv["kill"])}')
    return '\n'.join(rows)


def compose(events, nxt, miniapp_url=None):
    asof = escape(nxt.get('asof') or '')
    head = f'<b>ROBINHOOD SIGNAL RADAR</b> · close {asof}'
    parts = [head, '']
    news = [e for e in events if e['type'] == 'NEW']
    if len(news) == 1 and len(events) <= 3:
        parts += [detail(news[0]), '']
        rest = [e for e in events if e is not news[0]]
    else:
        rest = events
    body, used = [], len('\n'.join(parts))
    for i, e in enumerate(rest):
        ln = '• ' + line(e)
        if used + len(ln) + 1 > TG_LIMIT:
            body.append(f'… và {len(rest) - i} thay đổi khác')
            break
        body.append(ln)
        used += len(ln) + 1
    parts += body
    n = len(events)
    parts += ['', f'{n} signal change{"s" if n != 1 else ""} detected. Cập nhật: close {asof}.',
              '<i>Không phải lời khuyên đầu tư.</i>']
    return '\n'.join(p for p in parts if p is not None).strip()


def send(text, miniapp_url=None):
    token = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
    chat = os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    if not token or not chat:
        missing = [n for n, v in (('TELEGRAM_BOT_TOKEN', token), ('TELEGRAM_CHAT_ID', chat)) if not v]
        print('::warning::Not set for this workflow: ' + ', '.join(missing) + ' — message not sent. '
              'Add it under Settings > Secrets and variables > Actions > Repository secrets (exact name, not Environment secrets).')
        return False
    body = {'chat_id': chat, 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
    if miniapp_url:
        # Private chats (positive id) get a web_app button: it opens the Mini App inside Telegram,
        # with no "open this link?" prompt and no URL shown. Groups/channels do not allow web_app
        # buttons, so they keep a plain link.
        private = chat.lstrip('-').isdigit() and not chat.startswith('-')
        btn = {'text': BUTTON_TEXT, 'web_app': {'url': miniapp_url}} if private else {'text': BUTTON_TEXT, 'url': miniapp_url}
        body['reply_markup'] = {'inline_keyboard': [[btn]]}
    req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage',
                                 data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.load(r)
    except urllib.error.HTTPError as err:  # the URL holds the token: report status and Telegram's reason only
        try:
            desc = json.load(err).get('description')
        except Exception:
            desc = ''
        print(f'::error::Telegram sendMessage failed: HTTP {err.code} {desc}')
        return False
    except Exception as err:
        print(f'::error::Telegram sendMessage failed: {type(err).__name__}')
        return False
    if not res.get('ok'):
        print(f'::error::Telegram sendMessage failed: {res.get("description")}')
        return False
    print(f'Telegram: sent message {res["result"]["message_id"]}')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prev')
    ap.add_argument('--next', required=True)
    ap.add_argument('--state', default='.github/telegram-state.json')
    ap.add_argument('--dry-run', action='store_true', help='print the message, send nothing, keep the state')
    ap.add_argument('--test', action='store_true', help='send one connectivity message built from the current feed')
    a = ap.parse_args()
    url = os.environ.get('MINIAPP_URL', '').strip() or None

    nxt = load(a.next)
    if nxt is None:
        print(f'::error::{a.next} missing or empty')
        return 1

    if a.test:
        sig = nxt.get('signals', [])
        cnt = {}
        for s in sig:
            cnt[s['group_label']] = cnt.get(s['group_label'], 0) + 1
        text = (f'<b>ROBINHOOD SIGNAL RADAR</b> · kiểm tra kết nối\n\n'
                f'Bot đã kết nối. Dữ liệu hiện tại: close {escape(nxt.get("asof", ""))}, {len(sig)} tín hiệu ('
                + ', '.join(f'{escape(k)} {v}' for k, v in cnt.items()) + ').\n'
                f'BTC: {escape(str((nxt.get("btc") or {}).get("level_label", "—")))}.')
        print(text)
        return 0 if (a.dry_run or send(text, url)) else 1

    prev = load(a.prev)
    if prev is None:
        print('No baseline feed (first run or the previous commit had no data) — nothing compared, nothing sent.')
        return 0

    events = diff(prev, nxt)
    state = load(a.state) or {'sent': []}
    sent = set(state.get('sent', []))
    fresh = [e for e in events if e['key'] not in sent]
    print(f'{len(events)} change(s) found, {len(events) - len(fresh)} already sent, {len(fresh)} to send.')
    for e in events:
        print(('  SKIP ' if e['key'] in sent else '  NEW  ') + e['key'])
    if not a.dry_run:
        missing = [n for n in ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID') if not os.environ.get(n, '').strip()]
        if missing:  # visible even when nothing is pending, so a broken setup cannot stay hidden
            print('::warning::Not set for this workflow: ' + ', '.join(missing)
                  + (' — the changes above stay pending and the run fails.' if fresh else ' — nothing pending this time.'))
    if not fresh:
        return 0

    text = compose(fresh, nxt, url)
    print('---- message ----\n' + text + '\n-----------------')
    if a.dry_run:
        return 0
    if not send(text, url):
        return 1
    keys = state.get('sent', []) + [e['key'] for e in fresh]
    state = {'sent': keys[-MAX_KEYS:], 'last_asof': nxt.get('asof_iso'),
             'last_digest': hashlib.sha256('\n'.join(e['key'] for e in fresh).encode()).hexdigest()[:16]}
    os.makedirs(os.path.dirname(a.state) or '.', exist_ok=True)
    with open(a.state, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
        f.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
