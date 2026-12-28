"""Ethereal Adornments (item.dat slots 18 weapon, 19 armour, 20 signet, 21 pendant): fortify, combine, evolve, alter the Radiance, decompose.

Instance fields (tooltip 0x8C04D0): +8E u8 radiance type (1 ice, 2 fire, 3 light, 4 dark), +8F u8 attribute kind, +90 u16 value,
+94 u16 evolution progress in 1/100 %. it['spirit'] = [type, kind, value], it['growth'] = progress.
SpiritEquip.slk: 0 item, 1 quality 1-6, 2 worth in an evolution, 3 worth needed, 4 evolves into, 5 crystal, 6 count, 7 coins.
SpiritEquipBoost.slk, one row per level to reach: 1 f32 bonus on the main stats, 2 stones, 3 count, 4 charms, 5 / 6 level after a failure without / with
a charm, 7 f32 chance, 8 coins. SpiritAttr.slk: 0 item, 1 crystal level, 2 crystals, 3 radiance type, 4 / 5 lowest and highest value, 6 coins.
ItemMerge.slk: 1 class (all five must share it), 2 count, 3 result, 4 coins, 5 / 6 item and count that keep the Radiance.

13560 (0x5C4930) {u64 main, 4 x u64, u8 1 = with the Glow of Athena} combine      13561 (0x5CF2D0) {u64, u8 crystal level, 8 bytes} alter
13562 (0x5C5050) {u64 target, u64 material} evolve     13563 (0x5C4DC0) {u64} decompose     13564 (0x5C53C0) {u64, u32 level, u8 charm} fortify
-> 13565 {u8 window: 1 combine, 2 alter, 3 evolve, 4 decompose, 5 fortify} (0x5D7650): the window reads its items again.
A Radiance works while the piece before it in the ring weapon - pendant - signet - armour - weapon has the same type (tooltip "Requires:")."""
import random
import struct
from collections import Counter
from functools import cache

from .. import attrs as A
from .. import forge, gear, npcs, stats
from ..bags import R_COMBINE
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

COMBINED, ALTERED, EVOLVED, DECOMPOSED, FORTIFIED = 1, 2, 3, 4, 5
WEAPON, ARMOUR, SIGNET, PENDANT = 18, 19, 20, 21
NEEDS = {WEAPON: PENDANT, ARMOUR: WEAPON, SIGNET: ARMOUR, PENDANT: SIGNET}
FIRST_RADIANT = 4                              # SpiritAttr.slk starts with Flawless pieces
SEAL, SEAL_COMBINER, SEAL_REMOVER = 3, 0x18, 0x17
# Which attribute a Radiance gives is not in the client: own choice, guided by the size of the values in SpiritAttr.slk.
KINDS = {WEAPON: {1: 20, 2: 19, 3: 1, 4: 10}, ARMOUR: {1: 29, 2: 48, 3: 55, 4: 54}, SIGNET: {1: 15, 2: 18, 3: 36, 4: 4}, PENDANT: {1: 6, 2: 9, 3: 37, 4: 1}}


def _f(v):
    return struct.unpack('<f', struct.pack('<I', int(v)))[0]


def _ids(s):
    return [int(i) for i in s.split(';') if i.strip().isdigit()]


@cache
def pieces():
    return {int(r[0]): {'quality': int(r[1]), 'worth': int(r[2]), 'need': int(r[3]), 'next': int(r[4]) if int(r[4]) > 0 else 0,
                        'crystal': int(r[5]), 'crystals': int(r[6]), 'coins': int(r[7])} for r in DATA.rows('SpiritEquip')}


@cache
def boosts():
    return {int(r[0]): {'bonus': _f(r[1]), 'stones': _ids(r[2]), 'n': int(r[3]), 'charms': _ids(r[4]), 'fail': int(r[5]), 'saved': int(r[6]),
                        'chance': _f(r[7]), 'coins': int(r[8])} for r in DATA.rows('SpiritEquipBoost')}


@cache
def radiance_rows():
    """(item, crystal level, type) -> (crystals, lowest, highest, coins)"""
    return {(int(r[0]), int(r[1]), int(r[3])): (int(r[2]), int(r[4]), int(r[5]), int(r[6])) for r in DATA.rows('SpiritAttr')}


@cache
def merges():
    return {int(r[0]): {'class': int(r[1]), 'n': int(r[2]), 'result': int(r[3]), 'coins': int(r[4]), 'keep': _ids(r[5]), 'keep_n': int(r[6])}
            for r in DATA.rows('ItemMerge')}


@cache
def crystals():
    """crystal level -> item ids"""
    out = {}
    for r in DATA.rows('ReformItemLevel'):
        out.setdefault(int(r[1]), []).append(int(r[0]))
    return out


def boost(level):
    return boosts().get(level, {'bonus': 0})['bonus']


def slot_of(item_id):
    return DATA.item(item_id).gear_slot


def new_radiance(item_id, kind=None, level=1):
    kind = kind or random.randint(1, 4)
    row = radiance_rows().get((item_id, level, kind))
    return [kind, KINDS[slot_of(item_id)][kind], random.randint(row[1], row[2])] if row else None


def created(it, info):
    """Called by world.new_item."""
    if info.id in pieces() and 'spirit' not in it:
        r = new_radiance(info.id)
        if r:
            it['spirit'] = r


def worn(p):
    return {info.gear_slot: it for it in p.equipment.values() if (info := DATA.item(it['id'])) and info.id in pieces()}


def bonuses(p):
    out, on_ = [], worn(p)
    for slot, it in on_.items():
        s, before = it.get('spirit'), on_.get(NEEDS[slot], {}).get('spirit')
        if s and before and s[0] == before[0] and it.get('durability', 1) > 0:
            out += gear.bonus(s[1], s[2])
    return out


stats.SOURCES.append(bonuses)


def piece(world, p, guid):
    key, it, on_ = forge.by_guid(world, p, guid)
    if it and it['id'] in pieces() and (on_ or key[0] != gear.STORAGE):
        return key, it, on_
    text(p, 'Only for Ethereal Adornments.')
    return None, None, False


def stock(world, p, ids, n):
    """[(item id, count)] taken from several kinds of the same material, or None"""
    out = []
    for i in ids:
        have = min(n, world.bags.count(p, i))
        if have:
            out.append((i, have))
            n -= have
    return None if n else out


def pay(world, p, coins, *materials):
    """Checks everything first, then takes coins and materials."""
    if any(m is None for m in materials):
        text(p, 'Cannot find required item in your bag.')
        return False
    if not world.events.add(p, A.COINS, -coins):
        text(p, 'You do not have enough coins.')
        return False
    for m in materials:
        for i, n in m:
            world.bags.take(p, i, n, R_COMBINE)
    return True


def ack(p, code):
    p.send(Writer(13565).u8(code).build())


@on(13564)
def fortify(world, p, pkt):
    guid, _, charm = pkt.get('QIB', 0x0C)
    key, it, on_ = piece(world, p, guid)
    if not it:
        return
    level = it.get('fortify', 0)
    row = boosts().get(level + 1)
    if not row:
        return text(p, 'This Adornment cannot be fortified further.')
    if not pay(world, p, row['coins'], stock(world, p, row['stones'], row['n']), stock(world, p, row['charms'], 1) if charm else []):
        return
    if random.random() < row['chance']:
        it['fortify'] = level + 1
        text(p, 'Fortified to +%d.' % (level + 1))
    else:
        it['fortify'] = row['saved'] if charm else row['fail']
        text(p, 'Fortifying failed.')
    forge.changed(world, p, key, on_)
    ack(p, FORTIFIED)


@on(13560)
def combine(world, p, pkt):
    *guids, keep = pkt.get('5QB', 0x0C)
    used = [world.bags.by_guid(p, g) for g in guids]
    if any(not it or k[0] == gear.STORAGE for k, it in used):
        return text(p, 'Cannot find required item in your bag.')
    rows = [merges().get(it['id']) for _, it in used]
    row, need = rows[0], Counter(k for k, _ in used)
    if not row or row['result'] <= 0 or any(not r or r['class'] != row['class'] for r in rows) or any(p.bags[k]['count'] < n for k, n in need.items()):
        return text(p, 'These items cannot be combined.')
    main = used[0][1]
    glow = stock(world, p, row['keep'], row['keep_n']) if keep and row['keep'] else []
    if not pay(world, p, row['coins'], glow):
        return
    extra = {'bound': 1} if any(it.get('bound') for _, it in used) else {}
    if row['result'] in pieces():
        extra['fortify'] = max(it.get('fortify', 0) for _, it in used)
        if main.get('gems') and any(main['gems']) and DATA.item(row['result'])._u('I', 0x1B8):
            extra['gems'] = main['gems']
        if keep and main.get('spirit'):
            extra['spirit'] = main['spirit']
    for k, n in need.items():
        world.bags.take_slot(p, k, n, R_COMBINE, quiet=False)
    world.bags.give_new(p, row['result'], 1, R_COMBINE, **extra)
    ack(p, COMBINED)


@on(13561)
def alter(world, p, pkt):
    guid, level = pkt.get('QB', 0x0C)
    key, it, on_ = piece(world, p, guid)
    if not it:
        return
    row = it.get('spirit') and radiance_rows().get((it['id'], level, it['spirit'][0]))
    if not row:
        return text(p, 'This Adornment does not have a Radiance. Cannot be altered.')
    if pay(world, p, row[3], stock(world, p, crystals().get(level, ()), row[0])):
        it['spirit'] = [*it['spirit'][:2], random.randint(row[1], row[2])]
        forge.changed(world, p, key, on_)
        ack(p, ALTERED)


@on(13562)
def evolve(world, p, pkt):
    guid, other = pkt.get('QQ', 0x0C)
    key, it, on_ = piece(world, p, guid)
    okey, food = world.bags.by_guid(p, other)
    if not it or not food or food is it or food['id'] not in pieces() or okey[0] == gear.STORAGE:
        return
    row, worth = pieces()[it['id']], pieces()[food['id']]
    if not row['next'] or not DATA.item(row['next']):
        return text(p, 'This Adornment cannot evolve.')
    if worth['quality'] < row['quality']:
        return text(p, 'The quality of the gear that you used in the evolution cannot be lower than the target gear.')
    if not world.events.add(p, A.COINS, -row['coins']):
        return text(p, 'You do not have enough coins.')
    world.bags.take_slot(p, okey, 1, R_COMBINE, quiet=False)
    it['growth'] = min(10000, it.get('growth', 0) + max(1, worth['worth'] * 10000 // row['need']))
    if food.get('bound'):
        it['bound'] = 1
    if it['growth'] >= 10000:
        it.update(id=row['next'], growth=0)
        info = DATA.item(it['id'])
        it['durability'] = info.durability
        it['gems'] = (it.get('gems') or []) + [None] * (info._u('I', 0x1B8) - len(it.get('gems') or []))
        text(p, 'Your Adornment evolved into %s.' % info.name.strip())
    forge.changed(world, p, key, on_)
    ack(p, EVOLVED)


@on(13563)
def decompose(world, p, pkt):
    key, it = world.bags.by_guid(p, pkt.get('Q', 0x0C))
    row = it and pieces().get(it['id'])
    if not row or key[0] == gear.STORAGE:
        return
    if not world.bags.fits(p, [(row['crystal'], row['crystals'])]):
        return text(p, 'Your bag is full.')
    if not world.events.add(p, A.COINS, -row['coins']):
        return text(p, 'You do not have enough coins.')
    world.bags.take_slot(p, key, 1, R_COMBINE, quiet=False)
    world.bags.give_new(p, row['crystal'], row['crystals'], R_COMBINE)
    ack(p, DECOMPOSED)


def services(npc):
    """Johnny: "Speak to Johnny in Atlantis" (stones, crystals); Dyana for the Seals beside the other gems."""
    title = npc.row_title.lower()
    return [104] if title == 'fortifying gear' else [105, 106] if title.startswith('gem, stardust') else []


def setup(world):
    if services not in npcs.EXTRA_FUNCTIONS:
        npcs.EXTRA_FUNCTIONS.append(services)
    forge.INLAYS.setdefault(SEAL, forge.embed)
