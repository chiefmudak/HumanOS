"""Defensive HTTP regression checks using disposable fixtures."""

import unittest
from concurrent.futures import ThreadPoolExecutor

from test import Client, PASSWORD, PG_TEST_URL, local_server, test_store, unique


class SecurityChecks:
    postgres = None

    def setUp(self):
        self.store = self.enterContext(test_store(self.postgres))
        self.server = self.enterContext(local_server(self.store))

    def client(self, role=None):
        client = Client(self.server)
        if role:
            self.assertEqual(client.post('login', {'login': role, 'password': PASSWORD})[0], 200)
        return client

    def registration(self):
        return {'login': 'demo-test-' + unique(), 'password': PASSWORD, 'name': 'Синтетический посетитель',
                'consent': True, 'terms': True, 'rules': True}

    def member(self):
        client = self.client()
        status, state = client.post('register', self.registration())
        self.assertEqual(status, 200)
        return client, state

    def snapshot(self):
        with self.store.transaction() as conn:
            return [
                sorted(repr(dict(row)) for row in conn.execute(query))
                for query in (
                    'SELECT * FROM accounts', 'SELECT * FROM guests', 'SELECT * FROM visits',
                    'SELECT * FROM ledger', 'SELECT * FROM payments', 'SELECT * FROM payment_details',
                    'SELECT * FROM reviews', 'SELECT * FROM operators', 'SELECT * FROM admin_audit',
                )
            ]

    def test_role_boundaries_and_record_ownership(self):
        guest, state = self.member()
        other, other_state = self.member()
        own = state['session']['guest']
        foreign = other_state['session']['guest']
        staff = self.client('staff')
        self.assertEqual(staff.post('start', {'guest': foreign})[0], 200)
        before = self.snapshot()
        for action in ('adjust', 'rules', 'staff-create', 'staff-status', 'member-status',
                       'review-decision', 'notice', 'notice-archive'):
            self.assertEqual(self.client().post(action)[0], 401)
            self.assertEqual(guest.post(action)[0], 403)
            self.assertEqual(staff.post(action)[0], 403)
        self.assertEqual(guest.post('start', {'guest': foreign})[0], 403)
        self.assertEqual(other.post('scan', {'card': state['member']['card']})[0], 403)
        status, result = guest.post('state', {'guest': foreign})
        self.assertEqual(status, 200)
        self.assertEqual([row['id'] for row in result['guests']], [own])
        self.assertEqual(result['visits'], [])
        self.assertNotIn('audit', result)
        self.assertEqual(self.snapshot(), before)

    def test_registration_rejects_server_owned_fields(self):
        client = self.client()
        before = self.snapshot()
        for field in ('role', 'balance', 'status', 'workspace_id'):
            self.assertEqual(client.post('register', {**self.registration(), field: 'test'})[0], 400)
        self.assertEqual(self.snapshot(), before)

    def test_payment_contract_and_staff_confirmation(self):
        guest, state = self.member()
        staff = self.client('staff')
        admin = self.client('admin')
        own = state['session']['guest']
        self.assertEqual(admin.post('adjust', {'guest': own, 'amount': 100, 'reason': 'Тест',
                                               'key': unique()})[0], 200)
        key = unique()
        payload = {'key': key, 'service': 'console'}
        before = self.snapshot()
        for amount in (-1, 0, 0.5, True, 10**20):
            self.assertEqual(guest.post('request', {**payload, 'amount': amount})[0], 400)
        self.assertEqual(guest.post('request', {**payload, 'amount': 101})[0], 409)
        for field in ('price', 'guest', 'status'):
            self.assertEqual(guest.post('request', {**payload, field: 1})[0], 400)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(guest.post('request', {**payload, 'amount': 100})[0], 200)
        pending = self.snapshot()
        self.assertEqual(guest.post('pay', {'key': key})[0], 403)
        self.assertEqual(self.snapshot(), pending)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: Client(self.server, staff.cookie).post('pay', {'key': key})[0],
                                     range(2)))
        self.assertEqual(outcomes, [200, 200])
        with self.store.transaction() as conn:
            rows = list(conn.execute('SELECT amount FROM ledger WHERE s=? AND event=?', ('club', key)))
            self.assertEqual([row['amount'] for row in rows], [-100])

    def test_login_limit_normalization_and_persistence(self):
        data = self.registration()
        self.assertEqual(self.client().post('register', data)[0], 200)
        before = self.snapshot()
        with ThreadPoolExecutor(max_workers=6) as pool:
            def attempt(index):
                login = data['login'].upper() if index % 2 else data['login']
                return self.client().post('login', {'login': ' ' + login + ' ', 'password': 'synthetic-invalid'})[0]

            results = list(pool.map(attempt, range(6)))
        self.assertCountEqual(results, [401] * 5 + [429])
        with local_server(self.store) as second:
            status, headers, _ = Client(second).send('POST', '/api/login',
                                                     {'login': data['login'], 'password': PASSWORD})
            self.assertEqual(status, 429)
            self.assertIn(int(headers['Retry-After']), range(1, 901))
        self.assertEqual(self.snapshot(), before)

    def test_socket_address_limits_untrusted_proxy_metadata(self):
        before = self.snapshot()
        for attempt in range(31):
            payload = {'login': 'demo-unknown-' + unique(), 'password': PASSWORD}
            status, headers, _ = self.client().send(
                'POST', '/api/login', payload, headers={'X-Forwarded-For': f'192.0.2.{attempt + 1}'}
            )
            self.assertEqual(status, 401 if attempt < 30 else 429)
        self.assertIn(int(headers['Retry-After']), range(1, 901))
        self.assertEqual(self.snapshot(), before)

    def test_registration_preserves_apostrophe_in_data(self):
        data = {**self.registration(), 'name': "Тест О'Коннор"}
        client = self.client()
        status, state = client.post('register', data)
        self.assertEqual(status, 200)
        self.assertEqual(state['guests'][0]['name'], data['name'])
        self.assertEqual(state['session']['role'], 'guest')

    def test_public_responses_and_request_origin(self):
        before = self.snapshot()
        for path in ('/.env', '/.git/config', '/app.py', '/render.yaml', '/humanos.db', '/backup.zip'):
            self.assertEqual(self.client().send('GET', path)[0], 404)
        for path in ('/', '/client.js', '/admin.js', '/health'):
            status, headers, _ = self.client().send('GET', path)
            self.assertEqual(status, 200)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
            self.assertNotIn('Access-Control-Allow-Origin', headers)
        status, _, _ = self.client().send('POST', '/api/register', self.registration(),
                                         headers={'Origin': 'http://example.invalid'})
        self.assertEqual(status, 403)
        self.assertEqual(self.snapshot(), before)


class SQLiteSecurityTests(SecurityChecks, unittest.TestCase):
    pass


@unittest.skipUnless(PG_TEST_URL, 'Set HUMANOS_TEST_DATABASE_URL for a disposable PostgreSQL instance.')
class PostgreSQLSecurityTests(SecurityChecks, unittest.TestCase):
    postgres = PG_TEST_URL
