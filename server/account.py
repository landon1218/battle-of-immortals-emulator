"""Account tool: python account.py add NAME PASSWORD | register [--stdin] NAME [PASSWORD] | gm NAME LEVEL | ban NAME | unban NAME | list
With --config FILE as the first two arguments the accounts of that configuration are used."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from boi.db import Database
from boi.gnet import account_key
from main import load_config

config = os.path.join(HERE, 'config.json')
if sys.argv[1:2] == ['--config'] and len(sys.argv) > 2:
    config = sys.argv[2]
    del sys.argv[1:3]
db = Database(os.path.join(HERE, load_config(config)['database']))
cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ''), sys.argv[2:]
if cmd == 'register' and (len(args) == 2 or (len(args) == 2 and args[0] == '--stdin')):
    if args[0] == '--stdin':
        name = args[1].strip()
        pw = sys.stdin.readline().rstrip('\r\n')
    else:
        name, pw = args[0].strip(), args[1]
    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,20}', name):
        print('Username must be 3-20 letters, numbers, dots, hyphens, or underscores.')
        sys.exit(1)
    if not (6 <= len(pw) <= 32) or any(ord(c) < 32 or ord(c) > 126 for c in pw):
        print('Password must be 6-32 printable ASCII characters.')
        sys.exit(1)
    if db.account(name):
        print('Account name is already taken.')
        sys.exit(2)
    db.add_account(name, account_key(name, pw), gm=0)
    print('Account created.')
elif cmd == 'add' and len(args) == 2:
    if db.account(args[0]):
        db.set_account(args[0], login_key=account_key(*args))
        print('password changed')
    else:
        db.add_account(args[0], account_key(*args))
        print('account created')
elif cmd == 'gm' and len(args) == 2 and db.account(args[0]):
    db.set_account(args[0], gm=int(args[1]))
    print('ok')
elif cmd in ('ban', 'unban') and len(args) == 1 and db.account(args[0]):
    db.set_account(args[0], banned=int(cmd == 'ban'))
    print('ok')
elif cmd == 'list':
    for r in db.con.execute('SELECT a.id, a.name, a.gm, a.banned, a.login_key IS NULL AS nopw, COUNT(r.id) AS n FROM accounts a LEFT JOIN roles r ON r.account_id=a.id GROUP BY a.id'):
        print(r['id'], r['name'], 'gm %d' % r['gm'], '%d roles' % r['n'], 'banned' if r['banned'] else '', 'no password (open login)' if r['nopw'] else '')
else:
    sys.exit(__doc__)
