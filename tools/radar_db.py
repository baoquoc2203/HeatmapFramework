#!/usr/bin/env python3
"""Robinhood Radar database pipeline: load, export, backfill, reconcile.

    python3 tools/radar_db.py load      --feed data.json [--git-commit SHA] [--page ro-signals.html] [--state .github/telegram-state.json] [--dry-run]
    python3 tools/radar_db.py export    [--asof YYYY-MM-DD [--revision N]] --out FILE
    python3 tools/radar_db.py backfill  [--repo .] [--dry-run]
    python3 tools/radar_db.py reconcile [--feed data.json]
    python3 tools/radar_db.py import-state --state .github/telegram-state.json

The connection string comes ONLY from the environment variable RADAR_DB_URL (a GitHub / local secret). It is
never read from the command line and never printed; connection errors are reported without it.

What a load does, in one transaction:
  1. keeps the feed's bytes (gzip) in ops.raw_payloads, keyed by sha256 — the same feed twice is a no-op;
  2. writes the rows tools/db_feed.split() gives: tokens, the signal snapshot, BTC context, breakout rows, scan
     notes, money-flow basket + daily series + wallet rankings;
  3. computes the change events with tools/ro_notify.py's own diff() against the previous loaded snapshot, so
     the keys are the ones Telegram uses;
  4. runs the data-quality checks and records every one in ops.dq_checks. Any 'fail' rolls the data back; the
     run and its checks are still recorded, and the command exits non-zero.
The database never decides anything about a signal: it stores what the page published.

Requires psycopg 3 (pip install "psycopg[binary]==3.2.13"). tools/db_feed.py itself needs no database.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import db_feed as F  # noqa: E402
import ro_notify  # noqa: E402

SOURCE_PAGE, SOURCE_STATE = 1, 2
CHAIN = 'robinhood'


class LoadFailed(Exception):
    pass


# ─────────────────────────── connection ───────────────────────────
def connect():
    url = os.environ.get('RADAR_DB_URL', '').strip()
    if not url:
        raise SystemExit('RADAR_DB_URL is not set (put the connection string in the environment, never on the command line).')
    try:
        import psycopg
        from psycopg.types.json import set_json_loads
    except ImportError:
        raise SystemExit('psycopg 3 is required: pip install "psycopg[binary]==3.2.13"')
    try:
        conn = psycopg.connect(url, connect_timeout=20, application_name='radar_db', autocommit=True,
                               prepare_threshold=None)  # no server-side prepared statements: safe behind Supabase's pooler
    except psycopg.Error as e:
        # the message can carry host and user names; keep only the class and SQLSTATE
        raise SystemExit(f'Database connection failed ({type(e).__name__}{", " + e.sqlstate if getattr(e, "sqlstate", None) else ""}).')
    # json columns come back as their exact text (db_feed parses them itself, keeping key order)
    set_json_loads(lambda b: b.decode('utf-8') if isinstance(b, (bytes, bytearray)) else b, conn)
    return conn


def dict_cursor(conn):
    from psycopg.rows import dict_row
    return conn.cursor(row_factory=dict_row)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def git(repo, *args, binary=False):
    out = subprocess.run(['git', '-C', repo, *args], check=True, capture_output=True)
    return out.stdout if binary else out.stdout.decode('utf-8').strip()


# ─────────────────────────── read a snapshot back ───────────────────────────
SNAPSHOT_COLS = ('asof_day', 'feed_schema', 'feed_source', 'asof_text', 'lead', 'disclaimer', 'lottery_note', 'labels',
                 'odds_asof', 'odds_window', 'radar_order', 'flow_lmi_asof', 'flow_days', 'flow_first_day', 'flow_last_day',
                 'breakout_title', 'breakout_intro', 'breakout_asof', 'breakout_columns', 'breakout_summary')


def read_rows(conn, snapshot_id):
    cur = dict_cursor(conn)
    q = lambda sql: cur.execute(sql, (snapshot_id,)).fetchall()
    sn = q(f'select {", ".join(SNAPSHOT_COLS)} from signals.signal_snapshots where snapshot_id = %s')
    if not sn:
        raise LookupError(f'snapshot {snapshot_id} not found')
    btc = q('select level, level_label, price, levels, counts, beta, closes, why, source_text '
            'from signals.btc_context where snapshot_id = %s')
    return dict(
        snapshot=sn[0],
        signals=q('select * from signals.signal_states where snapshot_id = %s order by sort_order'),
        btc=btc[0] if btc else dict(level=None, level_label=None, price=None, levels=None, counts=None, beta=None,
                                    closes=None, why=None, source_text=None),
        breakouts=q('select * from signals.breakout_events where snapshot_id = %s order by position'),
        scan=q('select seq, note from signals.scan_notes where snapshot_id = %s order by seq'),
        basket=q('select * from analytics.flow_basket where snapshot_id = %s order by position'),
        daily=q('select * from analytics.flow_daily where snapshot_id = %s'),
        wallets=q('select * from analytics.wallet_rank_snapshots where snapshot_id = %s'))


def export_bytes(conn, snapshot_id):
    return F.dumps(F.join(read_rows(conn, snapshot_id))).encode('utf-8')


def find_snapshot(conn, asof=None, revision=None):
    cur = conn.cursor()
    if asof is None:
        row = cur.execute('select snapshot_id from signals.signal_snapshots order by asof_day desc, revision desc limit 1').fetchone()
    elif revision is None:
        row = cur.execute('select snapshot_id from signals.signal_snapshots where asof_day = %s order by revision desc limit 1',
                          (asof,)).fetchone()
    else:
        row = cur.execute('select snapshot_id from signals.signal_snapshots where asof_day = %s and revision = %s',
                          (asof, revision)).fetchone()
    return row[0] if row else None


# ─────────────────────────── load ───────────────────────────
SIGNAL_COLS = ('snapshot_id', 'signal_id', 'sort_order', 'token_id', 'ticker', 'sub_text', 'group_code', 'group_label',
               'action_code', 'action_label', 'action_text', 'is_now', 'waiting', 'event_only', 'price', 'change_pct',
               'trigger_price', 'dist_pct', 'levels', 'status_text', 'details', 'contract', 'odds', 'liquidity',
               'flow_state', 'has_lmi', 'lmi_code', 'lmi_label', 'lmi_why', 'logo')
BASKET_COLS = ('snapshot_id', 'position', 'ticker', 'token_id', 'flow_state', 'has_lmi', 'lmi_code', 'lmi_label', 'lmi_why',
               'lmi_metrics', 'large_min_usd', 'whale_min_usd', 'partial_days', 'from_day', 'whale_marks', 'n_closes',
               'n_mfi', 'n_money', 'n_flow_days', 'n_lmi_days')
DAILY_COLS = ('snapshot_id', 'ticker', 'day_index', 'trade_day', 'close_price', 'mfi', 'has_money', 'large_buy_k',
              'large_sell_k', 'whale_buy_k', 'whale_sell_k', 'flow_day', 'lmi_day')
WALLET_COLS = ('snapshot_id', 'ticker', 'side', 'rank', 'wallet_label', 'net_k', 'buy_k', 'sell_k', 'avg_buy_price',
               'n_days', 'multi_token')
BREAKOUT_COLS = ('snapshot_id', 'position', 'ticker', 'name', 'date_label', 'flags', 'contract', 'token_id', 'cells')
JSON_COLS = {'waiting', 'levels', 'details', 'odds', 'liquidity', 'lmi_metrics', 'partial_days', 'whale_marks', 'cells',
             'lottery_note', 'labels', 'breakout_columns', 'counts', 'beta', 'closes', 'why'}


def _sql_cols(table, cols):
    """values (%s, %s::json …) so json text is stored as json, not text."""
    return f'insert into {table} ({", ".join(cols)}) values ({", ".join("%s::json" if c in JSON_COLS else "%s" for c in cols)})'


def _insert(cur, table, rows, cols):
    if not rows:
        return 0
    cur.executemany(_sql_cols(table, cols), [tuple(r[c] for c in cols) for r in rows])
    return len(rows)


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, entity, ok, observed=None, expected=None, warn_only=False):
        status = 'pass' if ok else ('warn' if warn_only else 'fail')
        self.items.append(dict(check_name=name, entity=entity, status=status, observed=observed, expected=expected))
        return ok

    @property
    def failed(self):
        return [c for c in self.items if c['status'] == 'fail']


def _open_run(cur, job, source_id, git_commit, params):
    return cur.execute('insert into ops.ingest_runs (source_id, job, git_commit, params) values (%s, %s, %s, %s::jsonb) '
                       'returning ingest_run_id', (source_id, job, git_commit, json.dumps(params))).fetchone()[0]


def _close_run(cur, run_id, status, rows_in=None, inserted=None, dup=None, error=None):
    cur.execute('update ops.ingest_runs set finished_at = now(), status = %s, rows_in = %s, rows_inserted = %s, '
                'rows_skipped_dup = %s, error = %s where ingest_run_id = %s',
                (status, rows_in, inserted, dup, (error or '')[:2000] or None, run_id))


def _write_checks(cur, run_id, checks):
    cur.executemany('insert into ops.dq_checks (ingest_run_id, check_name, entity, status, observed, expected) '
                    'values (%s, %s, %s, %s, %s::jsonb, %s::jsonb)',
                    [(run_id, c['check_name'], c['entity'], c['status'],
                      None if c['observed'] is None else json.dumps(c['observed'], ensure_ascii=False, default=str),
                      None if c['expected'] is None else json.dumps(c['expected'], ensure_ascii=False, default=str))
                     for c in checks.items])


def _load_into(cur, conn, run_id, raw, feed, rows, meta, checks):
    """All data writes and checks for one feed. Returns rows inserted. Raises LoadFailed on a failed check."""
    sn = rows['snapshot']
    asof = sn['asof_day']
    n = 0

    # raw payload (exact bytes, gzip)
    cur.execute('insert into ops.raw_payloads (ingest_run_id, source_id, endpoint, fetched_at, sha256, byte_size, body_gz) '
                'values (%s, %s, %s, %s, %s, %s, %s) on conflict (sha256) do nothing',
                (run_id, SOURCE_PAGE, meta.get('endpoint') or 'data.json', meta.get('fetched_at') or datetime.now(timezone.utc),
                 sha256(raw), len(raw), gzip.compress(raw, mtime=0)))
    n += cur.rowcount

    # tokens (first sighting wins; later tickers stay on the snapshot rows)
    for addr, ticker in rows['tokens'].items():
        cur.execute('insert into core.tokens (chain_code, address, symbol, first_seen_on, ingest_run_id) '
                    'values (%s, %s, %s, %s, %s) on conflict (chain_code, address) do nothing',
                    (CHAIN, addr, ticker, asof, run_id))
        n += cur.rowcount
    tok = {}
    if rows['tokens']:
        for tid, addr in cur.execute('select token_id, address from core.tokens where chain_code = %s and address = any(%s)',
                                     (CHAIN, list(rows['tokens']))).fetchall():
            tok[addr] = tid

    # close ordering and revision
    latest = cur.execute('select max(asof_day) from signals.signal_snapshots').fetchone()[0]
    checks.add('asof_not_backwards', 'signals.signal_snapshots', latest is None or asof >= latest or meta.get('allow_older'),
               observed=str(asof), expected=f'>= {latest}' if latest else None)
    rev = cur.execute('select coalesce(max(revision), 0) + 1 from signals.signal_snapshots where asof_day = %s',
                      (asof,)).fetchone()[0]
    checks.add('same_close_revision', 'signals.signal_snapshots', rev == 1, observed=rev, expected=1, warn_only=True)

    snapshot_id = cur.execute(
        'insert into signals.signal_snapshots (asof_day, revision, feed_sha256, page_sha256, git_commit, committed_at, '
        'feed_schema, feed_source, asof_text, lead, disclaimer, lottery_note, labels, odds_asof, odds_window, radar_order, '
        'flow_lmi_asof, flow_days, flow_first_day, flow_last_day, breakout_title, breakout_intro, breakout_asof, '
        'breakout_columns, breakout_summary, ingest_run_id) values '
        '(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::json, %s::json, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::json, %s, %s) '
        'returning snapshot_id',
        (asof, rev, sha256(raw), meta.get('page_sha256'), meta.get('git_commit'), meta.get('committed_at'),
         sn['feed_schema'], sn['feed_source'], sn['asof_text'], sn['lead'], sn['disclaimer'], sn['lottery_note'], sn['labels'],
         sn['odds_asof'], sn['odds_window'], sn['radar_order'], sn['flow_lmi_asof'], sn['flow_days'], sn['flow_first_day'],
         sn['flow_last_day'], sn['breakout_title'], sn['breakout_intro'], sn['breakout_asof'], sn['breakout_columns'],
         sn['breakout_summary'], run_id)).fetchone()[0]
    n += 1

    by_ticker = {}
    for s in rows['signals']:
        s['snapshot_id'] = snapshot_id
        s['token_id'] = tok.get((s['contract'] or '').lower())
        if s['token_id']:
            by_ticker.setdefault(str(s['ticker']).upper(), set()).add(s['token_id'])
    n += _insert(cur, 'signals.signal_states', rows['signals'], SIGNAL_COLS)

    b = dict(rows['btc'], snapshot_id=snapshot_id)
    n += _insert(cur, 'signals.btc_context', [b], ('snapshot_id', 'level', 'level_label', 'price', 'levels', 'counts',
                                                   'beta', 'closes', 'why', 'source_text'))
    for r in rows['breakouts']:
        r['snapshot_id'] = snapshot_id
        r['token_id'] = tok.get((r['contract'] or '').lower())
    n += _insert(cur, 'signals.breakout_events', rows['breakouts'], BREAKOUT_COLS)
    for r in rows['scan']:
        r['snapshot_id'] = snapshot_id
    n += _insert(cur, 'signals.scan_notes', rows['scan'], ('snapshot_id', 'seq', 'note'))

    for r in rows['basket']:
        r['snapshot_id'] = snapshot_id
        ids = by_ticker.get(r['ticker'], set())
        r['token_id'] = next(iter(ids)) if len(ids) == 1 else None
    n += _insert(cur, 'analytics.flow_basket', rows['basket'], BASKET_COLS)
    for r in rows['daily']:
        r['snapshot_id'] = snapshot_id
    n += _insert(cur, 'analytics.flow_daily', rows['daily'], DAILY_COLS)
    for r in rows['wallets']:
        r['snapshot_id'] = snapshot_id
    n += _insert(cur, 'analytics.wallet_rank_snapshots', rows['wallets'], WALLET_COLS)

    # change events: ro_notify's own detector against the previous loaded snapshot
    prev_id = cur.execute('select snapshot_id from signals.signal_snapshots where snapshot_id <> %s and '
                          '(asof_day, revision) < (%s, %s) order by asof_day desc, revision desc limit 1',
                          (snapshot_id, asof, rev)).fetchone()
    events = []
    if prev_id:
        prev_feed = F.join(read_rows(conn, prev_id[0]))
        events = ro_notify.diff(prev_feed, feed)
        sig_tok = {s['signal_id']: s['token_id'] for s in rows['signals']}
        if any(e['type'] == 'REMOVED' for e in events):
            sig_tok.update({k: v for k, v in cur.execute(
                'select signal_id, token_id from signals.signal_states where snapshot_id = %s', (prev_id[0],)).fetchall()
                if k not in sig_tok})
        for e in events:
            s = e.get('s') or {}
            tid = sig_tok.get(e['id']) if e['type'] not in ('BTC', 'BREAKOUT') else None
            if e['type'] == 'BREAKOUT':
                c = (e.get('row') or {}).get('contract')
                tid = tok.get(c.lower()) if c else None
            price = s.get('price') if e['type'] not in ('BTC', 'BREAKOUT') else None
            cur.execute('insert into signals.signal_events (event_key, snapshot_id, prev_snapshot_id, asof_day, kind, subject_id, '
                        'signal_id, token_id, from_value, to_value, price_at_event) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) '
                        'on conflict (event_key) do nothing',
                        (e['key'], snapshot_id, prev_id[0], asof, e['type'], str(e['id']),
                         e['id'] if e['type'] not in ('BTC', 'BREAKOUT') else None, tid,
                         None if e['frm'] is None else str(e['frm']), None if e['to'] is None else str(e['to']), F.num(price)))
            n += cur.rowcount
    checks.add('events_computed', 'signals.signal_events', True,
               observed={'events': len(events), 'baseline_snapshot': prev_id[0] if prev_id else None})

    # ── data-quality checks ──
    counts = {
        'signals.signal_states': (len(rows['signals']), 'signal_states'),
        'signals.breakout_events': (len(rows['breakouts']), 'breakout_events'),
        'signals.scan_notes': (len(rows['scan']), 'scan_notes'),
        'analytics.flow_basket': (len(rows['basket']), 'flow_basket'),
        'analytics.flow_daily': (len(rows['daily']), 'flow_daily'),
        'analytics.wallet_rank_snapshots': (len(rows['wallets']), 'wallet_rank_snapshots'),
    }
    for table, (want, _) in counts.items():
        got = cur.execute(f'select count(*) from {table} where snapshot_id = %s', (snapshot_id,)).fetchone()[0]
        checks.add('row_count', table, got == want, observed=got, expected=want)
    checks.add('source_counts', 'feed', True, observed={'signals': len(feed['signals']), 'flow_tokens': len(feed['flow']['basket']),
                                                         'breakout_rows': len(feed['breakout']['rows'])})

    out = export_bytes(conn, snapshot_id)
    checks.add('export_byte_equal', 'signals.signal_snapshots', out == raw,
               observed={'sha256': sha256(out), 'bytes': len(out)}, expected={'sha256': sha256(raw), 'bytes': len(raw)})

    ids = [s['id'] for s in feed['signals']]
    checks.add('order_matches_signals', 'feed.order', sorted(feed['order']) == sorted(ids),
               observed=sorted(set(feed['order']) ^ set(ids)), expected=[], warn_only=True)
    no_contract = [s['id'] for s in feed['signals'] if not s['contract']]
    checks.add('signal_contracts', 'feed.signals', not no_contract, observed=no_contract, expected=[], warn_only=True)
    dates = rows['dates']
    if dates:
        first = dates[0].strftime('%d/%m')
        checks.add('flow_window_dates', 'feed.flow', first == feed['flow']['first_day'],
                   observed={'computed_first_day': first, 'last_day_resolved': dates[-1].isoformat()},
                   expected=feed['flow']['first_day'])
    short = [b['ticker'] for b in rows['basket'] if b['n_closes'] != feed['flow']['days']]
    checks.add('flow_series_length', 'feed.flow.basket', not short, observed=short, expected=[], warn_only=True)

    sent = meta.get('state_keys')
    if sent is not None:
        mine = [k for k in sent if k.startswith(f'{asof.isoformat()}|')]
        have = {r[0] for r in cur.execute('select event_key from signals.signal_events where event_key = any(%s)', (mine,)).fetchall()} if mine else set()
        missing = [k for k in mine if k not in have]
        checks.add('telegram_keys_present', 'signals.signal_events', not missing, observed=missing, expected=[], warn_only=True)

    if checks.failed:
        raise LoadFailed('; '.join(f'{c["check_name"]} ({c["entity"]})' for c in checks.failed))
    return n, snapshot_id, rev, len(events)


def load_feed(conn, raw, meta, dry_run=False):
    """Load one feed. Returns a summary dict. Raises LoadFailed (after recording the run) on a failed check."""
    import psycopg
    job = meta.get('job', 'feed_load')
    params = {k: meta[k] for k in ('endpoint', 'page_sha256') if meta.get(k)}
    checks = Checks()
    cur = conn.cursor()
    if not dry_run:
        with conn.transaction():
            run_id = _open_run(cur, job, SOURCE_PAGE, meta.get('git_commit'), params)
    summary = dict(status=None, run_id=None if dry_run else run_id, sha256=sha256(raw))

    def finish(status, checks, **kw):
        if dry_run:
            return
        with conn.transaction():
            _write_checks(cur, run_id, checks)
            _close_run(cur, run_id, status, **kw)

    def reject(name, why):
        checks.add(name, 'feed', False, observed=why[:500])
        finish('failed', checks, rows_in=1, inserted=0, error=f'{name}: {why}')
        raise LoadFailed(f'{name}: {why}')

    try:
        feed = F.loads(raw)
    except ValueError as e:
        reject('feed_json', str(e))
    if F.dumps(feed).encode('utf-8') != raw:
        reject('feed_canonical', 'the input is not byte-identical to what tools/ro_data.js writes for it')
    checks.add('feed_canonical', 'feed', True)
    try:
        rows = F.split(feed)
    except F.FeedShapeError as e:
        reject('feed_shape', str(e))
    checks.add('feed_shape', 'feed', True, observed=F.FEED_SCHEMA)

    dup = cur.execute('select snapshot_id, asof_day, revision from signals.signal_snapshots where feed_sha256 = %s',
                      (sha256(raw),)).fetchone()
    if dup:
        checks.add('duplicate_feed', 'signals.signal_snapshots', True, observed={'snapshot_id': dup[0], 'asof_day': str(dup[1]),
                                                                                  'revision': dup[2]})
        finish('succeeded', checks, rows_in=1, inserted=0, dup=1)
        summary.update(status='duplicate', snapshot_id=dup[0], asof=str(dup[1]), revision=dup[2], checks=checks.items)
        return summary

    try:
        with conn.transaction():
            run_for_rows = run_id if not dry_run else _open_run(cur, job, SOURCE_PAGE, meta.get('git_commit'), params)
            n, snapshot_id, rev, n_events = _load_into(cur, conn, run_for_rows, raw, feed, rows, meta, checks)
            if dry_run:
                raise psycopg.Rollback()
    except LoadFailed as e:
        finish('failed', checks, rows_in=1, inserted=0, error=str(e))
        summary.update(status='failed', error=str(e), checks=checks.items)
        raise
    except psycopg.Error as e:
        msg = f'{type(e).__name__}: {str(e).splitlines()[0][:300]}'
        checks.add('database_write', 'transaction', False, observed=msg)
        finish('failed', checks, rows_in=1, inserted=0, error=msg)
        summary.update(status='failed', error=msg, checks=checks.items)
        raise LoadFailed(msg)
    if dry_run:
        summary.update(status='dry-run (rolled back)', checks=checks.items)
        return summary
    finish('succeeded', checks, rows_in=1, inserted=n, dup=0)
    summary.update(status='loaded', snapshot_id=snapshot_id, asof=feed['asof_iso'], revision=rev, rows=n, events=n_events,
                   checks=checks.items)
    return summary


def import_state(conn, state_path, git_commit=None):
    data = json.load(open(state_path, encoding='utf-8'))
    keys = data.get('sent', [])
    cur = conn.cursor()
    with conn.transaction():
        run_id = _open_run(cur, 'state_import', SOURCE_STATE, git_commit, {'file': os.path.basename(state_path)})
    with conn.transaction():
        n = 0
        for k in keys:
            cur.execute('insert into ops.notifications_sent (event_key, channel, sent_at, ingest_run_id) values (%s, %s, null, %s) '
                        'on conflict (event_key) do nothing', (k, 'telegram', run_id))
            n += cur.rowcount
        _close_run(cur, run_id, 'succeeded', rows_in=len(keys), inserted=n, dup=len(keys) - n)
    return dict(keys=len(keys), inserted=n)


# ─────────────────────────── ro_data.js runner (backfill) ───────────────────────────
def failure_reason(output):
    """The error ro_data.js reported, from Node's or osascript's output (Node ends with its version line)."""
    lines = [x.strip() for x in output.splitlines() if x.strip()]
    errs = [x for x in lines if 'Error: ' in x]
    line = errs[0] if errs else (lines[-1] if lines else 'ro_data.js failed')
    return re.sub(r'\s*\(-?\d+\)$', '', line.rsplit('Error: ', 1)[-1])[:300]


# ro_data.js evaluates the page's own inline scripts. Those run with a scrubbed environment, so a page (any
# historical version, during backfill) can never read RADAR_DB_URL or any other credential of this process.
CHILD_ENV_KEYS = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TMP', 'TEMP', 'SYSTEMROOT')


def child_env():
    return {k: os.environ[k] for k in CHILD_ENV_KEYS if k in os.environ}


def run_ro_data(repo, page, out):
    tool = os.path.join(repo, 'tools', 'ro_data.js')
    for cmd in (['node', tool, '--in', page, '--out', out], ['osascript', '-l', 'JavaScript', tool, '--in', page, '--out', out]):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=child_env())
        except FileNotFoundError:
            continue
        if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            return True, (p.stdout + p.stderr).strip()
        return False, failure_reason(p.stdout + '\n' + p.stderr)
    raise SystemExit('Neither node nor osascript is available to run tools/ro_data.js')


def page_history(repo):
    lines = git(repo, 'log', '--reverse', '--format=%H %cI', '--', 'ro-signals.html').splitlines()
    return [tuple(x.split(' ', 1)) for x in lines if x.strip()]


def backfill(conn, repo, dry_run=False, log=print):
    results = []
    cur = conn.cursor()
    with tempfile.TemporaryDirectory() as tmp:
        for sha, when in page_history(repo):
            page = os.path.join(tmp, 'page.html')
            out = os.path.join(tmp, 'feed.json')
            if os.path.exists(out):
                os.remove(out)
            body = git(repo, 'show', f'{sha}:ro-signals.html', binary=True)
            with open(page, 'wb') as f:
                f.write(body)
            ok, msg = run_ro_data(repo, page, out)
            if not ok:
                reason = msg
                if not dry_run:
                    with conn.transaction():
                        rid = _open_run(cur, 'backfill_git', SOURCE_PAGE, sha, {'page_sha256': sha256(body)})
                        _close_run(cur, rid, 'skipped', rows_in=1, inserted=0, error=f'page layout not readable by ro_data.js: {reason}')
                results.append(dict(commit=sha[:7], status='skipped', note=reason))
                log(f'{sha[:7]} skipped: {reason}')
                continue
            raw = open(out, 'rb').read()
            meta = dict(job='backfill_git', git_commit=sha, committed_at=when, page_sha256=sha256(body),
                        endpoint='ro-signals.html@git', fetched_at=when)
            try:
                s = load_feed(conn, raw, meta, dry_run=dry_run)
            except LoadFailed as e:
                results.append(dict(commit=sha[:7], status='failed', note=str(e)))
                log(f'{sha[:7]} FAILED: {e}')
                continue
            results.append(dict(commit=sha[:7], status=s['status'], asof=s.get('asof'), revision=s.get('revision'),
                                events=s.get('events')))
            log(f'{sha[:7]} {s["status"]} asof={s.get("asof")} rev={s.get("revision")} events={s.get("events")}')
    return results


def reconcile(conn, feed_path=None, log=print):
    cur = conn.cursor()
    bad = 0
    rows = cur.execute('select snapshot_id, asof_day, revision, feed_sha256 from signals.signal_snapshots '
                       'order by asof_day, revision').fetchall()
    for sid, asof, rev, want in rows:
        got = sha256(export_bytes(conn, sid))
        ok = got == want
        bad += not ok
        log(f'{asof} r{rev}: export {"==" if ok else "!="} stored feed ({got[:12]})')
    if feed_path:
        raw = open(feed_path, 'rb').read()
        latest = find_snapshot(conn)
        got = export_bytes(conn, latest) if latest else b''
        ok = got == raw
        bad += not ok
        log(f'{feed_path}: latest export {"==" if ok else "!="} file ({sha256(raw)[:12]})')
    log(f'{len(rows)} snapshot(s) checked, {bad} mismatch(es)')
    return bad


# ─────────────────────────── CLI ───────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('load')
    p.add_argument('--feed', required=True)
    p.add_argument('--git-commit')
    p.add_argument('--committed-at')
    p.add_argument('--page', help='the ro-signals.html the feed was built from (its sha256 is recorded)')
    p.add_argument('--state', help='telegram-state.json: warn if a key sent for this close has no matching event')
    p.add_argument('--allow-older', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p = sub.add_parser('export')
    p.add_argument('--asof')
    p.add_argument('--revision', type=int)
    p.add_argument('--out', required=True)
    p = sub.add_parser('backfill')
    p.add_argument('--repo', default=os.path.dirname(HERE))
    p.add_argument('--dry-run', action='store_true')
    p = sub.add_parser('reconcile')
    p.add_argument('--feed')
    p = sub.add_parser('import-state')
    p.add_argument('--state', required=True)
    p.add_argument('--git-commit')
    a = ap.parse_args(argv)

    conn = connect()
    try:
        if a.cmd == 'load':
            raw = open(a.feed, 'rb').read()
            meta = dict(job='feed_load', git_commit=a.git_commit, committed_at=a.committed_at,
                        page_sha256=sha256(open(a.page, 'rb').read()) if a.page else None,
                        endpoint=os.path.basename(a.feed), allow_older=a.allow_older)
            if a.state and os.path.exists(a.state):
                meta['state_keys'] = json.load(open(a.state, encoding='utf-8')).get('sent', [])
            try:
                s = load_feed(conn, raw, meta, dry_run=a.dry_run)
                rc = 0
            except LoadFailed as e:
                s = dict(status='failed', error=str(e))
                rc = 1
            checks = s.pop('checks', None) or []
            print(json.dumps(s, ensure_ascii=False, default=str))
            for c in checks:
                print(f'  {c["status"].upper():4} {c["check_name"]} [{c["entity"]}]'
                      + (f' observed={json.dumps(c["observed"], ensure_ascii=False, default=str)[:200]}' if c['status'] != 'pass' else ''))
            return rc
        if a.cmd == 'export':
            sid = find_snapshot(conn, a.asof, a.revision)
            if sid is None:
                print('No such snapshot.', file=sys.stderr)
                return 1
            out = export_bytes(conn, sid)
            with open(a.out, 'wb') as f:
                f.write(out)
            print(f'export: snapshot {sid} -> {a.out} ({len(out)} bytes, sha256 {sha256(out)[:12]})')
            return 0
        if a.cmd == 'backfill':
            res = backfill(conn, a.repo, dry_run=a.dry_run)
            failed = [r for r in res if r['status'] == 'failed']
            print(f'backfill: {len(res)} page versions, '
                  + ', '.join(f'{k} {sum(1 for r in res if r["status"] == k)}' for k in sorted({r["status"] for r in res})))
            return 1 if failed else 0
        if a.cmd == 'reconcile':
            return 1 if reconcile(conn, a.feed) else 0
        if a.cmd == 'import-state':
            print(json.dumps(import_state(conn, a.state, a.git_commit)))
            return 0
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
