"""Contract tests: data.json <-> ro-signals.html <-> miniapp/index.html. Standard library only.

    python3 -m unittest discover -s tests -v

- every field the Mini App reads exists in data.json with the right type
- data.json is exactly what tools/ro_data.js produces from the committed ro-signals.html
  (runs with Node, or with macOS osascript; skipped if neither is available)
- the Mini App fetches the right relative URL and initialises the Telegram SDK
"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from urllib.parse import urljoin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = 'https://baoquoc2203.github.io/HeatmapFramework/'
MINIAPP_URL = PAGES + 'miniapp/'


def read(p):
    with open(os.path.join(ROOT, p), encoding='utf-8') as f:
        return f.read()


class TestSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = json.loads(read('data.json'))
        cls.app = read('miniapp/index.html')

    def test_top_level(self):
        d = self.d
        self.assertEqual(d['schema'], 'ro-signal-feed/1')
        self.assertRegex(d['asof'], r'^\d\d/\d\d/\d{4}$')
        self.assertRegex(d['asof_iso'], r'^\d{4}-\d\d-\d\d$')
        for k in ('lead', 'disclaimer', 'labels', 'odds_engine', 'order', 'signals', 'btc', 'flow', 'breakout', 'scan_log'):
            self.assertIn(k, d)
        for k in ('groups', 'actions', 'lmi', 'btc_levels', 'flow'):
            self.assertIn(k, d['labels'])

    def test_signals_have_every_field_the_app_reads(self):
        need = {'id', 'ticker', 'sub', 'group', 'group_label', 'action', 'action_label', 'action_text', 'now', 'waiting',
                'event_only', 'price', 'change_pct', 'trigger', 'dist_pct', 'levels', 'status_text', 'details', 'contract',
                'odds', 'liquidity', 'flow', 'lmi', 'logo'}
        self.assertTrue(self.d['signals'])
        for s in self.d['signals']:
            self.assertFalse(need - set(s), s['id'])
            self.assertIn(s['group'], self.d['labels']['groups'])
            self.assertIn(s['action'], self.d['labels']['actions'])
            self.assertIsInstance(s['price'], (int, float))
            if s['odds']:
                for k in ('verdict', 'verdict_label', 'be', 'kill', 'tp'):
                    self.assertIn(k, s['odds'])
            self.assertIn(s['flow'], (None, -1, 0, 1))

    def test_order_lists_every_signal_once(self):
        ids = [s['id'] for s in self.d['signals']]
        self.assertEqual(sorted(self.d['order']), sorted(ids))
        self.assertEqual(len(set(ids)), len(ids))

    def test_btc_flow_breakout_shapes(self):
        b = self.d['btc']
        self.assertIn(b['level'], (0, 1, 2, 3))
        self.assertEqual(b['level_label'], self.d['labels']['btc_levels'][b['level']])
        for k in ('support', 'neutral', 'alarm'):
            self.assertIsInstance(b['levels'][k], (int, float))
        self.assertTrue(all(len(c) == 2 for c in b['closes']))
        f = self.d['flow']
        self.assertEqual({len(x['closes']) for x in f['basket']}, {f['days']})
        for r in self.d['breakout']['rows']:
            self.assertEqual(len(r['cells']), len(self.d['breakout']['columns']) - 1)

    def test_app_reads_fields_that_exist(self):
        # every `D.<key>` the app touches is a real top-level key
        used = set(re.findall(r'\bD\.([a-z_]+)', self.app))
        self.assertFalse(used - set(self.d), used - set(self.d))

    def test_no_secrets_in_public_files(self):
        token = re.compile(r'\b\d{8,10}:[A-Za-z0-9_-]{30,}\b')
        for p in ('data.json', 'miniapp/index.html', 'tools/ro_data.js', 'tools/ro_notify.py',
                  '.github/workflows/telegram-notify.yml', '.github/workflows/telegram-setup.yml'):
            self.assertIsNone(token.search(read(p)), p)


class TestNoPersonalPortfolio(unittest.TestCase):
    """The owner's own book (positions, NAV, cash, P&L, real order sizes) is private and lives outside
    this public repository. Every file here is served by GitHub Pages, so none of it may appear here."""
    PUBLIC = ('data.json', 'index.html', 'ro-signals.html', 'miniapp/index.html',
              'btc-dashboard.html', 'ada-dashboard.html')
    # the same patterns tools/ro_public.py refuses to publish
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    from ro_public import LEAKS

    def test_private_desk_pages_are_not_in_the_repo(self):
        for p in ('ro-desk.html', 'robinhood.html', 'tools/ro_extract.js'):
            self.assertFalse(os.path.exists(os.path.join(ROOT, p)), p + ' belongs in the private desk repo')

    def test_public_files_carry_no_personal_portfolio_text(self):
        for p in self.PUBLIC:
            s = read(p)
            for pat, what in self.LEAKS:
                m = re.search(pat, s)
                self.assertIsNone(m, '%s: %s: %r' % (p, what, m and s[max(0, m.start() - 40):m.end() + 40]))

    def test_no_public_page_links_to_the_desk(self):
        for p in self.PUBLIC:
            self.assertNotRegex(read(p), r'href="[^"]*(?:robinhood|ro-desk)\.html', p)


class TestMiniApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = read('miniapp/index.html')

    def test_data_url_resolves_to_the_published_feed(self):
        rel = re.search(r"var DATA_URL = '([^']+)'", self.app).group(1)
        self.assertEqual(urljoin(MINIAPP_URL, rel), PAGES + 'data.json')
        # Telegram appends #tgWebAppData=… to the URL; a fragment never changes relative resolution
        self.assertEqual(urljoin(MINIAPP_URL + '#tgWebAppData=x', rel), PAGES + 'data.json')
        self.assertIn("cache: 'no-store'", self.app)

    def test_telegram_sdk_initialised_with_fallback(self):
        self.assertRegex(self.app, r'<script src="https://telegram\.org/js/telegram-web-app\.js[^"]*"')
        for call in ('tg.ready()', 'tg.expand()', "tg.onEvent('themeChanged'", 'BackButton'):
            self.assertIn(call, self.app)
        self.assertIn('__TG_SDK_FAILED', self.app)       # SDK load failure handled
        self.assertNotIn('initDataUnsafe', self.app)     # no identity is trusted client-side

    def test_english_version(self):
        app = self.app
        self.assertIn('<html lang="vi" data-auto-lang>', app)        # first visit follows the device language
        self.assertLess(app.index('<script id="cre-i18n">'), app.index("'use strict';"))   # site dictionary loads first
        self.assertIn('data-act="lang"', app)
        # every Vietnamese string the app script writes is wrapped in T('vi', 'en')
        js = app[app.index("'use strict';"):]
        js = js[:js.index('</script>')]
        vi = re.compile(r'[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹáàãéèíìóòõúùýĐ]|XANH', re.I)
        left = []
        for line in js.split('\n'):
            t = line.strip()
            if t.startswith(('//', '/*', '*')):
                continue
            t = re.sub(r"T\('(?:[^'\\]|\\.)*', '(?:[^'\\]|\\.)*'\)", 'T()', t)
            left += [m.group(1) for m in re.finditer(r"'((?:[^'\\]|\\.)*)'", t) if vi.search(m.group(1))]
        self.assertEqual(left, [], 'untranslated app strings')

    def test_workflows_point_at_this_pages_site(self):
        for wf in ('telegram-notify.yml', 'telegram-setup.yml'):
            y = read('.github/workflows/' + wf)
            self.assertIn('https://${owner}.github.io/${repo}/miniapp/', y)
        owner, repo = 'baoquoc2203', 'HeatmapFramework'
        self.assertEqual(f'https://{owner.lower()}.github.io/{repo}/miniapp/', MINIAPP_URL)


class TestExtractor(unittest.TestCase):
    def runner(self):
        if shutil.which('node'):
            return ['node']
        if shutil.which('osascript'):
            return ['osascript', '-l', 'JavaScript']
        return None

    def test_committed_feed_equals_extractor_output(self):
        r = self.runner()
        if not r:
            self.skipTest('neither node nor osascript available')
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'data.json')
            subprocess.run(r + [os.path.join(ROOT, 'tools/ro_data.js'), '--out', out], check=True, capture_output=True)
            with open(out, encoding='utf-8') as f:
                self.assertEqual(f.read(), read('data.json'))

    def test_signal_values_come_straight_from_the_page(self):
        page, d = read('ro-signals.html'), json.loads(read('data.json'))
        self.assertIn('const DATE="%s"' % d['asof'], page)
        for s in d['signals']:
            m = re.search(r'\{id:"%s",g:"(\w+)",t:"([^"]+)".*?px:([\d.e-]+),ch:(-?[\d.]+),act:"(\w+)"' % re.escape(s['id']), page)
            self.assertIsNotNone(m, s['id'])
            g, t, px, ch, act = m.groups()
            self.assertEqual((s['group'], s['ticker'], s['action']), (g, t, act), s['id'])
            self.assertAlmostEqual(s['price'], float(px), places=12)
            self.assertAlmostEqual(s['change_pct'], float(ch), places=6)


if __name__ == '__main__':
    unittest.main()
