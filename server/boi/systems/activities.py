"""What a character is offered beside fighting: list of events, first steps, presents, returning players, weekly and offline rewards.

  21702 C>S u8 list / 21703 S>C u8 sec, min, hour, day, month, weekday, the same list, u16 n, n x {u32 Activity.slk id, u32 times done}      (0x5E02B0)
  20102 C>S u8 tip, u8 1 = seen (tip 0: tips on or off) / 20103 S>C 39 x u8 the same at login / 20104 C>S show all tips again    (0x6B7AD0)
  20106 S>C u8 gift, 5 bytes, u32 wait, u8 count, u32 item: the next newcomer gift / 20105 C>S the wait is over / 20107 C>S u8 gift, take it / 20108 S>C u8 ok   (0x7FBD30)
  20109 S>C 2 x u8 taken, 2 x u32 item: presents of the event list (the client shows them from level 30) / 20110 C>S u32 item / 20111 S>C u8 ok, u32 item   (0x83A040)
  20112 S>C u8 open the window, u8 show the button / 20113 C>S status / 20114 S>C u16 n, n x u32 can be taken; u16 n, n x u32 taken / 20115 C>S u16 id / 20116 S>C u8 ok, u16 id
  24353 C>S expedition rewards opened, 24352 C>S u32 id / 24354 S>C u16 n, n x u32 id, u16 n, n x u8 progress (FF = taken)     (0x871280)
  24303 S>C u8 show, u64 EXP, u64 exalted EXP, 3 x u16 quest: Odin's Blessing / 24302, 24304 C>S u8 (0-2 which button) / 24305 S>C taken     (0x84DC60)
  14010 C>S start Combat Aid / 14011 S>C u8 ok;  14012 C>S stop / 14013 S>C stopped. The client fights by itself."""
import datetime
import time

from .. import attrs as A
from .. import session
from ..bags import MAX_SIZE, uses
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

DAY = 86400
WISDOM, LOVE_MATCH, BOI_QUIZ = 45, 87, 91           # Activity.slk ids counted by code
TIPS = 39
# Newcomer gifts in this order: (gift, seconds to wait, item, count). Gifts and the last two waits are from the texts eClient_En_*; the first two waits are ours.
GIFTS = ((2, 300, 0, 0), (1, 300, 6319, 1), (3, 600, 6319, 1), (4, 1200, 36532, 1))
GIFT_LEVEL = 30                                     # own value: characters above it get no more
BAG_SLOTS = 5                                       # "5 extra slots in your bag"
PRESENT_LEVEL, PRESENTS = 30, (60060, 44505)        # level from the client; which two items were given is ours: Beginner Gift, Platinum Noble Trial Set
# Returning players: 30 days away is the first step in the texts of the "Returning Player" items. How long the offer stays is ours.
AWAY, OFFER = 30 * DAY, 30 * DAY
# ComeBack.slk as the running client holds it (0x1649150): id -> (rewards, quests of which one has to be finished)
COMEBACK = {2: ([(59082, 1)], ()), 3: ([(6623, 6), (6624, 6)], (1572, 1573, 1574, 1575, 1619, 1597, 1598, 1621, 1599)),
            4: ([(59075, 1), (6623, 1), (6624, 1)], (1563, 1564, 1565, 1566, 1605, 1606, 1607, 1608, 1609)),
            5: ([(59075, 1), (6623, 1), (6624, 1)], (1601, 1620, 1603, 1604, 1567, 1568, 1569, 1570, 1571)),
            6: ([(59075, 1), (6623, 1), (6624, 1)], (1610, 1611, 1612, 1613, 1614, 1615, 1616, 1617, 1618)),
            7: ([(59075, 1), (6623, 1), (6624, 1)], (26, 36, 46, 58, 2533, 2535, 2536, 2537))}
INVITATIONS = (59073, 59082)                        # "Used to get Return of the Warriors quests"
# Expedition rewards, again from the running client (map at 0x165AD18): id -> (level, exalted level, times a week, items, dungeon keys)
EXPEDITIONS = {101: (101, 0, 1, (44518, 44520), ('pangaea',)), 103: (120, 20, 1, (44519,), ('coast',)),
               105: (120, 25, 1, (44588,), ('fae',)), 106: (20, 0, 2, (44521,), ('trials',))}
TAKEN = 0xFF
BLESSING_AFTER, BLESSING_FULL = DAY, 3 * DAY        # "after they have been logged out for a full day"; the full amount after three days is ours
BLESSING_QUESTS = (1872, 1873, 1874)                # Fallen Darkness, Dragon Island, Cavern of Trials
BLESSING_DUNGEONS = {'darkness': 1872, 'dragonisle': 1873, 'trials': 1874}


def day():
    return datetime.date.today().isoformat()


def week():
    return time.strftime('%G-%V')


def state(p):
    s = p.vars.setdefault('activities', {})
    if s.get('day') != day():
        s.update(day=day(), done={})
    if s.get('week') != week():
        s.update(week=week(), expeditions={})
    return s


# -- list of events
def count(p, activity):
    d = state(p)['done']
    d[str(activity)] = d.get(str(activity), 0) + 1


def quest_done(p, q):
    """A daily quest of an event NPC counts for this event."""
    if q.repeat:
        for r in DATA.rows('Activity'):
            if int(r[9] or 0) and int(r[9]) in (q.accept_npc, q.finish_npc):
                count(p, int(r[0]))


def record(p, pkt):
    """Answer of 21702. session.activity_record calls it for characters in the world."""
    t, kind = time.localtime(), pkt.get('B', 0x0C)
    w = Writer(21703).u8(t.tm_sec).u8(t.tm_min).u8(t.tm_hour).u8(t.tm_mday).u8(t.tm_mon).u8(t.tm_wday).u8(kind if kind < 5 else 5)
    done = state(p)['done']
    rows = [int(r[0]) for r in DATA.rows('Activity') if int(r[0])]
    w.u16(len(rows))
    for i in rows:
        w.u32(i).u32(done.get(str(i), 0))
    return w.build()


session.RECORD.append(record)


# -- tips
def tips(p):
    return p.vars.setdefault('tips', [1] + [0] * (TIPS - 1))


@on(20102)
def tip_seen(world, p, pkt):
    n, v = pkt.get('BB', 0x0C)
    if n < TIPS:
        tips(p)[n] = v


@on(20104)
def tips_again(world, p, pkt):
    p.vars['tips'] = [1] + [0] * (TIPS - 1)


# -- newcomer gifts
def offer_gift(p):
    s = p.vars.setdefault('gifts', {'next': 0})
    if s['next'] >= len(GIFTS) or p.level >= GIFT_LEVEL:
        return
    gift, wait, item, n = GIFTS[s['next']]
    s.setdefault('ready', time.time() + wait)
    if s['ready'] > time.time() + wait:
        s['ready'] = time.time() + wait
    left = max(3, round(s['ready'] - time.time()))             # from 0 the client counts on below zero ("71582788 min") and never asks
    p.send(Writer(20106).u8(gift).raw(bytes(5)).u32(left).u8(n).u32(item).build())


@on(20105)
def wait_over(world, p, pkt):
    """Nothing to say: the gift itself is asked for with 20107."""


@on(20107)
def take_gift(world, p, pkt):
    s, gift = p.vars.get('gifts', {'next': 99}), pkt.get('B', 0x0C)
    if s['next'] >= len(GIFTS) or GIFTS[s['next']][0] != gift or time.time() < s.get('ready', 0) - 3:
        return p.send(Writer(20108).u8(0).build())
    _, _, item, n = GIFTS[s['next']]
    if gift == 2:
        if p.bag_sizes[0] < MAX_SIZE:
            p.bag_sizes[0] += BAG_SLOTS
            p.send(Writer(1288).u16(0).u8(0).u8(p.bag_sizes[0]).build())
    elif not world.bags.give_new(p, item, n):
        return p.send(Writer(20108).u8(0).build())
    s['next'] += 1
    s.pop('ready', None)
    p.send(Writer(20108).u8(1).build())
    offer_gift(p)


# -- presents of the event list
def show_presents(p):
    if p.level >= PRESENT_LEVEL:
        got = p.vars.setdefault('presents', [])
        p.send(Writer(20109).u8(PRESENTS[0] in got).u8(PRESENTS[1] in got).u32(PRESENTS[0]).u32(PRESENTS[1]).build())


@on(20110)
def present(world, p, pkt):
    item, got = pkt.get('I', 0x0C), p.vars.setdefault('presents', [])
    ok = p.level >= PRESENT_LEVEL and item in PRESENTS and item not in got and world.bags.give_new(p, item, 1)
    if ok:
        got.append(item)
    p.send(Writer(20111).u8(bool(ok)).u32(item).build())


# -- returning players
def comeback(p):
    c = p.vars.get('comeback')
    return c if c and time.time() < c['at'] + OFFER else None


def comeback_ready(p, i, c):
    quests = COMEBACK[i][1]
    return i not in c['taken'] and (not quests or any(p.quests_done.get(q, (0, 0))[1] >= c['at'] for q in quests))


@on(20113)
def comeback_status(world, p, pkt):
    c = comeback(p) or {'taken': [], 'at': 1 << 60}
    ready = [i for i in COMEBACK if comeback(p) and comeback_ready(p, i, c)]
    w = Writer(20114).u16(len(ready)).put('%dI' % len(ready), *ready)
    p.send(w.u16(len(c['taken'])).put('%dI' % len(c['taken']), *c['taken']).build())


@on(20115)
def comeback_award(world, p, pkt):
    i, c = pkt.get('H', 0x0C), comeback(p)
    ok = bool(c) and i in COMEBACK and comeback_ready(p, i, c) and world.bags.fits(p, COMEBACK[i][0])
    if ok:
        c['taken'].append(i)
        for item, n in COMEBACK[i][0]:
            world.bags.give_new(p, item, n)
    p.send(Writer(20116).u8(ok).u16(i).build())


@uses
def invitation(world, p, it, info, target):
    """The invitations give the quests of the return list that fit the level."""
    if info.id not in INVITATIONS:
        return False
    got = 0
    for _, quests in COMEBACK.values():
        for i in quests:
            q = world.quests.all.get(i)
            if q and not q.accept_npc and not world.quests.refusal(p, q):
                got += world.quests.accept(p, q) == 0
                break
    if not got:
        text(p, 'There is no Return of the Warriors quest for your level.')
        return False
    return bool(world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]))


# -- expedition rewards
def expeditions(p):
    e = state(p)['expeditions']
    return {i: e.get(str(i), 0) for i in EXPEDITIONS}


@on(24353)
def show_expeditions(world, p, pkt):
    e = expeditions(p)
    p.send(Writer(24354).u16(len(e)).put('%dI' % len(e), *e).u16(len(e)).put('%dB' % len(e), *e.values()).build())


@on(24352)
def take_expedition(world, p, pkt):
    i = pkt.get('I', 0x0C)
    if i in EXPEDITIONS:
        level, field, need, items, _ = EXPEDITIONS[i]
        if expeditions(p)[i] == need and p.level >= level and p.field_level >= field and world.bags.fits(p, [(x, 1) for x in items]):
            state(p)['expeditions'][str(i)] = TAKEN
            for x in items:
                world.bags.give_new(p, x, 1)
    show_expeditions(world, p, pkt)


def dungeon_done(p, key, mode):
    e = state(p)['expeditions']
    for i, (_, _, need, _, keys) in EXPEDITIONS.items():
        if key in keys and e.get(str(i), 0) < need:
            e[str(i)] = e.get(str(i), 0) + 1
    seen = p.vars.setdefault('blessing', {}).setdefault('dungeons', [])
    if key in BLESSING_DUNGEONS and key not in seen:
        seen.append(key)                            # "The player must have participated in the instance previously"


# -- Odin's Blessing: EXP for days without playing
def most(p):
    """(EXP, exalted EXP) a character of this level can collect, CompensateExp.slk"""
    for level, field, exp, field_exp in ([int(c or 0) for c in r[:4]] for r in DATA.rows('CompensateExp')):
        if p.field_level and field == p.field_level or not p.field_level and level == p.level and level:
            return exp, field_exp
    return 0, 0


def bless(world, p, away):
    b = p.vars.setdefault('blessing', {})
    if away >= BLESSING_AFTER:
        part = min(1.0, away / BLESSING_FULL)
        limit = most(p)
        b['exp'], b['field'] = (min(m, int(b.get(k, 0) + m * part)) for m, k in zip(limit, ('exp', 'field')))
        b['quests'] = [BLESSING_DUNGEONS[k] for k in b.get('dungeons', ())]
        if b['exp'] or b['field']:
            show_blessing(p, True)


def show_blessing(p, window):
    b = p.vars.get('blessing', {})
    quests = [q if q in b.get('quests', ()) else 0 for q in BLESSING_QUESTS]
    p.send(Writer(24303).u8(window).u64(b.get('exp', 0)).u64(b.get('field', 0)).put('3H', *quests).build())


@on(24302)
def ask_blessing(world, p, pkt):
    show_blessing(p, True)


@on(24304)
def take_blessing(world, p, pkt):
    """Three buttons: half for free, all for coins, half as much again for ZEN. The prices are ours, the client shows none."""
    b, how = p.vars.get('blessing', {}), pkt.get('B', 0x0C)
    if not b.get('exp') and not b.get('field') or how > 2:
        return
    share, attr, price = ((.5, A.COINS, 0), (1, A.COINS, p.level * 1000), (1.5, A.ZEN, 20))[how]
    if not world.events.add(p, attr, -price):
        return text(p, 'You do not have enough %s.' % ('ZEN' if attr == A.ZEN else 'coins'))
    from . import field_level
    exp = int(b.get('exp', 0) * share)
    field_exp = int(b.get('field', 0) * share)
    b['exp'] = b['field'] = 0
    if exp:
        world.events.gain_exp(p, exp)
    if field_exp:
        field_level.gain(world, p, field_exp)
    p.send(Writer(24305).build())


# -- Combat Aid
@on(14010)
def aid_on(world, p, pkt):
    ok = not p.dead and not p.riding
    p.aid = ok
    p.send(Writer(14011, p.eid).u8(ok).build())
    if ok:
        p.map.broadcast(p, Writer(14011, p.eid).u8(1).build(), include_self=False)


@on(14012)
def aid_off(world, p, pkt):
    p.aid = False
    p.map.broadcast(p, Writer(14013, p.eid).build())


# -- login
def begin(world, p):
    now = time.time()
    seen, p.vars['seen'] = p.vars.get('seen', now), now
    p.send(Writer(20103).put('%dB' % TIPS, *tips(p)).build())
    offer_gift(p)
    show_presents(p)
    if now - seen >= AWAY:
        p.vars['comeback'] = {'at': int(now), 'taken': []}
        p.send(Writer(20112).u8(1).u8(1).build())
    elif comeback(p):
        p.send(Writer(20112).u8(0).u8(1).build())
    bless(world, p, now - seen)


def leave(world, p):
    p.vars['seen'] = time.time()


def setup(world):
    world.listen('login', lambda p: begin(world, p))
    world.listen('leave', lambda p: leave(world, p))
    world.listen('quest', quest_done)
    world.listen('dungeon', dungeon_done)
    world.listen('level', lambda p: p.level >= PRESENT_LEVEL and 'presents' not in p.vars and show_presents(p))
