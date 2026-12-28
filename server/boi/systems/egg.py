"""Easter Egg (Magic_egg.UI): ten knocks a day, one egg a day, Lucky Points for prizes.

22112 S>C u32 lucky points, u32 knocks today (of 10), u32 eggs opened (of 20), 3 x u32 [not read], u32 days left, u8 1 = after a knock
      (0x7B4790, texts eUI_MagicEgg_Str0-3); it opens the window
22113 C>S knock;  22114 S>C u8 ok, 8 bytes [not read], u32 points won
From the texts: 10 knocks a day, a small amount of coins each, 20 eggs earn Nielder's Deity (g_configures MagicItem0 = 21153), the
Easter Egg item (63756) opens the window, the Easter Egg in Atlantis exchanges the points. Own values: the numbers below."""
import random
import time

from .. import attrs as A
from .. import npcs
from ..bags import uses
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

EGG, BADGE, NPCS = 63756, 21153, (1198, 2301)
KNOCKS, EGGS, DAYS = 10, 20, 90
FEE, POINTS = 500, (1, 10)
OPENED = [(2, 2), (59838, 1), (2223, 2), (51801, 2), (59141, 1), (63359, 1)]           # one of these for every opened egg
EXCHANGE = [(50, 59837, 1), (100, 2223, 3), (150, 59839, 1), (300, 59840, 1), (800, 62070, 1)]      # points, item, count


def state(p):
    today = time.strftime('%Y-%m-%d')
    d = p.vars.setdefault('egg', {'points': 0, 'eggs': 0, 'day': today, 'knocks': 0, 'start': int(time.time()), 'badge': False})
    if d['day'] != today:
        d.update(day=today, knocks=0)
    return d


def show(p, knocked=False):
    d = state(p)
    left = max(0, DAYS - int((time.time() - d['start']) // 86400))
    p.send(Writer(22112).u32(d['points']).u32(d['knocks']).u32(d['eggs']).u32(0).u32(0).u32(0).u32(left).u8(1 if knocked else 0).build())


@uses
def egg(world, p, it, info, target):
    if info.id != EGG:
        return False
    show(p)
    return True


@on(22113)
def knock(world, p, pkt):
    d, points = state(p), 0
    owns = world.bags.count(p, EGG) or any(p.map.npcs[e].npc_id in NPCS and p.distance(p.map.npcs[e]) < 20 for e in p.map.npcs)
    if owns and d['knocks'] < KNOCKS and d['eggs'] < EGGS + 1 and world.events.add(p, A.COINS, -FEE):
        points = random.randint(*POINTS)
        d['points'] += points
        d['knocks'] += 1
        if d['knocks'] == KNOCKS:
            d['eggs'] += 1
            item, n = random.choice(OPENED)
            world.bags.give_new(p, item, n)
    p.send(Writer(22114).u8(1 if points else 0).raw(bytes(8)).u32(points).build())
    show(p, bool(points))


def options(world, p, npc):
    if npc.npc_id not in NPCS:
        return []
    d = state(p)
    out = [('Crack the egg', lambda: show(p))]
    if d['eggs'] >= EGGS and not d['badge']:
        out.append(('Receive the badge for %d eggs' % EGGS, lambda: badge(world, p)))
    for cost, item, n in EXCHANGE:
        out.append(('%s x%d for %d Lucky Points' % (DATA.item(item).name.strip(), n, cost), lambda c=cost, i=item, k=n: exchange(world, p, c, i, k)))
    return out


def badge(world, p):
    if not state(p)['badge'] and world.bags.give_new(p, BADGE, 1):
        state(p)['badge'] = True


def exchange(world, p, cost, item, n):
    if state(p)['points'] < cost:
        return text(p, 'You have %d Lucky Points, this costs %d.' % (state(p)['points'], cost))
    if world.bags.give_new(p, item, n):
        state(p)['points'] -= cost
        text(p, '%d Lucky Points left.' % state(p)['points'])


def setup(world):
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
