"""Technology and crafting (Technology_skill.UI, Produce_compose.UI).

The tree with its costs, times and level limits is the client's own (technologyskill.eml, exported by tools/eml.py), recipes
are the item.dat records of type 12, and the dialogs state the rules: one craft at a time, cancelling refunds all,
a Tech Seed saves an hour (item text). How fast points come back is not in the client: REFILL is ours.

18502 -> 18503 {u32 points, u32 most, u8 research level, u16 0, u8 1 = a craft can be learned}
18506 -> 18507 {u8 n, n x {u16 skill, u32 seconds left, u8 level}}
18511 {u8 type} -> 18512 {u8 n, n x {u16 skill, u8 level, u32 mastery, u32 proficiency}}; none = craft not learned.
Known skills start at level 1; at 0 the client hides the upgrade button (0x50CDE0)
18508 {u16 skill} upgrade -> 18509 {u16, u8 ok}; 18518 cancel; 18517 speed up
18513 / 18515 {u8 type} learn / forget -> 18514 / 18516 {u8 type, u8 ok}
18519 -> 18520 {u32 exhaustion, u32 most}
17008 {u16 recipe item, u16 count, u8} -> 17009 {u16 result, u16 recipe, u8 last}; 17012 stops -> 17013"""
import json
import os
import random
import time
from functools import cache

from . import attrs as A
from . import packets as P
from .bags import uses
from .data import DATA, ROOT
from .handlers import on
from .wire import Writer

RESEARCH, POOL, SPEED, ENDURANCE = 9905, 9906, 9907, 9927
PLATFORM, COLLECTING, REFINE = 0, 1, 6             # known to everyone; types 2-5 are crafts
CRAFTS = range(2, 6)
BASE_POINTS, BASE_TIRED = 2200, 100               # both at level 1 of their skill, from the texts
REFILL = 12 * 3600                                 # seconds in which the smallest pool fills up
SEED = 3600                                        # seconds one Tech Seed saves
EXTRA_SLOT = (63337, 60040, 60035)                 # owning one allows a second upgrade at the same time (0x50CDE0)
CRAFT_GAIN = 10                                    # proficiency per craft, own value
OK, FAILED, NO_COINS, NO_ENERGY, NO_SKILL, LOW_LEVEL, BAG_FULL, NO_POINTS = range(8)


class Skill:
    def __init__(self, sid, d):
        self.id, self.type, self.name, self.max, self.levels, self.text = sid, d['type'], d['name'], d['max'], d['levels'], d['text']
        self.by_use = self.name == 'Fittings'      # showlvspe: upgrades cost proficiency instead of tech points


@cache
def skills():
    with open(os.path.join(ROOT, 'server', 'data', 'technology.json'), encoding='utf-8') as f:
        return {int(k): Skill(int(k), v) for k, v in json.load(f).items()}


class Recipe:
    """item.dat type 12: +98 2 x product, +A4 2 x count, +B0 materials, +C8 item / +148 count (each +C8 further on),
    +3D8 2 x odds of 10000, +3EC coins, +3F0 exhaustion, +3F4 seconds, +408 skill, +40C skill level, +414 tech points"""

    def __init__(self, info):
        u = lambda o: info._u('I', o)
        self.id = info.id
        self.products = [(u(0x98 + 4 * i), max(1, u(0xA4 + 4 * i)), u(0x3D8 + 4 * i)) for i in range(2) if u(0x98 + 4 * i) not in (0, 0xFFFFFFFF)]
        self.materials = [(u(0xC8 + 0xC8 * i), u(0x148 + 0xC8 * i)) for i in range(min(4, u(0xB0)))]
        self.coins, self.tired, self.seconds, self.skill, self.level, self.points = u(0x3EC), u(0x3F0), u(0x3F4), u(0x408), u(0x40C), u(0x414)


@cache
def recipes():
    return {i.id: Recipe(i) for i in DATA.item_infos.values() if i.type == 12}


def state(p):
    """points (float), at (when they were counted), levels, prof, craft, up [[skill, end]], tired, day"""
    t = p.vars.setdefault('tech', {'points': 0.0, 'at': time.time(), 'levels': {}, 'prof': {}, 'craft': None, 'up': [], 'tired': 0, 'day': ''})
    now, day = time.time(), time.strftime('%Y-%m-%d')
    most = pool(t)
    if t['points'] < most:
        t['points'] = min(most, t['points'] + max(0, now - t['at']) * BASE_POINTS / REFILL * (1 + (skills()[SPEED].text[level(t, SPEED)] or 0) / 100))
    t['at'] = now
    if t['day'] != day:
        t['day'], t['tired'] = day, 0
    return t


def level(t, sid):
    s = skills()[sid]
    return t['levels'].get(str(sid), 1) if s.type not in CRAFTS or t['craft'] == s.type else 0


def pool(t):
    return skills()[POOL].text[level(t, POOL) - 1]


def endurance(t):
    return skills()[ENDURANCE].text[level(t, ENDURANCE) - 1] or BASE_TIRED


def show_points(p):
    t = state(p)
    p.send(Writer(18503).u32(int(t['points'])).u32(pool(t)).u8(level(t, RESEARCH)).u16(0).u8(1 if t['craft'] is None else 0).build())


def show_upgrades(p):
    t, now = state(p), time.time()
    w = Writer(18507).u8(len(t['up']))
    for sid, end in t['up']:
        w.u16(sid).u32(max(0, int(end - now))).u8(level(t, sid))
    p.send(w.build())


def show_skills(p, kind):
    t = state(p)
    known = [s for s in skills().values() if s.type == kind] if kind not in CRAFTS or t['craft'] == kind else []
    w = Writer(18512).u8(len(known))
    for s in known:
        n = t['prof'].get(str(s.id), 0)
        w.u16(s.id).u8(level(t, s.id)).u32(n).u32(n)
    p.send(w.build())


def finish(p, t):
    """Apply upgrades whose time is over."""
    done = [u for u in t['up'] if u[1] <= time.time()]
    for u in done:
        t['up'].remove(u)
        s = skills()[u[0]]
        t['levels'][str(s.id)] = min(s.max, level(t, s.id) + 1)
        p.send(P.system_text('%s: research completed (level %d).' % (s.name, level(t, s.id))))
        show_skills(p, s.type)
    if done:
        show_upgrades(p)
        show_points(p)


def may_gather(p, row):
    """Ores, crystals, crops and herbs need the collecting skill at the level monster.slk gives."""
    s = skills().get(row.gather_skill)
    if not s or s.type != COLLECTING or p.level >= skills()[RESEARCH].levels[0][0] and level(state(p), s.id) >= row.gather_level:
        return True
    p.send(P.system_text('You need %s level %d. Raise it in the Tech window.' % (s.name, row.gather_level)))
    return False


class Work:
    """A running series of crafts."""
    def __init__(self, recipe, count, now):
        self.recipe, self.left, self.next = recipe, count, now + max(1, recipe.seconds)


def tick(world, now):
    for p in list(world.players.values()):
        if p.vars.get('tech', {}).get('up'):
            finish(p, p.vars['tech'])
        job = getattr(p, 'work', None)
        if job and now >= job.next:
            job.left -= 1
            result = make(world, p, job.recipe)
            if result != OK or job.left <= 0:
                p.work = None
            else:
                job.next = now + max(1, job.recipe.seconds)
            p.send(Writer(17009).u16(result).u16(job.recipe.id).u8(0 if p.work else 1).build())


def possible(world, p, r):
    """Result code of trying this recipe now."""
    t = state(p)
    s = skills().get(r.skill)
    if not s or s.type in CRAFTS and t['craft'] != s.type:
        return NO_SKILL
    if level(t, r.skill) < r.level:
        return LOW_LEVEL
    if p.attrs.get(A.COINS, 0) < r.coins:
        return NO_COINS
    if t['tired'] + r.tired > endurance(t):
        return NO_ENERGY
    if t['points'] < r.points:
        return NO_POINTS
    if any(world.bags.count(p, i) < n for i, n in r.materials):
        return FAILED
    if not world.bags.fits(p, [r.products[0][:2]]):
        return BAG_FULL
    return OK


def make(world, p, r):
    code = possible(world, p, r)
    if code != OK:
        return code
    t = state(p)
    world.events.add(p, A.COINS, -r.coins)
    for i, n in r.materials:
        world.bags.take(p, i, n)
    t['tired'] += r.tired
    t['points'] -= r.points
    item, count, _ = random.choices(r.products, [max(1, o) for _, _, o in r.products])[0]
    world.bags.give_new(p, item, count)
    t['prof'][str(r.skill)] = t['prof'].get(str(r.skill), 0) + CRAFT_GAIN
    show_skills(p, skills()[r.skill].type)
    if r.points:
        show_points(p)
    return OK


def login(p):
    t = p.vars.get('tech')
    if t:
        away, before = time.time() - t['at'], t['points']
        gained = int(state(p)['points'] - before)
        finish(p, t)
        if gained > 0 and away > 300:
            p.send(Writer(18523).u32(gained).u32(int(away)).build())       # "You are offline %s, Tech Point in total %d"


def setup(world):
    world.listen('login', login)
    world.listen('tick', lambda now: tick(world, now))


@on(18502)
def points(world, p, pkt):
    show_points(p)


@on(18506)
def upgrades(world, p, pkt):
    show_upgrades(p)


@on(18511)
def list_skills(world, p, pkt):
    show_skills(p, pkt.get('B', 0x0C))


def pay(t, s, cost):
    if s.by_use:
        t['prof'][str(s.id)] = t['prof'].get(str(s.id), 0) - cost
    else:
        t['points'] -= cost


@on(18508)
def upgrade(world, p, pkt):
    s, t = skills().get(pkt.get('H', 0x0C)), state(p)
    n = level(t, s.id) if s else 0
    good = False
    slots = 1 + any(world.bags.count(p, i) for i in EXTRA_SLOT)
    if s and 0 < n < s.max and len(t['up']) < slots and s.id not in [u[0] for u in t['up']]:
        need_role, need_research, cost, coins, seconds, _ = s.levels[n]
        research = level(t, RESEARCH)
        funds = t['prof'].get(str(s.id), 0) if s.by_use else t['points']
        if p.level >= need_role and research >= need_research and funds >= cost and world.events.add(p, A.COINS, -coins):
            pay(t, s, cost)
            t['up'].append([s.id, time.time() + seconds])
            good = True
    p.send(Writer(18509).u16(s.id if s else 0).u8(1 if good else 0).build())


@on(18518)
def cancel(world, p, pkt):
    sid, t = pkt.get('H', 0x0C), state(p)
    u = next((u for u in t['up'] if u[0] == sid), None)
    if u:
        t['up'].remove(u)
        _, _, cost, coins, _, _ = skills()[sid].levels[level(t, sid)]
        pay(t, skills()[sid], -cost)
        world.events.add(p, A.COINS, coins)
    show_upgrades(p)
    show_points(p)


@on(18517)
def speed_up(world, p, pkt):
    sid, t = pkt.get('H', 0x0C), state(p)
    u = next((u for u in t['up'] if u[0] == sid), None)
    seed = next((it['id'] for it in p.bags.values() if DATA.item(it['id']).name.startswith('Tech Seed')), None)
    if u and seed is None:
        p.send(P.system_text('You need a Tech Seed.'))
    elif u and world.bags.take(p, seed, 1):
        u[1] -= SEED
        finish(p, t)
    show_upgrades(p)


@on(18513)
def learn_craft(world, p, pkt):
    kind, t = pkt.get('B', 0x0C), state(p)
    good = kind in CRAFTS and t['craft'] is None and p.level >= skills()[RESEARCH].levels[0][0]
    if good:
        t['craft'] = kind
    p.send(Writer(18514).u8(kind).u8(1 if good else 0).build())


@on(18515)
def forget_craft(world, p, pkt):
    kind, t = pkt.get('B', 0x0C), state(p)
    good = kind in CRAFTS and t['craft'] == kind
    if good:
        t['craft'] = None
        mine = {str(s.id) for s in skills().values() if s.type == kind}
        t['levels'] = {k: v for k, v in t['levels'].items() if k not in mine}
        t['prof'] = {k: v for k, v in t['prof'].items() if k not in mine}
        t['up'] = [u for u in t['up'] if str(u[0]) not in mine]
    p.send(Writer(18516).u8(kind).u8(1 if good else 0).build())


@on(18519)
def tired(world, p, pkt):
    t = state(p)
    p.send(Writer(18520).u32(t['tired']).u32(endurance(t)).build())


@on(17008)
def begin(world, p, pkt):
    rid, count, _ = pkt.get('HHB', 0x0C)
    r = recipes().get(rid)
    if not r or not 0 < count <= 999 or p.dead:
        return
    code = possible(world, p, r)
    if code != OK:
        p.work = None
        return p.send(Writer(17009).u16(code).u16(rid).u8(1).build())
    p.work = Work(r, count, time.monotonic())


@on(17012)
def stop(world, p, pkt):
    p.work = None
    p.send(Writer(17013).u16(1).build())


@uses
def tech_stone(world, p, it, info, target):
    """"increase your Tech Points by 2000" / "decrease your Exhaustion by 100", three times a day each."""
    kind = {'Tech Stone of Power': 'power', 'Tech Stone of Stamina': 'stamina'}.get(info.name.strip())
    if not kind:
        return False
    t = state(p)
    today = time.strftime('%Y-%m-%d')
    used = t.setdefault('stones', {})
    if used.get('day') != today:
        used.clear()
        used['day'] = today
    if p.level < skills()[RESEARCH].levels[0][0] or used.get(kind, 0) >= 3:
        p.send(P.system_text('You cannot use this item now.'))
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    used[kind] = used.get(kind, 0) + 1
    if kind == 'power':
        t['points'] += 2000
        show_points(p)
    else:
        t['tired'] = max(0, t['tired'] - 100)
        tired(world, p, None)
    return True
