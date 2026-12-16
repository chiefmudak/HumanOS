"""Administrative actions and the guided demo."""

import hashlib
import json
import secrets

from loyalty import (
    Actor, DEMO_COST, DEMO_FRIEND, Problem, award, balance, finish_visit, int_field, key_field, login_name,
    member, password_hash, pay, register, request_payment, rules, start_visit, text_field, timestamp,
)
from storage import ensure_identity_codes


def audit(c, actor, action, target, detail, *, event=None):
    eid = event or secrets.token_hex(16)
    c.execute("""
        INSERT INTO admin_audit(s,id,actor,action,target,detail,at) VALUES (?,?,?,?,?,?,?)
    """, (actor.workspace, eid, actor.audit_name, action, str(target), detail, timestamp()))
    return eid


def adjust(c, actor, p):
    s = actor.workspace
    guest = member(c, s, p.get('guest'))['id']
    amount = int_field(p.get('amount'), -100000, 100000, 'Проверьте размер корректировки.')
    reason = text_field(p.get('reason'), 200, 'Укажите основание до 200 символов.')
    key = key_field(p.get('key'))
    ref = hashlib.sha256(f'{actor.audit_name}:{key}'.encode()).hexdigest()
    detail = f'{amount:+} Б · {reason}'
    previous = c.execute('SELECT target,detail FROM admin_audit WHERE s=? AND id=?', (s, ref)).fetchone()
    if previous:
        if previous['target'] != str(guest) or previous['detail'] != detail:
            raise Problem('Ключ уже использован для другой корректировки.', 409)
        return
    if not amount or balance(c, s, guest) + amount < 0:
        raise Problem('Корректировка должна изменять баланс и не может сделать его отрицательным.', 409)
    audit(c, actor, 'Корректировка', guest, detail, event=ref)
    award(c, s, guest, f'adjust:{ref}', amount, f'Корректировка: {reason}', ref)


def save_rules(c, actor, p):
    s = actor.workspace
    bounds = {
        'referral': (0, 100000), 'welcome': (0, 100000), 'regular': (0, 100000),
        'threshold': (1, 1000), 'hours': (1, 1000), 'hours_reward': (0, 100000),
        'review_reward': (0, 100000), 'bonus_rate': (1, 100), 'max_percent': (0, 100),
    }
    settings = {key: int_field(p.get(key), *limits, f'Проверьте значение поля «{RULE_LABELS[key]}».')
                for key, limits in bounds.items()}
    old = rules(c, s)
    if old == settings:
        return
    # Anchor existing history to the previous rules before changing thresholds.
    if any(old[key] != settings[key] for key in ('threshold', 'hours')):
        c.execute("""
            INSERT INTO loyalty_progress(s,guest,seconds,visits)
            SELECT g.s,g.id,COALESCE(SUM(CASE WHEN v.finish>=v.start THEN v.finish-v.start ELSE 0 END),0) % 36000,
                   COUNT(v.id) % ?
            FROM guests g LEFT JOIN visits v ON v.s=g.s AND v.guest=g.id AND v.finish IS NOT NULL
            WHERE g.s=? GROUP BY g.s,g.id ON CONFLICT DO NOTHING
        """, (old['threshold'], s))
    c.execute('UPDATE sessions SET referral=?,regular=?,threshold=? WHERE s=?',
              (*(settings[key] for key in ('referral', 'regular', 'threshold')), s))
    c.execute("""
        INSERT INTO referral_settings(s,welcome) VALUES (?,?) ON CONFLICT (s) DO UPDATE SET welcome=excluded.welcome
    """, (s, settings['welcome']))
    c.execute("""
        INSERT INTO loyalty_rules(s,hours,hours_reward,review_reward,bonus_rate,max_percent) VALUES (?,?,?,?,?,?)
        ON CONFLICT (s) DO UPDATE SET hours=excluded.hours,hours_reward=excluded.hours_reward,
            review_reward=excluded.review_reward,bonus_rate=excluded.bonus_rate,max_percent=excluded.max_percent
    """, (s, *(settings[key] for key in ('hours', 'hours_reward', 'review_reward', 'bonus_rate', 'max_percent'))))
    changes = [f'{RULE_LABELS[key]} {old[key]} → {value}' for key, value in settings.items() if old[key] != value]
    audit(c, actor, 'Правила лояльности', 'Программа', ', '.join(changes))


RULE_LABELS = {
    'referral': 'Бонус пригласившему', 'welcome': 'Бонус приглашённому',
    'regular': 'Бонус за регулярность', 'threshold': 'Число визитов',
    'hours': 'Часы до награды', 'hours_reward': 'Бонус за время',
    'review_reward': 'Бонус за отзыв', 'bonus_rate': 'Рублей за бонус', 'max_percent': 'Доля оплаты, %',
}


def moderate_review(c, actor, p):
    s = actor.workspace
    g = member(c, s, p.get('guest'))['id']
    status = p.get('status')
    if status not in ('approved', 'rejected'):
        raise Problem('Выберите решение по отзыву.')
    reason = text_field(p.get('reason', ''), 200, 'Укажите причину отклонения.', required=status == 'rejected')
    review = c.execute('SELECT status FROM reviews WHERE s=? AND guest=?', (s, g)).fetchone()
    if not review:
        raise Problem('Отзыв не найден.', 404)
    if review['status'] == status:
        return
    if review['status'] != 'pending':
        raise Problem('Этот отзыв уже проверен.', 409)
    title = 'Отзыв одобрен' if status == 'approved' else 'Отзыв отклонён'
    event = audit(c, actor, title, g, reason or 'Проверен администратором')
    c.execute('UPDATE reviews SET status=?,decided_at=?,decision=? WHERE s=? AND guest=?',
              (status, timestamp(), reason, s, g))
    reward = rules(c, s)['review_reward']
    if status == 'approved' and reward:
        award(c, s, g, f'review:{g}', reward, 'Отзыв', event)


def notice(c, actor, p):
    body = text_field(p.get('body'), 500, 'Введите сообщение до 500 символов.')
    key = key_field(p.get('key'))
    s = actor.workspace
    previous = c.execute('SELECT body FROM notices WHERE s=? AND id=?', (s, key)).fetchone()
    if previous:
        if previous['body'] != body:
            raise Problem('Этот идентификатор уже использован.', 409)
        return
    c.execute('INSERT INTO notices(s,id,body,at) VALUES (?,?,?,?)', (s, key, body, timestamp()))
    audit(c, actor, 'Публикация объявления', key, body)


def archive_notice(c, actor, p):
    key = key_field(p.get('key'))
    result = c.execute('UPDATE notices SET archived=1 WHERE s=? AND id=? AND archived=0', (actor.workspace, key))
    if result.rowcount:
        audit(c, actor, 'Архивирование объявления', key, 'Объявление скрыто от гостей')


def set_member(c, actor, p):
    s = actor.workspace
    g = member(c, s, p.get('guest'))['id']
    enabled = int_field(p.get('enabled'), 0, 1, 'Укажите состояние аккаунта.')
    result = c.execute('UPDATE accounts SET enabled=? WHERE s=? AND guest=? AND enabled<>?', (enabled, s, g, enabled))
    if not result.rowcount:
        return
    if not enabled:
        c.execute("UPDATE auth_tokens SET expires=0 WHERE workspace=? AND role='guest' AND guest=?", (s, g))
    audit(c, actor, 'Аккаунт посетителя', g, 'Доступ включён' if enabled else 'Доступ приостановлен')


def reset_member_password(c, actor, p):
    if actor.demo:
        raise Problem('Сброс пароля недоступен в демо.', 403)
    password = p.get('password')
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise Problem('Новый пароль должен содержать от 12 до 128 символов.')
    guest = member(c, actor.workspace, p.get('guest'))['id']
    try:
        hashed = password_hash(password)
    except ValueError:
        raise Problem('Пароль содержит недопустимые символы.') from None
    changed = c.execute('UPDATE accounts SET hash=? WHERE s=? AND guest=?', (hashed, actor.workspace, guest))
    if not changed.rowcount:
        raise Problem('У посетителя нет учётной записи.', 404)
    if changed.rowcount != 1:
        raise Problem('У посетителя несколько учётных записей. Смена пароля отменена.', 409)
    c.execute("UPDATE auth_tokens SET expires=0 WHERE workspace=? AND role='guest' AND guest=?",
              (actor.workspace, guest))
    audit(c, actor, 'Сброс пароля посетителя', guest, 'Прежние сеансы завершены')


def add_staff(c, actor, p):
    if actor.demo:
        raise Problem('В демо используется готовая роль сотрудника.', 403)
    login = login_name(p.get('login'))
    if login.startswith('demo-') or login == 'admin':
        raise Problem('Выберите отдельный логин сотрудника.')
    name = text_field(p.get('name'), 100, 'Введите имя сотрудника.')
    password = p.get('password')
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise Problem('Пароль сотрудника должен содержать от 12 до 128 символов.')
    try:
        hashed = password_hash(password)
    except ValueError:
        raise Problem('Пароль содержит недопустимые символы.') from None
    if c.execute("SELECT 1 FROM accounts WHERE s='club' AND login=?", (login,)).fetchone():
        raise Problem('Такой логин уже используется.', 409)
    result = c.execute("""
        INSERT INTO operators(login,hash,role,display_name) VALUES (?,?,'staff',?) ON CONFLICT DO NOTHING
    """, (login, hashed, name))
    if not result.rowcount:
        raise Problem('Такой логин уже используется.', 409)
    audit(c, actor, 'Учётная запись сотрудника', login, name)


def set_staff(c, actor, p):
    if actor.demo:
        raise Problem('В демо используется готовая роль сотрудника.', 403)
    login = login_name(p.get('login'))
    enabled = int_field(p.get('enabled'), 0, 1, 'Укажите состояние аккаунта.')
    result = c.execute("UPDATE operators SET enabled=? WHERE login=? AND role='staff' AND enabled<>?",
                       (enabled, login, enabled))
    if not result.rowcount:
        return
    if not enabled:
        c.execute("UPDATE auth_tokens SET expires=0 WHERE workspace='club' AND actor=?", (login,))
    audit(c, actor, 'Доступ сотрудника', login, 'Доступ включён' if enabled else 'Доступ приостановлен')


ADMIN_ACTIONS = {
    'adjust': adjust, 'rules': save_rules, 'review-decision': moderate_review, 'notice': notice,
    'notice-archive': archive_notice, 'member-status': set_member, 'member-reset-password': reset_member_password, 'staff-create': add_staff, 'staff-status': set_staff,
}


def create_demo(c):
    s = secrets.token_urlsafe(24)
    c.execute("INSERT INTO sessions(s,role,guest,demo) VALUES (?,'guest',2,1)", (s,))
    c.execute('INSERT INTO demo_activity(s,seen) VALUES (?,?)', (s, timestamp()))
    c.execute('INSERT INTO demo_journey(s,step) VALUES (?,0)', (s,))
    c.execute('INSERT INTO guests(s,id,name) VALUES (?,1,?),(?,2,?)', (s, 'Анна', s, 'Михаил'))
    for g in (1, 2):
        ensure_identity_codes(c, s, g)
    previous = timestamp() - 172800
    c.execute("INSERT INTO visits(s,id,guest,start,finish) VALUES (?,'seed',1,?,?)",
              (s, previous, previous + 32400))
    return Actor(s, 'guest', 2, True)


def demo_role(c, actor, payload):
    if not actor.demo:
        raise Problem('Смена роли доступна в демо.', 403)
    role = payload.get('role')
    if role not in ('guest', 'staff', 'admin'):
        raise Problem('Выберите роль.')
    actor.guest = member(c, actor.workspace, payload.get('guest', actor.guest))['id']
    actor.role = role


def guided_step(c, actor, payload):
    if not actor.demo:
        raise Problem('Сценарий доступен в демо.', 403)
    s = actor.workspace
    expected = int_field(payload.get('step'), 0, 9, 'Обновите шаг демонстрации.')
    step = c.execute('SELECT step FROM demo_journey WHERE s=?', (s,)).fetchone()['step']
    if expected != step:
        return
    if step == 1:
        code = c.execute('SELECT code FROM referral_codes WHERE s=? AND guest=2', (s,)).fetchone()['code']
        register(c, s, {
            'name': 'Максим', 'login': DEMO_FRIEND, 'password': secrets.token_urlsafe(24), 'ref': code,
            'consent': True, 'terms': True, 'rules': True,
        })
    friend = c.execute('SELECT guest FROM accounts WHERE s=? AND login=?', (s, DEMO_FRIEND)).fetchone()
    if step in (2, 3, 4):
        actor.role, actor.guest = 'staff', friend['guest']
    if step == 3:
        start_visit(c, actor, actor.guest)
    if step == 4:
        visit = c.execute('SELECT id FROM visits WHERE s=? AND guest=? AND finish IS NULL', (s, actor.guest)).fetchone()
        if visit:
            finish_visit(c, actor, visit['id'])
    if step == 5:
        actor.role, actor.guest = 'guest', 2
    if step == 6:
        actor.role, actor.guest = 'staff', 1
        finish_visit(c, actor, start_visit(c, actor, 1), demo_hour=True)
    if step in (6, 7, 8):
        actor.role, actor.guest = 'guest', 1
    if step == 8:
        request_payment(c, actor, {'key': DEMO_COST, 'service': 'game', 'amount': 500})
        pay(c, Actor(s, 'staff', 1, True), DEMO_COST)
    if step == 9:
        actor.role = 'admin'
    c.execute('UPDATE demo_journey SET step=? WHERE s=?', (step + 1, s))
