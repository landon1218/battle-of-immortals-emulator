"""SQLite storage. Role state that is only read by its owner lives in one JSON column."""
import json
import sqlite3
import time

SCHEMA = '''
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, login_key BLOB,
  gm INTEGER NOT NULL DEFAULT 0, banned INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS roles(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id), name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  profession INTEGER NOT NULL, sex INTEGER NOT NULL, level INTEGER NOT NULL DEFAULT 1, delete_at INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, state TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS roles_account ON roles(account_id);
CREATE TABLE IF NOT EXISTS world(key TEXT PRIMARY KEY, value TEXT NOT NULL);
'''
FIRST_ROLE_ID = 10001


class Database:
    def __init__(self, path):
        self.con = sqlite3.connect(path, timeout=15.0)
        self.con.row_factory = sqlite3.Row
        self.con.execute('PRAGMA busy_timeout=15000')
        self.con.execute('PRAGMA journal_mode=WAL')
        self.con.execute('PRAGMA synchronous=NORMAL')
        self.con.execute('PRAGMA cache_size=-262144')
        self.con.execute('PRAGMA temp_store=MEMORY')
        self.con.execute('PRAGMA mmap_size=268435456')
        self.con.executescript(SCHEMA)
        if not self.con.execute("SELECT 1 FROM sqlite_sequence WHERE name='roles'").fetchone():
            self.con.execute("INSERT INTO sqlite_sequence(name, seq) VALUES('roles', ?)", (FIRST_ROLE_ID - 1,))
        self.con.commit()

    # accounts
    def account(self, name):
        return self.con.execute('SELECT * FROM accounts WHERE name=?', (name,)).fetchone()

    def all_accounts(self):
        return [dict(r) for r in self.con.execute('SELECT id, name, gm, banned, created FROM accounts ORDER BY id')]

    def delete_role(self, role_id):
        with self.con:
            self.con.execute('DELETE FROM roles WHERE id=?', (role_id,))

    def add_account(self, name, login_key, gm=0):
        with self.con:
            self.con.execute('INSERT INTO accounts(name, login_key, gm, created) VALUES(?,?,?,?)', (name, login_key, gm, int(time.time())))
        return self.account(name)

    def set_account(self, name, **fields):
        assert set(fields) <= {'login_key', 'gm', 'banned'}
        with self.con:
            for k, v in fields.items():
                self.con.execute('UPDATE accounts SET %s=? WHERE name=?' % k, (v, name))

    # roles
    def roles(self, account_id):
        self.purge_deleted()
        return [self._role(r) for r in self.con.execute('SELECT * FROM roles WHERE account_id=? ORDER BY id', (account_id,))]

    def role(self, role_id):
        r = self.con.execute('SELECT * FROM roles WHERE id=?', (role_id,)).fetchone()
        return self._role(r) if r else None

    def role_by_name(self, name):
        r = self.con.execute('SELECT * FROM roles WHERE name=?', (name,)).fetchone()
        return self._role(r) if r else None

    def all_roles(self):
        return map(self._role, self.con.execute('SELECT * FROM roles'))

    @staticmethod
    def _role(r):
        d = dict(r)
        d['state'] = json.loads(d['state'])
        return d

    def name_taken(self, name):
        return self.con.execute('SELECT 1 FROM roles WHERE name=?', (name,)).fetchone() is not None

    def add_role(self, account_id, name, profession, sex, state):
        with self.con:
            cur = self.con.execute('INSERT INTO roles(account_id, name, profession, sex, created, state) VALUES(?,?,?,?,?,?)',
                                   (account_id, name, profession, sex, int(time.time()), json.dumps(state)))
        return self.role(cur.lastrowid)

    def save_roles(self, *roles):
        """Several roles in one transaction, so trades cannot be half saved."""
        with self.con:
            for r in roles:
                self.con.execute('UPDATE roles SET name=?, profession=?, sex=?, level=?, state=? WHERE id=?',
                                 (r['name'], r['profession'], r['sex'], r['level'], json.dumps(r['state']), r['id']))

    def set_delete_at(self, role_id, when):
        with self.con:
            self.con.execute('UPDATE roles SET delete_at=? WHERE id=?', (when, role_id))

    def purge_deleted(self):
        with self.con:
            self.con.execute('DELETE FROM roles WHERE delete_at<>0 AND delete_at<=?', (int(time.time()),))

    # shared state (guilds, mail, auctions ...)
    def load(self, key, default=None):
        r = self.con.execute('SELECT value FROM world WHERE key=?', (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def store(self, key, value):
        with self.con:
            self.con.execute('INSERT INTO world(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value)))

    def close(self):
        self.con.close()
