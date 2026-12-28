"""Stardust and Starwords on Soul Gear.

Instance fields of gear (tooltip 0x8BB3F0): +14 4 x {u8 slot shape, u32 stardust, u16 value}, +30 u8 starword active, +31 u32 starword,
+35 u16 charge x 100. Shapes: 1 triangle, 2 square, 3 round, 4 diamond. item.dat +17D marks Soul Gear.
item.dat type 20 stardust: +98 shape, +9C attribute kind, +A0 next level, +A8 gear level. Type 21 starword: +98 5 x {u8 kind, i32 value},
+B4 most charge, +B8 steps of the charge bonus, +BC can be charged, +C0 4 x u32 stardusts in order, +D0 gear level, +D4 u32 per gear slot.

13533 kind 3 (0x7A3B90) {3, u64 gear, u64 slot, u64 wand}, kind 4 (0x7A76A0) {4, u32 stardust, u8 n, u64 catalyst}: answer {kind, u32 coins, u16 chance x 100}
13536 (0x7BD280) {u64 gear, u64 wand, u8 slot}          open a slot; wands fit gear by 0x7A3960
13537 (0x7F6BF0) {u64 gear, u64 stardust, u64 charm, u8 slot}   imbue; rules 0x7DAAC0: same shape, gear level >= stardust level
13539 (0x7AF610) {u64 gear, u64 starword}               imbue a starword; rules 0x7A3140
13540 (0x6FB960) {u64 gear, u64 recharger}              +charge (item.dat +94 of the recharger)
13541 (0x7A7A70) {u32 stardust, u32 0, u64 n, u64, u64} merge n stardusts; the two guids are the merge stone and the catalyst
13549 (0x7F6FE0) {u64 gear, u8 slot}                    remove a stardust
13559 {u8 1 = switch the charge bonus off, 0 = on}, answered with the same message (0x518DB0)"""
import random
import re
import struct
import time
from functools import cache

from .. import attrs as A
from .. import forge, gear, stats
from ..bags import R_COMBINE
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

SHAPES = {1: 'triangle', 2: 'square', 3: 'round', 4: 'diamond'}
WAND, RECHARGER, STONE, CATALYST, CHARM = 7, 8, 9, 10, 11             # item.dat +98 of type 14
WAND_SLOTS = {1: {0, 4, 5}, 2: {2, 3, 6, 7, 8}, 3: {0, *range(2, 9)}, 4: {0, *range(2, 9)}}
ADD_STAR = 91                                                          # attribute kind "Stardust Attribute Bonus"
# not in the client, own values
OPEN_CHANCE, OPEN_COST = 60, 20000                                     # percent, coins
MERGE_CHANCE, MERGE_COST = {3: 25, 4: 50, 5: 75}, {1: 5000, 2: 20000}  # by number of stardusts, by level; the catalyst's +25 % is its own text
IMBUE_COST = WORD_COST = 10000
DRAIN = 60.0                                                           # seconds of play per point of charge
RANGES = {2: (1, 3), 3: (1, 3), 10: (1, 3), 12: (1, 3), 14: (1, 3), 54: (1, 5), 55: (1, 5), 56: (1, 5)}      # tooltips without numbers
MASTER = (1, 3)                                                        # damage against a race, percent per level


@cache
def dust(item_id):
    """(shape, kind, next id, gear level, lowest, highest value) or None"""
    info = DATA.item(item_id)
    if not info or info.type != gear.STARDUST:
        return None
    shape, kind, following = info._u('I', 0x98), info._u('I', 0x9C), info._u('I', 0xA0)
    m = re.search(r'by ([\d.]+)%?-([\d.]+)(%?)', info.desc)
    level = next(l for l in (1, 2, 3) if info._u('I', 0xA8) <= {1: 45, 2: 75, 3: 999}[l])
    if m:
        k = 100 if m[3] else 1                     # resistances are kept in hundredths of a percent (0x88D0F0)
        low, high = round(float(m[1]) * k), round(float(m[2]) * k)
    else:
        a, b = RANGES.get(kind, MASTER)
        low, high = a * level, b * level
    return shape, kind, following, info._u('I', 0xA8), low, high


@cache
def word(item_id):
    info = DATA.item(item_id)
    if not info or info.type != gear.STARWORD:
        return None
    r = info.raw
    mods = [(k, v) for k, v in (struct.unpack_from('<Bi', r, 0x98 + 5 * i) for i in range(5)) if k]
    return {'mods': mods, 'charge': info._u('I', 0xB4), 'steps': max(1, info._u('I', 0xB8)), 'chargeable': info._u('B', 0xBC) != 0,
            'needs': [i for i in struct.unpack_from('<4I', r, 0xC0) if i], 'level': info._u('I', 0xD0),
            'slots': {i for i, v in enumerate(struct.unpack_from('<22I', r, 0xD4)) if v}}


def is_soul(info):
    return info.is_gear and info._u('B', 0x17D) != 0


def activate(it):
    """A starword works when its stardusts lie in the first slots in the written order."""
    w = word(it.get('word', 0))
    it['word_on'] = int(bool(w) and [s[1] for s in it.get('stars', ())][:len(w['needs'])] == w['needs'])


def charge_steps(it, w):
    """How many steps of the charge bonus are lit, the tooltip's own rounding (0x8BBE..)."""
    per = max(1, w['charge'] // w['steps'])
    return min(w['steps'], -(-(it.get('charge', 0) // 100) // per)) if w['chargeable'] else 0


def bonuses(p):
    out = []
    for it in p.equipment.values():
        info = DATA.item(it['id'])
        if not info or not it.get('stars') and not it.get('word') or info.durability and it.get('durability', 1) <= 0:
            continue
        more = 1 + gear.extra(it, ADD_STAR) / 100
        for shape, sid, value in it.get('stars', ()):
            if sid:
                out += gear.bonus(dust(sid)[1], int(value * more))
        w = word(it.get('word', 0))
        if w and it.get('word_on'):
            k = 0 if p.vars.get('star_off') else charge_steps(it, w)
            for kind, value in w['mods']:
                out += gear.bonus(kind, value + value * k // w['steps'])
    return out


stats.SOURCES.append(bonuses)


def soul_gear(world, p, guid):
    key, it, worn = forge.by_guid(world, p, guid)
    if it and is_soul(DATA.item(it['id'])):
        return key, it, worn
    text(p, 'This only works on Soul Gear.')
    return None, None, False


def material(world, p, guid, test):
    key, it = world.bags.by_guid(p, guid)
    return (key, it) if it and key[0] != gear.STORAGE and test(DATA.item(it['id'])) else (None, None)


def charm(kind):
    return lambda i: i.type == gear.CHARM and i._u('B', 0x98) == kind


def done(world, p, key, it, worn):
    activate(it)
    forge.changed(world, p, key, worn)
    world.combat.changed(p) if worn else None


def wand_fits(info, wand):
    return info.gear_slot in WAND_SLOTS.get(wand._u('I', 0x94), ())


# -- costs shown by the windows
def open_cost(world, p, pkt):
    return struct.pack('<IH', OPEN_COST, OPEN_CHANCE * 100)


def merge_chance(world, p, n, guid=0):
    key, it = material(world, p, guid, charm(CATALYST)) if guid else (None, None)
    return min(100, MERGE_CHANCE.get(n, 0) + (DATA.item(it['id'])._u('I', 0x94) // 100 if it else 0)), key


def dust_level(item_id):
    return {45: 1, 75: 2}.get(dust(item_id)[3], 3)


def merge_cost(world, p, pkt):
    item_id, n, catalyst = pkt.get('IBQ', 0x0D)
    if not dust(item_id):
        return b''
    return struct.pack('<IH', MERGE_COST.get(dust_level(item_id), 0), merge_chance(world, p, n, catalyst)[0] * 100)


# -- requests
@on(13536)
def open_slot(world, p, pkt):
    guid, wand_guid, slot = pkt.get('QQB', 0x0C)
    key, it, worn = soul_gear(world, p, guid)
    wkey, wand = material(world, p, wand_guid, charm(WAND))
    if not it or slot > 3:
        return
    if not wand or not wand_fits(DATA.item(it['id']), DATA.item(wand['id'])):
        return text(p, 'This Insignia Wand cannot be used on this gear.')
    stars = it.setdefault('stars', [[0, 0, 0] for _ in range(4)])
    if slot and not stars[slot - 1][0]:
        return text(p, 'Open the slot before this one first.')
    if not world.events.add(p, A.COINS, -OPEN_COST):
        return text(p, 'You do not have enough coins.')
    shape = DATA.item(wand['id'])._u('I', 0x94)
    world.bags.take_slot(p, wkey, 1, R_COMBINE, quiet=False)
    if random.random() * 100 < OPEN_CHANCE:
        stars[slot] = [shape, 0, 0]
        text(p, 'A %s Stardust Slot is open.' % SHAPES[shape])
    else:
        text(p, 'The Stardust Slot could not be opened.')
    done(world, p, key, it, worn)


@on(13537)
def imbue(world, p, pkt):
    guid, dust_guid, charm_guid, slot = pkt.get('3QB', 0x0C)
    key, it, worn = soul_gear(world, p, guid)
    dkey, d = material(world, p, dust_guid, lambda i: i.type == gear.STARDUST)
    if not it or not d or slot > 3:
        return
    shape, kind, _, level, low, high = dust(d['id'])
    stars = it.get('stars') or [[0, 0, 0]] * 4
    if stars[slot][0] != shape or DATA.item(it['id']).level < level:
        return text(p, 'This Stardust does not fit this slot.')
    ckey, c = material(world, p, charm_guid, charm(CHARM)) if charm_guid else (None, None)
    if not world.events.add(p, A.COINS, -IMBUE_COST):
        return text(p, 'You do not have enough coins.')
    if c:
        world.bags.take_slot(p, ckey, 1, R_COMBINE, quiet=False)
    world.bags.take_slot(p, dkey, 1, R_COMBINE, quiet=False)
    stars[slot] = [shape, d['id'], high if c else random.randint(low, high)]
    done(world, p, key, it, worn)
    text(p, 'The Stardust was imbued.')


@on(13549)
def clear(world, p, pkt):
    guid, slot = pkt.get('QB', 0x0C)
    key, it, worn = soul_gear(world, p, guid)
    if it and slot < 4 and it.get('stars') and it['stars'][slot][1]:
        it['stars'][slot] = [it['stars'][slot][0], 0, 0]
        done(world, p, key, it, worn)


@on(13539)
def imbue_word(world, p, pkt):
    guid, word_guid = pkt.get('QQ', 0x0C)
    key, it, worn = soul_gear(world, p, guid)
    wkey, item = material(world, p, word_guid, lambda i: i.type == gear.STARWORD)
    if not it or not item:
        return
    w, info = word(item['id']), DATA.item(it['id'])
    if info.level < w['level'] or info.gear_slot not in w['slots']:
        return text(p, 'This Starword does not fit this gear.')
    if not world.events.add(p, A.COINS, -WORD_COST):
        return text(p, 'You do not have enough coins.')
    world.bags.take_slot(p, wkey, 1, R_COMBINE, quiet=False)
    it.update(word=item['id'], charge=w['charge'] * 100 if w['chargeable'] else 0)
    done(world, p, key, it, worn)
    text(p, 'The Starword was imbued.' + ('' if it['word_on'] else ' It works once its Stardusts lie in the right order.'))


@on(13540)
def recharge(world, p, pkt):
    guid, tool_guid = pkt.get('QQ', 0x0C)
    key, it, worn = forge.by_guid(world, p, guid)
    tkey, tool = material(world, p, tool_guid, charm(RECHARGER))
    w = it and word(it.get('word', 0))
    if not tool:
        return
    if not w or not w['chargeable'] or it.get('charge', 0) >= w['charge'] * 100:
        return text(p, 'This gear cannot be recharged.')
    world.bags.take_slot(p, tkey, 1, R_COMBINE, quiet=False)
    it['charge'] = min(w['charge'], it.get('charge', 0) // 100 + DATA.item(tool['id'])._u('I', 0x94)) * 100
    done(world, p, key, it, worn)


@on(13541)
def merge(world, p, pkt):
    item_id, _, n, a, b = pkt.get('IIQQQ', 0x0C)
    d = dust(item_id)
    if not d or not d[2]:
        return text(p, 'These cannot be merged.')
    if n not in MERGE_CHANCE or world.bags.count(p, item_id) < n:
        return text(p, 'Merging takes three to five Stardusts of one kind.')
    stone = next((k for k, it in p.bags.items() if k[0] != gear.STORAGE and charm(STONE)(DATA.item(it['id']))), None)
    if not stone:
        return text(p, 'You need a Stardust Merge Stone.')
    catalyst = next((g for g in (a, b) if g and material(world, p, g, charm(CATALYST))[1]), 0)
    chance, ckey = merge_chance(world, p, n, catalyst)
    if not world.events.add(p, A.COINS, -MERGE_COST.get(dust_level(item_id), 0)):
        return text(p, 'You do not have enough coins.')
    for k in filter(None, (stone, ckey)):
        world.bags.take_slot(p, k, 1, R_COMBINE, quiet=False)
    world.bags.take(p, item_id, n, R_COMBINE)
    if random.random() * 100 < chance:
        world.bags.give_new(p, d[2], 1, R_COMBINE)
        text(p, 'The Stardusts merged into %s.' % DATA.item(d[2]).name)
    else:
        text(p, 'Merging failed. The materials were lost.')


@on(13559)
def switch(world, p, pkt):
    p.vars['star_off'] = pkt.get('B', 0x0C)
    show_switch(p)
    world.combat.changed(p)


def show_switch(p):
    p.send(Writer(13559).u8(1 if p.vars.get('star_off') else 0).build())


def setup(world):
    forge.COSTS.update({3: open_cost, 4: merge_cost})
    next_drain = [time.monotonic() + DRAIN]

    def tick(now):
        if now < next_drain[0]:
            return
        next_drain[0] = now + DRAIN
        for p in world.players.values():
            if p.vars.get('star_off'):
                continue
            before = None
            for slot, it in p.equipment.items():
                w = it.get('word_on') and it.get('charge', 0) > 0 and word(it['word'])
                if w and w['chargeable']:
                    steps, it['charge'] = charge_steps(it, w), max(0, it['charge'] - 100)
                    if charge_steps(it, w) != steps or it['charge'] % 1000 == 0:
                        world.bags.refresh_gear(p, slot)
                        before = True
            if before:
                world.combat.changed(p)
    world.listen('tick', tick)
    world.listen('login', lambda p: p.vars.get('star_off') and show_switch(p))
