"""Guild territory: the six buildings, their materials, guild skills, the Bounty Tavern and the Trial Ground.

13054 asks for the territory (NPC function 81; the client wants the leader and guild level 2, 0x6416F0). 13056 {u64 item} hands a material
in from the Guild_material_refer window, which opens by 13117. 13058 {u32 0} is the "transit" button of the guild window. Buildings travel
as {u32 kind, u8 kind, u8 level, u8 1 = under construction, u32 points, u16}: 13118 new, 13119 {u32, u8} gone, 13120 changed; 13116 = guild
record + buildings when a territory is entered, the client draws the houses from it (map type 5, 0x67E640).
13057 -> 13121 {u8 accepted today, u8 a day, u16 n, {u16 quest, u8 1 = can be taken}} the tavern's board (0x78BD90); it accepts with 11506.
13044 -> 13101 / 13102 {u32, u16 n, u32 quests} the older quest board.

Costs, points, hand-ins a day (one) and the guild's daily maximum (6000) are GuildBuildingLevel.slk's, the materials' recipes and "+100" come from their item texts, guild skills
from skill.slk (kind 7: 23 coins, 24 experience, 49 contribution, 50 library level, 51 fund, 52 development, as the learn window 0x765DF0 reads
them). OWN: points of Hephaestus' Light, contribution per material, where raw material lies, how much a swing gives, the Trial Ground's
monsters and rewards."""
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import npcs, quests, stats
from .. import packets as P
from ..bags import uses
from ..chat import command_
from ..data import DATA
from ..guild import LEADER, OFFICER, Guilds, beliefs, building
from ..handlers import on
from ..skills import BOOK
from ..social import text
from ..wire import Writer
from . import dungeons

HALL, TAVERN, LIBRARY, ARSENAL, TRIAL, BEASTS = 1, 2, 3, 4, 5, 6
MANOR, VILLAGE, CITY, TRIAL_MAP = 173, 409, 410, 411
MANAGER, HEADMEN, TRIAL_NPCS = 2447, (2448, 2449), (2439, 2444)
HOUSES = {2435: HALL, 2440: HALL, 2436: TAVERN, 2441: TAVERN, 2437: LIBRARY, 2442: LIBRARY, 2438: ARSENAL, 2443: ARSENAL, 2439: TRIAL, 2444: TRIAL, 849: BEASTS, 850: BEASTS}
LIGHT, MATERIAL, ADVANCED, RAW, PICKAXE = 59786, 59785, 59788, 59789, 59787
LIGHT_FROM = (4043, 4053, 4063)                     # Silver Chunk, Violet Lotus Bud, Aquamarine Bead, 200 each
ADVANCED_FROM = (59122, 63691, 64175, 1)            # Holy Water, Aura of Souljade, Magic Stone of Growth, Fortify Crystal, 200 each
RAW_PER_MATERIAL, EACH = 200, 200
MATERIAL_LIFE, PICKAXE_LIFE = 2 * 3600, 3600        # item texts
LIGHT_POINTS, MATERIAL_POINTS = 500, 100
OFFER = {LIGHT: 20, MATERIAL: 5, ADVANCED: 15}
ADVANCED_EXP = .01                                  # "gives lots of EXP": share of the next level
RAW_NODE, RAW_NODES, RAW_PER_SWING = 34013, 24, 20
TAVERN_PER_DAY = 1                                  # "The quest is available once a day"
TASK_TYPE = 10
R_LEVEL, R_TODAY, R_GUILD = 28, 27, 10              # TaskAcceptResult%d
WAVES = {0: 10, 1: 20, 2: 20, 3: 30, 4: 30, 5: 40}  # building text
CHEQUES = {50513: (0, 7500), 50514: (0, 7500), 50515: (225000, 0), 50516: (225000, 0)}
CHEQUE_REST = 12 * 3600


# -- tables
class Step:
    def __init__(self, r):
        self.kind, self.level, self.fund, self.dev, self.points = (int(r[i]) for i in (0, 1, 2, 3, 5))
        self.open, self.items = r[6] == '1', [int(x) for x in r[12].split(';') if x]
        self.times, self.per_day = int(r[13]), int(r[14])      # "Times Left Today" of a member, "Daily Max Construction" of the guild


@cache
def steps():
    """(kind, level) -> what it takes to reach that level"""
    return {(s.kind, s.level): s for s in map(Step, DATA.rows('GuildBuildingLevel'))}


@cache
def names():
    """kind -> building name, from the first line of its description"""
    out = {}
    for r in DATA.rows('GuildBuildingLevel'):
        m = re.search(r'=([^#{}]+)#', DATA.text(r[7]))
        out[int(r[0])] = m[1] if m else 'Building'
    return out


@cache
def board():
    """GuildTask.slk: [(quest, quality)]"""
    return [(int(r[0]), int(r[1])) for r in DATA.rows('GuildTask')]


class GuildSkill:
    def __init__(self, r):
        n = lambda i: int(r[i] or 0)
        self.id, self.level, self.need_level, self.coins, self.exp = n(0), n(2), n(22), n(23), n(24)
        self.offer, self.library, self.fund, self.dev = n(49), n(50), n(51), n(52)
        self.text = re.sub(r'\{#|#\}|<#[0-9A-Fa-f]+=?|\\n', ' ', DATA.text(r[36]))


@cache
def skills():
    return {(s.id, s.level): s for s in (GuildSkill(r) for r in DATA.rows('skill') if len(r) > 52 and r[38] == '7')}


@cache
def effect(skill, level):
    """[(attribute, percent, flat)] of a guild skill, read from its text."""
    s = skills().get((skill, level))
    if not s:
        return []
    num = lambda pattern: next((float(m[1].replace(',', '')) for m in [re.search(pattern, s.text, re.I)] if m), 0)
    main = num(r'(?:by|\+|MP)\s*([\d,]+)')
    flat = lambda *ids: [(a, 0, main) for a in ids]
    if skill == 3850:
        return flat(A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)
    if skill == 3851:
        return flat(A.CRIT_ODDS_SUB)
    if skill == 3852:
        return flat(A.STR, A.VIT, A.DEX, A.INT, A.SPI)
    if skill == 3853:
        return flat(A.MAX_HP, A.MAX_MP)
    if skill == 3854:
        return flat(A.DEF, A.MAGIC_DEF)
    if 3855 <= skill <= 3858:
        return [((A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF)[skill - 3855], 0, main * 100)]
    if 3859 <= skill <= 3862:
        return [((A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)[skill - 3859], 0, main * 100)]
    if skill == 2573:
        return [(A.MAX_HP, 0, main), (A.HEAL_ADD, 0, num(r'Effect by (\d+)%') * 100)]
    if skill == 2574:
        return [(A.CRIT_ODDS_SUB, 0, main), (A.CRIT_HURT_SUB, 0, num(r'reduction by (\d+)'))]
    if skill == 2575:
        return [(A.CRIT, 0, main), (A.CRIT_HURT_ADD, 0, num(r'Bonus by (\d+)'))]
    return []


def bonuses(p):
    """The library's morale for every member (8906 'max HP and MP by 1000', 500 more per level) and the member's own guild skills.
    Without a guild neither works (own rule)."""
    g = getattr(p, 'guild', None)
    if not g:
        return []
    morale = beliefs(g).get(8906, 0)
    out = [(A.MAX_HP, 0, 500 + 500 * morale), (A.MAX_MP, 0, 500 + 500 * morale)] if morale else []
    for sid, level in p.skills.items():
        out += effect(sid, level)
    return out


def learn(world, p, skill_id, level):
    """The guild skill window (NPC function 17) sends the same 11015 as the class trainer."""
    from ..training import set_skill
    s, g = skills()[skill_id, level], p.guild
    if not g:
        return text(p, 'You have not joined any guild.')
    m = world.guilds.member(p)
    for ok, what in ((p.level >= s.need_level, 'level %d' % s.need_level), (p.attrs.get(A.COINS, 0) >= s.coins, '%d coins' % s.coins),
                     (p.attrs.get(A.EXP, 0) >= s.exp, '%d experience' % s.exp), (m['offer'] >= s.offer, '%d contribution' % s.offer),
                     (building(g, LIBRARY) >= s.library, 'a Knowledge Library of level %d' % s.library), (g['money'] >= s.fund, '%d guild fund' % s.fund),
                     (g['exp'] >= s.dev, '%d guild development' % s.dev)):
        if not ok:
            return text(p, 'This skill needs %s.' % what)
    world.events.add(p, A.COINS, -s.coins)
    world.events.add(p, A.EXP, -s.exp)
    m['offer'] -= s.offer
    world.guilds.show_offer(p)
    world.guilds.gain(g, -s.fund, -s.dev)
    set_skill(world, p, skill_id, level)
    world.combat.changed(p)


# -- buildings
class Territory:
    def __init__(self, world):
        self.world = world
        world.listen('map', self.arrived)
        world.listen('kill', self.gathered)

    def busy(self, g):
        """(kind, building) under construction, or (0, None)"""
        return next(((int(k), b) for k, b in g['buildings'].items() if b['busy']), (0, None))

    def missing(self, g, kind):
        """Why this building cannot be raised now, or None. The rules are the notices of the construction window (0x777110)."""
        level, hall = building(g, kind), building(g, HALL)
        s = steps().get((kind, level + 1))
        if self.busy(g)[0]:
            return 'Another building is under construction.'
        if not s or not s.open:
            return 'This building is at its highest level.'
        if kind == HALL:
            if g['level'] <= level and level:
                return 'Guild level must be higher than Guild Meeting Hall level'
            if level and not any(building(g, k) >= level for k in range(2, 7)):
                return "At least one building's level is the same as that of Guild Meeting Hall"
        elif level >= hall:
            return 'Please upgrade Guild Meeting Hall first'
        if g['money'] < s.fund or g['exp'] < s.dev:
            return 'This needs %d fund and %d development.' % (s.fund, s.dev)

    def begin(self, g, kind):
        s, new = steps()[kind, building(g, kind) + 1], str(kind) not in g['buildings']
        self.world.guilds.gain(g, -s.fund, -s.dev)
        b = g['buildings'].setdefault(str(kind), {'level': 0, 'busy': 0, 'points': 0})
        b.update(busy=1, points=0)
        self.show(g, kind, 13118 if new else 13120)
        self.world.guilds.save()
        self.world.guilds.say(g, '%s: construction of level %d has begun. Materials go to the Guild Building Headman.' % (names()[kind], s.level))

    def show(self, g, kind, op=13120):
        self.world.guilds.send(g, Guilds._building(Writer(op), kind, g['buildings'][str(kind)]).build())

    def add(self, g, points):
        kind, b = self.busy(g)
        s = steps()[kind, b['level'] + 1]
        b['points'] += points
        if b['points'] >= s.points:
            b.update(level=s.level, busy=0, points=0)
        self.show(g, kind)
        self.world.guilds.dirty = True
        if not b['busy']:
            self.world.guilds.save()
            self.world.guilds.say(g, '%s has reached level %d.' % (names()[kind], b['level']))
            self.world.guilds.refresh(g)
            for q in self.world.guilds.online(g):
                self.world.combat.changed(q)
            if kind == HALL and b['level'] == 5:                       # the village becomes a city
                for q in list(self.world.instance(VILLAGE, key(g)).players.values()):
                    self.enter(q)

    # -- going there
    def enter(self, p):
        g = p.guild
        if not g:
            return text(p, 'You have not joined any guild.')
        if building(g, HALL) < 1:
            return text(p, 'Your guild has no territory yet. It opens when the Guild Meeting Hall is built.')
        map_id = CITY if building(g, HALL) >= 5 else VILLAGE
        m = self.world.instance(map_id, key(g))
        if not getattr(m, 'raw', None):
            m.raw, m.guild = True, g['id']
            self.scatter(m)
        self.world.teleport(p, map_id, *ENTRY, m)

    def scatter(self, m):
        """The Construction Area: raw material on free ground around the Headman."""
        row, rng, spots = DATA.monsters[RAW_NODE], random.Random(m.id), 0
        while spots < RAW_NODES:
            x, y = AREA[0] + rng.uniform(-18, 18), AREA[1] + rng.uniform(-18, 18)
            if m.grid.free(x, y):
                m.spawn_group(row, x, y, 1)
                spots += 1

    def arrived(self, p):
        """The owner's houses must be known before they can be drawn."""
        show_times(p)
        owner = getattr(p.map, 'guild', None)
        if owner in self.world.guilds.all:
            p.send(zone(self.world.guilds.all[owner]))

    def gathered(self, p, mo):
        if mo.monster_id != RAW_NODE:
            return
        if not self.world.bags.count(p, PICKAXE):
            return text(p, "You need a Miner's Pickaxe from the Guild Building Headman.")
        if not self.busy(p.guild)[0] if p.guild else True:
            return text(p, 'Your guild builds nothing at the moment.')
        self.world.bags.give_new(p, RAW, RAW_PER_SWING, 6, expires=int(time.time()) + MATERIAL_LIFE)


ENTRY = (163.0, 230.0)                              # beside the portal back to the Guild Manor (NPC 2445)
AREA = (163.0, 150.0)                               # "Building Material" on the minimap


def key(g):
    return 'guild:%d' % g['id']


def zone(g):
    """13116: record and buildings, no members (0x657FB0)"""
    w = Guilds._data(Writer(13116), g).u16(len(g['buildings']))
    for kind, b in sorted(g['buildings'].items()):
        Guilds._building(w, int(kind), b)
    return w.build()


@on(13054)
def create(world, p, pkt):
    g, t = p.guild, world.territory
    if not world.guilds.can(p, LEADER):
        return text(p, 'Only the Guild Leader can create Guild Territory')
    if g['level'] < 2:
        return text(p, 'Creating Guild Territory requires Guild level reaches 2 or above')
    if g['buildings']:
        return text(p, 'Guild Territory already exists.')
    err = t.missing(g, HALL)
    if err:
        return text(p, err)
    t.begin(g, HALL)
    p.send(Writer(13117).build())


@on(13058)
def transit(world, p, pkt):
    world.territory.enter(p)


@on(13056)
def hand_in(world, p, pkt):
    """u64 item. The window counts a member's hand-ins of today (attribute 206) and shows the guild's daily maximum."""
    g, t = p.guild, world.territory
    bag, it = world.bags.by_guid(p, pkt.get('Q', 0x0C))
    if not g or not it:
        return
    kind, b = t.busy(g)
    s = kind and steps()[kind, b['level'] + 1]
    if not kind or it['id'] not in s.items:
        return text(p, 'This is not the material for the building under construction.')
    today = p.vars.setdefault('building', {})
    if today.get('day') != time.strftime('%F'):
        today.update(day=time.strftime('%F'), times=0)
    built = g.get('built', ['', 0])
    built = g['built'] = built if built[0] == today['day'] else [today['day'], 0]
    if today['times'] >= s.times:
        return text(p, 'You have already handed in material today.')
    if built[1] >= s.per_day:
        return text(p, 'The guild has reached the daily maximum of %d construction.' % s.per_day)
    points = min(s.per_day - built[1], int((LIGHT_POINTS if it['id'] == LIGHT else MATERIAL_POINTS) * world.config.get('guild_build_rate', 1)))
    item = it['id']
    world.bags.take_slot(p, bag, 1, quiet=False)
    built[1] += points
    today['times'] += 1
    show_times(p)
    if item == ADVANCED:
        world.events.gain_exp(p, int(stats.exp_to_next(p.level) * ADVANCED_EXP))
    world.guilds.offer(p, OFFER[item])
    t.add(g, points)


BUILT_TODAY = 206                                   # attribute the material window subtracts from the times a day (0x78B2B0)


def show_times(p):
    today = p.vars.get('building', {})
    p.attrs[BUILT_TODAY] = today.get('times', 0) if today.get('day') == time.strftime('%F') else 0
    p.send(P.attributes(p.eid, {BUILT_TODAY: p.attrs[BUILT_TODAY]}))


@uses
def materials(world, p, it, info, target):
    """200 Raw Construction Material -> 1 Construction Material; fund cheques and development medals."""
    if info.id == RAW:
        if world.bags.count(p, RAW) < RAW_PER_MATERIAL:
            text(p, '%d Raw Construction Material make one Construction Material.' % RAW_PER_MATERIAL)
            return False
        world.bags.take(p, RAW, RAW_PER_MATERIAL)
        return world.bags.give_new(p, MATERIAL, 1, 24, expires=int(time.time()) + MATERIAL_LIFE)
    if info.id in CHEQUES:
        fund, dev = CHEQUES[info.id]
        rest = p.vars.setdefault('cheques', {})
        if not p.guild:
            text(p, 'You have not joined any guild.')
        elif time.time() < rest.get('dev' if dev else 'fund', 0) + CHEQUE_REST:
            text(p, 'This can be used once in 12 hours.')
        else:
            rest['dev' if dev else 'fund'] = int(time.time())
            world.guilds.gain(p.guild, fund, dev)
            return world.bags.take(p, info.id, 1)
    return False


# -- the people of the territory
def exchange(world, p, wanted, out):
    if any(world.bags.count(p, i) < EACH for i in wanted):
        return text(p, 'Needed: ' + ', '.join('%s x%d' % (DATA.item(i).name, EACH) for i in wanted))
    if not world.bags.fits(p, [(out, 1)]):
        return text(p, 'Your bag is full.')
    for i in wanted:
        world.bags.take(p, i, EACH)
    world.bags.give_new(p, out, 1, 24)


def pickaxe(world, p):
    if world.bags.count(p, PICKAXE):
        return text(p, 'You already have one.')
    world.bags.give_new(p, PICKAXE, 1, 6, expires=int(time.time()) + PICKAXE_LIFE)


def lines(world, p, npc):
    g, t, out = p.guild, world.territory, []
    i = npc.npc_id
    if i == MANAGER:
        out.append(('Enter the Guild Territory', lambda: t.enter(p)))
        out.append(("Exchange for Hephaestus' Light", lambda: exchange(world, p, LIGHT_FROM, LIGHT)))
        out.append(('Exchange for Advanced Materials', lambda: exchange(world, p, ADVANCED_FROM, ADVANCED)))
    if i in (MANAGER, *HEADMEN) and g and t.busy(g)[0]:
        out.append(('Hand in construction materials (%s)' % names()[t.busy(g)[0]], lambda: p.send(Writer(13117).build())))
    if i in HEADMEN:
        out.append(("Take a Miner's Pickaxe", lambda: pickaxe(world, p)))
    kinds = range(1, 7) if i in HEADMEN else [HOUSES[i]] if i in HOUSES else []
    if g and world.guilds.can(p, LEADER):
        for k in kinds:
            s = steps().get((k, building(g, k) + 1))
            if s and s.open and not t.busy(g)[0]:
                out.append(('Build %s LV%d (%d fund, %d dev)' % (names()[k], s.level, s.fund, s.dev), lambda k=k: raise_(world, p, k)))
    if i in TRIAL_NPCS:
        out.append(('Enter the Trial Ground (once a week)', lambda: trial(world, p, npc)))
    return out


def raise_(world, p, kind):
    err = world.territory.missing(p.guild, kind)
    return text(p, err) if err else world.territory.begin(p.guild, kind)


# -- Bounty Tavern
def taken_today(p):
    d = p.vars.get('tavern', ['', 0])
    return d[1] if d[0] == time.strftime('%F') else 0


def gate(world, p, q):
    """Quest rules the quest module leaves to us: guild bounty quests need the tavern level of Accept_GuildBuild and one a day."""
    need = q.d.get('Accept_GuildBuild') or [0, 0]
    if not need[0]:
        return 0
    if not p.guild:
        return R_LEVEL
    if building(p.guild, need[0]) < need[1]:
        return R_LEVEL
    return R_TODAY if taken_today(p) >= TAVERN_PER_DAY else 0


@on(13057)
def tavern(world, p, pkt):
    if not p.guild or building(p.guild, TAVERN) < 1:
        return text(p, 'Your guild has no Bounty Tavern.')
    level = building(p.guild, TAVERN)
    rng = random.Random('%s:%d' % (time.strftime('%F'), p.eid))
    rows = [(q, quality) for q, quality in board() if quality <= level and q in world.quests.all]
    best = [r for r in rows if r[1] == level]                         # one of every quality up to the tavern's, today's choice
    rows = [rng.choice([r for r in rows if r[1] == n]) for n in range(1, level) if any(r[1] == n for r in rows)] + rng.sample(best, min(2, len(best)))
    w = Writer(13121).u8(taken_today(p)).u8(TAVERN_PER_DAY).u16(len(rows))
    for q, _ in rows:
        w.u16(q).u8(1 if world.quests.refusal(p, world.quests.all[q]) == 0 else 0)
    p.send(w.build())


@on(13044)
def old_board(world, p, pkt):
    level = building(p.guild, TAVERN) if p.guild else 0
    ids = [q for q, quality in board() if quality <= level]
    p.send(Writer(13101).u32(int(time.time())).u16(len(ids)).put('%dI' % len(ids), *ids).build())


# -- Trial Ground
class Trial:
    """One party of guild members against waves of monsters; one more ten waves for the better building."""

    def __init__(self, world, m, waves, level):
        self.world, self.map, self.waves, self.level = world, m, waves, level
        self.wave, self.left, self.next = 0, set(), time.monotonic() + 8
        self.at = dungeons.route(TRIAL_MAP)[0][0]

    def tick(self, now):
        if self.next and now >= self.next and self.map.players:
            self.next = 0
            self.wave += 1
            boss = self.wave % 10 == 0
            level = self.level + self.wave // 4
            row = dungeons.scaled(dungeons.typical(level), level, boss, 1)
            if boss:
                row = dungeons.scaled(DATA.monsters[TRIAL_BOSS], level, True, 1)
            for mo in self.map.spawn_group(row, *self.at, 1 if boss else 4 + self.wave // 10):
                mo.summoned = mo.aggressive = True
                self.left.add(mo.eid)
            for p in self.map.players.values():
                text(p, 'Wave %d of %d' % (self.wave, self.waves))

    def fallen(self, p, mo):
        if mo.eid not in self.left:
            return
        self.left.discard(mo.eid)
        if self.left:
            return
        for q in self.map.players.values():
            self.world.events.gain_exp(q, int(stats.exp_to_next(q.level) * (.02 if self.wave % 10 == 0 else .004)))
            if self.wave % 10 == 0:
                self.world.guilds.offer(q, 5)
        if self.wave < self.waves:
            self.next = time.monotonic() + 5
        else:
            for q in list(self.map.players.values()):
                text(q, 'The Trial Ground is conquered. All %d waves are beaten!' % self.waves)

    def revive_at(self, p):
        return self.at


TRIAL_BOSS = 20211


def trial(world, p, npc):
    g, week = p.guild, time.strftime('%G-%V')
    if not g or getattr(p.map, 'guild', None) != g['id']:
        return text(p, 'Only guild members may enter.')
    party = [q for q in (p.team.members if p.team else [p]) if q.guild is g and q.map is p.map and q.distance(npc) < 40]
    k = 'trial:%d:%s' % (p.team.leader.eid if p.team else p.eid, week)
    m = world.instance(TRIAL_MAP, k, monsters=False)
    if m.game is None:
        m.game, m.linger = Trial(world, m, WAVES[min(5, building(g, TRIAL))], max(30, sum(q.level for q in party) // len(party))), 180.0
        world.territory.trials.append(m.game)
    for q in party:
        if q.vars.get('trial') not in (None, k) and q.vars['trial'].endswith(week):
            text(q, 'The Trial Ground can be entered once a week.')
            continue
        q.vars['trial'] = k
        world.teleport(q, TRIAL_MAP, *m.game.at, m)


def tick(world, now):
    for t in list(world.territory.trials):
        if world.maps.get((t.map.id, t.map.key)) is not t.map:
            world.territory.trials.remove(t)
        else:
            t.tick(now)


def setup(world):
    world.territory = Territory(world)
    world.territory.trials = []
    world.listen('tick', lambda now: tick(world, now))
    world.listen('kill', lambda p, mo: [t.fallen(p, mo) for t in list(world.territory.trials) if t.map is mo.map])
    world.listen('quest accepted', lambda p, q: q.d.get('Accept_GuildBuild', [0])[0] and p.vars.__setitem__('tavern', [time.strftime('%F'), taken_today(p) + 1]))


stats.SOURCES.append(bonuses)
stats.OWN_RULES.update(i for i, _ in skills())
quests.GATES.append(gate)
quests.BOARD.update(q for q, _ in board())
npcs.OPTIONS.append(lines)
npcs.EXTRA_FUNCTIONS.append(lambda npc: {MANAGER: [81], 1500: [52], 2436: [82], 2441: [82], 2437: [17], 2442: [17]}.get(npc.npc_id, []))


@command_('guild', 'guild level|fund|dev|offer|building [KIND] N   (your own guild)')
def _guild(world, p, args, say):
    g, what, n = p.guild, args[0], int(args[-1])
    if not g:
        return say('You are in no guild.')
    if what == 'level':
        g['level'] = max(1, min(6, n))
    elif what == 'fund':
        world.guilds.gain(g, fund=n)
    elif what == 'dev':
        world.guilds.gain(g, dev=n)
    elif what == 'offer':
        world.guilds.member(p)['offer'] += n
    elif what == 'building':
        g['buildings'][str(int(args[1]))] = {'level': max(0, min(5, n)), 'busy': 0, 'points': 0}
    world.guilds.refresh(g)
    world.combat.changed(p)
