"""Pet Enhancements: the four pieces a pet wears (0 weapon, 1 artifact, 2 aegis, 3 soulcore), items of type 26; type 27 are sealed ones.

23702 {u16 bag slot, u64 pet, u8 place} wear (0x803CC0), 23703 {u64 pet, u8 place, u32 -1} take off (0x803E50), 23704 {u64 sealed item} open it (0x6CC730)
23705 {u64 item, u8 1 = safeguard charm} fortify (0x767220, PetEquipIntensify.slk), 23706 {u64 item, u64 consumed item} manufacture (0x766E00)
23707 {u64 item, u64 glyph} (0x722ED0, PetEquipEnchant.slk), 23708 {u64 item} disassemble, 23709 {u64 item, u64 conduit stone}, 23710 {u64 item, u64 unbind charm} (0x6CBC90)
23711 {u64 higher item, u64 lower item} transfer (0x5CD770, 0x5CDA50, PetEquipSwitch.slk: quality, percent, coins)

item.dat: +94 place, +95 quality, +96 pet level, +97 exalted level, +98 2 x u16 manufacturing bonus id, +9C 2 x value, +A0 4 x u16 reward id for fortify
levels 3, 6, 8, 10, +A8 4 x value (id 52: a skill), +B0 manufacturing limit.
Item instance (tooltip 0x8BF440): +15 u8 fortify level, +16 u16 basic power %, +18 u32 glyph, +1C u16 its strength x 10, +1E u8 times manufactured,
+1F 4 x {u16 value, u16 most}, +2F 2 x {u8 id, u16 value, 2 bytes}, +39 4 x the same, +4D u8 conduit stones used (5 at most).
What a value is worth: 0x88CB50 with PetEquipParam.slk and the attribute table at 0xAFF180, followed exactly below."""
import random
import re
import struct
from functools import cache

from .. import attrs as A
from .. import gear, items, pets
from ..bags import R_COMBINE
from ..chat import command_
from ..data import DATA
from ..handlers import on
from ..items import new_guid
from ..social import text
from .pet_forge import at, pay, take_some

GEAR, SEALED = 26, 27
FORTIFY, MANUFACTURE, DISASSEMBLE, TRANSFER = 84, 85, 86, 103
CONDUITS, UNBIND, MOST_CONDUITS = (4905, 4906), (4907, 4908), 5
REWARD_LEVELS, SKILL = (3, 6, 8, 10), 52
ATTRIBUTES = ((15, 1, 168, 10), (18, 4, 37, 166), (29, 36, 50, 81), (48, 167, 51, 85))      # by place, from 0xAFF180
SPECIAL = {166: (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK), 167: (A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF),
           168: (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)}
# --- own values
MOST_VALUE = {1: 80, 2: 100, 3: 120, 4: 140}           # the "x / most" of the four powers by quality
ROLL = (.35, .9)                                       # a new piece has this share of them
MANUFACTURE_GAIN, CONDUIT_GAIN = (.04, .10), 1         # share of "most" added per manufacture; points per conduit stone
SCRAP = {1: (4676, 2), 2: (4677, 3), 3: (4678, 3), 4: (4679, 2)}      # disassembling: crystals by quality, and a conduit stone from quality 2 on


class Info:
    """item.dat record of a type 26 item"""

    def __init__(self, i):
        self.place, self.quality, self.level, self.field = i.raw[0x94:0x98]
        v = struct.unpack_from('<2H2H4H4H', i.raw, 0x98)
        self.made = list(zip(v[0:2], v[2:4]))
        self.rewards = list(zip(v[4:8], v[8:12]))
        self.limit = i.raw[0xB0]


@cache
def info(item_id):
    i = DATA.item(item_id)
    return Info(i) if i and i.type == GEAR else None


@cache
def row(level):
    """PetEquipIntensify.slk: rate, level after a failure, basic power, stones, number, charms, pet level of the gear, coins"""
    r = next((r for r in DATA.rows('PetEquipIntensify') if int(r[0]) == level), None)
    ids = lambda s: tuple(map(int, s.split(';')))
    return r and (int(r[1]), int(r[2]), int(r[3]), ids(r[4]), int(r[5]), ids(r[6]), int(r[7]), int(r[8]))


def state(it):
    """The enhancement's own numbers, rolled the first time they are needed."""
    if 'pe' not in it:
        i = info(it['id'])
        most = MOST_VALUE.get(i.quality, 80)
        it['pe'] = {'level': 0, 'power': 0, 'glyph': 0, 'gp': 0, 'made': 0, 'conduits': 0, 'most': [most] * 4,
                    'value': [int(most * random.uniform(*ROLL)) for _ in range(4)]}
    return it['pe']


def power(e):
    return row(e['level'])[2] + e['conduits']


def made_bonus(i, e):
    """The two manufacturing bonuses grow to the values of item.dat over the ten times a piece can be manufactured."""
    return [(k, max(1, v * min(e['made'], i.limit) // i.limit)) for k, v in i.made] if e['made'] else []


def rewards(i, e):
    return [r for r, level in zip(i.rewards, REWARD_LEVELS) if e['level'] >= level]


def wire(it, bag=0xFF, slot=0xFF):
    """Bytes +15..+4D of the item instance, see items.pack."""
    i, e = info(it['id']), state(it)
    b = bytearray(0x4E - 0x15)
    put = lambda fmt, off, *v: struct.pack_into('<' + fmt, b, off - 0x15, *v)
    put('BHIHB', 0x15, e['level'], power(e), 0, 0, 0)
    put('IHB', 0x18, e['glyph'], e['gp'], e['made'])
    for n in range(4):
        put('HH', 0x1F + 4 * n, e['value'][n], e['most'][n])
    for n, (k, v) in enumerate(made_bonus(i, e)):
        put('BH', 0x2F + 5 * n, k, v)
    for n, (k, v) in enumerate(rewards(i, e)):
        put('BH', 0x39 + 5 * n, k, v)
    put('B', 0x4D, e['conduits'])
    return bytes(b)


def worth(place, n, value, power_, quality, glyph):
    """0x88CB50; the experience resistance (id 85) is not used by this server."""
    coef = int(next(r for r in DATA.rows('PetEquipParam') if int(r[0]) == place)[n + 1])
    x = (value + 50) * coef * (power_ + 100) / 100
    x = x * ((quality - 1 if quality >= 2 else 0) * 7 + 100) / 100
    return int(x * (glyph + 1000) / 1000 / 2000)


def piece_mods(it):
    i, e = info(it['id']), state(it)
    out = []
    for n, kind in enumerate(ATTRIBUTES[i.place]):
        v = worth(i.place, n, e['value'][n], power(e), i.quality, e['gp'])
        out += [(a, 0, v) for a in SPECIAL[kind]] if kind in SPECIAL else gear.bonus(kind, v)
    for kind, v in made_bonus(i, e) + [r for r in rewards(i, e) if r[0] != SKILL]:
        out += gear.bonus(kind, v)
    return out


def pet_mods(d):
    """For pets.stats: everything the four pieces give."""
    out = []
    for it in d.get('gear', {}).values():
        out += piece_mods(it)
    return out


def pet_skills(d):
    """Skills unlocked at fortify +10 (reward kind SKILL = 52) on equipped pet enhancements."""
    out = []
    for it in d.get('gear', {}).values():
        i = info(it['id'])
        if i:
            out += [v for k, v in rewards(i, state(it)) if k == SKILL and v]
    return out


def pet_record(d):
    return {'gear': {int(k): items.pack(it, 0, int(k)) for k, it in d['gear'].items()}} if d.get('gear') else {}


# ------------------------------------------------------------------ where a piece is
def piece(world, p, guid):
    """(bag key or None, item, pet or None) of an enhancement in the bags or worn by one of the pets"""
    key, it = world.bags.by_guid(p, guid)
    if it and info(it['id']) and key[0] != gear.STORAGE:
        return key, it, None
    for d in p.pets:
        for it in d.get('gear', {}).values():
            if it['guid'] == guid:
                return None, it, d
    return None, None, None


def changed(world, p, key, d):
    if key:
        world.bags.show(p, key)
    elif d:
        world.pets.refresh(p, d)


def drop(world, p, key, it, d):
    if key:
        world.bags.take_slot(p, key, 1, R_COMBINE)
    else:
        d['gear'] = {k: x for k, x in d['gear'].items() if x is not it}
        world.pets.refresh(p, d)


# ------------------------------------------------------------------ wearing
@on(23702)
def wear(world, p, pkt):
    slot, guid, place = pkt.get('HQB', 0x0C)
    d = world.pets.find(p, guid)
    key = next(((t, slot) for t in (gear.COMMON, gear.MATERIAL) if p.bags.get((t, slot)) and info(p.bags[t, slot]['id'])), None)
    if not d or not key:
        return
    i = info(p.bags[key]['id'])
    if i.place != place or d['level'] < i.level or d.get('field', 0) < i.field:
        return text(p, 'Level or position do not match requirements')
    worn = d.setdefault('gear', {})
    new, old = world.bags.take_slot(p, key), worn.get(str(place))
    if DATA.item(new['id']).binds:
        new['bound'] = 1
    worn[str(place)] = new
    state(new)
    if old:
        world.bags.give(p, old)
    world.pets.refresh(p, d)


@on(23703)
def take_off(world, p, pkt):
    guid, place = pkt.get('QB', 0x0C)
    d = world.pets.find(p, guid)
    it = d and d.get('gear', {}).get(str(place))
    if it and world.bags.give(p, it):
        del d['gear'][str(place)]
        world.pets.refresh(p, d)


@on(23704)
def unseal(world, p, pkt):
    """The sealed piece 49005 "Isfaris" opens to 49505, all 68 pairs lie 500 apart and share their names."""
    key, it = world.bags.by_guid(p, pkt.get('Q', 0x0C))
    if not it or DATA.item(it['id']).type != SEALED or not info(it['id'] + 500):
        return
    new = world.new_item(it['id'] + 500, 1, **({'bound': 1} if it.get('bound') else {}))
    state(new)
    if world.bags.fits(p, [(new['id'], 1)]) and world.bags.take_slot(p, key):
        world.bags.give(p, new)


# ------------------------------------------------------------------ improving
@on(23705)
def fortify(world, p, pkt):
    guid, charm = pkt.get('QB', 0x0C)
    key, it, d = piece(world, p, guid)
    if not it or not at(world, p, FORTIFY):
        return
    i, e = info(it['id']), state(it)
    r = row(e['level'] + 1)
    if not r or r[6] > i.level:
        return text(p, 'The Fortification Level is at its maximum')
    rate, after, _, stones, n, charms, _, coins = r
    if sum(world.bags.count(p, s) for s in stones) < n:
        return text(p, 'You need %d Enhancement Fortify Stones.' % n)
    if charm and not any(world.bags.count(p, c) for c in charms):
        return text(p, 'The chosen charm is missing.')
    if not pay(world, p, coins):
        return
    bound = world.bags.count(p, stones[0]) or charm and world.bags.count(p, charms[0])          # the first of each list is the bound kind
    take_some(world, p, stones, n)
    if charm:
        take_some(world, p, charms, 1)
    if bound:
        it['bound'] = 1
    if random.random() * 100 < rate:
        e['level'] += 1
        text(p, 'The enhancement has been fortified to +%d.' % e['level'])
    else:
        e['level'] = max(0, e['level'] - 1) if charm else after
        text(p, 'Fortifying failed.')
    changed(world, p, key, d)


@on(23706)
def manufacture(world, p, pkt):
    a, b = pkt.get('QQ', 0x0C)
    (key, it, d), (key2, food, d2) = piece(world, p, a), piece(world, p, b)
    if not it or not food or it is food or not at(world, p, MANUFACTURE):
        return
    i, j, e = info(it['id']), info(food['id']), state(it)
    if (i.place, i.level, i.field) != (j.place, j.level, j.field):
        return text(p, 'The Enhancement type and level must match')
    if e['made'] >= i.limit + e['conduits']:
        return text(p, 'This Enhancement cannot be manufactured any more.')
    if food.get('bound'):
        it['bound'] = 1
    drop(world, p, key2, food, d2)
    e['made'] += 1
    for n in range(4):
        e['value'][n] = min(e['most'][n], e['value'][n] + max(1, int(e['most'][n] * random.uniform(*MANUFACTURE_GAIN))))
    changed(world, p, key, d)


@on(23707)
def engrave(world, p, pkt):
    a, b = pkt.get('QQ', 0x0C)
    key, it, d = piece(world, p, a)
    gkey, glyph = world.bags.by_guid(p, b)
    r = glyph and next((r for r in DATA.rows('PetEquipEnchant') if int(r[0]) == glyph['id']), None)
    if not it or not r:
        return
    i = info(it['id'])
    if i.level < int(r[3]) or i.quality < int(r[4]) or str(i.place) not in r[5].split(';'):
        return text(p, 'Gear cannot be enchanted.')
    m = re.search(r'Attributes by (\d+)(?:-(\d+))?%', DATA.item(glyph['id']).desc)
    lo, hi = int(m[1]), int(m[2] or m[1])
    world.bags.take_slot(p, gkey, 1, R_COMBINE)
    state(it).update(glyph=glyph['id'], gp=random.randint(lo * 10, hi * 10))
    it['bound'] = 1
    changed(world, p, key, d)


@on(23708)
def disassemble(world, p, pkt):
    key, it, d = piece(world, p, pkt.get('Q', 0x0C))
    if not it or not at(world, p, DISASSEMBLE):
        return
    i = info(it['id'])
    item, n = SCRAP.get(i.quality, SCRAP[1])
    out = [(item, n)] + ([(CONDUITS[1], 1)] if i.quality >= 2 else [])
    if not world.bags.fits(p, out):
        return text(p, 'Your bag is full.')
    drop(world, p, key, it, d)
    for item, n in out:
        world.bags.give_new(p, item, n, R_COMBINE)


@on(23709)
def conduit(world, p, pkt):
    key, it, d = piece(world, p, pkt.get('Q', 0x0C))
    skey, stone = world.bags.by_guid(p, pkt.get('Q', 0x14))
    if not it or not stone or stone['id'] not in CONDUITS:
        return
    e = state(it)
    if e['conduits'] >= MOST_CONDUITS:
        return text(p, 'No more Arcane Conduit Stones can be used on this Enhancement.')
    world.bags.take_slot(p, skey, 1, R_COMBINE)
    e['conduits'] += 1
    e['value'] = [min(m, v + CONDUIT_GAIN) for v, m in zip(e['value'], e['most'])]
    if stone['id'] == CONDUITS[0]:
        it['bound'] = 1
    changed(world, p, key, d)


@on(23710)
def unbind(world, p, pkt):
    """"Glyphs will vanish once the Bound status is removed\""""
    key, it, d = piece(world, p, pkt.get('Q', 0x0C))
    ckey, charm = world.bags.by_guid(p, pkt.get('Q', 0x14))
    if not it or not charm or charm['id'] not in UNBIND or not it.get('bound'):
        return
    world.bags.take_slot(p, ckey, 1, R_COMBINE)
    it.pop('bound')
    state(it).update(glyph=0, gp=0)
    changed(world, p, key, d)


@on(23711)
def transfer(world, p, pkt):
    """Fortify level, conduit stones, glyph and the four powers move to the better piece; the other one is gone."""
    a, b = pkt.get('QQ', 0x0C)
    (key, it, d), (key2, old, d2) = piece(world, p, a), piece(world, p, b)
    if not it or not old or it is old or not at(world, p, TRANSFER):
        return
    i, j = info(it['id']), info(old['id'])
    if i.place != j.place:
        return text(p, 'Target gear and source gear must be of the same type to be able to transfer.')
    if (i.level, i.field) <= (j.level, j.field):
        return text(p, "Target gear's level must be higher than the source gear's level to start transfer.")
    r = next(r for r in DATA.rows('PetEquipSwitch') if int(r[0]) == i.quality)
    if not pay(world, p, int(r[2])):
        return
    e, s = state(it), state(old)
    e.update(level=s['level'], glyph=s['glyph'], gp=s['gp'], conduits=s['conduits'])
    e['value'] = [min(m, int(v * (1 + random.uniform(0, int(r[1])) / 100))) for v, m in zip(s['value'], e['most'])]
    if old.get('bound'):
        it['bound'] = 1
    drop(world, p, key2, old, d2)
    changed(world, p, key, d)


def bound_gear(d):
    """"A bound Pet Enhancement is equipped. The Pet cannot be traded\""""
    return any(it.get('bound') for it in d.get('gear', {}).values())


def setup(world):
    if pet_mods not in pets.EXTRA_STATS:
        pets.EXTRA_STATS.append(pet_mods)
        pets.RECORD_EXTRA.append(pet_record)


@command_('petgear', 'petgear [LEVEL 70/100/130]   (one piece for each place)')
def _petgear(world, p, args, say):
    level = int(args[0]) if args else 70
    for place in range(4):
        ids = [i for i in range(49505, 49569) if info(i) and info(i).place == place and info(i).level == level and not info(i).field]
        world.bags.give_new(p, random.choice(ids), 1)
