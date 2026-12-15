"""Read models scoped to the current session."""

from loyalty import CATALOG, list_rows, progress, rules


def dashboard(c, actor):
    s = actor.workspace
    settings = rules(c, s)
    guest_only = actor.role == 'guest'
    admin = actor.role == 'admin'
    scope = ' AND guest=?' if guest_only else ''
    args = (s, actor.guest) if guest_only else (s,)
    guests = list_rows(c, """
        SELECT g.id,g.name,g.ref,COALESCE(a.enabled,1) AS enabled,
               COALESCE(b.amount,0) AS balance,COALESCE(v.completed,0) AS completed,
               COALESCE(v.seconds,0) AS seconds
        FROM guests g LEFT JOIN accounts a ON a.s=g.s AND a.guest=g.id
        LEFT JOIN (SELECT s,guest,SUM(amount) AS amount FROM ledger WHERE s=? GROUP BY s,guest) b
            ON b.s=g.s AND b.guest=g.id
        LEFT JOIN (
            SELECT s,guest,COUNT(*) AS completed,
                   SUM(CASE WHEN finish>=start THEN finish-start ELSE 0 END) AS seconds
            FROM visits WHERE s=? AND finish IS NOT NULL GROUP BY s,guest
        ) v ON v.s=g.s AND v.guest=g.id
        WHERE g.s=?
    """ + (' AND g.id=?' if guest_only else '') + ' ORDER BY g.id', (s, s, *args))
    visits = list_rows(c, 'SELECT id,guest,start,finish FROM visits WHERE s=?' + scope + ' ORDER BY start DESC,id', args)
    ledger = list_rows(c, """
        SELECT id,guest,amount,reason,event,at FROM ledger WHERE s=?
    """ + scope + ' ORDER BY at DESC,id DESC', args)
    payments = list_rows(c, """
        SELECT p.id,p.guest,p.price,p.service,p.status,COALESCE(d.rubles,p.price) AS rubles,
               COALESCE(d.rate,1) AS rate,d.at FROM payments p
        LEFT JOIN payment_details d ON d.s=p.s AND d.id=p.id WHERE p.s=?
    """ + (' AND p.guest=?' if guest_only else '') + ' ORDER BY COALESCE(d.at,0) DESC,p.id', args)
    notices = list_rows(c, """
        SELECT id,body,at,archived FROM notices WHERE s=?
    """ + ('' if admin else ' AND archived=0') + ' ORDER BY at DESC,id', (s,))
    result = {
        'session': {'role': actor.role, 'guest': actor.guest, 'demo': actor.demo,
                    'login': actor.login if not actor.demo else '', 'rules': settings},
        'guests': guests, 'visits': visits, 'ledger': ledger, 'payments': payments, 'notices': notices,
        'catalog': [{'id': key, 'name': title, 'rubles': cost} for key, (title, cost) in CATALOG.items()],
    }
    if actor.demo:
        result['demo'] = demo_details(c, s)
    if guest_only:
        identity = c.execute("""
            SELECT r.code,m.code AS card FROM referral_codes r JOIN member_cards m ON m.s=r.s AND m.guest=r.guest
            WHERE r.s=? AND r.guest=?
        """, args).fetchone()
        seconds, count = progress(c, s, actor.guest, settings)
        result['member'] = {**dict(identity), 'seconds': seconds, 'visits': count}
        result['invitations'] = invitations(c, s, actor.guest)
        result['referral_earned'] = sum(op['amount'] for op in ledger if op['id'].startswith('ref:'))
        result['reviews'] = list_rows(c, """
            SELECT status,decision,submitted_at,decided_at FROM reviews WHERE s=? AND guest=?
        """, args)
    if admin:
        accounts = {a['guest']: a for a in list_rows(c, """
            SELECT guest,login,consent,rules,terms,version FROM accounts WHERE s=?
        """, (s,))}
        for guest in guests:
            guest.update(accounts.get(guest['id'], {}))
        result['reviews'] = list_rows(c, """
            SELECT guest,body,status,decision,submitted_at,decided_at FROM reviews WHERE s=?
            ORDER BY COALESCE(submitted_at,0) DESC,guest
        """, (s,))
        result['invitations'] = invitations(c, s)
        result['audit'] = list_rows(c, """
            SELECT id,actor,action,target,detail,at FROM admin_audit WHERE s=? ORDER BY at DESC,id DESC
        """, (s,))
        result['staff'] = ([{'login': 'Демо', 'display_name': 'Сотрудник ресепшена', 'enabled': 1}] if actor.demo
                           else list_rows(c, """
                               SELECT login,display_name,enabled FROM operators WHERE role='staff' ORDER BY login
                           """))
    return result


def invitations(c, workspace, inviter=None):
    if inviter is None:
        mask, args = '', (workspace,)
    else:
        mask, args = ' AND g.ref=?', (workspace, inviter)
    return list_rows(c, """
        SELECT g.id,g.name,g.ref,
               CASE WHEN EXISTS (
                   SELECT 1 FROM visits v WHERE v.s=g.s AND v.guest=g.id AND v.finish IS NOT NULL
               ) THEN 1 ELSE 0 END AS visited,
               CASE WHEN EXISTS (
                   SELECT 1 FROM ledger l WHERE l.s=g.s AND l.guest=g.id AND l.reason=?
               ) THEN 1 ELSE 0 END AS rewarded
        FROM guests g WHERE g.s=? AND g.ref IS NOT NULL
    """ + mask + ' ORDER BY g.id', ('Бонус по приглашению', *args))


def demo_details(c, workspace):
    step = c.execute('SELECT step FROM demo_journey WHERE s=?', (workspace,)).fetchone()['step']
    people = list_rows(c, """
        SELECT g.id,g.name,COALESCE(SUM(l.amount),0) AS balance
        FROM guests g LEFT JOIN ledger l ON l.s=g.s AND l.guest=g.id
        WHERE g.s=? GROUP BY g.id,g.name ORDER BY g.id
    """, (workspace,))
    return {'step': step, 'people': people}
