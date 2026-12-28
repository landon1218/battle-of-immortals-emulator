"""Double EXP time: 300 free minutes a week (balloon_ActiveDoubleExperience) plus what stones add.

11019 {u8 1 = only ask, u8 1 = start / 0 = pause} -> 11020 {u16 0, u32 state, u32 seconds from stones, u32 free seconds},
states from 0x715D40: 0 running, 1 paused, 2 stone time used up, 3 all used up, 4 new amounts."""
import re
import time

from . import packets as P
from .bags import uses
from .handlers import on
from .wire import Writer

FREE = 300 * 60
BONUS = []             # fn(player) -> share of EXP added by other systems, .1 = 10 %
RUNNING, PAUSED, OVER, AMOUNTS = 0, 1, 3, 4
RESEND = 60


def account(p):
    d = p.vars.setdefault('double', {'week': '', 'free': 0, 'extra': 0, 'on': False})
    week = time.strftime('%G-%V')
    if d['week'] != week:
        d.update(week=week, free=FREE)
    return d


def show(p, state=None):
    d = account(p)
    state = (RUNNING if d['on'] else PAUSED) if state is None else state
    p.send(Writer(11020).u16(0).u32(state).u32(int(d['extra'])).u32(int(d['free'])).build())


def factor(p):
    return (2 if p.vars.get('double', {}).get('on') else 1) + sum(f(p) for f in BONUS)


def tick(world, now):
    for p in list(world.players.values()):
        d = p.vars.get('double')
        if not d or not d['on']:
            continue
        step = min(5, now - d.get('at', now))
        d['at'] = now
        kind = 'free' if d['free'] > 0 else 'extra'
        minute = int(d[kind]) // RESEND
        d[kind] = max(0, d[kind] - step)
        if d['free'] + d['extra'] <= 0:
            d['on'] = False
            show(p, OVER)
        elif int(d[kind]) // RESEND != minute:
            show(p, AMOUNTS)


def login(p):
    account(p).update({'on': False})             # the client starts paused as well
    show(p)


def setup(world):
    world.listen('tick', lambda now: tick(world, now))
    world.listen('login', login)


@on(11019)
def switch(world, p, pkt):
    ask, start = pkt.get('BB', 0x0C)
    d = account(p)
    if not ask:
        d['on'] = bool(start) and d['free'] + d['extra'] > 0
        d['at'] = time.monotonic()
    show(p)


@uses
def stone(world, p, it, info, target):
    """Double EXP Stone and Orb: one hour, Crystal: half an hour (item texts)."""
    if not re.match(r'(Double EXP (Stone|Orb)|Crystal of Double EXP)( \(Bound\))?$', info.name):
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    account(p)['extra'] += 1800 if info.name.startswith('Crystal') else 3600
    show(p, AMOUNTS if account(p)['on'] else PAUSED)
    p.send(P.system_text('Double EXP time added.'))
    return True
