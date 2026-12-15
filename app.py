"""HumanOS HTTP server. Run with python app.py."""

import hashlib
import time

from demo_cleanup import retire_demos
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dashboard import dashboard
from loyalty import (
    Actor, Problem, authenticate, bootstrap_operators, card_guest, finish_visit, login_name,
    pay, register, request_payment, start_visit, submit_review, timestamp,
)
from management import ADMIN_ACTIONS, create_demo, demo_role, guided_step
from storage import Store


ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('humanos')
ASSETS = {
    '/theme.js': ('theme.js', 'application/javascript'),
    '/brand.css': ('brand.css', 'text/css'),
    '/assets/brand.png': ('assets/brand.png', 'image/png'),
    '/assets/hero.webp': ('assets/hero.webp', 'image/webp'),
    '/': ('index.html', 'text/html'),
    '/styles.css': ('styles.css', 'text/css'),
    '/client.js': ('client.js', 'application/javascript'),
    '/admin.js': ('admin.js', 'application/javascript'),
    '/vendor/jsQR.js': ('vendor/jsQR.js', 'application/javascript'),
    '/vendor/jsQR-LICENSE.txt': ('vendor/jsQR-LICENSE.txt', 'text/plain'),
}
for name in ('consent', 'rules', 'privacy', 'terms', 'marketing', 'cookies', 'staff-policy', 'staff'):
    ASSETS[f'/{name}'] = (f'legal/{name}.html', 'text/html')

ACTIONS = {
    'start': lambda c, actor, p: start_visit(c, actor, p.get('guest')),
    'finish': lambda c, actor, p: finish_visit(c, actor, p.get('visit'), demo_hour=p.get('hour') is True),
    'request': request_payment,
    'pay': lambda c, actor, p: pay(c, actor, p.get('key')),
    'review': lambda c, actor, p: submit_review(c, actor, p.get('body')),
    'role': demo_role,
    'demo-next': guided_step,
}
ROUTES = {*ACTIONS, *ADMIN_ACTIONS, 'state', 'login', 'register', 'logout', 'demo', 'demo-reset', 'scan'}
TOKEN_FORMAT = re.compile(r'[A-Za-z0-9_-]{43}')


def token_digest(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


def new_session(c, actor):
    token = secrets.token_urlsafe(32)
    c.execute("""
        INSERT INTO auth_tokens(token,workspace,role,guest,expires,actor) VALUES (?,?,?,?,?,?)
    """, (token_digest(token), actor.workspace, actor.role, actor.guest,
          timestamp() + (7200 if actor.demo else 43200), actor.login))
    return token


def revoke(c, digest):
    if digest:
        c.execute('UPDATE auth_tokens SET expires=0 WHERE token=?', (digest,))


def load_actor(c, digest, *, lock=True):
    if not digest:
        return None
    now = timestamp()
    where = 'WHERE t.token=? AND t.expires>?'
    args = (digest, now)
    if lock:
        workspace = c.execute('SELECT t.workspace FROM auth_tokens t ' + where, args).fetchone()
        if not workspace:
            return None
        c.lock('humanos:' + workspace['workspace'])
    auth = c.execute("""
        SELECT t.workspace,t.role,t.guest,t.actor,s.demo FROM auth_tokens t
        JOIN sessions s ON s.s=t.workspace
    """ + where, args).fetchone()
    if not auth:
        return None
    actor = Actor(auth['workspace'], auth['role'], auth['guest'], bool(auth['demo']), auth['actor'] or '')
    if actor.demo:
        return actor
    if actor.role == 'guest':
        active = c.execute("""
            SELECT 1 FROM accounts WHERE s=? AND guest=? AND login=? AND enabled=1
        """, (actor.workspace, actor.guest, actor.login)).fetchone()
    else:
        active = c.execute('SELECT 1 FROM operators WHERE login=? AND role=? AND enabled=1',
                           (actor.login, actor.role)).fetchone()
    return actor if active else None


class Application(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store, *, external_url='', passwords=None):
        self.store = store
        self.external_url = external_url.rstrip('/')
        self.secure = store.cloud or self.external_url.startswith('https://')
        self.cookie = '__Host-humanos' if self.secure else 'humanos'
        self.store.migrate()
        if passwords:
            bootstrap_operators(store, passwords)
        with store.transaction(write=True) as c:
            c.execute("INSERT INTO app_meta VALUES('rate-secret',?) ON CONFLICT DO NOTHING", (secrets.token_hex(32),))
            self.rate_secret = bytes.fromhex(c.execute(
                "SELECT value FROM app_meta WHERE key='rate-secret'"
            ).fetchone()['value'])
        self.next_cleanup = time.monotonic() + 60
        super().__init__(address, Handler)

    def service_actions(self):
        if time.monotonic() < self.next_cleanup:
            return
        self.next_cleanup = time.monotonic() + 60
        try:
            retire_demos(self.store)
        except Exception as exc:
            LOG.error('Demo cleanup failed (%s)', type(exc).__name__)

    def limit(self, scopes):
        duration = 900
        bucket = timestamp() // duration
        allowed = True
        with self.store.transaction(write=True) as c:
            for scope, limit in sorted(scopes):
                key = hmac.new(self.rate_secret, scope.encode(), hashlib.sha256).hexdigest()
                row = c.execute("""
                    INSERT INTO rate_windows(scope,bucket,hits) VALUES (?,?,1)
                    ON CONFLICT (scope,bucket) DO UPDATE SET hits=rate_windows.hits+1
                    WHERE rate_windows.hits<=? RETURNING hits
                """, (key, bucket, limit)).fetchone()
                if not row or row['hits'] > limit:
                    allowed = False
            if secrets.randbelow(32) == 0:
                c.execute('DELETE FROM rate_windows WHERE bucket<?', (bucket - 8,))
        if not allowed:
            raise Problem('Слишком много попыток. Повторите через несколько минут.', 429)

    def run_action(self, action, payload, digest):
        with self.store.transaction(write=True) as c:
            token = None
            if action in ('login', 'register'):
                c.lock('humanos:club')
                if action == 'register':
                    previous = load_actor(c, digest, lock=False)
                    requester = previous.guest if previous and not previous.demo and previous.role == 'guest' else None
                    guest = register(c, 'club', payload, requester=requester)
                    actor = Actor('club', 'guest', guest, login=login_name(payload.get('login')))
                else:
                    actor = authenticate(c, login_name(payload.get('login'), strict=False), payload.get('password'))
                # Revoke the old session before issuing the new identity.
                revoke(c, digest)
                token = new_session(c, actor)
            elif action == 'logout':
                load_actor(c, digest)
                revoke(c, digest)
                return {'logout': True}, ''
            elif action in ('demo', 'demo-reset'):
                current = load_actor(c, digest)
                if action == 'demo-reset' and (not current or not current.demo):
                    raise Problem('Откройте демонстрацию перед сбросом.', 403)
                revoke(c, digest)
                actor = create_demo(c)
                token = new_session(c, actor)
            else:
                actor = load_actor(c, digest)
                if not actor:
                    raise Problem('Войдите в аккаунт.', 401)
                if actor.demo:
                    c.execute('UPDATE demo_activity SET seen=? WHERE s=?', (timestamp(), actor.workspace))
                if action in ADMIN_ACTIONS:
                    actor.require('admin')
                    ADMIN_ACTIONS[action](c, actor, payload)
                elif action in ACTIONS:
                    ACTIONS[action](c, actor, payload)
                    if actor.demo and action in ('role', 'demo-next'):
                        c.execute('UPDATE auth_tokens SET role=?,guest=? WHERE token=?',
                                  (actor.role, actor.guest, digest))
                elif action == 'scan':
                    return {'guest': card_guest(c, actor, payload.get('card'))}, None
            return dashboard(c, actor), token


class Handler(BaseHTTPRequestHandler):
    server_version = 'HumanOS'
    sys_version = ''
    timeout = 12

    def log_message(self, *_):
        # Paths, headers, database URLs and session identifiers are not logged.
        pass

    def reply(self, status, content, mime='application/json', *, cookie=None, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Permissions-Policy', 'camera=(self), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'")
        if self.server.secure:
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
        if cookie is not None:
            value = f'{self.server.cookie}={cookie}; HttpOnly; SameSite=Lax; Path=/'
            if self.server.secure:
                value += '; Secure'
            if cookie == '':
                value += '; Max-Age=0'
            self.send_header('Set-Cookie', value)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def json_reply(self, status, data, **kwargs):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode('utf-8'), **kwargs)

    def session_digest(self):
        try:
            token = SimpleCookie(self.headers.get('Cookie', '')).get(self.server.cookie)
            if token and TOKEN_FORMAT.fullmatch(token.value):
                return token_digest(token.value)
        except CookieError:
            pass
        return ''

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/health':
            try:
                with self.server.store.transaction(health=True) as c:
                    ready = c.execute("SELECT 1 FROM app_meta WHERE key='5.0'").fetchone()
            except Exception:
                ready = False
            self.json_reply(200 if ready else 503, {'status': 'ok' if ready else 'unavailable'})
        elif path == '/api/card.svg':
            try:
                self.show_card()
            except Problem as exc:
                self.json_reply(exc.status, {'error': str(exc)})
            except Exception as exc:
                LOG.error('Не удалось показать карту (%s)', type(exc).__name__)
                self.json_reply(503, {'error': 'Карта временно недоступна.'})
        elif path in ASSETS:
            filename, mime = ASSETS[path]
            self.reply(200, (ROOT / filename).read_bytes(), mime)
        else:
            self.json_reply(404, {'error': 'Страница не найдена.'})

    do_HEAD = do_GET

    def show_card(self):
        import io

        import qrcode
        from qrcode.image.svg import SvgPathFillImage

        with self.server.store.transaction() as c:
            actor = load_actor(c, self.session_digest(), lock=False)
            if not actor:
                raise Problem('Войдите в аккаунт.', 401)
            actor.require('guest')
            card = c.execute('SELECT code FROM member_cards WHERE s=? AND guest=?',
                             (actor.workspace, actor.guest)).fetchone()['code']
        qr = qrcode.make(f'HOS5:{card}', image_factory=SvgPathFillImage, border=4)
        output = io.BytesIO()
        qr.save(output)
        self.reply(200, output.getvalue(), 'image/svg+xml')

    def request_payload(self):
        if self.headers.get('X-HumanOS-Request') != '1' or self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
            raise Problem('Запрос отклонён.', 403)
        origin = self.headers.get('Origin')
        expected = self.server.external_url or (('https://' if self.server.secure else 'http://') +
                                                self.headers.get('Host', ''))
        if origin and origin != expected:
            raise Problem('Запрос отклонён.', 403)
        if self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json':
            raise Problem('Нужен запрос в формате JSON.', 415)
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            raise Problem('Проверьте размер запроса.', 400)
        length = self.headers['Content-Length']
        if not re.fullmatch(r'[0-9]{1,5}', length) or not 1 <= int(length) <= 8192:
            raise Problem('Проверьте размер запроса.', 413)
        try:
            payload = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            raise Problem('Некорректный JSON.') from None
        if not isinstance(payload, dict):
            raise Problem('Ожидается объект JSON.')
        return payload

    def client_ip(self):
        if self.server.store.cloud:
            forwarded = self.headers.get('X-Forwarded-For', '').rsplit(',', 1)[-1].strip()
            try:
                return str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
        return self.client_address[0]

    def do_POST(self):
        try:
            path = urlsplit(self.path).path
            action = path.removeprefix('/api/')
            if path != f'/api/{action}' or action not in ROUTES:
                raise Problem('Операция не найдена.', 404)
            payload = self.request_payload()
            ip = self.client_ip()
            if action in ('login', 'register'):
                scopes = [(f'{action}:ip:{ip}', 80 if action == 'login' else 24)]
                if action == 'login':
                    try:
                        login = login_name(payload.get('login'), strict=False)
                    except Problem:
                        login = ''
                    if login:
                        scopes.append((f'login:account:{login}', 12))
                self.server.limit(scopes)
            elif action in ('demo', 'demo-reset'):
                self.server.limit([(f'demo:ip:{ip}', 50)])
            body, cookie = self.server.run_action(action, payload, self.session_digest())
            self.json_reply(200, body, cookie=cookie)
        except Problem as exc:
            self.json_reply(exc.status, {'error': str(exc)}, headers={'Retry-After': '900'} if exc.status == 429 else None)
        except (TimeoutError, ConnectionError):
            self.json_reply(408, {'error': 'Не удалось прочитать запрос.'})
        except Exception as exc:
            unavailable = type(exc).__name__ in ('OperationalError', 'ConnectionTimeout', 'QueryCanceled', 'LockNotAvailable')
            LOG.error('Ошибка обработки запроса (%s)', type(exc).__name__)
            self.json_reply(503 if unavailable else 500, {'error': 'Сервис временно недоступен. Повторите попытку.'})


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        app = Application(
            ('0.0.0.0', int(os.getenv('PORT', '8000'))), Store.from_env(),
            external_url=os.getenv('PUBLIC_ORIGIN') or os.getenv('RENDER_EXTERNAL_URL', ''),
            passwords={name: os.getenv(name.upper() + '_PASSWORD') for name in ('staff', 'admin')},
        )
    except Exception as exc:
        LOG.error('Запуск HumanOS прерван. Проверьте PORT, доступность базы и права на миграцию (%s).', type(exc).__name__)
        return 1
    LOG.info('HumanOS запущен на порту %d', app.server_port)
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
