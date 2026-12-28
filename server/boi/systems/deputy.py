"""The Nether Butterfly (Soul_Deputy_Main.UI, Soul_Deputy_Choose.UI): it gathers EXP while its owner is away; a friend can look after it.

This client draws the windows and reads the packets but has no button that opens them, so the feature was never finished. The amounts below are ours.
  21802 C>S feed;  21804 C>S u32 friend asked to look after it;  21805 S>C u32 player who asks (box with yes and no) / 21806 C>S u8 yes, u32 player
  21807 C>S u8 1 take it back, 2 collect the EXP;  21808 C>S u8 1 look after it, 2 pause, 3 give it back, u32 owner
  21810 S>C u8 what, u32 owner, record (0x4F6200): 1 show, 3 expired, 4 9 12 mine changed, 8 friend not online, 10 friend said no, 11 no answer, 13 mine is gone,
        14 16 changed, 18 20 another one is gone, 21 another one arrived
  record, 30 bytes (0x4F4020): +0 u8 level, +1 u8 state (3 = looked after), +10 u32 time left, +18 u32 EXP, +22 u32 most EXP, +26 f32 rate"""
import struct
import time

from .. import attrs as A
from .. import stats
from ..chat import command_
from ..handlers import on
from ..social import text
from ..wire import Writer

SHOW, EXPIRED, MINE, OFFLINE, REFUSED, NO_ANSWER, GONE, CHANGED, OTHER_GONE, ARRIVED = 1, 3, 4, 8, 10, 11, 13, 14, 18, 21
IDLE, HELPED = 1, 3
LEVEL, FEED_COINS, FED, ANSWER = 30, 5000, 24 * 3600, 60          # first level, price and length of a meal, seconds to answer a request
SHARE, HELP_RATE = .05, 1.5                                       # part of the next level in one fed day, rate while a friend helps


def butterfly(p):
    return p.vars.setdefault('butterfly', {'fed': 0, 'exp': 0, 'at': time.time(), 'friend': 0})


def grow(p):
    """Bring the stored EXP up to date."""
    b, now = butterfly(p), time.time()
    span = max(0, min(now, b['fed']) - b['at'])
    b['exp'] = min(most(p), b['exp'] + stats.exp_to_next(p.level) * SHARE * span / FED * rate(b))
    b['at'] = now
    return b


def most(p):
    return int(stats.exp_to_next(p.level) * SHARE * 3)


def rate(b):
    return HELP_RATE if b['friend'] else 1.0


def packet(what, owner):
    b = grow(owner)
    body = struct.pack('<BB8xI4xIIf', min(100, owner.level // 10), HELPED if b['friend'] else IDLE, int(max(0, b['fed'] - time.time()) // 60), int(b['exp']), most(owner), rate(b))
    return Writer(21810).u8(what).u32(owner.eid).raw(body).build()


def feed_allowed(p):
    if p.level < LEVEL:
        text(p, 'The Nether Butterfly comes to you at level %d.' % LEVEL)
    return p.level >= LEVEL


@on(21802)
def feed(world, p, pkt):
    if feed_allowed(p):
        b = grow(p)
        if b['fed'] > time.time():
            return text(p, 'It is not hungry yet.')
        if world.events.add(p, A.COINS, -FEED_COINS):
            b['fed'] = time.time() + FED
            p.send(packet(MINE, p))


@on(21804)
def ask(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if not feed_allowed(p):
        return
    if not q or q is p:
        return p.send(packet(OFFLINE, p))
    if butterfly(p)['friend']:
        return
    q.invites['butterfly'] = (p.eid, time.time() + ANSWER)
    q.send(Writer(21805).u32(p.eid).build())


@on(21806)
def answer(world, p, pkt):
    yes, eid = pkt.get('BI', 0x0C)
    asked, until = p.invites.pop('butterfly', (0, 0))
    q = world.players.get(eid)
    if not q or asked != eid:
        return
    if not yes or time.time() > until:
        return q.send(packet(REFUSED if not yes else NO_ANSWER, q))
    grow(q)['friend'] = p.eid
    q.send(packet(MINE, q))
    p.send(packet(ARRIVED, q))


def release(world, owner):
    b = grow(owner)
    friend, b['friend'] = world.players.get(b['friend']), 0
    owner.send(packet(MINE, owner))
    if friend:
        friend.send(packet(OTHER_GONE, owner))


@on(21807)
def mine(world, p, pkt):
    what, b = pkt.get('B', 0x0C), grow(p)
    if what == 1 and b['friend']:
        release(world, p)
    elif what == 2 and int(b['exp']):
        exp, b['exp'] = int(b['exp']), 0
        world.events.gain_exp(p, exp)
        p.send(packet(MINE, p))


@on(21808)
def others(world, p, pkt):
    what, eid = pkt.get('BI', 0x0C)
    q = world.players.get(eid)
    if q and butterfly(q)['friend'] == p.eid:
        if what == 3:
            release(world, q)
        else:
            p.send(packet(CHANGED, q))


@command_('butterfly', 'butterfly   (send the state of the Nether Butterfly)')
def _show(world, p, args, say):
    p.send(packet(SHOW, p))
