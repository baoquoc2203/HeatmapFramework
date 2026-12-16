"""Security tests: public-feed allowlist, credential isolation, workflow hardening, frontend integrity.
Standard library only.

    python3 -m unittest discover -s tests -v

Synthetic secrets are generated at run time; no real or realistic credential is written in this file.
"""
import hashlib, json, os, random, re, shutil, string, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import feed_schema  # noqa: E402
import radar_db  # noqa: E402


def read(p):
    with open(os.path.join(ROOT, p), encoding='utf-8') as f:
        return f.read()


def rnd(n, alphabet=string.ascii_letters + string.digits):
    return ''.join(random.choice(alphabet) for _ in range(n))


def fake_bot_token():
    return '%d:AA%s' % (random.randint(10 ** 8, 10 ** 9 - 1), rnd(33))


def fake_db_url():
    return 'postgresql://radar_ingest:%s@db.example.invalid:5432/postgres' % rnd(20)


class TestPublicFeedAllowlist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.feed = json.loads(read('data.json'))

    def mutated(self, fn):
        d = json.loads(json.dumps(self.feed))
        fn(d)
        return feed_schema.problems(d)

    def assertRejected(self, fn, path_part, why_part, secret=None):
        errs = self.mutated(fn)
        self.assertTrue(any(path_part in p and why_part in w for p, w in errs),
                        'not rejected: %s / %s -> %s' % (path_part, why_part, errs[:5]))
        if secret:   # the report names the place and the category, never the value
            self.assertNotIn(secret, json.dumps(errs))

    def test_committed_feed_is_publishable(self):
        self.assertEqual(feed_schema.check_file(os.path.join(ROOT, 'data.json')), [])
        self.assertEqual(self.feed['schema'], feed_schema.SCHEMA_VERSION)

    # default-deny: unknown fields fail wherever they appear, whatever their name
    def test_unknown_top_level_field(self):
        self.assertRejected(lambda d: d.update(portfolio={'value_usd': 12345.67}), '$.portfolio', 'allowlist')

    def test_unknown_signal_field(self):
        self.assertRejected(lambda d: d['signals'][0].update(position_usd=250.0), 'position_usd', 'allowlist')

    def test_unknown_field_with_harmless_name(self):
        self.assertRejected(lambda d: d['signals'][0].update(extra=1), '.extra', 'allowlist')

    def test_unknown_level_key(self):
        self.assertRejected(lambda d: d['signals'][0].update(levels={'cost': 1.0, 'kill': 0.5, 'tp': 2.0, 'size_usd': 75}),
                            'size_usd', 'allowlist')

    def test_unknown_basket_field(self):
        self.assertRejected(lambda d: d['flow']['basket'][0].update(model_weights=[0.4, 0.6]), 'model_weights', 'allowlist')

    def test_cost_basis_note_field(self):
        self.assertRejected(lambda d: d['signals'][1].update(private_note='trade journal'), 'private_note', 'allowlist')

    def test_portfolio_beta_must_stay_null(self):
        self.assertRejected(lambda d: d['btc'].update(beta=1.37), '$.btc.beta', 'null')

    def test_wallet_row_with_extra_column(self):
        def f(d):
            b = next(x for x in d['flow']['basket'] if x['whales_top'])
            b['whales_top'][0] = b['whales_top'][0] + ['owner label: my main wallet']
        self.assertRejected(f, 'whales_top[0]', 'row of 7')

    # content scan on free text
    def test_bot_token_in_text(self):
        t = fake_bot_token()
        self.assertRejected(lambda d: d.update(lead='x ' + t), '$.lead', 'telegram bot token', secret=t)

    def test_database_url_in_details(self):
        u = fake_db_url()
        self.assertRejected(lambda d: d['signals'][0]['details'].append(['Ghi chú', u]), 'details', 'database url', secret=u)

    def test_github_token_in_label(self):
        t = 'ghp_' + rnd(36)
        self.assertRejected(lambda d: d['labels']['actions'].update(BUY=t), 'labels.actions', 'github token', secret=t)

    def test_real_order_text(self):
        self.assertRejected(lambda d: d['signals'][0].update(status_text='Lệnh thật: mua T2 $25 ở close'),
                            'status_text', 'personal-book')

    def test_portfolio_move_text(self):
        self.assertRejected(lambda d: d.update(lead='Basket ổn; danh mục −3.2% hôm nay'), '$.lead', 'personal-book')

    def test_cash_share_text(self):
        self.assertRejected(lambda d: d['btc']['why'].append('Giữ nguyên vì 40% là tiền mặt'), 'btc.why', 'personal-book')

    # shapes that would turn data into markup or links
    def test_logo_must_be_https_on_allowed_host(self):
        self.assertRejected(lambda d: d['signals'][0].update(logo='javascript:alert(1)'), '.logo', 'allowed form')
        self.assertRejected(lambda d: d['signals'][0].update(logo='https://evil.example/x.png'), '.logo', 'allowed form')

    def test_contract_must_be_an_address(self):
        self.assertRejected(lambda d: d['signals'][0].update(contract='<img src=x onerror=alert(1)>'), '.contract', 'allowed form')

    def test_schema_version_is_pinned(self):
        self.assertRejected(lambda d: d.update(schema='ro-signal-feed/2'), '$.schema', 'schema')

    def test_oversized_string(self):
        self.assertRejected(lambda d: d.update(disclaimer='x' * (feed_schema.MAX_STR + 1)), '$.disclaimer', 'longer')

    def test_cli_fails_closed_and_prints_no_values(self):
        t = fake_bot_token()
        d = json.loads(json.dumps(self.feed))
        d['lead'] = t
        d['portfolio'] = {'nav': 1}
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, 'feed.json')
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(d, f, ensure_ascii=False)
            r = subprocess.run([sys.executable, '-I', os.path.join(ROOT, 'tools/feed_schema.py'), p],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('not publishable', r.stdout)
        self.assertNotIn(t, r.stdout + r.stderr)

    def test_broken_json_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, 'feed.json')
            with open(p, 'w') as f:
                f.write('{"schema": ')
            self.assertTrue(feed_schema.check_file(p))


class TestCredentialIsolation(unittest.TestCase):
    def test_page_scripts_get_a_scrubbed_environment(self):
        os.environ['RADAR_DB_URL'] = fake_db_url()
        os.environ['TELEGRAM_BOT_TOKEN'] = fake_bot_token()
        try:
            env = radar_db.child_env()
        finally:
            del os.environ['RADAR_DB_URL'], os.environ['TELEGRAM_BOT_TOKEN']
        self.assertNotIn('RADAR_DB_URL', env)
        self.assertNotIn('TELEGRAM_BOT_TOKEN', env)
        self.assertTrue(set(env) <= set(radar_db.CHILD_ENV_KEYS))

    def test_run_ro_data_child_cannot_read_the_db_url(self):
        """End to end: a stand-in ro_data.js dumps the environment it sees."""
        node, osa = shutil.which('node'), shutil.which('osascript')
        if not (node or osa):
            self.skipTest('neither node nor osascript available')
        dump = ("const IS_NODE = typeof require === 'function';\n"
                "let env, out;\n"
                "if (IS_NODE) { env = Object.keys(process.env); out = process.argv[process.argv.indexOf('--out') + 1];"
                " require('fs').writeFileSync(out, JSON.stringify(env)); }\n"
                "else { ObjC.import('Foundation'); const a = $.NSProcessInfo.processInfo.arguments.js.map(x => x.js);"
                " out = a[a.indexOf('--out') + 1]; env = Object.keys(ObjC.deepUnwrap($.NSProcessInfo.processInfo.environment));"
                " $(JSON.stringify(env)).writeToFileAtomicallyEncodingError(out, true, $.NSUTF8StringEncoding, null); }\n")
        secret = fake_db_url()
        with tempfile.TemporaryDirectory() as repo:
            os.makedirs(os.path.join(repo, 'tools'))
            with open(os.path.join(repo, 'tools', 'ro_data.js'), 'w') as f:
                f.write(dump)
            out = os.path.join(repo, 'env.json')
            os.environ['RADAR_DB_URL'] = secret
            try:
                ok, _ = radar_db.run_ro_data(repo, os.path.join(repo, 'page.html'), out)
            finally:
                del os.environ['RADAR_DB_URL']
            self.assertTrue(ok)
            with open(out) as f:
                seen = json.load(f)
        self.assertNotIn('RADAR_DB_URL', seen)


def jobs(yml):
    """{job name: job text} for a workflow file (two-space-indented job keys under `jobs:`)."""
    body = yml.split('\njobs:\n', 1)[1]
    parts = re.split(r'(?m)^  ([A-Za-z0-9_-]+):\s*$', body)
    return dict(zip(parts[1::2], parts[2::2]))


def steps(job):
    return re.split(r'(?m)^      - ', job)[1:]


class TestWorkflows(unittest.TestCase):
    DIR = os.path.join(ROOT, '.github', 'workflows')

    @classmethod
    def setUpClass(cls):
        cls.wf = {f: read(os.path.join('.github', 'workflows', f)) for f in sorted(os.listdir(cls.DIR)) if f.endswith('.yml')}

    def test_every_action_is_pinned_to_a_commit(self):
        for f, s in self.wf.items():
            for m in re.finditer(r'(?m)^\s*-?\s*uses:\s*(\S+)', s):
                ref = m.group(1)
                if ref.startswith('./'):
                    continue
                self.assertRegex(ref, r'@[0-9a-f]{40}$', '%s: %s is not pinned to a full commit SHA' % (f, ref))

    def test_no_untrusted_triggers(self):
        for f, s in self.wf.items():
            self.assertNotRegex(s, r'(?m)^\s*(pull_request_target|pull_request|issue_comment|fork)\s*:', f)

    def test_no_write_permission_at_workflow_level(self):
        for f, s in self.wf.items():
            top = s.split('\njobs:\n', 1)[0]
            m = re.search(r'(?m)^permissions:(.*(?:\n  .*)*)', top)
            self.assertIsNotNone(m, f + ' must declare top-level permissions')
            self.assertNotIn('write', m.group(1), f + ': write permissions belong on the job that needs them')

    def test_every_workflow_has_concurrency(self):
        for f, s in self.wf.items():
            self.assertRegex(s, r'(?m)^concurrency:', f)

    def test_page_code_runs_only_without_credentials(self):
        """tools/ro_data.js evaluates the page's scripts: only in a job with no secrets, no write token and
        no persisted git credentials."""
        for f, s in self.wf.items():
            for name, job in jobs(s).items():
                if 'tools/ro_data.js' not in job:
                    continue
                self.assertNotIn('secrets.', job, '%s/%s runs page code and sees a secret' % (f, name))
                self.assertIn('persist-credentials: false', job, '%s/%s keeps git credentials on disk' % (f, name))
                perms = re.search(r'(?m)^    permissions:(.*(?:\n      .*)*)', job)
                self.assertIsNotNone(perms, '%s/%s needs explicit permissions' % (f, name))
                self.assertNotIn('write', perms.group(1), '%s/%s has a write token' % (f, name))
                for st in steps(job):
                    if 'ro_data.js' in st:
                        self.assertNotIn('TOKEN', st.split('run:', 1)[0], '%s/%s: token in a page-code step' % (f, name))

    def test_telegram_token_only_in_the_send_step(self):
        s = self.wf['telegram-notify.yml']
        j = jobs(s)
        self.assertEqual(set(j), {'build', 'notify'})
        holders = [(n, st.splitlines()[0]) for n, job in j.items() for st in steps(job) if 'secrets.TELEGRAM_BOT_TOKEN' in st]
        self.assertEqual(holders, [('notify', 'name: Compare and send')])
        self.assertIn('needs: build', j['notify'])
        self.assertIn('tools/feed_schema.py', j['build'])
        self.assertIn('tools/feed_schema.py', j['notify'])

    def test_db_secret_only_in_the_shadow_run_step(self):
        s = self.wf['db-shadow.yml']
        holders = [st.splitlines()[0] for job in jobs(s).values() for st in steps(job) if 'secrets.' in st]
        self.assertEqual(holders, ['name: Run'])
        self.assertIn('persist-credentials: false', s)
        self.assertIn('contents: read', s)


class TestRepositoryHasNoCredentials(unittest.TestCase):
    PLACEHOLDER = re.compile(r'REPLACE_ME|PROJECT_REF|PASSWORD|\[YOUR|<[A-Z_-]+>|\$\{?[A-Z_]+')

    def scan(self, name, text, hits):
        for rx, what in feed_schema.SECRETS:
            if what == 'wallet secret wording':
                continue
            for m in rx.finditer(text):
                if not self.PLACEHOLDER.search(m.group(0)):
                    hits.append((name, what))

    def test_tracked_files(self):
        files = subprocess.run(['git', '-C', ROOT, 'ls-files', '-z'], capture_output=True).stdout.decode().split('\0')
        hits = []
        for p in filter(None, files):
            if p == 'tests/test_security.py':
                continue
            try:
                with open(os.path.join(ROOT, p), encoding='utf-8', errors='replace') as f:
                    self.scan(p, f.read(), hits)
            except (IsADirectoryError, FileNotFoundError):
                pass
        self.assertEqual(hits, [])

    def test_full_history(self):
        git = lambda *a, **k: subprocess.run(['git', '-C', ROOT, *a], capture_output=True, **k).stdout
        objs = git('rev-list', '--all', '--objects').decode().splitlines()
        if not objs:
            self.skipTest('not a git checkout')
        names = {}
        for line in objs:
            sha, _, path = line.partition(' ')
            if path:
                names.setdefault(sha, path)
        batch = git('cat-file', '--batch', input='\n'.join(names).encode())
        hits, i = [], 0
        while i < len(batch):
            nl = batch.index(b'\n', i)
            sha, typ, size = batch[i:nl].decode().split()
            body = batch[nl + 1: nl + 1 + int(size)]
            i = nl + 1 + int(size) + 1
            if typ == 'blob' and names.get(sha) != 'tests/test_security.py':
                self.scan(names.get(sha, sha), body.decode('utf-8', 'replace'), hits)
        self.assertEqual(hits, [])

    def test_env_files_are_ignored(self):
        for p in ('.env', '.env.local', 'secrets/x', 'k.pem', 'service-account-x.json'):
            r = subprocess.run(['git', '-C', ROOT, 'check-ignore', '-q', p])
            self.assertEqual(r.returncode, 0, p + ' must be ignored')
        r = subprocess.run(['git', '-C', ROOT, 'check-ignore', '-q', '.env.example'])
        self.assertEqual(r.returncode, 1, '.env.example must stay tracked')


class TestFrontend(unittest.TestCase):
    PAGES = ('index.html', 'ro-signals.html', 'miniapp/index.html', 'btc-dashboard.html', 'ada-dashboard.html')
    # Telegram serves telegram-web-app.js under a moving version; pinning its hash would break the Mini App
    NO_SRI_OK = ('https://telegram.org/js/telegram-web-app.js',)

    def test_no_dynamic_code_execution_in_public_pages(self):
        for p in self.PAGES:
            s = read(p)
            self.assertNotRegex(s, r'\beval\s*\(', p)
            self.assertNotRegex(s, r'new\s+Function\s*\(', p)
            self.assertNotRegex(s, r'setTimeout\s*\(\s*["\']', p)

    def test_external_scripts_carry_integrity(self):
        for p in self.PAGES:
            for m in re.finditer(r'<script\b[^>]*\bsrc="(https?://[^"]+)"[^>]*>', read(p)):
                if m.group(1).startswith(self.NO_SRI_OK):
                    continue
                self.assertRegex(m.group(0), r'integrity="sha(?:256|384|512)-[A-Za-z0-9+/=]+"', '%s: %s' % (p, m.group(1)))
                self.assertIn('crossorigin="anonymous"', m.group(0), p)

    def test_chart_library_loader_pins_integrity(self):
        s = read('ro-signals.html')
        self.assertRegex(s, r'sha384-[A-Za-z0-9+/=]{64}')
        self.assertIn('s.integrity=', s.replace(' ', ''))

    def test_no_credentials_in_pages(self):
        hits = []
        for p in self.PAGES + ('data.json',):
            TestRepositoryHasNoCredentials.scan(TestRepositoryHasNoCredentials(), p, read(p), hits)
        self.assertEqual(hits, [])


class TestExtractorGolden(unittest.TestCase):
    """Security changes must not move CRE outputs: the extractor's output for a frozen page version is pinned."""
    COMMIT = 'e68ceeb'

    def test_frozen_page_gives_the_pinned_feed(self):
        r = ['node'] if shutil.which('node') else ['osascript', '-l', 'JavaScript'] if shutil.which('osascript') else None
        if not r:
            self.skipTest('neither node nor osascript available')
        page = subprocess.run(['git', '-C', ROOT, 'show', self.COMMIT + ':ro-signals.html'], capture_output=True)
        if page.returncode:
            self.skipTest('frozen commit not in this clone')
        with open(os.path.join(ROOT, 'tests', 'golden', 'feed_%s.sha256' % self.COMMIT)) as f:
            want = f.read().split()[0]
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, 'page.html'), os.path.join(d, 'feed.json')
            with open(src, 'wb') as f:
                f.write(page.stdout)
            subprocess.run(r + [os.path.join(ROOT, 'tools/ro_data.js'), '--in', src, '--out', out], check=True, capture_output=True)
            with open(out, 'rb') as f:
                got = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(got, want)
            self.assertEqual(feed_schema.check_file(out), [])


if __name__ == '__main__':
    unittest.main()
