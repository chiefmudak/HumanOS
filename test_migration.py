"""Verify the deployed 4.2 schema, transaction rollback and restart."""

import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test import Client, PASSWORD, PG_TEST_URL, local_server, test_store
from loyalty import password_hash, timestamp
from storage import Store, ensure_identity_codes, table_columns


# Matches the deployed DDL at 56cb88d, including the active-visit index.
LEGACY = (
    "CREATE TABLE sessions(s TEXT PRIMARY KEY,role TEXT,guest INTEGER,demo INTEGER,referral INTEGER DEFAULT 200,regular INTEGER DEFAULT 150,threshold INTEGER DEFAULT 3)",
    "CREATE TABLE guests(s TEXT,id INTEGER,name TEXT,ref INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE visits(s TEXT,id TEXT,guest INTEGER,start INTEGER,finish INTEGER,PRIMARY KEY(s,id))",
    "CREATE UNIQUE INDEX active ON visits(s,guest) WHERE finish IS NULL",
    "CREATE TABLE ledger(s TEXT,id TEXT,guest INTEGER,amount INTEGER,reason TEXT,event TEXT,at INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE accounts(s TEXT,guest INTEGER,login TEXT,hash TEXT,consent INTEGER,rules INTEGER,version TEXT,PRIMARY KEY(s,login))",
    "CREATE TABLE payments(s TEXT,id TEXT,guest INTEGER,price INTEGER,service TEXT,status TEXT,PRIMARY KEY(s,id))",
    "CREATE TABLE reviews(s TEXT,guest INTEGER,body TEXT,PRIMARY KEY(s,guest))",
    "CREATE TABLE auth_tokens(token TEXT PRIMARY KEY,workspace TEXT,role TEXT,guest INTEGER,expires INTEGER)",
    "CREATE TABLE operators(login TEXT PRIMARY KEY,hash TEXT,role TEXT)",
    "CREATE TABLE notices(s TEXT,id TEXT,body TEXT,at INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE referral_codes(s TEXT,guest INTEGER,code TEXT UNIQUE,PRIMARY KEY(s,guest))",
    "CREATE TABLE referral_settings(s TEXT PRIMARY KEY,welcome INTEGER NOT NULL)",
)

LEGACY_COLUMNS = {
    'sessions': 's,role,guest,demo,referral,regular,threshold',
    'guests': 's,id,name,ref',
    'visits': 's,id,guest,start,finish',
    'ledger': 's,id,guest,amount,reason,event,at',
    'accounts': 's,guest,login,hash,consent,rules,version',
    'payments': 's,id,guest,price,service,status',
    'reviews': 's,guest,body',
    'auth_tokens': 'token,workspace,role,guest,expires',
    'operators': 'login,hash,role',
    'notices': 's,id,body,at',
    'referral_codes': 's,guest,code',
    'referral_settings': 's,welcome',
}


def snapshot(c):
    return {table: [dict(row) for row in c.execute(f'SELECT {cols} FROM {table} ORDER BY {cols}')]
            for table, cols in LEGACY_COLUMNS.items()}


def install_legacy(c, token):
    for query in LEGACY:
        c.execute(query)
    c.execute("INSERT INTO sessions VALUES('club','admin',0,0,240,160,4),('demo-prev','guest',1,1,200,150,3)")
    c.execute("""INSERT INTO guests VALUES
        ('club',1,'Гость 4.2',NULL),('club',2,'Друг 4.2',1),('demo-prev',1,'Отдельное демо',NULL)
    """)
    c.execute("""INSERT INTO visits VALUES
        ('club','visit-a',1,1700000000,1700032400),('club','active-visit',2,1700032400,NULL),
        ('club','legacy-unlinked',99,1700000000,1700000100)
    """)
    c.execute("""INSERT INTO ledger VALUES
        ('club','review:1',1,100,'Отзыв','review:1',1700000000),
        ('club','pay:old-paid',1,-25,'Консольная зона','old-paid',1700000300)
    """)
    c.execute("INSERT INTO reviews VALUES('club',1,'Вымышленный отзыв'),('club',2,'Другой отзыв')")
    c.execute("INSERT INTO accounts VALUES('club',1,'demo-гость 4.2',?,1700000000,1700000000,'demo-1')",
              (password_hash(PASSWORD),))
    for role in ('admin', 'staff'):
        c.execute('INSERT INTO operators VALUES(?,?,?)', (role, password_hash(PASSWORD), role))
    c.execute("INSERT INTO auth_tokens VALUES(?,'club','admin',0,?)", (token, timestamp() + 600))
    c.execute("INSERT INTO notices VALUES('club','announcement','Объявление 4.2',1700000000)")
    c.execute("INSERT INTO referral_codes VALUES('club',1,'ABCDEF')")
    c.execute("INSERT INTO referral_settings VALUES('club',120)")
    c.execute("""INSERT INTO payments VALUES
        ('club','old-pay',1,200,'Консольная зона','pending'),('club','old-paid',1,25,'Консольная зона','paid')
    """)


class MigrationTests(unittest.TestCase):
    def assert_upgrade(self, postgres=None):
        with test_store(postgres) as store:
            token = secrets.token_urlsafe(32)
            with store.transaction(write=True) as c:
                install_legacy(c, token)
                before = snapshot(c)

            def interrupt(c, workspace, guest):
                ensure_identity_codes(c, workspace, guest)
                raise RuntimeError('interrupted backfill')

            with patch('storage.ensure_identity_codes', side_effect=interrupt):
                with self.assertRaisesRegex(RuntimeError, 'interrupted backfill'):
                    store.migrate()
            with store.transaction() as c:
                self.assertEqual(snapshot(c), before)
                self.assertFalse(table_columns(c, 'app_meta'))
                self.assertFalse(table_columns(c, 'member_cards'))
                self.assertNotIn('terms', table_columns(c, 'accounts'))

            with ThreadPoolExecutor(max_workers=2) as pool:
                upgrades = [pool.submit(store.migrate) for _ in range(2)]
                for upgrade in upgrades:
                    upgrade.result(timeout=20)

            with store.transaction() as c:
                after = snapshot(c)
                migrated_codes = after.pop('referral_codes')
                old_codes = before.pop('referral_codes')
                self.assertEqual(after, before)
                self.assertTrue(all(row in migrated_codes for row in old_codes))
                self.assertEqual(len({row['code'] for row in migrated_codes}), 3)
                self.assertEqual(c.execute('SELECT COUNT(*) AS n FROM member_cards').fetchone()['n'], 3)
                statuses = {row['guest']: row['status'] for row in c.execute("SELECT guest,status FROM reviews WHERE s='club'")}
                self.assertEqual(statuses, {1: 'approved', 2: 'pending'})

            initial = None
            login = {'login': 'demo-Гость 4.2', 'password': PASSWORD}
            for run in range(2):
                with local_server(store) as server:
                    self.assertEqual(Client(server, f'{server.cookie}={token}').post('state')[0], 401)
                    self.assertEqual(Client(server).post('login', {'login': 'staff', 'password': PASSWORD})[1]['session']['role'], 'staff')
                    status, state = Client(server).post('login', login)
                    self.assertEqual(status, 200, state)
                    self.assertEqual(state['member']['code'], 'ABCDEF')
                    self.assertEqual(state['reviews'][0]['status'], 'approved')
                    self.assertEqual({row['id']: row['status'] for row in state['payments']},
                                     {'old-pay': 'pending', 'old-paid': 'paid'})
                    self.assertEqual(state['guests'][0]['balance'], 75)
                    self.assertEqual(state['guests'][0]['seconds'], 32400)
                    self.assertEqual(state['invitations'][0]['name'], 'Друг 4.2')
                    self.assertEqual(state['session']['rules']['welcome'], 120)
                    if run:
                        self.assertEqual(state['member'], initial)
                    initial = state['member']

            with self.assertRaises(Exception) as rejected, store.transaction(write=True) as c:
                c.execute("INSERT INTO visits VALUES('club','unlinked',99,1700000000,NULL)")
            self.assertIn('foreign key' if postgres else 'related record', str(rejected.exception).lower())

    def test_sqlite_legacy_and_restart(self):
        self.assert_upgrade()

    @unittest.skipUnless(PG_TEST_URL, 'Set HUMANOS_TEST_DATABASE_URL for a disposable PostgreSQL instance.')
    def test_postgres_legacy_and_restart(self):
        self.assert_upgrade(PG_TEST_URL)

    def test_render_requires_postgres(self):
        with patch.dict('os.environ', {'RENDER': 'true', 'DATABASE_URL': ''}):
            with self.assertRaises(RuntimeError):
                Store.from_env()
