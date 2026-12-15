"""SQLite for local use and additive migrations for the deployed PostgreSQL schema."""

import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager


REFERRAL_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    s TEXT PRIMARY KEY, role TEXT, guest INTEGER, demo INTEGER,
    referral INTEGER DEFAULT 200, regular INTEGER DEFAULT 150, threshold INTEGER DEFAULT 3
);
CREATE TABLE IF NOT EXISTS guests (
    s TEXT REFERENCES sessions(s), id INTEGER, name TEXT, ref INTEGER,
    PRIMARY KEY (s,id), FOREIGN KEY (s,ref) REFERENCES guests(s,id), CHECK (ref IS NULL OR ref<>id)
);
CREATE TABLE IF NOT EXISTS visits (
    s TEXT, id TEXT, guest INTEGER, start INTEGER, finish INTEGER,
    PRIMARY KEY (s,id), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active ON visits(s,guest) WHERE finish IS NULL;
CREATE TABLE IF NOT EXISTS ledger (
    s TEXT, id TEXT, guest INTEGER, amount INTEGER, reason TEXT, event TEXT, at INTEGER,
    PRIMARY KEY (s,id), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS accounts (
    s TEXT, guest INTEGER, login TEXT, hash TEXT, consent INTEGER, rules INTEGER, version TEXT,
    PRIMARY KEY (s,login), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS payments (
    s TEXT, id TEXT, guest INTEGER, price INTEGER, service TEXT, status TEXT,
    PRIMARY KEY (s,id), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS reviews (
    s TEXT, guest INTEGER, body TEXT, PRIMARY KEY (s,guest),
    FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS auth_tokens (
    token TEXT PRIMARY KEY, workspace TEXT REFERENCES sessions(s), role TEXT,
    guest INTEGER, expires INTEGER
);
CREATE TABLE IF NOT EXISTS operators (login TEXT PRIMARY KEY, hash TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS notices (
    s TEXT REFERENCES sessions(s), id TEXT, body TEXT, at INTEGER, PRIMARY KEY (s,id)
);
CREATE TABLE IF NOT EXISTS referral_codes (
    s TEXT, guest INTEGER, code TEXT UNIQUE, PRIMARY KEY (s,guest),
    FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS referral_settings (
    s TEXT PRIMARY KEY REFERENCES sessions(s), welcome INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS loyalty_rules (
    s TEXT PRIMARY KEY REFERENCES sessions(s), hours INTEGER NOT NULL, hours_reward INTEGER NOT NULL,
    review_reward INTEGER NOT NULL, bonus_rate INTEGER NOT NULL, max_percent INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS member_cards (
    s TEXT, guest INTEGER, code TEXT NOT NULL UNIQUE,
    PRIMARY KEY (s,guest), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS loyalty_progress (
    s TEXT, guest INTEGER, seconds BIGINT NOT NULL CHECK (seconds>=0), visits INTEGER NOT NULL CHECK (visits>=0),
    PRIMARY KEY (s,guest), FOREIGN KEY (s,guest) REFERENCES guests(s,id)
);
CREATE TABLE IF NOT EXISTS payment_details (
    s TEXT, id TEXT, sku TEXT NOT NULL, rubles INTEGER NOT NULL, rate INTEGER NOT NULL, at BIGINT NOT NULL,
    PRIMARY KEY (s,id), FOREIGN KEY (s,id) REFERENCES payments(s,id)
);
CREATE TABLE IF NOT EXISTS admin_audit (
    s TEXT REFERENCES sessions(s), id TEXT, actor TEXT NOT NULL,
    action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL, at BIGINT NOT NULL,
    PRIMARY KEY (s,id)
);
CREATE TABLE IF NOT EXISTS rate_windows (
    scope TEXT, bucket BIGINT, hits INTEGER NOT NULL, PRIMARY KEY (scope,bucket)
);
CREATE TABLE IF NOT EXISTS login_failures (
    scope TEXT PRIMARY KEY, expires BIGINT NOT NULL, hits INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS login_failures_by_expiry ON login_failures(expires);
CREATE TABLE IF NOT EXISTS demo_journey (
    s TEXT PRIMARY KEY REFERENCES sessions(s), step INTEGER NOT NULL CHECK (step BETWEEN 0 AND 10)
);
CREATE TABLE IF NOT EXISTS demo_activity (
    s TEXT PRIMARY KEY REFERENCES sessions(s), seen BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS demo_activity_seen ON demo_activity(seen);
CREATE INDEX IF NOT EXISTS visits_by_guest ON visits(s,guest,start);
CREATE INDEX IF NOT EXISTS ledger_by_guest ON ledger(s,guest,at);
CREATE INDEX IF NOT EXISTS guests_by_ref ON guests(s,ref);
CREATE INDEX IF NOT EXISTS payments_by_guest ON payments(s,guest,status);
CREATE INDEX IF NOT EXISTS accounts_by_guest ON accounts(s,guest);
CREATE INDEX IF NOT EXISTS tokens_by_actor ON auth_tokens(workspace,guest);
CREATE INDEX IF NOT EXISTS tokens_by_expiry ON auth_tokens(expires);
CREATE INDEX IF NOT EXISTS audit_by_date ON admin_audit(s,at);
CREATE INDEX IF NOT EXISTS rate_by_window ON rate_windows(bucket)
"""

COLUMNS = {
    'accounts': {'terms': 'BIGINT', 'enabled': 'INTEGER NOT NULL DEFAULT 1'},
    'auth_tokens': {'actor': 'TEXT'},
    'operators': {'display_name': "TEXT NOT NULL DEFAULT ''", 'enabled': 'INTEGER NOT NULL DEFAULT 1'},
    'notices': {'archived': 'INTEGER NOT NULL DEFAULT 0'},
    'reviews': {
        'status': "TEXT NOT NULL DEFAULT 'pending'",
        'submitted_at': 'BIGINT', 'decided_at': 'BIGINT', 'decision': 'TEXT',
    },
}

LEGACY_FOREIGN_KEYS = {
    'guests': [('s', 'sessions(s)'), ('s,ref', 'guests(s,id)')],
    'visits': [('s,guest', 'guests(s,id)')],
    'ledger': [('s,guest', 'guests(s,id)')],
    'accounts': [('s,guest', 'guests(s,id)')],
    'payments': [('s,guest', 'guests(s,id)')],
    'reviews': [('s,guest', 'guests(s,id)')],
    'referral_codes': [('s,guest', 'guests(s,id)')],
    'referral_settings': [('s', 'sessions(s)')],
    'notices': [('s', 'sessions(s)')],
    'auth_tokens': [('workspace', 'sessions(s)')],
}


class Connection:
    def __init__(self, connection, postgres):
        self.connection = connection
        self.postgres = postgres

    def execute(self, query, args=()):
        if self.postgres:
            if args:
                return self.connection.execute(query.replace('%', '%%').replace('?', '%s'), args)
            return self.connection.execute(query)
        return self.connection.execute(query, args)

    def lock(self, workspace):
        if self.postgres:
            self.execute('SELECT pg_advisory_xact_lock(hashtextextended(?, 0))', (workspace,))


SCHEMA_REVISION = '5.3'


class Store:
    def __init__(self, url=None, path='humanos.db', *, cloud=False, schema=None):
        if cloud and not url:
            raise RuntimeError('Для запуска на Render необходим DATABASE_URL')
        if schema is not None and not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', schema):
            raise ValueError('Некорректная тестовая схема')
        self.url = url
        self.path = path
        self.cloud = cloud
        self.schema = schema

    @classmethod
    def from_env(cls):
        return cls(os.getenv('DATABASE_URL'), os.getenv('DB', 'humanos.db'), cloud=os.getenv('RENDER') == 'true')

    @contextmanager
    def transaction(self, *, write=False, health=False):
        if self.url:
            import psycopg
            from psycopg.conninfo import conninfo_to_dict
            from psycopg.rows import dict_row

            mode = conninfo_to_dict(self.url).get('sslmode', 'require')
            if self.cloud and mode not in {'require', 'verify-ca', 'verify-full'}:
                raise RuntimeError('Для PostgreSQL на Render требуется SSL')
            with psycopg.connect(
                self.url, sslmode=mode, connect_timeout=3 if health else 5,
                prepare_threshold=None, row_factory=dict_row,
            ) as raw:
                c = Connection(raw, True)
                c.execute("SET LOCAL statement_timeout = '2s'" if health else "SET LOCAL statement_timeout = '10s'")
                if self.schema:
                    c.execute(f'SET LOCAL search_path TO "{self.schema}"')
                yield c
            return

        raw = sqlite3.connect(self.path, timeout=1 if health else 10)
        raw.row_factory = sqlite3.Row
        try:
            raw.execute('PRAGMA foreign_keys = ON')
            raw.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            with raw:
                yield Connection(raw, False)
        finally:
            raw.close()

    def schema_ready(self):
        with self.transaction(health=True) as c:
            return bool(c.execute('SELECT 1 FROM app_meta WHERE key=?', (SCHEMA_REVISION,)).fetchone())

    def migrate(self):
        with self.transaction(write=True) as c:
            c.lock('humanos:migrations')
            legacy = {
                table for table in LEGACY_FOREIGN_KEYS if table_columns(c, table)
            }
            for statement in SCHEMA.split(';'):
                if statement.strip():
                    c.execute(statement)
            c.execute("""
                INSERT INTO demo_activity(s,seen)
                SELECT s,? FROM sessions WHERE demo=1 AND s<>'club' ON CONFLICT DO NOTHING
            """, (int(time.time()),))
            c.execute("INSERT INTO app_meta VALUES('rate-secret',?) ON CONFLICT DO NOTHING",
                      (secrets.token_hex(32),))
            c.execute("INSERT INTO app_meta VALUES(?, 'applied') ON CONFLICT DO NOTHING", (SCHEMA_REVISION,))
            if c.execute("SELECT value FROM app_meta WHERE key='5.0'").fetchone():
                return
            for table, columns in COLUMNS.items():
                existing = table_columns(c, table)
                for name, definition in columns.items():
                    if name not in existing:
                        c.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
            attach_foreign_keys(c, legacy)
            c.execute("INSERT INTO sessions(s,role,guest,demo) VALUES('club','guest',0,0) ON CONFLICT DO NOTHING")
            c.execute("""
                UPDATE reviews SET status='approved' WHERE EXISTS (
                    SELECT 1 FROM ledger l WHERE l.s=reviews.s AND l.guest=reviews.guest AND l.reason=?
                )
            """, ('Отзыв',))
            missing = c.execute("""
                SELECT g.s,g.id FROM guests g WHERE NOT EXISTS (
                    SELECT 1 FROM referral_codes r WHERE r.s=g.s AND r.guest=g.id
                ) OR NOT EXISTS (
                    SELECT 1 FROM member_cards m WHERE m.s=g.s AND m.guest=g.id
                )
            """).fetchall()
            for person in missing:
                ensure_identity_codes(c, person['s'], person['id'])
            c.execute("INSERT INTO app_meta VALUES('5.0', 'applied')")


def table_columns(c, table):
    if c.postgres:
        result = c.execute("""
            SELECT column_name AS name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name=?
        """, (table,))
    else:
        result = c.execute(f'PRAGMA table_info({table})')
    return {row['name'] for row in result}


def attach_foreign_keys(c, legacy):
    for table in sorted(legacy):
        for index, (keys, reference) in enumerate(LEGACY_FOREIGN_KEYS[table]):
            label = f'h5_{table}_fk_{index}'
            if c.postgres:
                c.execute(f'ALTER TABLE {table} ADD CONSTRAINT {label} FOREIGN KEY ({keys}) REFERENCES {reference} NOT VALID')
                continue
            # Existing SQLite tables cannot gain a foreign key without a table rebuild.
            parent, fields = reference[:-1].split('(')
            pairs = list(zip(keys.split(','), fields.split(',')))
            has_keys = ' AND '.join(f'NEW.{key} IS NOT NULL' for key, _ in pairs)
            match = ' AND '.join(f'p.{field}=NEW.{key}' for key, field in pairs)
            for op, suffix in (('INSERT', 'add'), (f'UPDATE OF {keys}', 'edit')):
                c.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS {label}_{suffix} BEFORE {op} ON {table}
                    WHEN {has_keys} AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {match})
                    BEGIN SELECT RAISE(ABORT, 'Missing related record'); END
                """)


def ensure_identity_codes(c, workspace, guest):
    create_unique_code(c, 'referral_codes', workspace, guest,
                       lambda: ''.join(secrets.choice(REFERRAL_ALPHABET) for _ in range(6)))
    create_unique_code(c, 'member_cards', workspace, guest, lambda: secrets.token_urlsafe(24))


def create_unique_code(c, table, workspace, guest, generate):
    if table not in ('referral_codes', 'member_cards'):
        raise ValueError('Unknown identity code table')
    for _ in range(24):
        existing = c.execute(f'SELECT code FROM {table} WHERE s=? AND guest=?', (workspace, guest)).fetchone()
        if existing:
            return existing['code']
        result = c.execute(f'INSERT INTO {table}(s,guest,code) VALUES(?,?,?) ON CONFLICT DO NOTHING',
                           (workspace, guest, generate()))
        if result.rowcount:
            return
    raise RuntimeError('Не удалось создать уникальный код')


def main():
    if not os.getenv('DATABASE_URL'):
        print('Укажите DATABASE_URL для отдельного запуска миграций PostgreSQL.', file=sys.stderr)
        return 1
    try:
        Store.from_env().migrate()
    except Exception as exc:
        print(f'Миграция завершилась ошибкой ({type(exc).__name__}). Проверьте подключения и права роли.', file=sys.stderr)
        return 1
    print(f'Схема HumanOS {SCHEMA_REVISION} готова.')
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
