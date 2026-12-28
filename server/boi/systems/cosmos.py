"""Cosmos window: Deity ranks (Divinity.slk) and the star panel (AstroPanel.slk, StarPanelSkill.slk), plus Asteroids.

Attributes 95-101: Deity rank, Deity, ?, most Deity, fatigue, most fatigue, Deity needed for the next rank (0x5728A0).
Divinity.slk: 0 rank, 2 title, 4 most Deity, 5 most fatigue, 7 Deity for the next rank, 8/9 item and count for it.
11036 (0x51E050) rank up -> 11037 {u8 1 = done, u8, u16 title} (0x6D3440), header = who.
The window opens for owners of title 21 "Demigod" (0x5920A0); the fruit 12260 gives it.

23802 raise the panel -> 23803 {u8 level}, 23813 {u8 free points}
23804 stream (0x56B220): u8, u8 level, u8 points, u16 n, n x {u8 branch, u16 m, m x {u16 skill, u8 level, u8, u32 asteroid}}
23805 {u8 branch, u16 skill, u8} activate -> 23806 {u8 ok, u8 branch, u16 skill, u8 level}
23807 {u16 asteroid, u8 branch, u32 skill} embed -> 23808 {u16 asteroid, u8 branch, u8 ok, u32 skill, u8 level}
23809 {u8 branch, u32 skill} pull out -> 23810 {u8 branch, u32 skill, u8 level}
AstroPanel.slk: 0 class, 1 level, 2 exp, 4 character level, 6/7 skills of branch 1/2.
StarPanelSkill.slk: 0 id, 2 level (1 = activated, 2-5 = asteroid), 3 panel level, 4 skill before it, 5 points, 6 exp, 8 coins,
9 asteroids, 14 class, 15 tooltip, 16/17 class skills and their cooldown in %, 18/19 gem kind and % per gem level.

13553 (0x569360) {u64 gem, u8 1 = into an Ethereal Seal, 0 = into Asteroids} -> 13554 {u8 ok}. item.dat of the gem: +CC coins, +D0 item, count, charms
(Asteroids), +DC the same (Seals). 13555 (0x5A3310) {5 x u64 asteroid, u64 charm} -> 13556 {u32 item, u32 count} (0x6CCFE0)."""
import re
import struct
import time
from collections import Counter
from functools import cache

from .. import attrs as A
from .. import gear, stats
from ..bags import R_COMBINE, uses
from ..chat import command_
from ..data import DATA
from ..handlers import on
from ..skills import plain, stat_mods
from ..social import text
from ..wire import Writer

RANK, DEITY, _, MOST_DEITY, FATIGUE, MOST_FATIGUE, NEED_DEITY = A.DIVINITY
DEMIGOD_TITLE = 21
MAX_RANK = 61
TRANSMUTE_KIND, SYNTHESIS_KIND, SEAL_KIND = 0x12, 0x13, 0x19           # item.dat +98 of type 14
EXTRA_STATS = (('crit block', (A.CRIT_ODDS_SUB,), 1), ('fire and ice resistance', (A.FIRE_DEF, A.ICE_DEF), 100),
               ('light and dark resistance', (A.LIGHT_DEF, A.DARK_DEF), 100), ('healing effect', (A.HEAL_ADD,), 100),
               ('physical and magic resistance', (A.PHYS_RES, A.MAGIC_RES), 1))
# not in the client, own values: one point per panel level; what gives Deity besides items
POINTS_PER_LEVEL = 1
KILL_LEVEL, KILLS_PER_FATIGUE = 90, 10                                 # monsters from this level give level // 10 Deity; full fatigue ends the day


@cache
def ranks():
    n = lambda v: int(v or 0)
    return {n(r[0]): {'title': n(r[2]), 'most': n(r[4]), 'fatigue': n(r[5]), 'need': n(r[7]), 'item': n(r[8]), 'count': n(r[9])} for r in DATA.rows('Divinity')}


@cache
def panel(prof):
    """level -> (exp, character level)"""
    return {int(r[1]): (int(r[2]), int(r[4])) for r in DATA.rows('AstroPanel') if int(r[0]) == prof}


@cache
def branches(prof):
    r = next(r for r in DATA.rows('AstroPanel') if int(r[0]) == prof)
    return {b: [int(i) for i in r[5 + b].split(';') if i] for b in (1, 2)}


def ints(s):
    return [int(i) for i in str(s).split(';') if i.strip().isdigit()]


@cache
def star_skills():
    """(skill, level) -> row as a dict"""
    out = {}
    for r in DATA.rows('StarPanelSkill'):
        t = plain(DATA.text(r[15]))
        mods = dict(stat_mods(t))
        for phrase, ids, k in EXTRA_STATS:
            m = re.search(phrase + r' by (\d+)%', t.lower())
            if m:
                mods.update({a: (0.0, float(m[1]) * k) for a in ids})
        out[int(r[0]), int(r[2])] = {
            'panel': int(r[3]), 'before': int(r[4]), 'points': int(r[5]), 'exp': int(r[6]), 'coins': int(r[8]), 'gems': [i for i in ints(r[9]) if i],
            'mods': [(a, pct, flat) for a, (pct, flat) in mods.items()], 'cooldown': dict(zip([i for i in ints(r[16]) if i], ints(r[17]))),
            'gem_kind': int(r[18] or 0), 'gem_pct': ints(r[19])}
    return out


def state(p):
    return p.vars.setdefault('cosmos', {'rank': 0, 'deity': 0, 'fatigue': 0, 'day': 0, 'panel': 0, 'skills': {}})


def points(p):
    s = state(p)
    return s['panel'] * POINTS_PER_LEVEL - sum(star_skills()[int(k), 1]['points'] for k in s['skills'])


# -- Deity
def is_demigod(p):
    return DEMIGOD_TITLE in p.titles


def refresh(world, p, send=True):
    """Attributes 95-101."""
    s = state(p)
    today = time.localtime().tm_yday
    if s['day'] != today:
        s.update(day=today, fatigue=0)
    r = ranks()[s['rank']]
    v = {RANK: s['rank'], DEITY: s['deity'], MOST_DEITY: r['most'], FATIGUE: s['fatigue'], MOST_FATIGUE: r['fatigue'], NEED_DEITY: r['need']}
    p.attrs.update(v)
    if send:
        from .. import packets as P
        p.send(P.attributes(p.eid, v))


def gain_deity(world, p, n):
    s = state(p)
    s['deity'] = max(0, min(ranks()[s['rank']]['most'], s['deity'] + n))
    refresh(world, p)


@on(11036)
def rank_up(world, p, pkt):
    s, r = state(p), ranks()[state(p)['rank']]
    ok = is_demigod(p) and s['rank'] + 1 in ranks() and s['deity'] >= r['need'] and (not r['item'] or world.bags.count(p, r['item']) >= r['count'])
    title = 0xFFFF
    if ok:
        if r['item']:
            world.bags.take(p, r['item'], r['count'], R_COMBINE)
        s.update(rank=s['rank'] + 1, deity=s['deity'] - r['need'])
        new = ranks()[s['rank']]['title']
        if new != 500:                                                 # 500 = no title at this rank
            title = new
            world.emit('title', p, new)
        refresh(world, p)
    pkt_ = Writer(11037, p.eid).u8(1 if ok else 0).u8(0).u16(title).build()
    p.map.broadcast(p, pkt_) if ok else p.send(pkt_)


@uses
def deity_item(world, p, it, info, target):
    """'Right-click to increase Deity by 3000 points', 'granting the title of Demigod'"""
    if info.type != gear.MISC:
        return False
    t = plain(info.desc)
    m = re.search(r'[Ii]ncreases? Deity by ([\d,]+)', t)
    if m:
        if not is_demigod(p):
            text(p, 'Only a Demigod can receive Deity.')
            return False
        if state(p)['deity'] >= ranks()[state(p)['rank']]['most']:
            text(p, 'You cannot hold more Deity at this rank.')
            return False
    elif 'granting the title of Demigod' not in t or is_demigod(p):
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    if m:
        gain_deity(world, p, int(m[1].replace(',', '')))
    else:
        become_demigod(world, p)
    return True


def become_demigod(world, p):
    world.emit('title', p, DEMIGOD_TITLE)
    state(p)['panel'] = max(1, state(p)['panel'])
    refresh(world, p)
    show(p)


def killed(world, p, m):
    s = state(p)
    if is_demigod(p) and m.level >= KILL_LEVEL and abs(m.level - p.level) <= 15 and s['fatigue'] < ranks()[s['rank']]['fatigue']:
        s['kills'] = s.get('kills', 0) + 1
        if s['kills'] % KILLS_PER_FATIGUE == 0:
            s['fatigue'] += 1
        gain_deity(world, p, m.level // 10)


# -- the panel
def show(p):
    s = state(p)
    w = Writer(23804).u8(p.profession).u8(s['panel']).u8(points(p)).u16(2)
    for b, ids in branches(p.profession).items():
        w.u8(b).u16(len(ids))
        for i in ids:
            lvl, gem = s['skills'].get(str(i), (0, 0))
            w.u16(i).u8(lvl).u8(0).u32(gem)
    p.send(w.build())


def show_points(p):
    p.send(Writer(23813).u8(points(p)).build())


@on(23802)
def raise_panel(world, p, pkt):
    s = state(p)
    row = panel(p.profession).get(s['panel'])
    if not row or s['panel'] + 1 not in panel(p.profession):
        return
    exp, level = row
    if p.level < level or p.attrs.get(A.EXP, 0) < exp:
        return text(p, 'You need level %d and %d EXP.' % (level, exp))
    world.events.add(p, A.EXP, -exp)
    s['panel'] += 1
    p.send(Writer(23803).u8(s['panel']).build())
    show_points(p)


def own_skill(p, branch, skill):
    return skill in branches(p.profession).get(branch, ())


@on(23805)
def activate(world, p, pkt):
    branch, skill = pkt.get('BH', 0x0C)
    s, row = state(p), star_skills().get((skill, 1))
    ok = (row and own_skill(p, branch, skill) and str(skill) not in s['skills'] and s['panel'] >= row['panel'] and points(p) >= row['points']
          and (not row['before'] or str(row['before']) in s['skills'])
          and p.attrs.get(A.EXP, 0) >= row['exp'] and p.attrs.get(A.COINS, 0) >= row['coins'])
    if ok:
        world.events.add(p, A.EXP, -row['exp'])
        world.events.add(p, A.COINS, -row['coins'])
        s['skills'][str(skill)] = [1, 0]
        world.combat.changed(p)
    p.send(Writer(23806).u8(1 if ok else 0).u8(branch).u16(skill).u8(1 if ok else 0).build())
    show_points(p)


@on(23807)
def embed(world, p, pkt):
    gem, branch, skill = pkt.get('HBI', 0x0C)
    s = state(p)
    own = s['skills'].get(str(skill))
    level = next((l for l in range(2, 6) if gem in star_skills().get((skill, l), {'gems': ()})['gems']), 0)
    row = star_skills().get((skill, level))
    ok = bool(own and level and not own[1] and own_skill(p, branch, skill) and world.bags.count(p, gem) and world.events.add(p, A.COINS, -row['coins']))
    if ok:
        world.bags.take(p, gem, 1, R_COMBINE)
        s['skills'][str(skill)] = [level, gem]
        world.combat.changed(p)
    p.send(Writer(23808).u16(gem).u8(branch).u8(1 if ok else 0).u32(skill).u8(level if ok else own[0] if own else 0).build())


@on(23809)
def pull_out(world, p, pkt):
    branch, skill = pkt.get('BI', 0x0C)
    own = state(p)['skills'].get(str(skill))
    if not own or not own[1] or not world.bags.fits(p, [(own[1], 1)]):
        return text(p, 'Your bag is full.') if own and own[1] else None
    world.bags.give_new(p, own[1], 1, R_COMBINE)
    state(p)['skills'][str(skill)] = [1, 0]
    world.combat.changed(p)
    p.send(Writer(23810).u8(branch).u32(skill).u8(1).build())


def gem_info(info):
    """(kind, level) of a normal gem"""
    return info._u('B', 0x98), info._u('H', 0x94)


def bonuses(p):
    """Attributes of the active Cosmos skills; also fills p.cooldown_rate for combat."""
    s = p.vars.get('cosmos')
    p.cooldown_rate = {}
    if not s or not s['skills']:
        return []
    from ..forge import gem_effect
    out, refine = [], {}
    for k, (lvl, _) in s['skills'].items():
        row = star_skills().get((int(k), lvl))
        if not row:
            continue
        out += row['mods']
        p.cooldown_rate.update({i: v / 100 for i, v in row['cooldown'].items()})
        if row['gem_kind']:
            refine[row['gem_kind']] = row['gem_pct']
    if refine:
        for it in p.equipment.values():
            for g in filter(None, it.get('gems', ())):
                kind, level = gem_info(DATA.item(g))
                pct = refine.get(kind)
                if pct and 0 < level <= len(pct):
                    out += [(a, m * pct[level - 1] / 100, f * pct[level - 1] / 100) for a, m, f in gem_effect(g)]
    return out


stats.SOURCES.append(bonuses)


# -- Asteroids
def charms(world, p, kind):
    return [(k, it) for k, it in p.bags.items() if k[0] != gear.STORAGE and (i := DATA.item(it['id'])).type == gear.CHARM and i._u('B', 0x98) == kind]


def take_charms(world, p, kind, n):
    have = charms(world, p, kind)
    if sum(it['count'] for _, it in have) < n:
        return False
    for k, it in have:
        m = min(n, it['count'])
        if m:
            world.bags.take_slot(p, k, m, R_COMBINE, quiet=False)
            n -= m
    return True


@on(13553)
def transmute(world, p, pkt):
    guid, seal = pkt.get('QB', 0x0C)
    key, it = world.bags.by_guid(p, guid)
    info = it and DATA.item(it['id'])
    ok = False
    if it and key[0] != gear.STORAGE and info.type == gear.SEAL and len(info.raw) >= 0xE8:
        coins = info._u('I', 0xCC)
        item, n, need = struct.unpack_from('<3I', info.raw, 0xDC if seal else 0xD0)
        coins = 0 if coins == 0xFFFFFFFF else coins
        if not item or not DATA.item(item):
            text(p, 'This item cannot be transmuted.')
        elif not world.bags.fits(p, [(item, n)]):
            text(p, 'Your bag is full.')
        elif p.attrs.get(A.COINS, 0) < coins:
            text(p, 'You do not have enough coins.')
        elif not take_charms(world, p, SEAL_KIND if seal else TRANSMUTE_KIND, need):
            text(p, 'You need %d %s.' % (need, 'Ethereal Seal Converter' if seal else 'Asteroid Transmute Charm'))
        else:
            world.events.add(p, A.COINS, -coins)
            world.bags.take_slot(p, key, 1, R_COMBINE, quiet=False)
            world.bags.give_new(p, item, n, R_COMBINE, **({'bound': 1} if seal or it.get('bound') else {}))
            ok = True
    p.send(Writer(13554).u8(1 if ok else 0).build())


@on(13555)
def synthesise(world, p, pkt):
    """Five Asteroids of one level and a charm; no chance of failure is mentioned anywhere."""
    *stars, _ = pkt.get('6Q', 0x0C)
    used = [world.bags.by_guid(p, g) for g in stars]
    if not all(it for _, it in used):
        return
    infos = [DATA.item(it['id']) for _, it in used]
    result = infos[0]._u('I', 0x9C)
    need = Counter(k for k, _ in used)
    if any(i.type != gear.SEAL or i._u('B', 0x96) != 2 or i._u('I', 0x9C) != result for i in infos) or any(p.bags[k]['count'] < n for k, n in need.items()):
        return text(p, 'Only Asteroids of the same type can be synthesized!')
    if not DATA.item(result):
        return text(p, 'Cannot be synthesized!')
    if not take_charms(world, p, SYNTHESIS_KIND, 1):
        return text(p, 'You need an Asteroid Synthesis Charm.')
    for k, n in need.items():
        world.bags.take_slot(p, k, n, R_COMBINE, quiet=False)
    world.bags.give_new(p, result, 1, R_COMBINE, bound=1)
    p.send(Writer(13556).u32(result).u32(1).build())


@command_('cosmos', 'cosmos [RANK [PANEL]]   (become a Demigod)')
def _cosmos(world, p, args, say):
    become_demigod(world, p)
    s = state(p)
    if args:
        s['rank'] = max(0, min(MAX_RANK, int(args[0])))
    if len(args) > 1:
        s['panel'] = max(1, min(40, int(args[1])))
    refresh(world, p)
    show(p)


@command_('deity', 'deity N')
def _deity(world, p, args, say):
    gain_deity(world, p, int(args[0]))


def setup(world):
    def login(p):
        if is_demigod(p):
            state(p)['panel'] = max(1, state(p)['panel'])
        if 'cosmos' in p.vars:
            refresh(world, p)
            show(p)
    world.listen('login', login)
    world.listen('kill', lambda p, m: killed(world, p, m))
