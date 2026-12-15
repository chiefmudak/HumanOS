"""Retire only expired, inactive demonstration workspaces."""
from loyalty import timestamp


def retire_demos(store, now=None):
    now = timestamp() if now is None else now
    cutoff = now - 86400
    with store.transaction(write=True) as c:
        candidates = c.execute("""
            SELECT d.s FROM demo_activity d JOIN sessions s ON s.s=d.s
            WHERE s.demo=1 AND s.s<>'club' AND d.seen<? ORDER BY d.seen,d.s LIMIT 25
        """, (cutoff,)).fetchall()
        for row in candidates:
            workspace = row['s']
            c.lock('humanos:' + workspace)
            if not c.execute("""
                SELECT 1 FROM sessions s JOIN demo_activity d ON d.s=s.s
                WHERE s.s=? AND s.s<>'club' AND s.demo=1 AND d.seen<?
                AND NOT EXISTS (SELECT 1 FROM auth_tokens t WHERE t.workspace=s.s AND t.expires>?)
            """, (workspace, cutoff, now)).fetchone():
                continue
            c.execute('DELETE FROM auth_tokens WHERE workspace=?', (workspace,))
            for table in ('payment_details', 'payments', 'ledger', 'visits', 'reviews', 'accounts',
                          'referral_codes', 'member_cards', 'loyalty_progress', 'referral_settings',
                          'loyalty_rules', 'notices', 'admin_audit', 'demo_journey', 'demo_activity'):
                c.execute(f'DELETE FROM {table} WHERE s=?', (workspace,))
            c.execute('UPDATE guests SET ref=NULL WHERE s=?', (workspace,))
            c.execute('DELETE FROM guests WHERE s=?', (workspace,))
            c.execute("DELETE FROM sessions WHERE s=? AND s<>'club' AND demo=1", (workspace,))
