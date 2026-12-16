"""Business operations. Callers hold the workspace's transaction lock for writes."""

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

from storage import ensure_identity_codes


CATALOG = {'game': ('Игровая зона', 500), 'console': ('Консольная зона', 200)}
DEFAULT_RULES = {'hours': 10, 'hours_reward': 500, 'review_reward': 100, 'bonus_rate': 1, 'max_percent': 100}
LOGIN = re.compile(r'[a-z0-9][a-z0-9._-]{2,59}')
KEY = re.compile(r'[a-zA-Z0-9_-]{1,80}')
REFERRAL = re.compile(r'[A-Z0-9]{6}')
CARD = re.compile(r'(?:HOS5:)?([a-zA-Z0-9_-]{32})')
DEMO_COST = 'guided-game'
DEMO_FRIEND = 'demo-friend'
LEGAL_VERSION = 'demo-5.0'
DUMMY_HASH = '0' * 32 + ':' + '0' * 128


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


@dataclass
class Actor:
    workspace: str
    role: str
    guest: int = 0
    demo: bool = False
    login: str = ''

    def require(self, *roles):
        if self.role not in roles:
            raise Problem('Недостаточно прав для этого действия.', 403)

    @property
    def audit_name(self):
        return f'Демо · {self.role}' if self.demo else self.login


def timestamp():
    return int(time.time())


def text_field(value, maximum, message, *, required=True):
    if not isinstance(value, str):
        raise Problem(message)
    value = value.strip()
    if (required and not value) or len(value) > maximum or any(
        ord(char) < 32 and char not in '\n\t' or 0xD800 <= ord(char) <= 0xDFFF for char in value
    ):
        raise Problem(message)
    return value


def int_field(value, minimum, maximum, message):
    if type(value) is str and re.fullmatch(r'-?[0-9]{1,10}', value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise Problem(message)
    return value


def key_field(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise Problem('Некорректный идентификатор операции.')
    return value


def login_name(value, *, strict=True):
    value = text_field(value, 60, 'Проверьте логин.').lower()
    if strict and not LOGIN.fullmatch(value):
        raise Problem('Логин должен содержать от 3 до 60 латинских букв, цифр, точек, дефисов или подчёркиваний.')
    return value


def password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return salt + ':' + digest.hex()


def verify(password, stored):
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        return False
    try:
        salt, expected = (stored or DUMMY_HASH).split(':', 1)
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
        return bool(stored) and hmac.compare_digest(actual.hex(), expected)
    except ValueError:
        return False


def list_rows(c, query, args=()):
    return [dict(row) for row in c.execute(query, args)]


def member(c, workspace, value, *, enabled=False):
    guest = int_field(value, 1, 2147483647, 'Выберите посетителя.')
    row = c.execute("""
        SELECT g.*, COALESCE(a.enabled,1) AS enabled FROM guests g
        LEFT JOIN accounts a ON a.s=g.s AND a.guest=g.id WHERE g.s=? AND g.id=?
    """, (workspace, guest)).fetchone()
    if not row:
        raise Problem('Посетитель не найден.', 404)
    if enabled and not row['enabled']:
        raise Problem('Аккаунт посетителя приостановлен.', 409)
    return row


def rules(c, workspace):
    row = c.execute("""
        SELECT s.referral,s.regular,s.threshold,COALESCE(f.welcome,100) AS welcome
        FROM sessions s LEFT JOIN referral_settings f ON f.s=s.s WHERE s.s=?
    """, (workspace,)).fetchone()
    extra = c.execute("""
        SELECT hours,hours_reward,review_reward,bonus_rate,max_percent FROM loyalty_rules WHERE s=?
    """, (workspace,)).fetchone()
    return {**dict(row), **(dict(extra) if extra else DEFAULT_RULES)}


def balance(c, workspace, guest):
    return c.execute('SELECT COALESCE(SUM(amount),0) AS total FROM ledger WHERE s=? AND guest=?',
                     (workspace, guest)).fetchone()['total']


def award(c, workspace, guest, key, amount, reason, event):
    c.execute("""
        INSERT INTO ledger(s,id,guest,amount,reason,event,at) VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING
    """, (workspace, key, guest, amount, reason, event, timestamp()))


def register(c, workspace, payload, *, requester=None):
    if any(payload.get(name) is not True for name in ('consent', 'terms', 'rules')):
        raise Problem('Отдельно подтвердите согласие, соглашение и правила программы.')
    login = login_name(payload.get('login'))
    if not login.startswith('demo-') or len(login) < 6:
        raise Problem('На конкурсном стенде логин посетителя начинается с demo-.')
    password = payload.get('password')
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise Problem('Пароль должен содержать от 10 до 128 символов.')
    try:
        hashed = password_hash(password)
    except ValueError:
        raise Problem('Пароль содержит недопустимые символы.') from None
    name = text_field(payload.get('name'), 100, 'Введите вымышленное имя до 100 символов.')
    code = text_field(payload.get('ref', ''), 6, 'Проверьте код приглашения.', required=False).upper()
    if c.execute('SELECT 1 FROM accounts WHERE s=? AND login=?', (workspace, login)).fetchone():
        raise Problem('Такой логин уже используется.', 409)
    if c.execute('SELECT 1 FROM operators WHERE login=?', (login,)).fetchone():
        raise Problem('Такой логин уже используется.', 409)
    inviter = None
    if code:
        ref = c.execute("""
            SELECT r.guest,a.login FROM referral_codes r
            LEFT JOIN accounts a ON a.s=r.s AND a.guest=r.guest
            WHERE r.s=? AND r.code=? AND COALESCE(a.enabled,1)=1
        """, (workspace, code)).fetchone() if REFERRAL.fullmatch(code) else None
        if not ref:
            raise Problem('Проверьте код приглашения.')
        if ref['login'] == login or ref['guest'] == requester:
            raise Problem('Нельзя пригласить собственный аккаунт.')
        inviter = ref['guest']
    guest = c.execute('SELECT COALESCE(MAX(id),0)+1 AS next_id FROM guests WHERE s=?',
                      (workspace,)).fetchone()['next_id']
    c.execute('INSERT INTO guests(s,id,name,ref) VALUES (?,?,?,?)', (workspace, guest, name, inviter))
    now = timestamp()
    c.execute("""
        INSERT INTO accounts(s,guest,login,hash,consent,rules,version,terms) VALUES (?,?,?,?,?,?,?,?)
    """, (workspace, guest, login, hashed, now, now, LEGAL_VERSION, now))
    ensure_identity_codes(c, workspace, guest)
    return guest


def authenticate(c, login, password, new_password=None):
    operator = c.execute("""
        SELECT hash,role,enabled FROM operators WHERE login=?
    """, (login,)).fetchone()
    if operator:
        if new_password is None and verify(password, operator['hash']) and operator['enabled'] and operator['role'] in ('staff', 'admin'):
            return Actor('club', operator['role'], login=login)
    else:
        account = c.execute("""
            SELECT guest,hash,enabled FROM accounts WHERE s='club' AND login=?
        """, (login,)).fetchone()
        stored = account['hash'] if account else ''
        recovery = stored and stored.startswith('reset:')
        if recovery:
            _, expires, code_hash = stored.split(':', 2)
            if verify(password, code_hash) and account['enabled'] and int(expires) > timestamp():
                if new_password is None:
                    raise Problem('Откройте вкладку «Есть код сброса», чтобы задать новый пароль.', 409)
                if (not isinstance(new_password, str) or not 12 <= len(new_password) <= 128
                        or new_password == password):
                    raise Problem('Придумайте новый пароль от 12 до 128 символов, отличный от кода сброса.')
                try:
                    replacement = password_hash(new_password)
                except ValueError:
                    raise Problem('Пароль содержит недопустимые символы.') from None
                c.execute("UPDATE accounts SET hash=? WHERE s='club' AND login=?", (replacement, login))
                return Actor('club', 'guest', account['guest'], login=login)
        elif verify(password, stored) and account['enabled'] and new_password is None:
            return Actor('club', 'guest', account['guest'], login=login)
    raise Problem('Неверный логин или пароль.', 401)


def card_guest(c, actor, value):
    actor.require('staff')
    value = text_field(value, 40, 'Введите код с карты посетителя.')
    match = CARD.fullmatch(value)
    row = c.execute('SELECT guest FROM member_cards WHERE s=? AND code=?',
                    (actor.workspace, match[1])).fetchone() if match else None
    if not row:
        raise Problem('Карта не найдена в этом пространстве.', 404)
    return member(c, actor.workspace, row['guest'], enabled=True)['id']


def start_visit(c, actor, guest):
    actor.require('staff')
    s = actor.workspace
    g = member(c, s, guest, enabled=True)['id']
    active = c.execute('SELECT id FROM visits WHERE s=? AND guest=? AND finish IS NULL', (s, g)).fetchone()
    if active:
        return active['id']
    visit = secrets.token_hex(12)
    c.execute('INSERT INTO visits(s,id,guest,start,finish) VALUES (?,?,?,?,NULL)', (s, visit, g, timestamp()))
    return visit


def progress(c, s, guest, settings):
    row = c.execute('SELECT seconds,visits FROM loyalty_progress WHERE s=? AND guest=?', (s, guest)).fetchone()
    if row:
        return row['seconds'], row['visits']
    history = c.execute("""
        SELECT COALESCE(SUM(CASE WHEN finish>=start THEN finish-start ELSE 0 END),0) AS seconds, COUNT(*) AS visits
        FROM visits WHERE s=? AND guest=? AND finish IS NOT NULL
    """, (s, guest)).fetchone()
    return history['seconds'] % 36000, history['visits'] % settings['threshold']


def finish_visit(c, actor, visit_id, *, demo_hour=False):
    actor.require('staff')
    s = actor.workspace
    visit = c.execute('SELECT * FROM visits WHERE s=? AND id=?', (s, key_field(visit_id))).fetchone()
    if not visit:
        raise Problem('Визит не найден.', 404)
    if visit['finish'] is not None:
        return
    g = visit['guest']
    settings = rules(c, s)
    seconds, visits = progress(c, s, g, settings)
    ended = visit['start'] + 3600 if actor.demo and demo_hour else max(timestamp(), visit['start'])
    c.execute('UPDATE visits SET finish=? WHERE s=? AND id=?', (ended, s, visit_id))
    time_awards, seconds = divmod(seconds + ended - visit['start'], settings['hours'] * 3600)
    visit_awards, visits = divmod(visits + 1, settings['threshold'])
    c.execute("""
        INSERT INTO loyalty_progress(s,guest,seconds,visits) VALUES (?,?,?,?)
        ON CONFLICT (s,guest) DO UPDATE SET seconds=excluded.seconds,visits=excluded.visits
    """, (s, g, seconds, visits))
    if time_awards and settings['hours_reward']:
        label = f'За {settings["hours"]} ч посещений'
        if time_awards > 1:
            label += f' × {time_awards}'
        award(c, s, g, f'v5:hours:{visit_id}', time_awards * settings['hours_reward'], label, visit_id)
    if visit_awards and settings['regular']:
        award(c, s, g, f'v5:regular:{visit_id}', visit_awards * settings['regular'], 'Регулярные визиты', visit_id)
    inviter = member(c, s, g)['ref']
    if inviter and inviter != g:
        completed = c.execute('SELECT COUNT(*) AS n FROM visits WHERE s=? AND guest=? AND finish IS NOT NULL',
                              (s, g)).fetchone()['n']
        if completed == 1:
            award(c, s, inviter, f'ref:{g}', settings['referral'], 'Первый визит друга', visit_id)
            award(c, s, g, f'welcome:{g}', settings['welcome'], 'Бонус по приглашению', visit_id)


def request_payment(c, actor, payload):
    actor.require('guest')
    if payload.keys() - {'key', 'service', 'amount'}:
        raise Problem('Заявка на оплату содержит неизвестные поля.')
    s, g = actor.workspace, actor.guest
    key = key_field(payload.get('key'))
    sku = text_field(payload.get('service'), 25, 'Выберите услугу.')
    if sku not in CATALOG:
        raise Problem('Услуга не найдена.', 404)
    service, rubles = CATALOG[sku]
    prior = c.execute("""
        SELECT p.guest,p.price,p.service,d.sku FROM payments p
        LEFT JOIN payment_details d ON d.s=p.s AND d.id=p.id WHERE p.s=? AND p.id=?
    """, (s, key)).fetchone()
    raw_amount = payload.get('amount')
    if prior:
        if (prior['guest'] != g or prior['service'] != service or (prior['sku'] and prior['sku'] != sku)
                or (raw_amount is not None and int_field(raw_amount, 1, 100000, 'Проверьте сумму.') != prior['price'])):
            raise Problem('Этот идентификатор уже использован для другой заявки.', 409)
        return
    settings = rules(c, s)
    rate = settings['bonus_rate']
    cap = min(balance(c, s, g), rubles * settings['max_percent'] // (100 * rate))
    if cap < 1:
        raise Problem('Нет доступных бонусов для этой оплаты.', 409)
    amount = cap if raw_amount is None else int_field(raw_amount, 1, 100000, 'Введите целое число бонусов.')
    if amount > cap:
        raise Problem('Сумма превышает баланс или разрешённую долю оплаты.', 409)
    c.execute("INSERT INTO payments(s,id,guest,price,service,status) VALUES (?,?,?,?,?,'pending')",
              (s, key, g, amount, service))
    c.execute('INSERT INTO payment_details(s,id,sku,rubles,rate,at) VALUES (?,?,?,?,?,?)',
              (s, key, sku, rubles, rate, timestamp()))


def pay(c, actor, key):
    actor.require('staff')
    s = actor.workspace
    key = key_field(key)
    payment = c.execute('SELECT * FROM payments WHERE s=? AND id=?', (s, key)).fetchone()
    if not payment:
        raise Problem('Заявка на оплату не найдена.', 404)
    if payment['status'] == 'paid':
        return
    if payment['status'] != 'pending' or payment['price'] < 1:
        raise Problem('Заявка недоступна для оплаты.', 409)
    member(c, s, payment['guest'], enabled=True)
    if balance(c, s, payment['guest']) < payment['price']:
        raise Problem('Недостаточно бонусов для подтверждения заявки.', 409)
    award(c, s, payment['guest'], 'pay:' + key, -payment['price'], payment['service'], key)
    c.execute("UPDATE payments SET status='paid' WHERE s=? AND id=?", (s, key))


def submit_review(c, actor, value):
    actor.require('guest')
    body = text_field(value, 1500, 'Введите отзыв от 10 до 1500 символов.')
    if len(body) < 10:
        raise Problem('Введите отзыв от 10 до 1500 символов.')
    result = c.execute("""
        INSERT INTO reviews(s,guest,body,status,submitted_at) VALUES (?,?,?,'pending',?) ON CONFLICT DO NOTHING
    """, (actor.workspace, actor.guest, body, timestamp()))
    if not result.rowcount:
        prior = c.execute('SELECT body FROM reviews WHERE s=? AND guest=?',
                          (actor.workspace, actor.guest)).fetchone()
        if prior['body'] != body:
            raise Problem('Вы уже отправили отзыв.', 409)


def bootstrap_operators(store, passwords):
    with store.transaction(write=True) as c:
        c.lock('humanos:club')
        for role, password in passwords.items():
            if not password or not 12 <= len(password) <= 128:
                continue
            existing = c.execute('SELECT 1 FROM operators WHERE login=?', (role,)).fetchone()
            if not existing:
                title = 'Администратор' if role == 'admin' else 'Сотрудник ресепшена'
                c.execute('INSERT INTO operators(login,hash,role,display_name) VALUES (?,?,?,?)',
                          (role, password_hash(password), role, title))
