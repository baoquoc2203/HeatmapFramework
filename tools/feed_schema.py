#!/usr/bin/env python3
"""Public feed contract for data.json — default-deny allowlist, fail closed.

    python3 tools/feed_schema.py [data.json ...]      exit 1 and list every problem; prints paths, never values

data.json is published on GitHub Pages and read by the Mini App, the Telegram notifier and the shadow
database. tools/ro_data.js selects its fields from ro-signals.html; this file is the separate gate that
decides whether the result may be published:

  * every object lists the keys it may carry; a key that is not listed is an error (nothing unknown is
    exported automatically, whatever its name),
  * every value has a declared type and shape (row widths, numbers, nullable fields),
  * values that must stay empty in public stay empty (btc.beta: the owner's portfolio beta is removed by
    tools/ro_public.py and must arrive here as null),
  * every string is scanned for personal-book phrases (the tools/ro_public.py LEAKS list) and for
    credentials (bot tokens, GitHub tokens, database URLs, JWTs, private keys),
  * contracts must be 0x addresses and logos https URLs on an allowed host.

Adding a field to the feed therefore needs an explicit change here, reviewed like any other change.
The schema version is the feed's own "schema" value (ro-signal-feed/1). The feed deliberately carries no
wall-clock timestamp: regenerating unchanged data must give a byte-identical file (the shadow database
checks that). Provenance is the feed's asof date plus the git commit that published it.
"""
import json, pathlib, re, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ro_public  # noqa: E402  (its LEAKS list is the personal-book phrase scan)

SCHEMA_VERSION = 'ro-signal-feed/1'
MAX_BYTES = 2_000_000
MAX_STR = 4_000
LOGO_HOSTS = ('coin-images.coingecko.com', 'assets.coingecko.com')


# ── schema DSL ────────────────────────────────────────────────────────────────────────────────────────
class Obj:
    def __init__(self, fields, required=()):
        self.fields, self.required = fields, set(required)


class Map:                       # object with free keys (labels, ranges): key pattern + one value spec
    def __init__(self, key, value):
        self.key, self.value = re.compile(key), value


class Arr:
    def __init__(self, item, max_len=5000):
        self.item, self.max_len = item, max_len


class Tup:                       # fixed-width row
    def __init__(self, *items):
        self.items = items


class One:
    def __init__(self, *specs):
        self.specs = specs


class Str:
    def __init__(self, pattern=None, max_len=MAX_STR):
        self.pattern, self.max_len = re.compile(pattern) if pattern else None, max_len


class Const:
    def __init__(self, value):
        self.value = value


S, N, B, Z = Str(), 'num', 'bool', 'null'
SN, NN, OBJN = One(S, Z), One(N, Z), None
ADDR = Str(r'^0x[0-9a-fA-F]{40}$', 42)
DAY = Str(r'^\d{2}/\d{2}(?:/\d{4})?$', 10)
LOGO = Str(r'^https://(?:' + '|'.join(re.escape(h) for h in LOGO_HOSTS) + r')/[^\s"\'<>]*$', 500)

LMI = Obj({'v': S, 'label': S, 'why': SN}, ['v'])
WALLET_ROW = Tup(S, NN, NN, NN, NN, NN, NN)          # wallet, net $k, buy $k, sell $k, avg buy price, days, multi-token flag
LMI_METRIC_KEYS = ('buyers', 'cov', 'dp', 'dup_share', 'gross', 'hold', 'mm_share', 'mm_wallets', 'n', 'net', 'nr',
                   'r1', 'r24', 'r4', 'repeat', 'sellers', 'top3')

SIGNAL = Obj({
    'id': S, 'ticker': S, 'sub': SN,
    'group': S, 'group_label': S, 'action': S, 'action_label': S, 'action_text': SN,
    'now': B, 'waiting': One(Z, B, S), 'event_only': B,
    'price': NN, 'change_pct': NN, 'trigger': NN, 'dist_pct': NN,
    'levels': One(Z, Obj({'cost': N, 'kill': N, 'tp': N, 'add': N})),
    'status_text': SN,
    'details': Arr(Tup(S, S), 50),
    'contract': One(Z, ADDR),
    'odds': One(Z, Obj({'verdict': S, 'verdict_label': S, 'watch': B, 'be': NN, 't0': NN, 'tp': NN, 't5': NN,
                        'kill': NN, 'add': NN, 'days_to_tp': NN, 'cls': SN, 'reliability': SN, 'note': SN})),
    'liquidity': One(Z, Obj({'label': S, 'mcap': NN, 'vol': NN})),
    'flow': NN,
    'lmi': One(Z, LMI),
    'logo': One(Z, LOGO),
}, ['id', 'ticker', 'group', 'action'])

BASKET = Obj({
    'ticker': S, 'flow': NN, 'lmi': One(Z, LMI),
    'closes': Arr(NN), 'mfi': Arr(NN),
    'large_min_usd': NN, 'whale_min_usd': NN,
    'money_k': One(Z, Arr(One(Z, Tup(NN, NN, NN, NN)))),
    'partial_days': Arr(N), 'from_day': NN,
    'flow_days': One(Z, Arr(N)),
    'whale_marks': One(Z, Map(r'^(?:30|90)$', Arr(Tup(N, NN)))),
    'lmi_days': One(Z, Arr(S)),
    'lmi_metrics': One(Z, Obj({k: NN for k in LMI_METRIC_KEYS})),
    'whales_top': Arr(WALLET_ROW, 50), 'whales_bot': Arr(WALLET_ROW, 50),
}, ['ticker'])

FEED = Obj({
    'schema': Const(SCHEMA_VERSION), 'source': Const('ro-signals.html'),
    'asof': DAY, 'asof_iso': Str(r'^\d{4}-\d{2}-\d{2}$', 10),
    'lead': SN, 'disclaimer': SN, 'lottery_note': One(Z, S, Arr(S, 20)),
    'labels': Obj({'groups': Map(r'^\w{1,40}$', S), 'actions': Map(r'^\w{1,40}$', S), 'lmi': Map(r'^\w{1,40}$', S),
                   'btc_levels': Arr(S, 10), 'flow': Map(r'^-?\d$', S)}),
    'odds_engine': Obj({'asof': SN, 'window': SN}),
    'order': Arr(S, 500),
    'signals': Arr(SIGNAL, 500),
    'btc': Obj({'level': N, 'level_label': S, 'price': NN,
                'levels': Obj({'support': NN, 'neutral': NN, 'alarm': NN}),
                'counts': Obj({'up': One(S, N), 'down': One(S, N)}),
                'beta': Z,                                   # portfolio beta: must never be published
                'closes': Arr(Tup(S, NN), 400), 'why': Arr(S, 50), 'source': SN}),
    'flow': Obj({'lmi_asof': SN, 'days': N, 'first_day': One(Z, DAY), 'last_day': One(Z, DAY), 'basket': Arr(BASKET, 200)}),
    'breakout': Obj({'title': S, 'intro': S, 'asof': S, 'columns': Arr(S, 20),
                     'rows': Arr(Obj({'ticker': S, 'name': SN, 'date': SN, 'flags': SN, 'contract': One(Z, ADDR),
                                      'cells': Arr(S, 20)}), 200),
                     'summary': S}),
    'scan_log': Arr(S, 500),
}, ['schema', 'source', 'asof', 'asof_iso', 'signals', 'order'])

# credentials that must never appear in any public string (categories only are reported)
SECRETS = [
    (r'\b\d{8,10}:AA[0-9A-Za-z_-]{33}\b', 'telegram bot token'),
    (r'\b(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{36}\b|\bgithub_pat_[0-9A-Za-z_]{40,}', 'github token'),
    (r'postgres(?:ql)?://[^\s:/@]+:[^\s@]+@', 'database url with password'),
    (r'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}', 'jwt / supabase key'),
    (r'\bsb_secret_[0-9A-Za-z_-]{16,}', 'supabase secret key'),
    (r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----', 'private key'),
    (r'(?i)\b(?:seed phrase|mnemonic|private key)\b', 'wallet secret wording'),
    (r'\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{35}\b|\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}', 'api key'),
]
SECRETS = [(re.compile(p), w) for p, w in SECRETS]
LEAKS = [(re.compile(p), w) for p, w in ro_public.LEAKS]


SHAPE = ('expected', 'must be null', 'unexpected value', 'type not allowed')


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float('inf'), float('-inf'))


def _check(v, spec, path, errs):
    """Append (path, problem) for every way v breaks spec. Returns True when v matches."""
    n0 = len(errs)
    if isinstance(spec, One):
        trials = []
        for sp in spec.specs:
            trial = []
            _check(v, sp, path, trial)
            if not trial:
                return True
            trials.append(trial)
        # report the alternative whose shape fits (an object with a bad key, a string of the wrong form),
        # so the message names the real problem; otherwise say the type itself is not allowed
        fits = [t for t in trials if not any(p == path and w.startswith(SHAPE) for p, w in t)]
        if fits:
            errs.extend(fits[0])
        else:
            errs.append((path, 'type not allowed here (' + type(v).__name__ + ')'))
    elif spec == 'num':
        if not _num(v):
            errs.append((path, 'expected a number'))
    elif spec == 'bool':
        if not isinstance(v, bool):
            errs.append((path, 'expected true/false'))
    elif spec == 'null':
        if v is not None:
            errs.append((path, 'must be null in the public feed'))
    elif isinstance(spec, Const):
        if v != spec.value:
            errs.append((path, 'unexpected value (schema/source mismatch)'))
    elif isinstance(spec, Str):
        if not isinstance(v, str):
            errs.append((path, 'expected a string'))
        elif len(v) > spec.max_len:
            errs.append((path, 'string longer than %d characters' % spec.max_len))
        elif spec.pattern and not spec.pattern.search(v):
            errs.append((path, 'string does not have the allowed form'))
    elif isinstance(spec, Obj):
        if not isinstance(v, dict):
            errs.append((path, 'expected an object'))
        else:
            for k in v:
                if k not in spec.fields:
                    errs.append((path + '.' + str(k), 'field not in the public allowlist'))
            for k in spec.required:
                if k not in v:
                    errs.append((path + '.' + k, 'required field missing'))
            for k, sp in spec.fields.items():
                if k in v:
                    _check(v[k], sp, path + '.' + k, errs)
    elif isinstance(spec, Map):
        if not isinstance(v, dict):
            errs.append((path, 'expected an object'))
        else:
            for k, x in v.items():
                if not spec.key.search(str(k)):
                    errs.append((path + '.' + str(k)[:40], 'key not in the allowed form'))
                else:
                    _check(x, spec.value, path + '.' + str(k), errs)
    elif isinstance(spec, Arr):
        if not isinstance(v, list):
            errs.append((path, 'expected a list'))
        elif len(v) > spec.max_len:
            errs.append((path, 'list longer than %d' % spec.max_len))
        else:
            for i, x in enumerate(v):
                _check(x, spec.item, '%s[%d]' % (path, i), errs)
    elif isinstance(spec, Tup):
        if not isinstance(v, list) or len(v) != len(spec.items):
            errs.append((path, 'expected a row of %d values' % len(spec.items)))
        else:
            for i, (x, sp) in enumerate(zip(v, spec.items)):
                _check(x, sp, '%s[%d]' % (path, i), errs)
    else:  # pragma: no cover — a bad spec is a programming error
        raise TypeError('bad spec at ' + path)
    return len(errs) == n0


def _strings(v, path):
    if isinstance(v, str):
        yield path, v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield path + '.' + str(k), str(k)
            yield from _strings(x, path + '.' + str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _strings(x, '%s[%d]' % (path, i))


def problems(feed, raw_size=None):
    """Every reason this feed may not be published, as (json path, problem). Empty list = publishable."""
    errs = []
    if raw_size is not None and raw_size > MAX_BYTES:
        errs.append(('$', 'feed larger than %d bytes' % MAX_BYTES))
    _check(feed, FEED, '$', errs)
    for path, s in _strings(feed, '$'):
        for rx, what in SECRETS:
            if rx.search(s):
                errs.append((path, 'credential-like text: ' + what))
        for rx, what in LEAKS:
            if rx.search(s):
                errs.append((path, 'personal-book text: ' + what))
    return errs


def check_file(p):
    raw = pathlib.Path(p).read_bytes()
    try:
        feed = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return [('$', 'not valid UTF-8 JSON (%s)' % type(e).__name__)]
    return problems(feed, len(raw))


def main(argv):
    files = argv or [str(pathlib.Path(__file__).resolve().parent.parent / 'data.json')]
    bad = 0
    for f in files:
        errs = check_file(f)
        for path, what in errs[:200]:
            print('FEED  %s  %s  %s' % (f, path, what))
        if errs:
            bad += 1
            print('feed_schema: %s — %d problem(s); not publishable' % (f, len(errs)))
        else:
            print('feed_schema: %s OK (%s)' % (f, SCHEMA_VERSION))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
