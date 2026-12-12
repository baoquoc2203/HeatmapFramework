"""Radar database against a real Postgres: migrations, roles, RLS, load, events, export, rollback.

Skipped unless both are available:
  * psycopg 3 (pip install "psycopg[binary]==3.2.13")
  * RADAR_TEST_ADMIN_URL: a superuser connection to a THROWAWAY server, e.g. postgresql://postgres@127.0.0.1:54329/postgres
    (never a Supabase project: the test creates and drops its own database and roles there).
"""
import json
import os
import sys
import unittest
import uuid
from urllib.parse import urlsplit, urlunsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import db_feed as F  # noqa: E402

ADMIN = os.environ.get('RADAR_TEST_ADMIN_URL', '').strip()
try:
    import psycopg
except ImportError:
    psycopg = None

MIGRATIONS = sorted(os.path.join(ROOT, 'supabase', 'migrations', x) for x in os.listdir(os.path.join(ROOT, 'supabase', 'migrations')))
ROLLBACKS = [os.path.join(ROOT, 'supabase', 'rollback', os.path.basename(m)[:-4] + '.down.sql') for m in reversed(MIGRATIONS)]


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def with_db(url, db, user=None):
    u = urlsplit(url)
    netloc = u.netloc if user is None else user + '@' + u.netloc.split('@')[-1]
    return urlunsplit((u.scheme, netloc, '/' + db, u.query, u.fragment))


def next_day(feed, days=1):
    from datetime import date, timedelta
    d = date.fromisoformat(feed['asof_iso']) + timedelta(days=days)
    feed['asof_iso'] = d.isoformat()
    feed['asof'] = d.strftime('%d/%m/%Y')
    return feed


@unittest.skipUnless(ADMIN and psycopg, 'set RADAR_TEST_ADMIN_URL (throwaway server) and install psycopg to run')
class RadarDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = 'radar_test_' + uuid.uuid4().hex[:8]
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(f'create database {cls.db}')
        cls.admin = psycopg.connect(with_db(ADMIN, cls.db), autocommit=True)
        # Supabase's browser roles, so the migrations' revokes run as they would there
        cls.admin.execute("do $$ begin create role anon nologin; exception when duplicate_object then null; end $$;"
                          "do $$ begin create role authenticated nologin; exception when duplicate_object then null; end $$;")
        for m in MIGRATIONS:
            cls.admin.execute(read(m))
        cls.admin.execute('alter role radar_ingest login')
        os.environ['RADAR_DB_URL'] = with_db(ADMIN, cls.db, 'radar_ingest')
        import radar_db
        cls.R = radar_db
        cls.conn = radar_db.connect()
        with open(os.path.join(ROOT, 'data.json'), 'rb') as f:
            cls.raw = f.read()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.admin.close()
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(f'drop database if exists {cls.db} with (force)')
            for r in ('radar_ingest', 'radar_reader'):  # kept if another database on this server still uses them
                c.execute(f"do $$ begin if exists (select 1 from pg_roles where rolname = '{r}') then "
                          f"execute 'drop role {r}'; end if; exception when dependent_objects_still_exist then null; end $$;")

    def q(self, sql, *a):
        return self.admin.execute(sql, a).fetchall()

    def test_1_load_export_duplicate(self):
        s = self.R.load_feed(self.conn, self.raw, dict(job='feed_load'))
        self.assertEqual(s['status'], 'loaded')
        self.assertEqual(self.R.export_bytes(self.conn, s['snapshot_id']), self.raw)
        again = self.R.load_feed(self.conn, self.raw, dict(job='feed_load'))
        self.assertEqual(again['status'], 'duplicate')
        self.assertEqual(self.q('select count(*) from signals.signal_snapshots')[0][0], 1)
        self.assertEqual(self.q("select count(*) from ops.dq_checks where status = 'fail'")[0][0], 0)

    def test_2_same_close_is_a_revision(self):
        feed = F.loads(self.raw)
        feed['lead'] = feed['lead'] + ' '
        s = self.R.load_feed(self.conn, F.dumps(feed).encode(), dict(job='feed_load'))
        self.assertEqual((s['status'], s['revision']), ('loaded', 2))
        self.assertEqual(self.q('select count(*) from signals.signal_snapshots_current')[0][0], 1)

    def test_3_events_use_ro_notify_keys(self):
        import ro_notify
        prev = F.loads(self.R.export_bytes(self.conn, self.R.find_snapshot(self.conn)))
        feed = next_day(F.loads(self.raw))
        sig = feed['signals'][0]
        sig['action'], sig['action_label'] = 'tp', feed['labels']['actions']['tp']
        if sig['action'] == prev['signals'][0]['action']:
            sig['action'], sig['action_label'] = 'add', feed['labels']['actions']['add']
        raw = F.dumps(feed).encode()
        want = sorted(e['key'] for e in ro_notify.diff(prev, feed))
        s = self.R.load_feed(self.conn, raw, dict(job='feed_load'))
        self.assertEqual(s['status'], 'loaded')
        got = sorted(r[0] for r in self.q('select event_key from signals.signal_events where asof_day = %s', feed['asof_iso']))
        self.assertTrue(want)
        self.assertEqual(got, want)
        self.assertEqual(self.R.export_bytes(self.conn, self.R.find_snapshot(self.conn)), raw)

    def test_4_failed_load_is_recorded_and_rolled_back(self):
        before = self.q('select count(*) from signals.signal_snapshots')[0][0]
        older = next_day(F.loads(self.raw), -5)
        with self.assertRaises(self.R.LoadFailed):
            self.R.load_feed(self.conn, F.dumps(older).encode(), dict(job='feed_load'))
        self.assertEqual(self.q('select count(*) from signals.signal_snapshots')[0][0], before)
        run = self.q("select status, error from ops.ingest_runs order by ingest_run_id desc limit 1")[0]
        self.assertEqual(run[0], 'failed')
        self.assertIn('asof_not_backwards', run[1])
        self.assertTrue(self.q("select 1 from ops.dq_checks where status = 'fail' and check_name = 'asof_not_backwards'"))

    def test_5_dry_run_writes_nothing(self):
        runs = self.q('select count(*) from ops.ingest_runs')[0][0]
        s = self.R.load_feed(self.conn, F.dumps(next_day(F.loads(self.raw), 3)).encode(), dict(job='feed_load'), dry_run=True)
        self.assertTrue(s['status'].startswith('dry-run'))
        self.assertEqual(self.q('select count(*) from ops.ingest_runs')[0][0], runs)

    def test_6_roles(self):
        bad = [('delete from signals.signal_states', 'radar_ingest'), ('update signals.signal_states set price = 1', 'radar_ingest'),
               ('truncate signals.scan_notes', 'radar_ingest'), ('create table core.x (i int)', 'radar_ingest'),
               ('select 1 from signals.signal_states limit 1', 'anon'), ('select 1 from api.snapshots limit 1', 'anon'),
               ('select 1 from signals.signal_states limit 1', 'radar_reader'), ('select 1 from ops.api_quota', 'radar_reader')]
        for sql, role in bad:
            with self.subTest(role=role, sql=sql):
                with self.admin.transaction():
                    self.admin.execute(f'set local role {role}')
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        with self.admin.transaction():
                            self.admin.execute(sql)
        with self.admin.transaction():
            self.admin.execute('set local role radar_reader')
            self.assertGreater(self.admin.execute('select count(*) from api.signal_history').fetchone()[0], 0)
            got = [self.admin.execute("select ops.take_quota('t', 2, 60)").fetchone()[0] for _ in range(3)]
        self.assertEqual(got, [True, True, False])

    def test_7_rollback_scripts_remove_everything(self):
        db2 = self.db + '_rb'
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(f'create database {db2}')
        try:
            with psycopg.connect(with_db(ADMIN, db2), autocommit=True) as c:
                for m in MIGRATIONS:
                    c.execute(read(m))
                # roles are cluster-wide and still used by the main test database, so drop only this db's objects
                for d in ROLLBACKS:
                    sql = read(d)
                    if '20261213000300' in d:
                        sql = sql.split('do $$\ndeclare r text;')[0]
                    c.execute(sql)
                left = c.execute("select count(*) from pg_namespace where nspname in ('ops','core','analytics','signals','api')").fetchone()[0]
                self.assertEqual(left, 0)
        finally:
            with psycopg.connect(ADMIN, autocommit=True) as c:
                c.execute(f'drop database if exists {db2} with (force)')


if __name__ == '__main__':
    unittest.main()
