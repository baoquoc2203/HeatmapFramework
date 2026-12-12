#!/usr/bin/env python3
"""Robinhood Radar database: the feed <-> table rows mapping. Standard library only, no database needed.

    split(feed)   -> Rows     one ro-signal-feed/1 document (data.json) -> the rows of every table
    join(rows)    -> feed     the same rows -> the document, field for field, in the same key order
    dumps(feed)   -> str      byte-identical to tools/ro_data.js's JSON.stringify(data, null, 1) + '\\n'

The loader stores split(feed); the exporter returns dumps(join(rows read back)). The reconciliation test is
that the result equals the original data.json byte for byte, so nothing the page published is lost or changed.

Numbers go to the database as Decimal built from the shortest repr of the float (never through float8, which
would round to 15 digits). Free-form parts the page publishes as-is (levels, details, odds …) go in `json`
columns as text, so their key order survives.
"""
import json
import math
import re
from datetime import date, timedelta
from decimal import Decimal

FEED_SCHEMA = 'ro-signal-feed/1'

TOP_KEYS = ('schema', 'source', 'asof', 'asof_iso', 'lead', 'disclaimer', 'lottery_note', 'labels', 'odds_engine',
            'order', 'signals', 'btc', 'flow', 'breakout', 'scan_log')
SIGNAL_KEYS = ('id', 'ticker', 'sub', 'group', 'group_label', 'action', 'action_label', 'action_text', 'now', 'waiting',
               'event_only', 'price', 'change_pct', 'trigger', 'dist_pct', 'levels', 'status_text', 'details', 'contract',
               'odds', 'liquidity', 'flow', 'lmi', 'logo')
BTC_KEYS = ('level', 'level_label', 'price', 'levels', 'counts', 'beta', 'closes', 'why', 'source')
FLOW_KEYS = ('lmi_asof', 'days', 'first_day', 'last_day', 'basket')
BASKET_KEYS = ('ticker', 'flow', 'lmi', 'closes', 'mfi', 'large_min_usd', 'whale_min_usd', 'money_k', 'partial_days',
               'from_day', 'flow_days', 'whale_marks', 'lmi_days', 'lmi_metrics', 'whales_top', 'whales_bot')
BREAKOUT_KEYS = ('title', 'intro', 'asof', 'columns', 'rows', 'summary')
BREAKOUT_ROW_KEYS = ('ticker', 'name', 'date', 'flags', 'contract', 'cells')
ODDS_ENGINE_KEYS = ('asof', 'window')
LMI_KEYS = ('v', 'label', 'why')
WALLET_SIDES = (('top', 'whales_top'), ('bottom', 'whales_bot'))
ADDRESS = re.compile(r'^0x[0-9a-fA-F]{40}$')


class FeedShapeError(ValueError):
    """The feed does not have the shape this schema stores. A new feed field needs a migration first."""


# ─────────────────────────── JSON exactly as JSON.stringify(x, null, 1) writes it ───────────────────────────
def js_num(x):
    """Number::toString of ECMAScript for the same double (Python's repr gives the same shortest digits)."""
    if isinstance(x, bool):
        raise TypeError('bool is not a number here')
    if isinstance(x, int):
        if abs(x) >= 10 ** 21:
            x = float(x)
        else:
            return str(x)
    x = float(x)
    if not math.isfinite(x):
        return 'null'
    if x == 0:
        return '0'
    sign = '-' if x < 0 else ''
    t = Decimal(repr(abs(x))).as_tuple()
    ds, e = ''.join(map(str, t.digits)), t.exponent
    while len(ds) > 1 and ds.endswith('0'):
        ds, e = ds[:-1], e + 1
    k = len(ds)
    n = e + k                      # value = 0.ds × 10^n
    if k <= n <= 21:
        s = ds + '0' * (n - k)
    elif 0 < n <= 21:
        s = ds[:n] + '.' + ds[n:]
    elif -6 < n <= 0:
        s = '0.' + '0' * (-n) + ds
    else:
        p = n - 1
        s = (ds if k == 1 else ds[0] + '.' + ds[1:]) + 'e' + ('+' if p >= 0 else '-') + str(abs(p))
    return sign + s


_ESC = {'"': '\\"', '\\': '\\\\', '\b': '\\b', '\f': '\\f', '\n': '\\n', '\r': '\\r', '\t': '\\t'}


def js_str(s):
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch in _ESC:
            out.append(_ESC[ch])
        elif o < 0x20 or 0xD800 <= o <= 0xDFFF:
            out.append('\\u%04x' % o)
        else:
            out.append(ch)
    out.append('"')
    return ''.join(out)


def _dump(v, level, indent):
    if v is None:
        return 'null'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, (int, float, Decimal)):
        return js_num(v)
    if isinstance(v, str):
        return js_str(v)
    pad, inner = '\n' + ' ' * (indent * level), '\n' + ' ' * (indent * (level + 1))
    if isinstance(v, (list, tuple)):
        if not v:
            return '[]'
        return '[' + ','.join(inner + _dump(x, level + 1, indent) for x in v) + pad + ']'
    if isinstance(v, dict):
        if not v:
            return '{}'
        return '{' + ','.join(inner + js_str(str(k)) + ': ' + _dump(x, level + 1, indent) for k, x in v.items()) + pad + '}'
    raise TypeError(f'cannot serialise {type(v).__name__}')


def dumps(feed):
    """The text tools/ro_data.js writes for this feed (with its trailing newline)."""
    return _dump(feed, 0, 1) + '\n'


def loads(text):
    if isinstance(text, (bytes, bytearray)):
        text = text.decode('utf-8')
    return json.loads(text)


# ─────────────────────────── value helpers ───────────────────────────
def num(x):
    """A JSON number for a numeric column: exact digits, never via float8."""
    if x is None:
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise FeedShapeError(f'expected a number, got {x!r}')
    if isinstance(x, int):
        return Decimal(x)
    if not math.isfinite(x):
        raise FeedShapeError('non-finite number')
    return Decimal(repr(x))


def jtxt(v):
    """A value for a json column: compact JSON text, key order kept. None -> SQL NULL."""
    return None if v is None else json.dumps(v, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def jval(t):
    return None if t is None else loads(t)


def out_num(d):
    """Numbers read back: Decimal/float/int -> the same JSON number. None stays None."""
    if d is None:
        return None
    if isinstance(d, Decimal):
        if d == d.to_integral_value() and abs(d) < 10 ** 15:
            return int(d)
        return float(d)
    return d


def _keys(obj, want, where):
    if not isinstance(obj, dict):
        raise FeedShapeError(f'{where}: expected an object, got {type(obj).__name__}')
    if tuple(obj.keys()) != want:
        raise FeedShapeError(f'{where}: fields {list(obj.keys())} differ from the stored layout {list(want)}')


def _opt_str(v, where):
    if v is not None and not isinstance(v, str):
        raise FeedShapeError(f'{where}: expected text, got {v!r}')
    return v


def _bool(v, where):
    if not isinstance(v, bool):
        raise FeedShapeError(f'{where}: expected true/false, got {v!r}')
    return v


def _flow(v, where):
    if v is not None and v not in (-1, 0, 1):
        raise FeedShapeError(f'{where}: flow flag {v!r}')
    return v


def _lmi(v, where):
    if v is None:
        return False, None, None, None
    _keys(v, LMI_KEYS, where)
    return True, _opt_str(v['v'], where), _opt_str(v['label'], where), _opt_str(v['why'], where)


def _contract(v, where):
    if v is not None and not (isinstance(v, str) and ADDRESS.match(v)):
        raise FeedShapeError(f'{where}: contract {v!r} is not 0x + 40 hex')
    return v


def _int(v, where, allow_none=True):
    if v is None and allow_none:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise FeedShapeError(f'{where}: expected an integer, got {v!r}')
    return v


def day_dates(last_label, ndays, asof):
    """Dates of day 0 … ndays-1 of the money-flow window: its last day is the 'DD/MM' label on or before asof."""
    if not last_label or not ndays:
        return None
    m = re.match(r'^(\d{2})/(\d{2})$', last_label)
    if not m:
        raise FeedShapeError(f'flow.last_day {last_label!r} is not DD/MM')
    d, mo = int(m.group(1)), int(m.group(2))
    last = None
    for y in (asof.year, asof.year - 1):
        try:
            c = date(y, mo, d)
        except ValueError:
            continue
        if c <= asof:
            last = c
            break
    if last is None:
        raise FeedShapeError(f'flow.last_day {last_label} is after the close {asof}')
    d0 = last - timedelta(days=ndays - 1)
    return [d0 + timedelta(days=i) for i in range(ndays)]


# ─────────────────────────── feed -> rows ───────────────────────────
def split(feed):
    """Every table's rows for one feed. Raises FeedShapeError if the feed has a layout this schema cannot hold."""
    _keys(feed, TOP_KEYS, 'feed')
    if feed['schema'] != FEED_SCHEMA:
        raise FeedShapeError(f'feed schema {feed["schema"]!r}, this database stores {FEED_SCHEMA}')
    try:
        asof = date.fromisoformat(feed['asof_iso'])
    except (TypeError, ValueError):
        raise FeedShapeError(f'asof_iso {feed["asof_iso"]!r} is not YYYY-MM-DD')
    _keys(feed['odds_engine'], ODDS_ENGINE_KEYS, 'odds_engine')
    fl, br = feed['flow'], feed['breakout']
    _keys(fl, FLOW_KEYS, 'flow')
    _keys(br, BREAKOUT_KEYS, 'breakout')
    if not isinstance(feed['order'], list) or not all(isinstance(x, str) for x in feed['order']):
        raise FeedShapeError('order: expected a list of signal ids')

    snapshot = dict(
        asof_day=asof, feed_schema=feed['schema'], feed_source=feed['source'], asof_text=feed['asof'],
        lead=_opt_str(feed['lead'], 'lead'), disclaimer=_opt_str(feed['disclaimer'], 'disclaimer'),
        lottery_note=jtxt(feed['lottery_note']), labels=jtxt(feed['labels']),
        odds_asof=_opt_str(feed['odds_engine']['asof'], 'odds_engine.asof'),
        odds_window=_opt_str(feed['odds_engine']['window'], 'odds_engine.window'),
        radar_order=list(feed['order']),
        flow_lmi_asof=_opt_str(fl['lmi_asof'], 'flow.lmi_asof'), flow_days=_int(fl['days'], 'flow.days', False),
        flow_first_day=_opt_str(fl['first_day'], 'flow.first_day'), flow_last_day=_opt_str(fl['last_day'], 'flow.last_day'),
        breakout_title=_opt_str(br['title'], 'breakout.title'), breakout_intro=_opt_str(br['intro'], 'breakout.intro'),
        breakout_asof=_opt_str(br['asof'], 'breakout.asof'), breakout_columns=jtxt(br['columns']),
        breakout_summary=_opt_str(br['summary'], 'breakout.summary'))

    signals = []
    for i, s in enumerate(feed['signals']):
        w = f'signals[{i}]'
        _keys(s, SIGNAL_KEYS, w)
        has_lmi, lc, ll, lw = _lmi(s['lmi'], w + '.lmi')
        if not isinstance(s['id'], str) or not s['id']:
            raise FeedShapeError(f'{w}: id {s["id"]!r}')
        signals.append(dict(
            signal_id=s['id'], sort_order=i, ticker=s['ticker'], sub_text=_opt_str(s['sub'], w),
            group_code=s['group'], group_label=_opt_str(s['group_label'], w), action_code=s['action'],
            action_label=_opt_str(s['action_label'], w), action_text=_opt_str(s['action_text'], w),
            is_now=_bool(s['now'], w + '.now'), waiting=jtxt(s['waiting']), event_only=_bool(s['event_only'], w + '.event_only'),
            price=num(s['price']), change_pct=num(s['change_pct']), trigger_price=num(s['trigger']), dist_pct=num(s['dist_pct']),
            levels=jtxt(s['levels']), status_text=_opt_str(s['status_text'], w), details=jtxt(s['details']),
            contract=_contract(s['contract'], w), odds=jtxt(s['odds']), liquidity=jtxt(s['liquidity']),
            flow_state=_flow(s['flow'], w), has_lmi=has_lmi, lmi_code=lc, lmi_label=ll, lmi_why=lw,
            logo=_opt_str(s['logo'], w)))
    ids = [s['signal_id'] for s in signals]
    if len(set(ids)) != len(ids):
        raise FeedShapeError('signal ids are not unique')

    b = feed['btc']
    _keys(b, BTC_KEYS, 'btc')
    btc = dict(level=_int(b['level'], 'btc.level'), level_label=_opt_str(b['level_label'], 'btc'), price=num(b['price']),
               levels=jtxt(b['levels']), counts=jtxt(b['counts']), beta=jtxt(b['beta']), closes=jtxt(b['closes']),
               why=jtxt(b['why']), source_text=_opt_str(b['source'], 'btc.source'))

    breakouts = []
    for i, r in enumerate(br['rows']):
        w = f'breakout.rows[{i}]'
        _keys(r, BREAKOUT_ROW_KEYS, w)
        breakouts.append(dict(position=i, ticker=r['ticker'], name=_opt_str(r['name'], w), date_label=_opt_str(r['date'], w),
                              flags=_opt_str(r['flags'], w), contract=_contract(r['contract'], w), cells=jtxt(r['cells'])))

    if not isinstance(feed['scan_log'], list) or not all(isinstance(x, str) for x in feed['scan_log']):
        raise FeedShapeError('scan_log: expected a list of text')
    scan = [dict(seq=i, note=x) for i, x in enumerate(feed['scan_log'])]

    dates = day_dates(fl['last_day'], fl['days'], asof)
    basket, daily, wallets = [], [], []
    for i, t in enumerate(fl['basket']):
        w = f'flow.basket[{i}]'
        _keys(t, BASKET_KEYS, w)
        has_lmi, lc, ll, lw = _lmi(t['lmi'], w + '.lmi')
        closes, mfi, money, fdays, ldays = t['closes'], t['mfi'], t['money_k'], t['flow_days'], t['lmi_days']
        for name, arr, nullable in (('closes', closes, False), ('mfi', mfi, False), ('money_k', money, True),
                                    ('flow_days', fdays, True), ('lmi_days', ldays, True)):
            if not (isinstance(arr, list) or (nullable and arr is None)):
                raise FeedShapeError(f'{w}.{name}: expected a list')
        n_c = len(closes)
        n_l = None if ldays is None else len(ldays)
        if n_l is not None and n_l > n_c:
            raise FeedShapeError(f'{w}: {n_l} LMI days but only {n_c} closes')
        basket.append(dict(
            position=i, ticker=t['ticker'], flow_state=_flow(t['flow'], w), has_lmi=has_lmi, lmi_code=lc, lmi_label=ll,
            lmi_why=lw, lmi_metrics=jtxt(t['lmi_metrics']), large_min_usd=num(t['large_min_usd']),
            whale_min_usd=num(t['whale_min_usd']), partial_days=jtxt(t['partial_days']),
            from_day=_int(t['from_day'], w + '.from_day'), whale_marks=jtxt(t['whale_marks']),
            n_closes=n_c, n_mfi=len(mfi), n_money=None if money is None else len(money),
            n_flow_days=None if fdays is None else len(fdays), n_lmi_days=n_l))
        span = max(n_c, len(mfi), len(money or []), len(fdays or []))
        if span and (dates is None or span > len(dates)):
            raise FeedShapeError(f'{w}: {span} days of series but the window has {fl["days"]}')
        for d in range(span):
            row = dict(ticker=t['ticker'], day_index=d, trade_day=dates[d],
                       close_price=num(closes[d]) if d < n_c else None,
                       mfi=num(mfi[d]) if d < len(mfi) else None,
                       has_money=False, large_buy_k=None, large_sell_k=None, whale_buy_k=None, whale_sell_k=None,
                       flow_day=_flow(fdays[d], f'{w}.flow_days[{d}]') if fdays is not None and d < len(fdays) else None,
                       lmi_day=None)
            if money is not None and d < len(money) and money[d] is not None:
                m = money[d]
                if not isinstance(m, list) or len(m) != 4:
                    raise FeedShapeError(f'{w}.money_k[{d}]: expected 4 numbers')
                row.update(has_money=True, large_buy_k=num(m[0]), large_sell_k=num(m[1]),
                           whale_buy_k=num(m[2]), whale_sell_k=num(m[3]))
            if n_l:
                k = d - (n_c - n_l)
                if 0 <= k < n_l:
                    row['lmi_day'] = _opt_str(ldays[k], f'{w}.lmi_days[{k}]')
            if row['close_price'] is not None and row['close_price'] <= 0:
                raise FeedShapeError(f'{w}: close {closes[d]} on day {d} is not positive')
            empty = (row['close_price'] is None and row['mfi'] is None and not row['has_money']
                     and row['flow_day'] is None and row['lmi_day'] is None)
            if not empty:
                daily.append(row)
        for side, key in WALLET_SIDES:
            rows = t[key]
            if not isinstance(rows, list):
                raise FeedShapeError(f'{w}.{key}: expected a list')
            for r, x in enumerate(rows):
                if not isinstance(x, list) or len(x) != 7:
                    raise FeedShapeError(f'{w}.{key}[{r}]: expected 7 fields')
                wallets.append(dict(ticker=t['ticker'], side=side, rank=r, wallet_label=_opt_str(x[0], w),
                                    net_k=num(x[1]), buy_k=num(x[2]), sell_k=num(x[3]), avg_buy_price=num(x[4]),
                                    n_days=num(x[5]), multi_token=num(x[6])))
    tick = [b_['ticker'] for b_ in basket]
    if len(set(tick)) != len(tick):
        raise FeedShapeError('flow basket tickers are not unique')

    tokens = {}
    for row in signals + breakouts:
        c = row['contract']
        if c and c.lower() not in tokens:
            tokens[c.lower()] = row['ticker']
    return dict(snapshot=snapshot, signals=signals, btc=btc, breakouts=breakouts, scan=scan,
                basket=basket, daily=daily, wallets=wallets, tokens=tokens, dates=dates)


# ─────────────────────────── rows -> feed ───────────────────────────
def join(r):
    """The feed document from rows (as split() made them, or as read back from the database)."""
    sn = r['snapshot']
    signals = []
    for s in sorted(r['signals'], key=lambda x: x['sort_order']):
        signals.append({
            'id': s['signal_id'], 'ticker': s['ticker'], 'sub': s['sub_text'],
            'group': s['group_code'], 'group_label': s['group_label'],
            'action': s['action_code'], 'action_label': s['action_label'], 'action_text': s['action_text'],
            'now': s['is_now'], 'waiting': jval(s['waiting']), 'event_only': s['event_only'],
            'price': out_num(s['price']), 'change_pct': out_num(s['change_pct']), 'trigger': out_num(s['trigger_price']),
            'dist_pct': out_num(s['dist_pct']), 'levels': jval(s['levels']), 'status_text': s['status_text'],
            'details': jval(s['details']), 'contract': s['contract'], 'odds': jval(s['odds']),
            'liquidity': jval(s['liquidity']), 'flow': s['flow_state'],
            'lmi': {'v': s['lmi_code'], 'label': s['lmi_label'], 'why': s['lmi_why']} if s['has_lmi'] else None,
            'logo': s['logo']})
    b = r['btc']
    btc = {'level': b['level'], 'level_label': b['level_label'], 'price': out_num(b['price']), 'levels': jval(b['levels']),
           'counts': jval(b['counts']), 'beta': jval(b['beta']), 'closes': jval(b['closes']), 'why': jval(b['why']),
           'source': b['source_text']}

    daily = {}
    for d in r['daily']:
        daily[(d['ticker'], d['day_index'])] = d
    wal = {}
    for x in r['wallets']:
        wal.setdefault((x['ticker'], x['side']), []).append(x)
    basket = []
    for t in sorted(r['basket'], key=lambda x: x['position']):
        tk = t['ticker']
        get = lambda i: daily.get((tk, i))
        closes = [out_num(get(i)['close_price']) if get(i) else None for i in range(t['n_closes'])]
        mfi = [out_num(get(i)['mfi']) if get(i) else None for i in range(t['n_mfi'])]
        money = None
        if t['n_money'] is not None:
            money = []
            for i in range(t['n_money']):
                d = get(i)
                money.append([out_num(d['large_buy_k']), out_num(d['large_sell_k']), out_num(d['whale_buy_k']),
                              out_num(d['whale_sell_k'])] if d and d['has_money'] else None)
        fdays = None if t['n_flow_days'] is None else [get(i)['flow_day'] if get(i) else None for i in range(t['n_flow_days'])]
        ldays = None
        if t['n_lmi_days'] is not None:
            off = t['n_closes'] - t['n_lmi_days']
            ldays = [get(off + k)['lmi_day'] if get(off + k) else None for k in range(t['n_lmi_days'])]
        sides = {}
        for side, key in WALLET_SIDES:
            rows = sorted(wal.get((tk, side), []), key=lambda x: x['rank'])
            sides[key] = [[x['wallet_label'], out_num(x['net_k']), out_num(x['buy_k']), out_num(x['sell_k']),
                           out_num(x['avg_buy_price']), out_num(x['n_days']), out_num(x['multi_token'])] for x in rows]
        basket.append({
            'ticker': tk, 'flow': t['flow_state'],
            'lmi': {'v': t['lmi_code'], 'label': t['lmi_label'], 'why': t['lmi_why']} if t['has_lmi'] else None,
            'closes': closes, 'mfi': mfi, 'large_min_usd': out_num(t['large_min_usd']),
            'whale_min_usd': out_num(t['whale_min_usd']), 'money_k': money, 'partial_days': jval(t['partial_days']),
            'from_day': t['from_day'], 'flow_days': fdays, 'whale_marks': jval(t['whale_marks']), 'lmi_days': ldays,
            'lmi_metrics': jval(t['lmi_metrics']), 'whales_top': sides['whales_top'], 'whales_bot': sides['whales_bot']})

    rows = [{'ticker': x['ticker'], 'name': x['name'], 'date': x['date_label'], 'flags': x['flags'],
             'contract': x['contract'], 'cells': jval(x['cells'])}
            for x in sorted(r['breakouts'], key=lambda x: x['position'])]
    asof_day = sn['asof_day']
    return {
        'schema': sn['feed_schema'], 'source': sn['feed_source'], 'asof': sn['asof_text'],
        'asof_iso': asof_day.isoformat() if isinstance(asof_day, date) else asof_day,
        'lead': sn['lead'], 'disclaimer': sn['disclaimer'], 'lottery_note': jval(sn['lottery_note']),
        'labels': jval(sn['labels']), 'odds_engine': {'asof': sn['odds_asof'], 'window': sn['odds_window']},
        'order': list(sn['radar_order']), 'signals': signals, 'btc': btc,
        'flow': {'lmi_asof': sn['flow_lmi_asof'], 'days': sn['flow_days'], 'first_day': sn['flow_first_day'],
                 'last_day': sn['flow_last_day'], 'basket': basket},
        'breakout': {'title': sn['breakout_title'], 'intro': sn['breakout_intro'], 'asof': sn['breakout_asof'],
                     'columns': jval(sn['breakout_columns']), 'rows': rows, 'summary': sn['breakout_summary']},
        'scan_log': [x['note'] for x in sorted(r['scan'], key=lambda x: x['seq'])]}
