"""HTTP and migration tests. Only isolated databases are used."""

import http.client
import json
import os
import secrets
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch

from app import Application
from loyalty import DEFAULT_RULES, Actor, finish_visit
from storage import Store


ROOT = Path(__file__).resolve().parent
PASSWORD = secrets.token_urlsafe(24)
PG_TEST_URL = os.getenv('HUMANOS_TEST_DATABASE_URL')


def unique():
    return uuid.uuid4().hex[:16]


@contextmanager
def test_store(postgres=None):
    if postgres:
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict

        connection = conninfo_to_dict(postgres)
        production = conninfo_to_dict(os.environ['DATABASE_URL']) if os.getenv('DATABASE_URL') else {}
        identity = ('host', 'hostaddr', 'port', 'dbname')
        if all(connection.get(key) == production.get(key) for key in identity):
            raise RuntimeError('Select an isolated PostgreSQL instance for tests.')
        schema = 'humanos_qa_' + unique()
        with psycopg.connect(postgres, autocommit=True) as pg:
            pg.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        try:
            yield Store(postgres, schema=schema)
        finally:
            with psycopg.connect(postgres, autocommit=True) as pg:
                pg.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
    else:
        qa = ROOT / '.qa'
        qa.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=qa) as temp:
            yield Store(path=Path(temp) / 'test.db')


@contextmanager
def local_server(store):
    server = Application(('127.0.0.1', 0), store, passwords={'admin': PASSWORD, 'staff': PASSWORD})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Client:
    def __init__(self, server, token=''):
        self.server = server
        self.cookie = token

    def send(self, method, path, payload=None, headers=None, raw=None):
        host, port = self.server.server_address
        connection = http.client.HTTPConnection(host, port, timeout=14)
        request_headers = {'X-HumanOS-Request': '1'}
        if self.cookie:
            request_headers['Cookie'] = self.cookie
        if payload is not None or raw is not None:
            request_headers['Content-Type'] = 'application/json'
        if headers:
            request_headers.update(headers)
        try:
            connection.request(method, path, raw if raw is not None else (json.dumps(payload) if payload is not None else None),
                               request_headers)
            response = connection.getresponse()
            body = response.read()
            cookie = response.getheader('Set-Cookie')
            if cookie:
                parsed = SimpleCookie(cookie)[self.server.cookie]
                self.cookie = f'{self.server.cookie}={parsed.value}' if parsed.value else ''
            return response.status, dict(response.getheaders()), body
        finally:
            connection.close()

    def post(self, action, payload=None):
        status, _, body = self.send('POST', '/api/' + action, payload or {})
        return status, json.loads(body)


class Flows:
    postgres = None

    @classmethod
    def setUpClass(cls):
        cls.store = cls.enterClassContext(test_store(cls.postgres))
        cls.server = cls.enterClassContext(local_server(cls.store))
        cls.staff = Client(cls.server)
        cls.admin = Client(cls.server)
        for client, login in ((cls.staff, 'staff'), (cls.admin, 'admin')):
            status, state = client.post('login', {'login': login, 'password': PASSWORD})
            if status != 200:
                raise RuntimeError(state)

    def accept(self, client, action, payload=None):
        status, body = client.post(action, payload)
        self.assertEqual(status, 200, (action, body))
        return body

    def register(self, *, code='', name='Тест', login=None):
        guest = Client(self.server)
        payload = {'name': name, 'login': login or 'demo-' + unique(), 'password': PASSWORD, 'ref': code,
                   'terms': True, 'consent': True, 'rules': True}
        state = self.accept(guest, 'register', payload)
        return guest, state, payload

    def start_visit(self, guest):
        state = self.accept(self.staff, 'start', {'guest': guest})
        return next(v['id'] for v in state['visits'] if v['guest'] == guest and v['finish'] is None)

    def set_visit_duration(self, visit, seconds, now):
        with self.store.transaction(write=True) as c:
            c.execute("UPDATE visits SET start=? WHERE s='club' AND id=?", (now - seconds, visit))

    def test_auth_assignment_and_referral_validation(self):
        client, state, payload = self.register()
        self.assertRegex(state['member']['code'], r'^[A-Z0-9]{6}$')
        self.assertEqual(state['session']['role'], 'guest')
        token = client.cookie
        self.assertEqual(client.post('role', {'role': 'admin'})[0], 403)
        self.assertEqual(client.post('adjust', {'guest': state['session']['guest'], 'amount': 100})[0], 403)
        self.assertEqual(client.post('start', {'guest': state['session']['guest']})[0], 403)
        anon = Client(self.server)
        self.assertEqual(anon.post('rules')[0], 401)
        self.assertEqual(anon.post('login', {'login': payload['login'], 'password': 'wrong'})[0], 401)
        self.assertEqual(anon.post('register', {**payload, 'ref': state['member']['code']})[0], 409)
        self.assertEqual(client.post('register', {**payload, 'login': 'demo-' + unique(),
                                                 'ref': state['member']['code']})[0], 400)
        self.assertEqual(anon.post('register', {**payload, 'login': 'demo-' + unique(), 'terms': False})[0], 400)
        self.assertEqual(anon.post('register', {**payload, 'login': 'demo-' + unique(), 'ref': '???ABC'})[0], 400)
        self.assertEqual(anon.post('register', {**payload, 'login': 'demo-' + unique(), 'ref': '000000'})[0], 400)
        self.accept(client, 'logout')
        self.assertEqual(Client(self.server, token).post('state')[0], 401)
        again = self.accept(client, 'login', payload)
        self.assertEqual(again['member'], state['member'])
        self.assertNotEqual(token, client.cookie)

    def test_referral_generator_retries_database_collision(self):
        _, old_state, _ = self.register()
        code = old_state['member']['code']
        next_code = 'AAAAA2' if code != 'AAAAA2' else 'AAAAA3'
        with patch('storage.secrets.choice', side_effect=list(code + next_code)):
            _, new_state, _ = self.register()
        self.assertEqual(new_state['member']['code'], next_code)

    def test_referrals_atomic_parallel_first_finish(self):
        inviter, state, _ = self.register(name='Пригласивший')
        friend, friend_state, _ = self.register(code=state['member']['code'], name='Приглашённый')
        self.assertNotEqual(state['member']['code'], friend_state['member']['code'])
        self.assertEqual(friend_state['guests'][0]['balance'], 0)
        self.assertEqual(self.accept(inviter, 'state')['invitations'][0]['visited'], 0)
        gid = friend_state['session']['guest']
        visit = self.start_visit(gid)
        self.assertEqual(self.start_visit(gid), visit)
        actor = Actor('club', 'staff', login='staff')
        # Force the second reward to fail. The visit and first reward must roll back together.
        from loyalty import award

        def fail_on_second(c, workspace, guest, key, amount, reason, event):
            if key.startswith('welcome:'):
                raise RuntimeError('simulated credit failure')
            return award(c, workspace, guest, key, amount, reason, event)

        with self.assertRaises(RuntimeError), patch('loyalty.award', fail_on_second):
            with self.store.transaction(write=True) as c:
                c.lock('humanos:club')
                finish_visit(c, actor, visit)
        self.assertEqual(self.accept(inviter, 'state')['guests'][0]['balance'], 0)
        self.assertIsNone(self.accept(friend, 'state')['visits'][0]['finish'])

        calls = [Client(self.server, self.staff.cookie) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(lambda employee: employee.post('finish', {'visit': visit})[0], calls))
        self.assertEqual(result, [200, 200])
        invited = self.accept(friend, 'state')
        source = self.accept(inviter, 'state')
        self.assertEqual(invited['guests'][0]['balance'], 100)
        self.assertEqual(source['guests'][0]['balance'], 200)
        self.assertEqual(source['invitations'][0]['rewarded'], 1)
        self.assertEqual([row['event'] for row in invited['ledger']], [visit])
        self.assertEqual([row['event'] for row in source['ledger']], [visit])
        next_visit = self.start_visit(gid)
        self.accept(self.staff, 'finish', {'visit': next_visit})
        self.assertEqual(self.accept(friend, 'state')['guests'][0]['balance'], 100)

    def test_hours_regular_reviews_and_payments(self):
        client, state, _ = self.register()
        gid = state['session']['guest']
        for seconds in (32400, 3600, 60):
            visit = self.start_visit(gid)
            now = 1760000000
            self.set_visit_duration(visit, seconds, now)
            with patch('loyalty.timestamp', return_value=now):
                self.accept(self.staff, 'finish', {'visit': visit})
        state = self.accept(client, 'state')
        self.assertEqual(state['guests'][0]['balance'], 650)
        self.assertEqual(state['guests'][0]['seconds'], 36060)
        self.assertEqual(state['guests'][0]['completed'], 3)
        review = {'body': 'Спасибо за хорошую организацию визита.'}
        pending = self.accept(client, 'review', review)
        self.assertEqual(pending['reviews'][0]['status'], 'pending')
        self.assertEqual(pending['guests'][0]['balance'], 650)
        self.accept(client, 'review', review)
        self.assertEqual(self.staff.post('review-decision', {'guest': gid, 'status': 'approved'})[0], 403)
        for _ in range(2):
            self.accept(self.admin, 'review-decision', {'guest': gid, 'status': 'approved'})
        self.assertEqual(self.accept(client, 'state')['guests'][0]['balance'], 750)
        self.assertEqual(client.post('request', {'service': 'game', 'key': unique(), 'amount': 751})[0], 409)
        keys = [unique(), unique()]
        for key in keys:
            self.accept(client, 'request', {'service': 'game', 'key': key, 'amount': 500})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda key: Client(self.server, self.staff.cookie).post('pay', {'key': key})[0], keys))
        self.assertEqual(sorted(results), [200, 409])
        self.accept(self.staff, 'pay', {'key': keys[results.index(200)]})
        self.assertEqual(client.post('request', {'service': 'game', 'key': unique(), 'amount': 251})[0], 409)
        state = self.accept(client, 'state')
        self.assertEqual(state['guests'][0]['balance'], 250)
        self.assertEqual(sum(item['amount'] < 0 for item in state['ledger']), 1)
        self.assertEqual(sum(item['reason'] == 'Отзыв' for item in state['ledger']), 1)

    def test_admin_rules_audit_announcements_and_staff(self):
        _, auth, _ = self.register()
        gid = auth['session']['guest']
        state = self.accept(self.admin, 'state')
        defaults = {'referral': 200, 'welcome': 100, 'regular': 150, 'threshold': 3, **DEFAULT_RULES}
        self.assertEqual(state['session']['rules'], defaults)
        new_rules = {**defaults, 'referral': 230, 'welcome': 110, 'hours': 12, 'max_percent': 50, 'bonus_rate': 2}
        try:
            self.accept(self.admin, 'rules', new_rules)
            client, state, _ = self.register(code=auth['member']['code'])
            visitor = state['session']['guest']
            self.accept(self.staff, 'finish', {'visit': self.start_visit(visitor)})
            self.assertEqual(self.accept(client, 'state')['guests'][0]['balance'], 110)
            adjustment = {'guest': gid, 'amount': 100, 'reason': 'Тест основания', 'key': unique()}
            self.accept(self.admin, 'adjust', adjustment)
            admin = self.accept(self.admin, 'adjust', adjustment)
            self.assertEqual(next(row['balance'] for row in admin['guests'] if row['id'] == gid), 330)
            self.assertEqual(self.admin.post('adjust', {**adjustment, 'amount': 101})[0], 409)
            self.assertEqual(self.admin.post('adjust', {**adjustment, 'key': unique(), 'amount': -331})[0], 409)
            self.assertTrue(any(event['detail'] == '+100 Б · Тест основания' for event in admin['audit']))
            self.assertEqual(client.post('request', {'service': 'console', 'key': unique(), 'amount': 51})[0], 409)
            paydata = self.accept(client, 'request', {'service': 'console', 'key': unique(), 'amount': 50})['payments'][0]
            self.assertEqual((paydata['price'], paydata['rubles'], paydata['rate']), (50, 200, 2))
            notice = {'key': unique(), 'body': '<b>Вымышленное объявление</b>'}
            self.accept(self.admin, 'notice', notice)
            self.assertTrue(any(item['body'] == notice['body'] for item in self.accept(client, 'state')['notices']))
            self.accept(self.admin, 'notice-archive', notice)
            self.assertFalse(any(item['body'] == notice['body'] for item in self.accept(client, 'state')['notices']))
            login = 'employee-' + unique()
            staff_actor = Client(self.server)
            self.accept(self.admin, 'staff-create', {'login': login, 'name': 'Тестовый сотрудник', 'password': PASSWORD})
            self.accept(staff_actor, 'login', {'login': login, 'password': PASSWORD})
            self.assertEqual(staff_actor.post('staff-status', {'login': 'staff', 'enabled': 0})[0], 403)
            self.accept(self.admin, 'staff-status', {'login': login, 'enabled': 0})
            self.assertEqual(staff_actor.post('state')[0], 401)
            self.accept(self.admin, 'member-status', {'guest': visitor, 'enabled': 0})
            self.assertEqual(client.post('state')[0], 401)
        finally:
            self.accept(self.admin, 'rules', defaults)

    def test_admin_resets_visitor_password_and_revokes_sessions(self):
        visitor, initial, registration = self.register()
        guest = initial['session']['guest']
        self.accept(self.staff, 'finish', {'visit': self.start_visit(guest)})
        self.accept(self.admin, 'adjust', {'guest': guest, 'amount': 50, 'reason': 'Тест сброса', 'key': unique()})
        before = self.accept(visitor, 'state')
        replacement = secrets.token_urlsafe(24)
        request = {'guest': guest}
        self.assertEqual(self.staff.post('member-reset-password', request)[0], 403)
        self.assertEqual(visitor.post('member-reset-password', request)[0], 403)
        demo = Client(self.server)
        self.accept(demo, 'demo')
        self.accept(demo, 'role', {'role': 'admin'})
        self.assertEqual(demo.post('member-reset-password', request)[0], 403)
        admin = self.accept(self.admin, 'member-reset-password', request)
        self.assertTrue(any(event['action'] == 'Сброс пароля посетителя' for event in admin['audit']))
        code = admin['recovery_code']
        self.assertNotIn(code, json.dumps(admin['audit']))
        self.assertNotIn('recovery_code', self.accept(self.admin, 'state'))
        self.assertEqual(visitor.post('state')[0], 401)
        self.assertEqual(visitor.post('login', {'login': registration['login'], 'password': PASSWORD})[0], 401)
        recovery = {'login': registration['login'], 'password': code}
        from loyalty import timestamp
        expires = timestamp() + 1801
        with patch('loyalty.timestamp', return_value=expires):
            self.assertEqual(visitor.post('login', {**recovery, 'new_password': replacement})[0], 401)
        self.assertEqual(visitor.post('login', recovery)[0], 409)
        self.assertEqual(visitor.post('state')[0], 401)
        after = self.accept(visitor, 'login', {**recovery, 'new_password': replacement})
        self.assertEqual(Client(self.server).post('login', {**recovery, 'new_password': replacement})[0], 401)
        self.accept(Client(self.server), 'login', {'login': registration['login'], 'password': replacement})
        self.assertEqual(after['guests'], before['guests'])
        self.assertEqual(after['visits'], before['visits'])
        self.assertEqual(after['ledger'], before['ledger'])

    def test_head_health_origin_and_qr_permissions(self):
        client, data, _ = self.register()
        for path, code in (('/', 200), ('/health', 200), ('/staff-policy', 200), ('/admin.js', 200), ('/unknown', 404)):
            get_status, get_headers, body = client.send('GET', path)
            status, headers, head = client.send('HEAD', path)
            self.assertEqual((get_status, status, head), (code, code, b''))
            self.assertEqual(int(headers['Content-Length']), len(body))
            self.assertEqual(get_headers['Content-Type'], headers['Content-Type'])
        self.assertEqual(json.loads(client.send('GET', '/health')[2]), {'status': 'ok'})
        self.assertEqual(client.send('POST', '/api/state', {}, {'Origin': 'https://other.invalid'})[0], 403)
        self.assertEqual(client.send('POST', '/api/state', {}, {'X-HumanOS-Request': '0'})[0], 403)
        self.assertEqual(client.send('POST', '/api/state', raw='[]')[0], 400)
        self.assertEqual(Client(self.server).send('GET', '/api/card.svg')[0], 401)
        self.assertEqual(self.staff.send('GET', '/api/card.svg')[0], 403)
        status, headers, card = client.send('GET', '/api/card.svg')
        self.assertEqual(status, 200)
        self.assertIn('image/svg+xml', headers['Content-Type'])
        self.assertIn(b'<svg', card)
        self.assertNotIn(data['guests'][0]['name'].encode(), card)
        payload = {'card': 'HOS5:' + data['member']['card']}
        self.assertEqual(client.post('scan', payload)[0], 403)
        self.assertEqual(self.accept(self.staff, 'scan', payload), {'guest': data['session']['guest']})
        with patch.object(self.store, 'transaction', side_effect=RuntimeError('confidential dsn')):
            response = client.send('GET', '/health')
            self.assertEqual((response[0], json.loads(response[2])), (503, {'status': 'unavailable'}))

    def test_demo_journey_reset_and_account_isolation(self):
        ordinary, original, credentials = self.register()
        first = Client(self.server)
        second = Client(self.server)
        initial = self.accept(first, 'demo')
        other = self.accept(second, 'demo')
        self.assertNotEqual(initial['member']['code'], other['member']['code'])
        self.assertEqual(ordinary.post('demo-reset')[0], 403)
        self.assertEqual(ordinary.post('demo-next', {'step': 0})[0], 403)
        for index in range(10):
            data = self.accept(first, 'demo-next', {'step': index})
            self.assertEqual(data['demo']['step'], index + 1)
            repeated = self.accept(first, 'demo-next', {'step': index})
            self.assertEqual(repeated['demo']['step'], index + 1)
        self.assertEqual(data['session']['role'], 'admin')
        self.assertEqual({row['name']: row['balance'] for row in data['demo']['people']},
                         {'Анна': 0, 'Михаил': 200, 'Максим': 100})
        self.assertEqual(sorted(x['amount'] for x in data['ledger']), [-500, 100, 200, 500])
        self.assertEqual(len([v for v in data['visits'] if v['finish'] is not None]), 3)
        token = first.cookie
        reset = self.accept(first, 'demo-reset')
        self.assertEqual(reset['demo']['step'], 0)
        self.assertEqual(Client(self.server, token).post('state')[0], 401)
        self.assertEqual(self.accept(second, 'state')['member']['code'], other['member']['code'])
        self.assertEqual(self.accept(second, 'state')['demo']['step'], 0)
        self.accept(second, 'role', {'role': 'staff'})
        self.assertEqual(second.post('scan', {'card': original['member']['card']})[0], 404)
        self.accept(ordinary, 'logout')
        self.assertEqual(self.accept(ordinary, 'login', credentials)['member']['code'], original['member']['code'])

    def test_demo_cleanup(self):
        from demo_cleanup import retire_demos
        from management import create_demo
        from loyalty import timestamp
        now = timestamp()
        with self.store.transaction(write=True) as c:
            old, active, fresh = [create_demo(c).workspace for _ in range(3)]
            c.execute('UPDATE demo_activity SET seen=? WHERE s IN (?,?)', (now-86401, old, active))
            c.execute("INSERT INTO auth_tokens(token,workspace,role,guest,expires) VALUES (?,?,'guest',2,?)",
                      (unique(), active, now+60))
            c.execute("INSERT INTO guests(s,id,name,ref) VALUES (?,3,'Синтетический друг',2)", (old,))
        retire_demos(self.store, now)
        with self.store.transaction() as c:
            self.assertFalse(c.execute('SELECT 1 FROM sessions WHERE s=?', (old,)).fetchone())
            for key in ('club', active, fresh):
                self.assertTrue(c.execute('SELECT 1 FROM sessions WHERE s=?', (key,)).fetchone())

    def test_rate_limit(self):
        client = Client(self.server)
        payload = {'login': 'demo-unknown-' + unique(), 'password': 'incorrect'}
        for _ in range(5):
            self.assertEqual(client.post('login', payload)[0], 401)
        self.assertEqual(client.post('login', payload)[0], 429)


class SQLiteTests(Flows, unittest.TestCase):
    pass


@unittest.skipUnless(PG_TEST_URL, 'Set HUMANOS_TEST_DATABASE_URL for a disposable PostgreSQL instance.')
class PostgreSQLTests(Flows, unittest.TestCase):
    postgres = PG_TEST_URL


if __name__ == '__main__':
    unittest.main()
