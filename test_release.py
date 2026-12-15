"""Release rehearsal. PostgreSQL tests create and remove only named loopback fixtures."""

import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from app import Application
from demo_cleanup import retire_demos
from storage import Store
from test import Client, PASSWORD, PG_TEST_URL, ROOT, local_server, test_store, unique
from test_migration import install_legacy, snapshot


PG_BIN = os.getenv('HUMANOS_TEST_PG_BIN')


class ReleaseTests(unittest.TestCase):
    def test_local_moderate_parallel_requests(self):
        with test_store() as store, local_server(store) as server:
            visitors = [Client(server) for _ in range(12)]
            for visitor in visitors:
                self.assertEqual(visitor.post('demo')[0], 200)

            def requests(visitor):
                results = []
                for action in ('health', 'state') * 5:
                    start = perf_counter()
                    status = (visitor.send('GET', '/health')[0] if action == 'health'
                              else visitor.post('state')[0])
                    results.append((status, perf_counter() - start))
                return results

            with ThreadPoolExecutor(max_workers=12) as pool:
                results = [result for batch in pool.map(requests, visitors) for result in batch]
            self.assertEqual([status for status, _ in results], [200] * 120)
            timings = sorted(elapsed for _, elapsed in results)
            print(f'\nlocal load: 120 responses, peak clients 12, p95 {timings[113]:.3f}s, '
                  f'max {timings[-1]:.3f}s', flush=True)

    def test_shared_login_limit_and_window_recovery(self):
        with test_store() as store, local_server(store) as server:
            visitor = Client(server)
            with patch('app.timestamp', return_value=1801):
                for _ in range(30):
                    self.assertEqual(visitor.post('login', {
                        'login': 'demo-unknown-' + unique(), 'password': PASSWORD,
                    })[0], 401)
                status, headers, _ = visitor.send('POST', '/api/login', {
                    'login': 'staff', 'password': PASSWORD,
                })
                self.assertEqual(status, 429)
                self.assertEqual(headers['Retry-After'], '899')
            with patch('app.timestamp', return_value=2700):
                self.assertEqual(visitor.post('login', {'login': 'staff', 'password': PASSWORD})[0], 200)

    @unittest.skipUnless(PG_TEST_URL and PG_BIN, 'Set loopback PostgreSQL and HUMANOS_TEST_PG_BIN.')
    def test_postgres_backup_restore_tls_and_restricted_runtime(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict, make_conninfo

        context = conninfo_to_dict(PG_TEST_URL)
        local_hosts = {'localhost', '127.0.0.1', '::1'}
        if (context.get('host') not in local_hosts or context.get('hostaddr', '127.0.0.1') not in local_hosts
                or context.get('sslmode') != 'verify-full' or context.get('service')):
            self.fail('Use the disposable local PostgreSQL endpoint with verify-full.')
        with self.assertRaisesRegex(psycopg.OperationalError, 'does not match'):
            psycopg.connect(PG_TEST_URL, host='wrong-name.example', hostaddr='127.0.0.1')
        name = 'hos_rc_' + unique()
        migrator, runtime, restored = name + '_m', name + '_r', name + '_backup'
        qa = ROOT / '.qa'
        qa.mkdir(exist_ok=True)
        with psycopg.connect(PG_TEST_URL, autocommit=True) as setup, ExitStack() as cleanup:
            with setup.cursor() as c:
                c.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()')
                self.assertEqual(c.fetchone(), (True,))

            def create(create_statement, drop_statement, identifier, *args):
                setup.execute(sql.SQL(create_statement).format(*map(sql.Identifier, (identifier, *args))))
                cleanup.callback(setup.execute, sql.SQL(drop_statement).format(sql.Identifier(identifier)))

            for role in (migrator, runtime):
                create('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION',
                       'DROP ROLE {}', role)
            for db in (name, restored):
                create('CREATE DATABASE {} OWNER {}', 'DROP DATABASE {} WITH (FORCE)', db, migrator)
                setup.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(sql.Identifier(db)))
                setup.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(
                    sql.Identifier(db), sql.Identifier(runtime)))

            def dsn(database, user):
                return make_conninfo(PG_TEST_URL, dbname=database, user=user)

            def pg(program, database, user, *args):
                executable = Path(PG_BIN) / (program + ('.exe' if os.name == 'nt' else ''))
                pg_env = {key: value for key, value in os.environ.items() if not key.startswith('PG')}
                params = conninfo_to_dict(dsn(database, user))
                for key in ('host', 'hostaddr', 'port', 'dbname', 'user', 'sslmode', 'sslrootcert', 'password'):
                    if key in params:
                        pg_env['PGDATABASE' if key == 'dbname' else 'PG' + key.upper()] = params[key]
                return subprocess.run((str(executable), '--no-password', *args), cwd=ROOT, env=pg_env,
                                      capture_output=True, check=True, timeout=30)

            owner = Store(dsn(name, migrator))
            with owner.transaction(write=True) as c:
                install_legacy(c, secrets.token_urlsafe(32))
                before = snapshot(c)
            with tempfile.TemporaryDirectory(dir=qa) as path:
                archive = str(Path(path) / 'legacy.dump')
                pg('pg_dump', name, migrator, '--format=custom', '--file', archive)
                pg('pg_restore', restored, migrator, '--exit-on-error', '--single-transaction',
                   '--no-owner', '--no-privileges', '--dbname', restored, archive)

            restored_store = Store(dsn(restored, migrator))
            with restored_store.transaction() as c:
                self.assertEqual(snapshot(c), before)
            migrator_env = {**os.environ, 'DATABASE_URL': dsn(restored, migrator)}
            migration = subprocess.run((sys.executable, '-B', '-m', 'storage'), cwd=ROOT, env=migrator_env,
                                       capture_output=True, timeout=30)
            self.assertEqual(migration.returncode, 0, migration.stderr.decode('utf-8', errors='replace'))
            with restored_store.transaction() as c:
                after = snapshot(c)
                for table in set(before) - {'referral_codes'}:
                    self.assertEqual(before[table], after[table], table)
                self.assertEqual(sum(row['amount'] for row in after['ledger'] if row['guest'] == 1), 75)
            self.assertTrue(restored_store.schema_ready())

            denied = Store(dsn(restored, runtime), cloud=True)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                Application(('127.0.0.1', 0), denied)
            pg('psql', restored, migrator, '-X', '-v', 'schema=public', '-v', f'runtime_role={runtime}',
               '-f', 'postgres-runtime-grants.sql')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege), denied.transaction(write=True) as c:
                c.execute('CREATE TABLE release_permissions_probe(id INTEGER)')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege), denied.transaction(write=True) as c:
                c.execute('UPDATE ledger SET amount=0 WHERE FALSE')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege), denied.transaction(write=True) as c:
                c.execute('DELETE FROM operators WHERE FALSE')

            with local_server(denied) as server:
                client = Client(server)
                status, state = client.post('login', {'login': 'demo-Гость 4.2', 'password': PASSWORD})
                self.assertEqual(status, 200)
                self.assertEqual(state['guests'][0]['balance'], 75)
                self.assertEqual(len(state['visits']), 1)
                self.assertEqual(client.post('demo')[0], 200)
                for step in range(10):
                    status, payload = client.post('demo-next', {'step': step})
                    self.assertEqual(status, 200, (step, payload))
                self.assertEqual(payload['demo']['step'], 10)
                self.assertEqual(client.send('GET', '/health')[0], 200)

            with restored_store.transaction(write=True) as c:
                c.execute('UPDATE auth_tokens SET expires=0')
                c.execute('UPDATE demo_activity SET seen=0')
            retire_demos(denied)
            with restored_store.transaction() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) AS n FROM sessions WHERE demo=1').fetchone()['n'], 0)
                self.assertTrue(c.execute("SELECT 1 FROM sessions WHERE s='club'").fetchone())
