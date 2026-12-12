"""tools/db_feed.py: the feed <-> database rows mapping. Standard library only; no database needed.

The property that matters: join(split(feed)) written with dumps() is byte-identical to data.json, so loading a
close into the database and exporting it again loses or changes nothing the page published.
"""
import copy
import json
import os
import sys
import unittest
from datetime import date
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import db_feed as F  # noqa: E402

FEED_PATH = os.path.join(ROOT, 'data.json')


def raw_feed():
    with open(FEED_PATH, 'rb') as f:
        return f.read()


class JsonLikeRoData(unittest.TestCase):
    def test_current_data_json_is_reproduced(self):
        raw = raw_feed()
        self.assertEqual(F.dumps(F.loads(raw)).encode('utf-8'), raw)

    def test_numbers_print_like_javascript(self):
        cases = {1e-7: '1e-7', 1.5e-7: '1.5e-7', 1e21: '1e+21', 1e20: '100000000000000000000', 123.456: '123.456',
                 1e-6: '0.000001', -0.0: '0', 5.0: '5', 0.1 + 0.2: '0.30000000000000004', 5e-324: '5e-324',
                 1.7976931348623157e308: '1.7976931348623157e+308', -12.5: '-12.5', 123e-20: '1.23e-18',
                 0.00047460: '0.0004746', 46959: '46959', Decimal('0.12519'): '0.12519', float('nan'): 'null'}
        for value, js in cases.items():
            self.assertEqual(F.js_num(value), js, value)

    def test_strings_escape_like_javascript(self):
        self.assertEqual(F.js_str('a"b\\c\n\t\x01é€😀'), '"a\\"b\\\\c\\n\\t\\u0001é€😀"')
        self.assertEqual(F.js_str(' '), '" "')

    def test_layout(self):
        self.assertEqual(F.dumps({'a': [], 'b': {}, 'c': [1, {'d': None}]}),
                         '{\n "a": [],\n "b": {},\n "c": [\n  1,\n  {\n   "d": null\n  }\n ]\n}\n')


class RoundTrip(unittest.TestCase):
    def test_split_then_join_is_byte_identical(self):
        raw = raw_feed()
        rows = F.split(F.loads(raw))
        self.assertEqual(F.dumps(F.join(rows)).encode('utf-8'), raw)

    def test_row_counts_follow_the_feed(self):
        feed = F.loads(raw_feed())
        rows = F.split(feed)
        self.assertEqual(len(rows['signals']), len(feed['signals']))
        self.assertEqual(len(rows['basket']), len(feed['flow']['basket']))
        self.assertEqual(len(rows['breakouts']), len(feed['breakout']['rows']))
        self.assertEqual(len(rows['scan']), len(feed['scan_log']))
        self.assertEqual(len(rows['wallets']), sum(len(b['whales_top']) + len(b['whales_bot']) for b in feed['flow']['basket']))

    def test_numbers_are_exact_decimals(self):
        rows = F.split(F.loads(raw_feed()))
        for s in rows['signals']:
            self.assertTrue(s['price'] is None or isinstance(s['price'], Decimal))
        x = 1.2345678901234567e-9
        tiny = F.split(self._with_price(x))['signals'][0]['price']
        self.assertEqual(tiny, Decimal(repr(x)))   # shortest digits of the double, not a 15-digit rounding
        self.assertEqual(float(tiny), x)

    def _with_price(self, p):
        feed = F.loads(raw_feed())
        feed['signals'][0]['price'] = p
        return feed

    def test_edge_values_survive(self):
        feed = F.loads(raw_feed())
        s = feed['signals'][0]
        s.update(price=1.2345678901234567e-9, waiting='07/12', sub=None, odds={'z': 1, 'a': [1.5e-7, None]},
                 levels={'tp': 2, 'kill': 0.0004746})
        feed['signals'][1]['waiting'] = True
        b = feed['flow']['basket'][0]
        b['money_k'][3] = None
        b['lmi_days'] = None
        b['lmi'] = None
        feed['scan_log'] = []
        raw = F.dumps(feed).encode('utf-8')
        self.assertEqual(F.dumps(F.join(F.split(F.loads(raw)))).encode('utf-8'), raw)

    def test_window_dates_cross_new_year(self):
        d = F.day_dates('31/12', 3, date(2027, 1, 2))
        self.assertEqual([x.isoformat() for x in d], ['2026-12-29', '2026-12-30', '2026-12-31'])
        d = F.day_dates('11/12', 90, date(2026, 12, 11))
        self.assertEqual((d[0].isoformat(), d[-1].isoformat()), ('2026-09-13', '2026-12-11'))


class Rejects(unittest.TestCase):
    """A feed this schema cannot hold exactly is refused, never stored partially."""

    def feed(self):
        return F.loads(raw_feed())

    def assertRejected(self, feed, fragment):
        with self.assertRaises(F.FeedShapeError) as cm:
            F.split(feed)
        self.assertIn(fragment, str(cm.exception))

    def test_new_field(self):
        f = self.feed()
        f['signals'][0]['extra'] = 1
        self.assertRejected(f, 'differ from the stored layout')

    def test_other_schema(self):
        f = self.feed()
        f['schema'] = 'ro-signal-feed/2'
        self.assertRejected(f, 'ro-signal-feed/2')

    def test_bad_contract(self):
        f = self.feed()
        f['signals'][0]['contract'] = '0x123'
        self.assertRejected(f, 'not 0x + 40 hex')

    def test_non_positive_close(self):
        f = self.feed()
        f['flow']['basket'][0]['closes'][-1] = 0
        self.assertRejected(f, 'not positive')

    def test_duplicate_signal_id(self):
        f = self.feed()
        f['signals'][1]['id'] = f['signals'][0]['id']
        self.assertRejected(f, 'not unique')

    def test_flow_flag(self):
        f = self.feed()
        f['signals'][0]['flow'] = 2
        self.assertRejected(f, 'flow flag')

    def test_wallet_row_width(self):
        f = self.feed()
        f['flow']['basket'][0]['whales_top'][0] = f['flow']['basket'][0]['whales_top'][0][:6]
        self.assertRejected(f, '7 fields')

    def test_more_lmi_days_than_closes(self):
        f = self.feed()
        b = f['flow']['basket'][0]
        b['lmi_days'] = ['GEN'] * (len(b['closes']) + 1)
        self.assertRejected(f, 'LMI days')

    def test_bad_asof(self):
        f = self.feed()
        f['asof_iso'] = '11/12/2026'
        self.assertRejected(f, 'YYYY-MM-DD')

    def test_input_untouched(self):
        f = self.feed()
        before = copy.deepcopy(f)
        F.split(f)
        self.assertEqual(f, before)


class BackfillMessages(unittest.TestCase):
    """A page ro_data.js cannot read is recorded with ro_data.js's own error, under Node and under osascript."""

    def test_reason(self):
        import radar_db
        node = ("/repo/tools/ro_data.js:96\n  if (!html.includes(need)) throw new Error('ro-signals.html layout changed');\n"
                "                            ^\n\nError: ro-signals.html layout changed \u2014 missing const BTCV=; update tools/ro_data.js\n"
                "    at Object.<anonymous> (/repo/tools/ro_data.js:96:35)\n\nNode.js v24.22.3\n")
        jxa = ("tools/ro_data.js: execution error: Error: Error: ro-signals.html layout changed \u2014 missing id=\"brk\"; "
               "update tools/ro_data.js (-2700)\n")
        self.assertEqual(radar_db.failure_reason(node),
                         'ro-signals.html layout changed \u2014 missing const BTCV=; update tools/ro_data.js')
        self.assertEqual(radar_db.failure_reason(jxa),
                         'ro-signals.html layout changed \u2014 missing id="brk"; update tools/ro_data.js')
        self.assertEqual(radar_db.failure_reason(''), 'ro_data.js failed')


class Migrations(unittest.TestCase):
    """Static checks on the SQL: every migration has a rollback; no secret-looking text in SQL or tools."""

    def test_every_migration_has_a_rollback(self):
        mig = sorted(x[:-4] for x in os.listdir(os.path.join(ROOT, 'supabase', 'migrations')) if x.endswith('.sql'))
        down = sorted(x[:-9] for x in os.listdir(os.path.join(ROOT, 'supabase', 'rollback')) if x.endswith('.down.sql'))
        self.assertTrue(mig)
        self.assertEqual(mig, down)

    def test_no_passwords_or_keys(self):
        import re
        paths = [os.path.join(ROOT, 'supabase', d, x) for d in ('migrations', 'rollback')
                 for x in os.listdir(os.path.join(ROOT, 'supabase', d))]
        paths += [os.path.join(ROOT, 'tools', x) for x in ('db_feed.py', 'radar_db.py', 'db_backup.sh', 'db_restore.sh')]
        fn = os.path.join(ROOT, 'supabase', 'functions', 'history', 'index.ts')
        if os.path.exists(fn):
            paths.append(fn)
        bad = re.compile(r"(?i)(password\s+'[^']+'|postgres(ql)?://[^\s\"'$]*:[^\s\"'@$]+@|eyJ[A-Za-z0-9_-]{20,}|sk_live|service_role_key\s*=)")
        for p in paths:
            with open(p, encoding='utf-8') as f:
                self.assertIsNone(bad.search(f.read()), p)


if __name__ == '__main__':
    unittest.main()
