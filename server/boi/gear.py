"""item.dat records: what an item is and which attributes it gives.

Offsets are into the raw struct (docs/PROTOCOL.md, "item.dat"). Bonus attribute ids come from the tooltip
code at 0x88D0F0, what a fortify level adds from 0x88CF80. An item instance is a dict; its optional keys:
fortify, durability, bound, gems [id or None], perfect [sockets], charm (Talisman), rand / rand2 [[kind, value, RandAttr id]] of
unpurified / other gear, insignia, glow, bless, astral, sealed, up (awakening), grow and grow_exp (weapon level)."""
import json
import os
import random
import re
import struct
from functools import cache, cached_property
from statistics import median

from . import attrs as A

CONSUMABLE, WEAPON, ARMOUR, MISC, SKILLBOOK, ORE, JUNK, SEAL, RECIPE, CRYSTAL, CHARM, CHALICE = 0, 1, 2, 4, 7, 9, 10, 11, 12, 13, 14, 15
EMOTE, STARDUST, STARWORD = 17, 20, 21
PET_GEAR, PET_GEAR_SEALED = 26, 27     # systems/pet_gear.py
COMPASS = {24: 100, 28: 200}           # Phasing and Exalted Compass -> full energy
COMMON, MATERIAL, STORAGE, QUEST = 0, 1, 2, 3          # bag tabs of the client
MATERIAL_TYPES = {ORE, RECIPE}         # gems and charms stay beside the gear: the inlay window names both by slot only
FORTIFY = tuple(n * (n + 5) for n in range(21))          # percent of the base stats, shown as (+6%) in the tooltip
# item.dat slot -> equipment slot (switch at 0x6F7350); rings may use 9 or 10
SLOTS = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 11, 11: 12, 12: 13, 13: 14, 14: 15, 15: 16, 16: 17, 17: 21,
         18: 22, 19: 23, 20: 24, 21: 25}
CHALICE_SLOT = 18
FLAT = {1: A.HIT, 4: A.DODGE, 5: A.STR, 6: A.VIT, 7: A.DEX, 8: A.INT, 9: A.SPI, 10: A.CRIT, 12: A.HOLY_HIT, 14: A.LUCKY_HIT, 16: A.ATK_MIN,
        17: A.ATK_MAX, 18: A.MAGIC_ATK, 19: A.FIRE_ATK, 20: A.ICE_ATK, 21: A.LIGHT_ATK, 22: A.DARK_ATK, 29: A.DEF, 31: A.FIRE_DEF,
        32: A.ICE_DEF, 33: A.LIGHT_DEF, 34: A.DARK_DEF, 35: A.HOLY_DEF, 36: A.MAX_HP, 37: A.MAX_MP, 40: A.HP_REGEN, 41: A.MP_REGEN,
        48: A.MAGIC_DEF, 50: A.PHYS_RES, 51: A.MAGIC_RES, 53: A.FREEZE_RES, 54: A.SLEEP_RES, 55: A.STUN_RES, 56: A.SILENCE_RES,
        59: A.FREEZE_RES, 60: A.STUN_RES, 61: A.SLEEP_RES, 62: A.SILENCE_RES, 74: A.MAX_SP,
        75: A.FIRE_SUB, 76: A.ICE_SUB, 77: A.LIGHT_SUB, 78: A.DARK_SUB, 79: A.PHYS_SUB, 80: A.MAGIC_SUB, 81: A.CRIT_ODDS_SUB,
        82: A.CRIT_HURT_ADD, 83: A.CRIT_HURT_SUB, 86: A.HEAL_ADD, 87: A.BE_HEALED_ADD, 165: A.LUCKY_RES}
PERCENT = {2: A.ATTACK_SPEED, 3: A.SPEED, 24: A.MAGIC_ATK, 25: A.FIRE_ATK, 26: A.ICE_ATK, 27: A.LIGHT_ATK, 28: A.DARK_ATK, 30: A.DEF,
           38: A.MAX_HP, 39: A.MAX_MP, 49: A.MAGIC_DEF, 63: A.HP_REGEN, 64: A.MP_REGEN, 65: A.HIT, 66: A.DODGE, 67: A.STR, 68: A.VIT,
           69: A.DEX, 70: A.INT, 71: A.SPI}
BLESS = 1.15             # blessed gear, float at 0xB00FAC
WEAPON_BASE = {0x1A8: A.ATK_MIN, 0x1AA: A.ATK_MAX, 0x1AC: A.MAGIC_ATK}
ARMOUR_BASE = {0x1A2: A.DEF, 0x1A4: A.MAGIC_DEF, 0x1A6: A.MAX_HP, 0x1A8: A.MAX_MP, 0x1AA: A.HIT, 0x1AC: A.DODGE, 0x1AE: A.ATK_MIN,
               0x1B0: A.ATK_MAX, 0x1B2: A.MAGIC_ATK}
# EquipUp.slk columns with the growth of the main stats per awakening level (0x8C04D0, 0x8BFF00)
UP_COLUMNS = {0x1A2: 12, 0x1A4: 13, 0x1A6: 20, 0x1A8: 21, 0x1AA: 17, 0x1AC: 18, 0x1AE: 14, 0x1B0: 15, 0x1B2: 16}
UP_WEAPON = {0x1A8: 14, 0x1AA: 15, 0x1AC: 16}
# gem kind (item.dat +98) -> attribute id, from the gems' texts; 31-39 are Ethereal Seals
GEM_KINDS = {1: 15, 2: 18, 3: 29, 4: 48, 5: 36, 6: 37, 7: 19, 8: 20, 9: 21, 10: 22, 11: 31, 12: 32, 13: 33, 14: 34, 15: 5, 16: 7, 17: 6, 18: 8, 19: 9,
             20: 10, 21: 14, 22: 1, 23: 4, 24: 12, 25: 35, 31: 15, 32: 18, 33: 4, 34: 1, 35: 36, 36: 19, 37: 20, 38: 21, 39: 22}
ADD_WHITE, ADD_YELLOW, ADD_GEM = 88, 89, 90        # random attributes that raise the main stats, the fixed bonuses, the gems (percent)
TALISMAN_WORDS = (('stun time', 60), ('sleep time', 61), ('silence time', 62), ('freeze time', 59), ('movement speed', 3), ('attack speed', 2),
                  ('fire attack', 19), ('ice attack', 20), ('light attack', 21), ('dark attack', 22), ('physical attack', 15), ('magic attack', 18))
# not in the client, own values
RANDOM_COUNT = {2: 2, 3: 3, 4: 4, 5: 5, 6: 5}      # random attributes of new gear without fixed bonuses, by quality
TIER_ODDS = (60, 30, 10, 5, 5)                     # the weak, middle and strong row of a reforged attribute
RANDOM_RANGE = (.55, 1.1)                          # their size against the fixed bonuses of gear of that level

with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'attr_names.json'), encoding='utf-8') as _f:
    ATTR_NAMES = json.load(_f)                     # attribute id -> the name the tables use (tools/data/build_attr_names.py)
ATTR_ID = {n: i for i, n in enumerate(ATTR_NAMES) if i}


def bonus(kind, value):
    """One item bonus as [(attribute, percent, flat)]."""
    if kind in FLAT:
        return [(FLAT[kind], 0, value)]
    if kind in PERCENT:
        return [(PERCENT[kind], value, 0)]
    if kind == 15:
        return [(A.ATK_MIN, 0, value), (A.ATK_MAX, 0, value)]
    if kind == 23:
        return [(A.ATK_MIN, value, 0), (A.ATK_MAX, value, 0)]
    if kind == 164:
        return [(A.PHYS_RES, 0, value), (A.MAGIC_RES, 0, value)]
    return []


class Item:
    """One item.dat record."""

    def __init__(self, d):
        self.id, self.type, self.name, self.desc = int(d['id']), int(d['type']), d['name'] or '', d['desc'] or ''
        self.raw = bytes.fromhex(d['raw'])
        self.level, self.quality, self.price = int(d['level']), self._u('H', 0x18), int(d['price'])

    def _u(self, fmt, off):
        n = struct.calcsize('<' + fmt)
        return struct.unpack_from('<' + fmt, self.raw, off)[0] if off + n <= len(self.raw) else 0

    movable = property(lambda s: s._u('B', 0x47) != 0)
    sellable = property(lambda s: s._u('B', 0x49) != 0 and s.price > 0)
    tradeable = property(lambda s: s._u('B', 0x60) != 0)          # the mail and shop windows refuse 0
    binds = property(lambda s: s._u('B', 0x69) != 0)
    cooldown = property(lambda s: (s._u('H', 0x70), s._u('I', 0x74)))         # (group, milliseconds)
    is_gear = property(lambda s: s.type in (WEAPON, ARMOUR))
    gear_slot = property(lambda s: s._u('H', 0xA0) if s.is_gear else None)
    sex = property(lambda s: s._u('B', 0xA2))
    class_mask = property(lambda s: s._u('B', 0xA3))
    need_level = property(lambda s: s._u('I', 0xA4) if s.is_gear else s.level)
    durability = property(lambda s: min(0xFFFF, s._u('I', 0xC0)) if s.is_gear else 0)
    set_id = property(lambda s: s._u('I', 0xC8) if s.is_gear else 0)
    heal_hp = property(lambda s: s._u('I', 0x98) if s.type == CONSUMABLE else 0)
    heal_mp = property(lambda s: s._u('I', 0x9C) if s.type == CONSUMABLE else 0)
    status = property(lambda s: (s._u('H', 0xA6), s._u('B', 0xA8)) if s.type == CONSUMABLE else (0, 0))
    tier = property(lambda s: s._u('I', 0xAC))                                 # row of the fortify and embedding fees
    max_fortify = property(lambda s: min(20, s._u('I', 0x18C)) if s.is_gear else 0)
    insignia = property(lambda s: (s._u('I', 0xEC), s._u('i', 0xF0)) if s.is_gear else (0, 0))      # what a Soul Insignia Charm wakes
    sealable = property(lambda s: s.is_gear and s._u('B', 0xB9) != 0)
    purified = property(lambda s: s.is_gear and s._u('B', 0x17D) != 0)
    glow = property(lambda s: s.service(0x134, 0x138, 0x150))                  # Activate Glow: (material ids, count, coins) or None
    bless = property(lambda s: s.service(0x158, 0x15C, 0x174))
    always_blessed = property(lambda s: s.type == ARMOUR and s._u('B', 0x1B6) != 0)
    transfers = property(lambda s: s.is_gear and s._u('B', 0x190) != 0)
    reforges = property(lambda s: s.is_gear and s._u('i', 0x194) > 0)
    remains = property(lambda s: max(0, s._u('i', 0x90)) if s.is_gear else 0)      # item gained by deconstructing
    astral = property(lambda s: (s._u('I', 0x1E4), s._u('i', 0x1E8), (s._u('I', 0x1EC), s._u('I', 0x1F0)))
                      if s.type == WEAPON and s._u('i', 0x1DC) > 0 and s._u('I', 0x1D4) and s._u('i', 0x1EC) > 0 else None)
    grows = property(lambda s: (s._u('I', 0x1BC), s._u('H', 0x1C4), s._u('I', 0x1C0), s._u('I', 0x1D0))
                     if s.type == WEAPON and s._u('I', 0x1D0) else None)       # (attribute id, per level, most, exp per level)

    def service(self, flag, ids, count):
        if not self.is_gear or not self._u('B', flag):
            return None
        return [i for i in struct.unpack_from('<6I', self.raw, ids) if i], self._u('I', count), self._u('I', count + 4)

    @property
    def equip_slot(self):
        return CHALICE_SLOT if self.type == CHALICE else SLOTS.get(self.gear_slot)

    @property
    def stack(self):
        """Gems (type 11) lie one per slot: the client draws no number on them and its combine window takes one item per gem."""
        return 1 if self.is_gear or self.type in (CHALICE, EMOTE, SKILLBOOK, SEAL, PET_GEAR, PET_GEAR_SEALED) or 'Pet' in self.name and 'Egg' in self.name else 99

    @property
    def bag(self):
        if self.type == JUNK:
            return QUEST
        return MATERIAL if self.type in MATERIAL_TYPES else COMMON

    @property
    def trade(self):
        """(item id, count) an NPC wants for it instead of coins; id 100 stands for alms. None: coins."""
        item, count = self._u('I', 136), self._u('I', 12)
        return (item, count) if item and count else None

    @property
    def sell_price(self):
        """The tooltip's own formula (0x8B7520)."""
        return max(1, self.price // 10000)

    @cached_property
    def base(self):
        """Main stats {attribute: value}, the part that fortifying raises."""
        table = WEAPON_BASE if self.type == WEAPON else ARMOUR_BASE if self.type == ARMOUR else {}
        return {a: v for off, a in table.items() if 0 < (v := self._u('H', off)) < 0xFFFF}

    @cached_property
    def bonuses(self):
        if not self.is_gear or len(self.raw) < 0xEC:
            return []
        return [(k, v) for k, v in zip(self.raw[0xD0:0xD5], struct.unpack_from('<5i', self.raw, 0xD8)) if k and v]

    def usable_by(self, p):
        return (self.sex in (p.sex, 255) or self.sex > 1) and (not self.class_mask or self.class_mask >> p.profession & 1) and p.level >= self.need_level


def sockets(info):
    """Free sockets on new gear, by quality. Our own rule."""
    if info.is_gear and 18 <= info.gear_slot <= 21:                            # Ethereal Adornments: room for Seals
        return [None] * min(4, info._u('I', 0x1B8))
    return [None] * min(4, max(0, info.quality)) if info.is_gear and info.gear_slot <= 11 else []


@cache
def up_table():
    """EquipUp.slk: item id -> its row. 1 material (0 = Deity Debris), 3 + 4 per level materials, 5 + 6 per level coins, 7-21 growth as f32."""
    f = lambda v: struct.unpack('<f', struct.pack('<I', int(v or 0) & 0xFFFFFFFF))[0]
    return {int(r[0]): [int(v or 0) for v in r[:7]] + [f(v) for v in r[7:]] for r in _data().rows('EquipUp')}


def _data():
    from .data import DATA                         # imports this module itself
    return DATA


def main_stats(it, info):
    """Main stats with fortify level, awakening and blessing, the way the tooltip counts them (0x8B4060)."""
    row, up = up_table().get(info.id), it.get('up', 0)
    out, columns = dict(info.base), UP_WEAPON if info.type == WEAPON else UP_COLUMNS
    if row and up:
        for off, a in (WEAPON_BASE if info.type == WEAPON else ARMOUR_BASE).items():
            if a in out and off in columns:
                out[a] += row[columns[off]] * up
    k = 1 + (FORTIFY[min(20, it.get('fortify', 0))] + extra(it, ADD_WHITE)) / 100
    if info.is_gear and 18 <= info.gear_slot <= 21:
        from .systems.adornments import boost
        k = 1 + boost(it.get('fortify', 0))
    if it.get('bless') or info.always_blessed:
        k *= BLESS
    return {a: int(v * k) for a, v in out.items()}


def rolled(it):
    return [*it.get('rand', ()), *it.get('rand2', ())]


def extra(it, kind):
    return sum(v for k, v, _ in rolled(it) if k == kind)


def gem_values(it):
    """Per socket None or (gem, attribute id, value, perfect). Every perfect gem lifts all of them by one step of item.dat +A2 (10 %)."""
    gems, perfect = it.get('gems', ())[:4], it.get('perfect', ())
    step = min(4, sum(1 for i, g in enumerate(gems) if g and i in perfect))
    out = []
    for i, g in enumerate(gems):
        info = g and _data().item(g)
        out.append((g, GEM_KINDS.get(info._u('B', 0x98), 0), info._u('H', 0xA2 + 2 * step), i in perfect) if info else None)
    return out


@cache
def talisman(item_id):
    """(attribute id, value) of a Talisman, from its text: "Increases Magic Attack by 8%." """
    info = _data().item(item_id)
    m = re.search(r'(?:Shortens|Increases)\s+([A-Za-z ]+?)\s+by\s+([\d.]+)(%?)', info.desc) if info else None
    kind = m and next((k for w, k in TALISMAN_WORDS if w in m[1].lower()), 0)
    if not kind:
        return None
    return {15: 23, 18: 24}.get(kind, kind) if m[3] and kind in (15, 18) else kind, int(float(m[2]))


@cache
def engraving(item_id):
    """(52 = AddSkill, skill_id) of an Engraving Blade (type SEAL, +96 == 4, skill id at +A2; 0x8BB3F0 / 0x8BAC90)."""
    info = _data().item(item_id)
    if not info or info.type != SEAL or info._u('B', 0x96) != 4:
        return None
    sid = info._u('H', 0xA2)
    return (52, sid) if sid else None


def mount_speed(p):
    """Bonus riding speed percentage (item bonus kind 58 RiderMoveSpeed, e.g. 36578 Mantle of Haste)."""
    total = 0
    for it in p.equipment.values():
        info = _data().item(it['id'])
        if not info or (info.is_gear and info.durability and it.get('durability', 1) <= 0):
            continue
        total += sum(v for k, v in info.bonuses if k == 58)
        total += sum(v for k, v, _ in rolled(it) if k == 58)
    return total


@cache
def typical():
    """What fixed bonuses gear has: {(slot, class mask): kinds}, {kind: {level: middle value}}"""
    kinds, sizes = {}, {}
    for i in _data().item_infos.values():
        if i.is_gear and i.need_level > 1:
            for k, v in i.bonuses:
                if k in FLAT or k in (15,):
                    kinds.setdefault((i.gear_slot, i.class_mask), set()).add(k)
                    kinds.setdefault((i.gear_slot, 0), set()).add(k)
                    sizes.setdefault(k, {}).setdefault(i.need_level, []).append(v)
    return kinds, {k: {l: median(v) for l, v in by.items()} for k, by in sizes.items()}


@cache
def random_rows():
    """RandAttr.slk: attribute id -> [(row id, group, lowest, highest)]"""
    out = {}
    for r in _data().rows('RandAttr'):
        if r[5] in ATTR_ID and int(r[4]) > 0 and _data().text(r[1]) != 'Test':
            out.setdefault(ATTR_ID[r[5]], []).append((int(r[0]), int(r[2]), int(r[3]), int(r[4])))
    return out


def roll(info, count, keep=()):
    """count random attributes [[kind, value, RandAttr id]] fit for this gear, besides the kept ones."""
    kinds, sizes = typical()
    own, any_class = (kinds.get((info.gear_slot, m), set()) - {k for k, *_ in keep} for m in (info.class_mask, 0))
    pool = random.sample(sorted(own), len(own)) + random.sample(sorted(any_class - own), len(any_class - own))
    out, level = [], max(1, info.need_level)
    for kind in pool:
        if len(out) >= count:
            break
        near = min(sizes[kind], key=lambda l: abs(l - level)) if sizes.get(kind) else None
        if near is None:
            continue
        size = sizes[kind][near] * (min(1, level / near) if level < near else 1)
        low, high = size * RANDOM_RANGE[0], size * RANDOM_RANGE[1]
        rows = [r for r in random_rows().get(kind, ()) if r[2] <= high and r[3] >= low] or random_rows().get(kind, ())
        if rows:
            rid, _, a, b = random.choice(rows)
            out.append([kind, max(1, random.randint(int(max(a, min(low, b))), int(max(a, min(high, b), min(low, b))))), rid])
    return out


@cache
def reforge_pool(item_id):
    """What reforging can give this gear: {attribute id: [(RandAttr row, lowest, highest), weakest first]}. The last column of
    ReRandAttrCtrl.slk is the group (third column of RandAttr.slk), the way the client lists the possible attributes (0x738530)."""
    group = next((int(r[7]) for r in _data().rows('ReRandAttrCtrl') if int(r[0]) == item_id), 0)
    out = {}
    for r in _data().rows('RandAttr'):
        if group and int(r[2]) == group and r[5] in ATTR_ID:
            out.setdefault(ATTR_ID[r[5]], []).append((int(r[0]), int(r[3]), int(r[4])))
    return {k: sorted(v, key=lambda t: t[2]) for k, v in out.items()}


def reforged(item_id, count, keep=()):
    """count new attributes besides the kept ones; bonuses to the main stats, the fixed bonuses and the gems exclude each other."""
    pool, out, special = reforge_pool(item_id), [], {ADD_WHITE, ADD_YELLOW, ADD_GEM}
    taken = {k for k, *_ in keep}
    while len(out) < count:
        kinds = [k for k in pool if k not in taken and not (k in special and taken & special)]
        if not kinds:
            break
        kind = random.choice(kinds)
        rid, low, high = random.choices(pool[kind], TIER_ODDS[:len(pool[kind])])[0]
        out.append([kind, random.randint(low, high), rid])
        taken.add(kind)
    return out


def new_random(info):
    """Random attributes of a fresh item: reforgeable gear always, other gear when it has no fixed bonuses."""
    m = re.search(r'Has (\d) random', info.desc)
    n = int(m[1]) if m else RANDOM_COUNT.get(info.quality, 0) if info.is_gear and info.gear_slot <= 11 and (info.reforges or not info.bonuses) else 0
    if not n or info.need_level < 2:
        return {}
    n = min(5, n)
    return {'rand2' if info.purified else 'rand': reforged(info.id, n) if info.reforges and reforge_pool(info.id) else roll(info, n)}


def mods(it, info):
    """Everything one equipped item adds, as [(attribute, percent, flat)]."""
    if info.is_gear and info.durability and it.get('durability', 1) <= 0:
        return []                                  # broken
    out = [(a, 0, v) for a, v in main_stats(it, info).items()]
    row, up, yellow = up_table().get(info.id), it.get('up', 0), 1 + extra(it, ADD_YELLOW) / 100
    if info.is_gear:
        for i, (kind, v) in enumerate(zip(info.raw[0xD0:0xD5], struct.unpack_from('<5i', info.raw, 0xD8)) if len(info.raw) >= 0xEC else ()):
            if kind and v:
                out += bonus(kind, int((v + (row[7 + i] * up if row and up else 0)) * yellow))
    for kind, v, _ in rolled(it):
        out += bonus(kind, v)
    more = 1 + extra(it, ADD_GEM) / 100
    for g in filter(None, gem_values(it)):
        out += bonus(g[1], int(g[2] * more))
    if it.get('charm'):
        if tal := talisman(it['charm']):
            out += bonus(*tal)
        elif eng := engraving(it['charm']):
            if 10026 <= eng[1] <= 10034:
                from .skills import BOOK
                st = BOOK.status(eng[1] + 2000, 1)
                if st:
                    out += [(a, pct, flat) for a, (pct, flat) in st.mods.items()]
    if it.get('insignia'):
        out += bonus(*info.insignia)
    if it.get('astral') and info.astral:
        out += bonus(*info.astral[:2])
    if info.is_gear and info.grows and it.get('grow', 1) > 1:
        out += bonus(info.grows[0], info.grows[1] * (it['grow'] - 1))
    return out
