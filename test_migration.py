"""Verify an upgrade from the deployed 4.2 table layout and a restart."""

import unittest
from unittest.mock import patch

from test import Client, PASSWORD, PG_TEST_URL, local_server, test_store
from loyalty import password_hash
from storage import Store


LEGACY = (
    "CREATE TABLE sessions(s TEXT PRIMARY KEY,role TEXT,guest INTEGER,demo INTEGER,referral INTEGER DEFAULT 200,regular INTEGER DEFAULT 150,threshold INTEGER DEFAULT 3)",
    "CREATE TABLE guests(s TEXT,id INTEGER,name TEXT,ref INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE visits(s TEXT,id TEXT,guest INTEGER,start INTEGER,finish INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE ledger(s TEXT,id TEXT,guest INTEGER,amount INTEGER,reason TEXT,event TEXT,at INTEGER,PRIMARY KEY(s,id))",
    "CREATE TABLE accounts(s TEXT,guest INTEGER,login TEXT,hash TEXT,consent INTEGER,rules INTEGER,version TEXT,PRIMARY KEY(s,login))",
    "CREATE TABLE payments(s TEXT,id TEXT,guest INTEGER,price INTEGER,service TEXT,status TEXT,PRIMARY KEY(s,id))",
    "CREATE TABLE reviews(s TEXT,guest INTEGER,body TEXT,PRIMARY KEY(s,guest))",
    "CREATE TABLE referral_codes(s TEXT,guest INTEGER,code TEXT UNIQUE,PRIMARY KEY(s,guest))",
    "CREATE TABLE referral_settings(s TEXT PRIMARY KEY,welcome INTEGER NOT NULL)",
)


class MigrationTests(unittest.TestCase):
    def assert_upgrade(self, postgres=None):
        with test_store(postgres) as store:
            with store.transaction(write=True) as c:
                for query in LEGACY:
                    c.execute(query)
                c.execute("INSERT INTO sessions VALUES('club','admin',0,0,240,160,4)")
                c.execute("INSERT INTO guests VALUES('club',1,'Гость 4.2',NULL),('club',2,'Друг 4.2',1)")
                c.execute("INSERT INTO visits VALUES('club','visit-a',1,1700000000,1700032400)")
                c.execute("INSERT INTO ledger VALUES('club','review:1',1,100,'Отзыв','review:1',1700000000)")
                c.execute("INSERT INTO reviews VALUES('club',1,'Вымышленный отзыв')")
                c.execute("INSERT INTO accounts VALUES('club',1,'demo-гость 4.2',?,1700000000,1700000000,'demo-1')",
                          (password_hash(PASSWORD),))
                c.execute("INSERT INTO referral_codes VALUES('club',1,'ABCDEF')")
                c.execute("INSERT INTO referral_settings VALUES('club',120)")
                c.execute("INSERT INTO payments VALUES('club','old-pay',1,200,'Консольная зона','pending')")
            initial = None
            login = {'login': 'demo-Гость 4.2', 'password': PASSWORD}
            for run in range(2):
                with local_server(store) as server:
                    client = Client(server)
                    status, state = client.post('login', login)
                    self.assertEqual(status, 200, state)
                    self.assertEqual(state['member']['code'], 'ABCDEF')
                    self.assertEqual(state['reviews'][0]['status'], 'approved')
                    self.assertEqual(state['payments'][0]['price'], 200)
                    self.assertEqual(state['guests'][0]['balance'], 100)
                    self.assertEqual(state['guests'][0]['seconds'], 32400)
                    self.assertEqual(state['invitations'][0]['name'], 'Друг 4.2')
                    self.assertEqual(state['session']['rules']['welcome'], 120)
                    if run:
                        self.assertEqual(state['member'], initial)
                    initial = state['member']
            with store.transaction() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM member_cards WHERE s='club'").fetchone()['n'], 2)
                self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM referral_codes WHERE s='club'").fetchone()['n'], 2)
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
