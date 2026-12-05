"""Tests for tools/ro_notify.py — standard library only.

    python3 -m unittest discover -s tests -v

Every test works on copies of the real data.json; the copies are changed only to provoke one event
type at a time. Nothing reaches Telegram: urlopen is replaced in each test that could send.
"""
import contextlib, copy, io, json, os, sys, tempfile, unittest, urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import ro_notify  # noqa: E402

FEED = os.path.join(ROOT, 'data.json')
TOKEN = '123456789:TEST_TOKEN_must_never_be_printed_xxxxxxxx'


def raw(path):
    with open(path, 'rb') as f:
        return f.read()


def load_feed():
    with open(FEED, encoding='utf-8') as f:
        return json.load(f)


class FakeResp:
    def __init__(self, payload): self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps(self.payload).encode()


class Telegram:
    """Stands in for urllib.request.urlopen; records every request body."""
    def __init__(self, fail_with=None):
        self.sent, self.fail_with = [], fail_with

    def __call__(self, req, timeout=None):
        self.sent.append(json.loads(req.data))
        if self.fail_with:
            code, desc = self.fail_with
            raise urllib.error.HTTPError(req.full_url, code, desc, {}, io.BytesIO(json.dumps({'ok': False, 'description': desc}).encode()))
        return FakeResp({'ok': True, 'result': {'message_id': len(self.sent)}})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.feed = load_feed()
        self.env = mock.patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': TOKEN, 'TELEGRAM_CHAT_ID': '1211140281',
                                                'MINIAPP_URL': 'https://baoquoc2203.github.io/HeatmapFramework/miniapp/'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, name, obj):
        p = os.path.join(self.d, name)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False)
        return p

    def changed(self):
        """A copy of the real feed with one change of every kind the notifier watches."""
        n = copy.deepcopy(self.feed)
        by = {s['id']: s for s in n['signals']}
        g = self.feed['labels']['groups']
        s = by['hmm-new']; s['group'] = 'gy'; s['group_label'] = g['gy']
        s = by['ubik']; s['now'] = True
        s = by['hydx']; s['price'] = s['levels']['kill'] * 0.98
        s = by['good']; s['flow'] = 1
        s = by['cashcat']; s['action'] = 'exit'; s['action_label'] = self.feed['labels']['actions']['exit']
        n['signals'] = [x for x in n['signals'] if x['id'] != 'kitsu-new']
        n['btc']['level'] = 2; n['btc']['level_label'] = self.feed['labels']['btc_levels'][2]
        return n

    def run_main(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['ro_notify.py', *args]), contextlib.redirect_stdout(out):
            rc = ro_notify.main()
        return rc, out.getvalue()


class TestDiff(Base):
    def test_every_watched_change_is_detected(self):
        ev = ro_notify.diff(self.feed, self.changed())
        kinds = {(e['type'], e['id']) for e in ev}
        self.assertEqual(kinds, {('GROUP', 'hmm-new'), ('NOW', 'ubik'), ('KILL', 'hydx'), ('FLOW', 'good'),
                                 ('ACTION', 'cashcat'), ('REMOVED', 'kitsu-new'), ('BTC', 'BTC')})

    def test_identical_feed_gives_no_events(self):
        self.assertEqual(ro_notify.diff(self.feed, copy.deepcopy(self.feed)), [])

    def test_price_and_text_only_changes_are_ignored(self):
        n = copy.deepcopy(self.feed)
        for s in n['signals']:
            s['price'] = s['price'] * 1.01 if s['price'] else s['price']
            s['change_pct'] = 1.23
            s['status_text'] = 'edited'
            s['lmi'] = None
        n['lead'] = 'edited'
        self.assertEqual(ro_notify.diff(self.feed, n), [])

    def test_kill_fires_once_not_on_every_feed_below_kill(self):
        n = self.changed()
        n2 = copy.deepcopy(n)  # still below kill on the next close
        self.assertNotIn('KILL', {e['type'] for e in ro_notify.diff(n, n2)})

    def test_message_uses_only_feed_values(self):
        n = self.changed()
        msg = ro_notify.compose(ro_notify.diff(self.feed, n), n)
        self.assertIn('close ' + n['asof'], msg)
        self.assertIn('7 signal changes detected', msg)
        self.assertIn(self.feed['labels']['groups']['td'] + ' → ' + self.feed['labels']['groups']['gy'], msg)
        self.assertLessEqual(len(msg), 4096)


class TestRuns(Base):
    def test_dry_run_sends_nothing_and_keeps_state(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        state = self.write('state.json', {'sent': ['keep-me']})
        before = raw(state)
        tg = Telegram()
        with mock.patch('urllib.request.urlopen', tg):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', state, '--dry-run')
        self.assertEqual(rc, 0)
        self.assertEqual(tg.sent, [])
        self.assertEqual(raw(state), before)
        self.assertIn('---- message ----', out)           # exact preview
        self.assertIn('7 change(s) found, 0 already sent, 7 to send.', out)

    def test_dry_run_reports_duplicate_suppression(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        keys = [e['key'] for e in ro_notify.diff(self.feed, self.changed())]
        state = self.write('state.json', {'sent': keys[:3]})
        with mock.patch('urllib.request.urlopen', Telegram()):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', state, '--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('3 already sent, 4 to send', out)
        self.assertEqual(out.count('  SKIP '), 3)

    def test_send_records_keys_and_rerun_is_silent(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        state = os.path.join(self.d, 'state.json')
        tg = Telegram()
        with mock.patch('urllib.request.urlopen', tg):
            self.assertEqual(self.run_main('--prev', prev, '--next', nxt, '--state', state)[0], 0)
            self.assertEqual(self.run_main('--prev', prev, '--next', nxt, '--state', state)[0], 0)
        self.assertEqual(len(tg.sent), 1)
        self.assertEqual(len(json.loads(raw(state))['sent']), 7)

    def test_telegram_error_fails_keeps_state_and_retry_sends(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        state = self.write('state.json', {'sent': []})
        before = raw(state)
        with mock.patch('urllib.request.urlopen', Telegram(fail_with=(400, 'Bad Request: chat not found'))):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', state)
        self.assertEqual(rc, 1)
        self.assertIn('chat not found', out)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(raw(state), before)
        tg = Telegram()
        with mock.patch('urllib.request.urlopen', tg):
            rc, _ = self.run_main('--prev', prev, '--next', nxt, '--state', state)
        self.assertEqual((rc, len(tg.sent)), (0, 1))

    def test_network_error_fails_without_leaking_token(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        state = os.path.join(self.d, 'state.json')
        def boom(req, timeout=None):
            raise urllib.error.URLError('connection refused to ' + req.full_url)
        with mock.patch('urllib.request.urlopen', boom):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', state)
        self.assertEqual(rc, 1)
        self.assertNotIn(TOKEN, out)
        self.assertFalse(os.path.exists(state))

    def test_missing_credentials_fail_and_keep_state(self):
        prev, nxt = self.write('prev.json', self.feed), self.write('next.json', self.changed())
        state = os.path.join(self.d, 'state.json')
        with mock.patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '', 'TELEGRAM_CHAT_ID': ''}):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', state)
        self.assertEqual(rc, 1)
        self.assertIn('TELEGRAM_BOT_TOKEN', out)
        self.assertFalse(os.path.exists(state))

    def test_missing_credentials_warn_even_when_nothing_pending(self):
        prev = nxt = self.write('feed.json', self.feed)
        with mock.patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': ''}):
            rc, out = self.run_main('--prev', prev, '--next', nxt, '--state', os.path.join(self.d, 's.json'))
        self.assertEqual(rc, 0)
        self.assertIn('::warning::Not set for this workflow: TELEGRAM_BOT_TOKEN', out)

    def test_no_baseline_sends_nothing(self):
        tg = Telegram()
        with mock.patch('urllib.request.urlopen', tg):
            rc, out = self.run_main('--prev', os.path.join(self.d, 'missing.json'), '--next', FEED, '--state', os.path.join(self.d, 's.json'))
        self.assertEqual((rc, tg.sent), (0, []))
        self.assertIn('No baseline', out)

    def test_connectivity_test_uses_real_feed(self):
        tg = Telegram()
        with mock.patch('urllib.request.urlopen', tg):
            rc, _ = self.run_main('--next', FEED, '--test')
        self.assertEqual(rc, 0)
        self.assertIn('close ' + self.feed['asof'], tg.sent[0]['text'])
        self.assertIn(f"{len(self.feed['signals'])} tín hiệu", tg.sent[0]['text'])


class TestButton(Base):
    def body_for(self, chat):
        tg = Telegram()
        with mock.patch.dict(os.environ, {'TELEGRAM_CHAT_ID': chat}), mock.patch('urllib.request.urlopen', tg), \
                contextlib.redirect_stdout(io.StringIO()):
            ro_notify.send('x', os.environ['MINIAPP_URL'])
        return tg.sent[0]['reply_markup']['inline_keyboard'][0][0]

    def test_private_chat_gets_in_telegram_web_app_button(self):
        b = self.body_for('1211140281')
        self.assertEqual(b, {'text': 'Robinhood Radar', 'web_app': {'url': 'https://baoquoc2203.github.io/HeatmapFramework/miniapp/'}})

    def test_group_gets_plain_link(self):
        b = self.body_for('-1001234567890')
        self.assertEqual(b, {'text': 'Robinhood Radar', 'url': 'https://baoquoc2203.github.io/HeatmapFramework/miniapp/'})


if __name__ == '__main__':
    unittest.main()
