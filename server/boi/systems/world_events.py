"""Events of the open world: attacks at fixed hours, gathering feasts, treasure digging, and the daily offerings.

From Activity.slk come names, hours, lengths, places, levels and the prizes shown (REWARDS). The rest was server script and is ours: how many
monsters, chests and shards appear, odds, EXP shares and daily limits (constants below)."""
import datetime
import random
import time

from .. import attrs as A
from .. import events, npcs, stats
from ..bags import uses
from ..chat import announce, command_
from ..data import DATA
from ..social import text
from . import dungeons, field_level

# prizes of the activity window: item id -> weight
REWARDS = {'loki': {63358: 5, 10: 6, 64246: 4, 64247: 2, 64248: 1}, 'nexus': {59838: 5, 64245: 5, 59839: 2, 10: 4},
           'bounty': {2311: 4, 2312: 2, 2126: 5, 2121: 3, 59840: 1, 2125: 1}, 'ruins': {64245: 6, 10: 6, 62502: 1, 62059: 1, 62545: 1},
           'probe': {64402: 6, 10: 6, 62503: 1, 62528: 1, 62114: 1, 62046: 1}}
LOKI = {90: 32432, 105: 32439, 115: 32445, 120: 32451, 125: 32457}          # Loki, wraith, four generals: six rows per level
SHARDS, SHARDS_LYING, FEAST_MAP = 80, 45, 186
NIGHTLIGHT, NIGHTLIGHT_PRICE = 12840, 5
SEED, SEED_EXP = 63048, .03
SHOVEL, SHOVELS_A_DAY, PROBE, PROBES = 12511, 5, 63392, 5
RUINS = (130, 131, 132, 237)
PROBE_MAPS = (119, 86, 87, 3)                       # Dragon Emperor's Catacomb, Sea of Atlantis, Great Abyss, Aegean North
DREAM_PARTS, DREAM_DUST, DREAM_EXP, DREAMS_A_DAY = (63477, 63478, 63479, 63480), 63481, .02, 5
THOR_STEP, THOR_GOAL = 10, 200                      # materials per offering; offerings until Thor answers
COINS_NODE, CHEST_NODE, LUNAR_CHEST, NEXUS = 30162, 32011, 12047, 12049


def share(p, part):
    """EXP as a share of the player's next level."""
    return int(stats.exp_to_next(p.level) * part)


def prize(key):
    pool = REWARDS[key]
    return random.choices(list(pool), pool.values())[0]


def today(p, key):
    """A counter that starts again every day: [date, n]"""
    d = datetime.date.today().isoformat()
    c = p.vars.setdefault('daily', {}).get(key)
    if not c or c[0] != d:
        c = p.vars['daily'][key] = [d, 0]
    return c


def spots(map_id, n, rng=random):
    places = [s for area in dungeons.route(map_id)[:1] for s in area]
    return [rng.choice(places) for _ in range(n)]


# -- things that happen at a time
class Event:
    key, name, map_id, hour, minutes, weekday = '', '', 0, 0.0, 0, None
    hello = ''

    def __init__(self, world):
        self.world, self.alive = world, []
        self.map = world.map(self.map_id)

    @classmethod
    def due(cls, now):
        """Is it running at this moment?"""
        start = now.replace(hour=int(cls.hour), minute=int(cls.hour % 1 * 60), second=0, microsecond=0)
        return (cls.weekday is None or now.weekday() == cls.weekday) and start <= now < start + datetime.timedelta(minutes=cls.minutes)

    def place(self, monster_id, x, y):
        e = self.map.spawn_group(DATA.monsters[monster_id], *self.map.grid.nearest_free(x, y), 1)[0]
        e.summoned = True
        self.alive.append(e)
        return e

    def begin(self):
        pass

    def tick(self, now):
        self.alive = [e for e in self.alive if e.eid in self.map.monsters]

    def killed(self, p, mo):
        pass

    def end(self):
        for e in self.alive:
            if e.eid in self.map.entities:
                self.map.remove(e)


class Loki(Event):
    key, name, map_id, hour, minutes, weekday = 'loki', "Loki's Scheme", 44, 20.0, 30, 2
    hello = "Loki's generals attack Olympus! Defeat them!"

    def begin(self):
        around = [m.level for m in self.map.monsters.values() if m.row.fights] or [120]
        level = min(LOKI, key=lambda l: abs(l - sum(around) / len(around)))
        first, places = LOKI[level], spots(self.map_id, 5)
        for k, (x, y) in enumerate(places[:4]):
            self.place(first + 2 + k, x, y)
            for _ in range(4):
                self.place(first + 1, x + random.uniform(-6, 6), y + random.uniform(-6, 6))
        if 8 <= datetime.date.today().day <= 14:                   # "on the second Wednesday of every month"
            self.place(first, *places[4])

    def killed(self, p, mo):
        if mo.name.strip() == 'Loki' and random.random() < .1:
            self.world.bags.give_new(p, 62632, 1)
        elif mo.row.rank >= 5 and 'Wraith' not in mo.name:
            self.world.bags.give_new(p, prize('loki'), 1)


class Nexus(Event):
    key, name, map_id, hour, minutes = 'nexus', 'Nexus of Hunger', 537, 20.5, 15
    hello = 'The Nexus of Hunger opens in Sunken Atlantis!'

    def begin(self):
        self.boss = self.place(NEXUS, *dungeons.route(self.map_id)[0][len(dungeons.route(self.map_id)[0]) // 2])

    def killed(self, p, mo):
        if mo is self.boss and self.boss:
            self.boss = None
            for k in range(16):
                self.place(LUNAR_CHEST, mo.x + random.uniform(-14, 14), mo.y + random.uniform(-14, 14))
            for q in self.map.players.values():
                text(q, 'The Nexus of Hunger is closed. Lunar Arc Chests have appeared!')


class Feast(Event):
    key, name, map_id, hour, minutes = 'feast', 'Astral Feast', FEAST_MAP, 20.5, 45
    hello = 'The Astral Feast begins in the Outer Starway! Be the first to collect %d Star Shards.' % SHARDS

    def begin(self):
        self.count, self.winners = {}, []

    def tick(self, now):
        super().tick(now)
        for x, y in spots(self.map_id, max(0, SHARDS_LYING - len(self.alive))):
            self.place(random.randint(41041, 41044), x + random.uniform(-6, 6), y + random.uniform(-6, 6))

    def killed(self, p, mo):
        if mo.name.strip() != 'Star Shard' or p.eid in self.winners:
            return
        n = self.count[p.eid] = self.count.get(p.eid, 0) + 1
        if n < SHARDS:
            return text(p, 'Star Shards: %d of %d' % (n, SHARDS)) if n % 5 == 0 else None
        self.winners.append(p.eid)
        rank = len(self.winners)
        self.world.events.gain_exp(p, share(p, max(.05, .25 - .05 * rank)))
        self.world.events.add(p, A.COINS, 20000 // rank)
        if rank <= 3:
            self.world.bags.give_new(p, (62630, 64508, 64246)[rank - 1], 1)
        announce(self.world, '%s finished the Astral Feast as number %d!' % (p.name, rank))


class Bounty(Event):
    key, name, map_id, hour, minutes, weekday = 'bounty', 'Bountyhunter', 154, 21.0, 120, 4
    hello = 'Bountyhunter: chests and coins appear in Wonderland for 15 minutes, every half hour!'

    def tick(self, now):
        super().tick(now)
        if datetime.datetime.now().minute % 30 < 15 or getattr(self, 'always', False):
            for x, y in spots(self.map_id, max(0, 40 - len(self.alive))):
                self.place(COINS_NODE if random.random() < .75 else CHEST_NODE, x + random.uniform(-5, 5), y + random.uniform(-5, 5))


class Ruins(Event):
    key, name, map_id, hour, minutes = 'ruins', "Quetzalcoatl's Treasure", 132, 14.0, 240
    hello = "The Lost Ruins are open. Dhocky in Atlantis hands out shovels for Quetzalcoatl's Treasure."

    def begin(self):
        rng = random.Random(self.world.quests.day())
        self.hot = {m: rng.choice(spots(m, 1)) for m in RUINS}


class Adventurer(Event):
    key, name, map_id, hour, minutes, weekday = 'probe', 'Great Adventurer', 475, 15.0, 120, 6
    hello = 'Great Adventurer: Lu Chen in Atlantis lends out Treasure Probes until 17:00.'

    @classmethod
    def due(cls, now):
        return 8 <= now.day <= 14 and super().due(now)


EVENTS = {e.key: e for e in (Loki, Nexus, Feast, Bounty, Ruins, Adventurer)}


def running(world, key):
    return world.happening.get(key)


def start(world, key):
    if key in world.happening:                         # one run at a time
        world.happening.pop(key).end()
    e = world.happening[key] = EVENTS[key](world)
    e.begin()
    announce(world, e.hello)
    return e


def stop(world, key):
    e = world.happening.pop(key, None)
    if e:
        e.end()
        announce(world, '%s has ended.' % e.name)


# -- chests and coins (events.NODE_LOOT: monster id -> fn(world, player) -> [(item, count)])
def coins(world, p):
    world.events.add(p, A.COINS, random.randint(20, 60) * p.level)
    return []


events.NODE_LOOT.update({COINS_NODE: coins, CHEST_NODE: lambda w, p: [(prize('bounty'), 1)],
                         LUNAR_CHEST: lambda w, p: [(NIGHTLIGHT, random.randint(1, 3))] + ([(prize('nexus'), 1)] if random.random() < .4 else [])})


# -- digging
@uses
def dig(world, p, it, info, target):
    if info.id == SHOVEL:
        ev = running(world, 'ruins')
        if not ev or p.map_id not in RUINS:
            text(p, "The shovel is for Quetzalcoatl's Ruins, from 14:00 to 18:00.")
            return False
        x, y = ev.hot[p.map_id]
        world.bags.take(p, SHOVEL, 1)
        unearth(world, p, 'ruins', 5 if (p.x - x) ** 2 + (p.y - y) ** 2 < 144 else 1, 55200)
        return True
    if info.id == PROBE:
        return probe(world, p)
    return False


def unearth(world, p, key, luck, guard):
    roll = random.random()
    if roll < .06 * luck:
        item = prize(key)
        world.bags.give_new(p, item, 1)
        text(p, 'You unearthed %s!' % DATA.item(item).name)
    elif roll > .85:
        row = dungeons.scaled(DATA.monsters[guard], p.level, False, 1)
        for m in p.map.spawn_group(row, *p.map.grid.nearest_free(p.x + 2, p.y), 1):
            m.summoned, m.hate = True, {p.eid: 1}
        text(p, 'Something was sleeping here!')
    elif roll > .5:
        world.events.gain_exp(p, share(p, .01))
    else:
        world.events.add(p, A.COINS, random.randint(30, 90) * p.level)


def probe(world, p):
    """Points to a hidden place; digs when the player stands on it. The probe is used up after PROBES finds."""
    s = p.vars.setdefault('probe', {})
    if not s.get('at'):
        m = random.choice(PROBE_MAPS)
        s['at'] = [m, *spots(m, 1)[0]]
        s.setdefault('found', 0)
    m, x, y = s['at']
    if p.map_id != m:
        text(p, 'The probe points to %s.' % DATA.maps[m])
        return False
    d = ((p.x - x) ** 2 + (p.y - y) ** 2) ** .5
    if d > 5:
        way = ('north' if y > p.y + 3 else 'south' if y < p.y - 3 else '') + ('east' if x > p.x + 3 else 'west' if x < p.x - 3 else '')
        text(p, 'The probe points %s, %d steps away.' % (way or 'here', d))
        return False
    s['at'], s['found'] = None, s['found'] + 1
    unearth(world, p, 'probe', 4, 55200)
    if s['found'] < PROBES:
        text(p, 'The probe has power for %d more.' % (PROBES - s['found']))
        return False
    p.vars.pop('probe')
    world.bags.take(p, PROBE, 1)
    return True


# -- offerings and exchanges, as lines of the NPCs' dialogue
def take_seed(world, p):
    c = today(p, 'seed')
    if c[1]:
        return text(p, 'One seed a day. Come back tomorrow.')
    if world.bags.give_new(p, SEED, 1):
        c[1] = 1
        text(p, 'Kyriaki gives you a Heaven Tree Seed. Offer it at the Tree of Purity.')


def offer_seed(world, p):
    if not world.bags.take(p, SEED, 1):
        return text(p, 'You need a Heaven Tree Seed. Kyriaki gives one a day.')
    mates = [q for q in (p.team.members if p.team else [p]) if q.map is p.map]
    for q in mates:
        world.events.gain_exp(q, share(q, SEED_EXP * (1 + .1 * (len(mates) - 1))))
        text(q, 'The goddesses of the Tree of Life bless you.')


def trade_nightlight(world, p):
    if world.bags.count(p, NIGHTLIGHT) < NIGHTLIGHT_PRICE:
        return text(p, 'You need %d Nightlight Stones.' % NIGHTLIGHT_PRICE)
    world.bags.take(p, NIGHTLIGHT, NIGHTLIGHT_PRICE)
    field_level.gain(world, p, 500)
    if random.random() < .2:
        world.bags.give_new(p, 59838, 1)


def trade_dream(world, p):
    if not all(world.bags.count(p, i) for i in DREAM_PARTS):
        return text(p, "Bring Freya's Earring, an Oceanblue Pearl, a Berry Heart and a Lunar Tear.")
    for i in DREAM_PARTS:
        world.bags.take(p, i, 1)
    world.bags.give_new(p, DREAM_DUST, 1)


@uses
def dream(world, p, it, info, target):
    """"Invite another player within 20 levels of you to a party, then make a vow in the Realm of Dreams"; the first five a day count."""
    if info.id != DREAM_DUST:
        return False
    mate = next((q for q in p.team.members if q is not p and q.map is p.map and p.distance(q) < 20), None) if p.team else None
    if p.map_id != 151 or not mate or abs(mate.level - p.level) > 20:
        text(p, 'Come to the Realm of Dreams with one more player within 20 levels of you.')
        return False
    c = today(p, 'dream')
    if c[1] >= DREAMS_A_DAY:
        text(p, 'Freya heard you often enough today.')
        return False
    c[1] += 1
    world.bags.take(p, DREAM_DUST, 1)
    for q in (p, mate):
        world.events.gain_exp(q, share(q, DREAM_EXP))
        text(q, "Freya's gift is with you.")
    return True


def give_shovel(world, p):
    if not running(world, 'ruins'):
        return text(p, 'The expedition digs from 14:00 to 18:00.')
    c = today(p, 'shovel')
    if c[1] >= SHOVELS_A_DAY:
        return text(p, 'You had all your shovels for today.')
    if world.bags.give_new(p, SHOVEL, 1):
        c[1] += 1


def hint(world, p):
    ev = running(world, 'ruins')
    if not ev:
        return text(p, 'Come back between 14:00 and 18:00.')
    m = random.choice(RUINS)
    x, y = ev.hot[m]
    text(p, 'I would dig near (%d, %d) in %s.' % (x, y, DATA.maps[m]))


def lend_probe(world, p):
    if not running(world, 'probe'):
        return text(p, 'Lu Chen lends probes from 15:00 to 17:00 on the second Sunday of the month.')
    c = today(p, 'probe')
    if c[1] or world.bags.count(p, PROBE):
        return text(p, 'You already have your probe.')
    if world.bags.give_new(p, PROBE, 1):
        c[1] = 1


def offer_thor(world, p):
    """Materials for Thor's Altar; when enough came together Thor blesses everyone there, and Khar attacks."""
    from ..gear import MATERIAL, ORE
    stacks = [(k, it) for k, it in p.bags.items() if k[0] == MATERIAL and DATA.item(it['id']).type == ORE and it['count'] >= THOR_STEP]
    if not stacks:
        return text(p, 'Offer %d pieces of one material.' % THOR_STEP)
    world.bags.take_slot(p, stacks[0][0], THOR_STEP)
    p.vars['thor'] = p.vars.get('thor', 0) + 1
    world.events.gain_exp(p, share(p, .002))
    n = world.db.load('thor', 0) + 1
    if n >= THOR_GOAL:
        n = 0
        for q in p.map.players.values():
            world.events.gain_exp(q, share(q, .05))
            text(q, 'Thor blesses his altar!')
        x, y = dungeons.route(p.map_id)[0][-1]
        row = dungeons.scaled(DATA.monsters[30141], p.level, True, 1)
        for m in p.map.spawn_group(row, x, y, 1):
            m.summoned = True
        announce(world, "Thor's Altar shines. Khar's Shadow attacks it!")
    else:
        text(p, "Thor's Faith %d. The altar has %d of %d offerings." % (p.vars['thor'], n, THOR_GOAL))
    world.db.store('thor', n)


def reward_thor(world, p):
    if p.vars.get('thor', 0) < 10:
        return text(p, "You need 10 points of Thor's Faith; you have %d." % p.vars.get('thor', 0))
    p.vars['thor'] -= 10
    world.bags.give_new(p, random.choice((2211, 2109, 2242, 2243, 2244)), 1)


LINES = {1712: [('Receive a Heaven Tree Seed (one a day)', take_seed)], 391: [('Offer a Heaven Tree Seed', offer_seed)],
         798: [('Trade %d Nightlight Stones for Exaltation' % NIGHTLIGHT_PRICE, trade_nightlight)], 2029: [('Trade four relics for a Dust of Dreams', trade_dream)],
         181: [("Quetzalcoatl's Treasure: take a Shovel", give_shovel)], 1734: [('Where should I dig?', hint)], 1771: [('Borrow a Treasure Probe', lend_probe)],
         1735: [('Offer %d materials to Thor' % THOR_STEP, offer_thor)], 1713: [("Trade 10 points of Thor's Faith", reward_thor)]}


def options(world, p, npc):
    return [(t, lambda fn=fn: fn(world, p)) for t, fn in LINES.get(npc.npc_id, ())]


def finds(mo, party):
    """Where the four relics of Freya come from (Activity.slk 74); Kardanny sells the first."""
    out = []
    if mo.map.id == 153 and random.random() < .03:
        out.append((63478, 1))
    if mo.level >= 30 and random.random() < .01:
        out.append((63479, 1))
    if mo.row.rank == 2 and random.random() < .15:
        out.append((63480, 1))
    return out


@command_('event', 'event KEY [stop]   (loki nexus feast bounty ruins probe)')
def _event(world, p, args, say):
    if len(args) > 1:
        return stop(world, args[0])
    e = start(world, args[0])
    e.forced = e.always = True
    say('%s runs on map %d until ".event %s stop".' % (e.name, e.map_id, e.key))


def setup(world):
    world.happening, world.next_event_check = {}, 0.0
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
        events.EXTRA_LOOT.append(finds)
    world.quests.sources.sold.setdefault(1526, []).append(63477)

    def tick(now):
        if now < world.next_event_check:
            return
        world.next_event_check = now + 3
        clock = datetime.datetime.now()
        for key, cls in EVENTS.items():
            e = world.happening.get(key)
            if not e and world.players and cls.due(clock):
                e = start(world, key)
            elif e and not getattr(e, 'forced', False) and not cls.due(clock):
                stop(world, key)
                continue
            if e:
                e.tick(now)

    def killed(p, mo):
        for e in list(world.happening.values()):
            if mo.map is e.map:
                e.killed(p, mo)
    world.listen('tick', tick)
    world.listen('kill', killed)


@command_('npc', 'npc ID   (go to an NPC)')
def _npc(world, p, args, say):
    n = DATA.npcs[int(args[0])]
    world.teleport(p, n.map, n.x + 2, n.y + 1.5)


@command_('take', 'take QUEST   (accept a quest whatever its conditions)')
def _take(world, p, args, say):
    q = world.quests.all[int(args[0])]
    if q.before:
        p.quests_done.setdefault(q.before, [1, 0, 1])
    p.quests_done.pop(q.id, None)
    refusal = world.quests.refusal
    world.quests.refusal = lambda *_: 0
    try:
        world.quests.accept(p, q)
    finally:
        world.quests.refusal = refusal
