"""Gear services: appearance shops, glow, blessing, upgrades, purifying, awakening, reforging, sealing, soul transfer, deconstruction, compasses.

Requests (offsets from the packet start; "sender" is the client function that fills them):
13512 (0x755150) 13514 (0x751DE0) 13515 (0x751D60) {u16 item}   hair, face, portrait -> 13517 {u32 player, u16 face, u16 hair, u16 portrait} (0x6AC600)
13516 (0x6E0830) {u8 flags: 1 fashion, 2 god gear, 4 helmet}    -> 13518 {u32 player, u8 flags}; also first byte of the 1047 equipment and 1013 +4138
13522 (0x716290) {u16, u16}          Soul Insignia Charm on gear, bag slots; wakes the attribute in item.dat +EC
13529 (0x725E70), 13530 (0x725C40)   {u64 gear} Activate Glow / Bless Gear: materials, count and coins from item.dat +138 / +15C
13531 (0x725B90) {u64 item}          decompose
13532 (0x721C60) {u64 item, u16 material, u16 material, u8 keep the fortify level, u8 kind}  kinds: 0 Oracle / Holy items and Talismans, 1 back gear,
      2 star gear, 3 fashion, 4 chalice, 6 purify, 7 pet cards, 8 Soul Jade, 9 medal -> 13534 {u8 1 or 0 for jades, u8 result}
13533 answers: {u8 kind, u32 coins, u16 chance x 100, 2 x {u32 item, u32 needed}, 2 x u32 owned, i16 text item_upgrade_%d or -1} (0x6ADF70, 0x710B00)
13535 (0x709580) {u64 gear, u8 socket}   polish an imperfect gem
13542 (0x71C970) {u64 target, u64 source, u16}  Soul Insignia Transferring, the source is destroyed
13543 (0x716330) {u64 gear} deconstruct -> 13544 {u8 done};  13545 {u64 gear} asks -> 13546 {u32 coins}
13547 (0x6FB960) {u64 gear, u64 hammer}  Hephaestus' Hammer: one level up on gear of exactly the level before
13548 (0x709980) {u64 gear, u8 socket, 4 x u64 gem}  raises a perfectly embedded gem with a Perfect Embed Charm
13550 (0x710C80) {u64 gear}          awakening ("Awakened Soul") and Exalted Fortification, prices from EquipUp.slk
13551 (0x70EA00) {u64 gear, u8 kept attribute, u8 kept attribute} -> 13551 {u32 result e_EquipRecast*}; ReRandAttrCtrl.slk
13558 (0x597660) {u64 gear}          seal; price in 0x5A0FF0 -> 13557 {u8 done}
13566 (0x82E000) {u16, u16}          Removal Charm on gear with a Talisman
13567 (0x5A86B0) {u64 gear, u32}     Astral Weapon, 10,000,000 coins (0x5A4240)
13556 S>C {u32, u32}                 rows of EquipGrade.slk and AmuletGrade.slk that are active
17017 / 17019 / 17021 Phasing Compass {u64 item, u8 slot}: record -> 17018 {.., u16 map, i16 x, y}, travel -> 17020, recharge -> 17022 {u64, u8 energy}
17026 / 17028 / 17030 Exalted Compass: {u32, u32, u64 item, u8 station, u16 slot} -> 17027, {8 bytes, u64 item, u8 slot} -> 17029, {8 bytes, u64} -> 17031"""
import random
import re
import struct
from functools import cache

from .. import attrs as A
from .. import chat, forge, gear, npcs, stats
from .. import packets as P
from ..bags import R_COMBINE
from ..data import DATA
from ..forge import by_guid, changed, charm_of, is_bound, pick
from ..handlers import on
from ..social import text
from ..wire import Writer

HAIR, FACE, PORTRAIT, LOOK = 0, 1, 2, 17                   # item.dat +94 of type 17; +95 sex, +98 coins, +A0 item it costs
INSIGNIA, POLISHER, ATHENA, HAMMER, EMBED_UP, REMOVER = 3, 6, 14, 15, 16, 22           # item.dat +98 of type 14
UPGRADE_CHARM = 5                                          # works like a Glow of Athena in the upgrade windows (its text)
GLOW_LEVEL = 4                                             # needed fortify level for glow and blessing (0x725CA0, 0x725F10)
SEAL_ITEMS, SEAL_COINS = (2401, 2421, 2460), 100000        # 0x5A0FF0
ASTRAL_COINS = 10000000
DEITY_DEBRIS, EXALT_SHARD, HOLY_WATER = 59144, 4933, 59122
MAX_EXALT = 5                                              # Exalted gear (item.dat +A8): the tooltip has five moons, seen live
MAX_AWAKE, AWAKE_NOTES = 15, {1: 1, 4: 2, 7: 3, 10: 4, 13: 5}      # last level and thresholds of the old item ids 18500-18515; texts item_upgrade_1-5
AWAKE_LEVEL = {**dict.fromkeys(range(1, 4), 100), **dict.fromkeys(range(4, 7), 105), **dict.fromkeys(range(7, 13), 110), 13: 115, 14: 115, 15: 115}
MOVES = ('fortify', 'gems', 'perfect', 'charm', 'stars', 'word', 'word_on', 'charge', 'up', 'sealed')      # text of the Glow of Athena
RECALL = {24: ('Recall Stone', 20, 100, 17022), 28: ('Exalted Recall Stone', 50, 200, 17031)}              # item type: stone, energy, most, answer
WEAPON_SLOTS, JEWEL_SLOTS = (0, 2, 3, 4, 5, 6, 7, 8), (9, 10, 11, 12)      # pieces named by the grade tooltip (0x6CCFE0)
# not in the client, own values
JEWEL_COINS, TALISMAN_COINS, FASHION_COINS, JADE_COINS, MEDAL_COINS, PURIFY_COINS = 500000, 20000, 50000, 10000, 20000, 20000
FRAGMENTS = 5                                              # Oracle Ring Fragments for a Holy Ring (the text gives no number)
CHALICE_CHANCE = {1: 100, 2: 95, 3: 90, 4: 85, 5: 75, 6: 65, 7: 60, 8: 55, 9: 50, 10: 40, 11: 35, 12: 30, 13: 25, 14: 20}
CHALICE_COINS = 10000                                      # per level; Holy Water: one per level
POLISH_CHANCE, POLISH_COINS = 50, 5000
GEM_UP_COINS = 20000                                       # per gem level
TRANSFER_COINS, TRANSFER_GLOWS = 200000, 1
ANALYZE_COINS, ANALYZE_YIELD = 50000, 2                    # plus one more per three fortify levels
DECOMPOSE = {2: (1, 1), 3: (1, 2), 4: (5, 1), 5: (5, 2)}   # gear quality -> (Fortify Crystal or Major one, count)
AWAKE_CHANCE = 100
WEAPON_EXP = 1                                             # weapon exp per monster level


def quote(coins, chance, first=(0, 0), second=(0, 0), have=(0, 0), note=-1):
    return struct.pack('<IH6Ih', coins, chance * 100, *first, *second, *have, note)


def clean(info):
    return re.sub(r'<#[0-9A-Fa-f]{6,8}A?=', '', info.desc).replace('\\n', '\n')


def pay(world, p, coins, *goods):
    """Takes coins and [(item id, count)] together, or nothing."""
    if any(world.bags.count(p, i) < n for i, n in goods if n):
        text(p, 'You do not have the materials.')
        return False
    if coins and not world.events.add(p, A.COINS, -coins):
        text(p, 'You do not have enough coins.')
        return False
    for i, n in goods:
        world.bags.take(p, i, n, R_COMBINE)
    return True


def carried(world, p, guid, test=lambda i: i.is_gear):
    key, it, worn = by_guid(world, p, guid)
    info = it and DATA.item(it['id'])
    return (key, it, worn, info) if it and (worn or key[0] != gear.STORAGE) and test(info) else (None, None, False, None)


# -- appearance
def look(world, p, pkt, kind, place):
    info = DATA.item(pkt.get('H', 0x0C))
    if not info or info.type != LOOK or info._u('B', 0x94) != kind or info._u('B', 0x95) != p.sex:
        return
    extra = info._u('H', 0xA0)
    if info.id == p.looks[place] or not pay(world, p, info._u('I', 0x98), *([(extra, 1)] if DATA.item(extra) else [])):
        return
    p.looks[place] = info.id
    p.map.broadcast(p, Writer(13517).u32(p.eid).u16(p.looks[3]).u16(p.looks[0]).u16(p.looks[2]).raw(bytes(4)).build())


@on(13512)
def hair_shop(world, p, pkt):
    look(world, p, pkt, HAIR, 0)


@on(13514)
def face_shop(world, p, pkt):
    look(world, p, pkt, FACE, 3)


@on(13515)
def portrait_shop(world, p, pkt):
    look(world, p, pkt, PORTRAIT, 2)


@on(13516)
def show_flags(world, p, pkt):
    p.vars['show'] = pkt.get('B', 0x0C) & 7
    p.map.broadcast(p, Writer(13518).u32(p.eid).u8(p.vars['show']).build())


# -- charms that go onto gear
@on(13522)
def wake_insignia(world, p, pkt):
    a, b = pkt.get('HH', 0x0C)
    is_gear, is_charm = lambda i: i.is_gear, lambda i: i.type == gear.CHARM and i._u('B', 0x98) == INSIGNIA
    g, c = pick(p, a, is_gear) or pick(p, b, is_gear), pick(p, a, is_charm) or pick(p, b, is_charm)
    if not g or not c:
        return
    it = p.bags[g]
    if it.get('insignia') or not DATA.item(it['id']).insignia[0]:
        return text(p, 'This gear cannot take a Soul Insignia.')
    if world.bags.take_slot(p, c).get('bound'):
        it['bound'] = 1
    it['insignia'] = 1
    world.bags.show(p, g)


@on(13566)
def remove_talisman(world, p, pkt):
    a, b = pkt.get('HH', 0x0C)
    is_gear, is_charm = lambda i: i.is_gear, lambda i: i.type == gear.CHARM and i._u('B', 0x98) == REMOVER
    g, c = pick(p, a, is_gear) or pick(p, b, is_gear), pick(p, a, is_charm) or pick(p, b, is_charm)
    if not g or not c or not p.bags[g].get('charm'):
        return
    if not world.bags.fits(p, [(p.bags[g]['charm'], 1)]):
        return text(p, 'Your bag is full.')
    world.bags.take_slot(p, c)
    p.bags[g]['bound'] = 1                                 # "the item will become Bound"
    world.bags.give_new(p, p.bags[g].pop('charm'), 1, R_COMBINE)
    world.bags.show(p, g)


@on(13547)
def hammer(world, p, pkt):
    ids = pkt.get('QQ', 0x0C)
    key, it, worn, info = next((c for g in ids if (c := carried(world, p, g))[1]), (None, None, False, None))
    ham = next((k for g in ids if (k := world.bags.by_guid(p, g))[1] and DATA.item(k[1]['id']).type == gear.CHARM), None)
    if not it or not ham or DATA.item(ham[1]['id'])._u('B', 0x98) != HAMMER:
        return
    level = DATA.item(ham[1]['id'])._u('I', 0x94)
    if it.get('fortify', 0) != level - 1 or level > info.max_fortify or level > forge.SEAL_LEVEL and info.sealable and not it.get('sealed'):
        return text(p, "The gear's fortify level does not match.")
    if ham[1].get('bound'):
        it['bound'] = 1
    world.bags.take_slot(p, ham[0], 1, R_COMBINE, quiet=False)
    it['fortify'] = level
    changed(world, p, key, worn)
    world.emit('fortify', p, it)


# -- glow, blessing
def shine(world, p, pkt, flag):
    """flag 'glow' or 'bless': also the name of the item.dat rule"""
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    need = it and getattr(info, flag)
    if not need or it.get(flag) or flag == 'bless' and info.always_blessed or it.get('fortify', 0) < GLOW_LEVEL:
        return
    ids, count, coins = need
    if sum(world.bags.count(p, i) for i in ids) < count:
        return text(p, 'You do not have the materials.')
    if not world.events.add(p, A.COINS, -coins):
        return text(p, 'You do not have enough coins.')
    for i in sorted(ids, key=lambda i: not is_bound(p, i)):
        n = min(count, world.bags.count(p, i))
        if n and is_bound(p, i):
            it['bound'] = 1
        if n:
            world.bags.take(p, i, n, R_COMBINE)
            count -= n
    it[flag] = 1
    changed(world, p, key, worn)
    if worn and flag == 'glow':
        world.respawn(p)


@on(13529)
def activate_glow(world, p, pkt):
    shine(world, p, pkt, 'glow')


@on(13530)
def bless_gear(world, p, pkt):
    shine(world, p, pkt, 'bless')


# -- the upgrade windows
class Offer:
    """What an upgrade costs and does. win(it) changes the item in place; lose(it) -> True when the item is gone."""

    def __init__(self, coins, chance, goods, win, lose=None, note=-1):
        self.coins, self.chance, self.goods, self.win, self.lose, self.note = coins, chance, goods, win, lose, note


def becomes(new_id):
    def win(it):
        new = DATA.item(new_id)
        it['id'] = new_id
        if new.is_gear:
            it['durability'] = new.durability
            it['fortify'] = min(it.get('fortify', 0), new.max_fortify)
            it.setdefault('gems', gear.sockets(new))
            for k, v in gear.new_random(new).items():
                it.setdefault(k, v)
    return win


@cache
def jewel_rules():
    """[(material id, old family, new family, kind, count)] from texts like "to upgrade Oracle Necklace into Holy Necklace. Requires 8 to upgrade." """
    out = []
    for i in DATA.item_infos.values():
        if i.type != gear.MISC:
            continue
        t = ' '.join(clean(i).split())
        for a, kind, b, n in re.findall(r'upgrade (\w+) (Ring|Necklace|Charm|Amulet) into (\w+) (?:Ring|Necklace|Charm)\. Requires (\d+) to upgrade', t):
            out.append((i.id, a, b, kind, int(n), ''))
        m = re.search(r'Can upgrade the (\w+) (Ring|Amulet) into a (\w+) (?:Ring|Charm)', t)
        if m:
            cls = re.search(r'\((\w+)\)', i.name)
            out.append((i.id, m[1], m[3], 'Charm' if m[2] == 'Amulet' else m[2], FRAGMENTS, cls[0] if cls else ''))
    return out


JEWEL_SLOT = {'Ring': 9, 'Necklace': 10, 'Charm': 11}


@cache
def jewels(family, slot, class_mask):
    """Item ids of one jewellery family. The Oracle set is called Earth Ring, Death Necklace, Life Amulet; its text names the set."""
    return sorted(i.id for i in DATA.item_infos.values() if i.is_gear and i.gear_slot == slot and i.class_mask == class_mask
                  and (i.name.startswith(family + ' ') or 'Oracle Set' in i.desc and family == 'Oracle'))


def jewel_offer(info, material):
    for mid, old, new, kind, n, cls in jewel_rules():
        slot = JEWEL_SLOT[kind]
        if mid == material and info.is_gear and info.gear_slot == slot and cls in info.name and info.id in jewels(old, slot, info.class_mask):
            targets = jewels(new, slot, info.class_mask)
            if targets:
                return Offer(JEWEL_COINS, 100, [(mid, n)], becomes(next((t for t in targets if t > info.id), targets[-1])))


@cache
def next_level(item_id):
    """The same item one level higher: "... LV 3" -> "... LV 4" with the nearest id, and Cyan Bronze Chalice LV6 after Bronze Chalice LV5."""
    info = DATA.item(item_id)
    m = re.search(r'LV\s*(\d+)', info.name)
    if not m:
        return None
    want = int(m[1]) + 1
    same = lambda i, strict: (n := re.search(r'LV\s*(\d+)', i.name)) and int(n[1]) == want and i.type == info.type and (
        not strict or re.sub(r'\s*LV\s*\d+', '', i.name).strip() == re.sub(r'\s*LV\s*\d+', '', info.name).strip()) and (
        not info.is_gear or (i.gear_slot, i.class_mask) == (info.gear_slot, info.class_mask))
    if (after := DATA.item(item_id + 1)) and same(after, info.gear_slot != 13):
        return after.id
    return min((i.id for i in DATA.item_infos.values() if same(i, True)), key=lambda i: abs(i - item_id), default=None)


def talisman_offer(info, material):
    stone, following = DATA.item(material), next_level(info.id)
    if stone and stone.name.startswith('Charmstone') and following and gear.talisman(info.id) and forge.gem_level(stone) == forge.gem_level(DATA.item(following)):
        return Offer(TALISMAN_COINS * forge.gem_level(info), 100, [(material, 1)], becomes(following))


def chalice_offer(info, material):
    level = re.search(r'LV\s*(\d+)', info.name)
    if info.gear_slot != 13 or 'Upgrade this Chalice' not in info.desc or not DATA.item(material) or DATA.item(material).name.strip() != 'Holy Water':
        return None
    level, t = int(level[1]) if level else 0, clean(info)
    following = next_level(info.id) if level else info.id + 1
    if not following or DATA.item(following).gear_slot != 13:
        return None
    back = re.search(r'will become an? ([^.]+)\.', t)       # LV7-9 fall back to the Basic one
    destroyed = 'will be destroyed' in t

    def lose(it):
        if back:
            old = min((i.id for i in DATA.item_infos.values() if i.name.strip() == back[1].strip() and i.class_mask == info.class_mask),
                      key=lambda i: abs(i - info.id), default=None)
            if old:
                it['id'] = old
        return destroyed
    return Offer(CHALICE_COINS * max(1, level), CHALICE_CHANCE.get(level, 100 if level < 1 else 20), [(material, max(1, level))], becomes(following),
                 lose, 0 if destroyed else -1)


def chalice_scrap(info):
    shard = next((i.id for i in DATA.item_infos.values() if i.name.startswith(info.name.split(' LV')[0] + ' Shard') and i.name.endswith(info.name.split()[-1])), None)
    return shard or next(i.id for i in DATA.item_infos.values() if i.name == 'Chalice Fragment')


VOID = re.compile(r'([\d]+)-([\d]+) (Physical|Magic|Fire|Ice|Light|Dark) (Attack|Defense)|(Physical|Magic|Fire|Ice|Light|Dark) (Attack|Defense) (\d+)-(\d+)|(\d+)% (Critstrike|Lucky Strike)')
VOID_KIND = {'Physical Attack': 15, 'Magic Attack': 18, 'Physical Defense': 29, 'Magic Defense': 48, 'Fire Attack': 19, 'Ice Attack': 20, 'Light Attack': 21,
             'Dark Attack': 22, 'Critstrike': 10, 'Lucky Strike': 14}


def fashion_offer(info, material):
    """Essences of Void put one to three attributes of their own list into fashion; the RandAttr row is only needed to be non-zero."""
    essence = DATA.item(material)
    if info.gear_slot != 16 or re.search('cannot be (altered|upgraded)', info.desc, re.I) or not essence or 'Essence of Void' not in essence.name:
        return None
    pool = []
    for a, b, k1, k2, m1, m2, c, d, n, k3 in VOID.findall(clean(essence)):
        name = k3 or ('%s %s' % (k1 or m1, k2 or m2))
        pool.append((VOID_KIND[name], int(a or c or n), int(b or d or n)))
    if not pool:
        return None

    def win(it):
        rows = gear.random_rows()
        it['rand'] = [[k, random.randint(lo, hi), next((r[0] for r in rows.get(k, ()) if r[2] <= hi), 6)] for k, lo, hi in random.sample(pool, random.randint(1, 3))]
    return Offer(FASHION_COINS, 100, [(material, 1)], win)


@cache
def purified(item_id):
    """The same Soul Gear with its attributes fixed (item.dat +17D)."""
    a = DATA.item(item_id)
    if not a.is_gear or a.purified:
        return None
    return min((i.id for i in DATA.item_infos.values() if i.purified and i.name.strip() == a.name.strip()
                and (i.need_level, i.gear_slot, i.class_mask, i.sex) == (a.need_level, a.gear_slot, a.class_mask, a.sex)), default=None)


def purify_offer(info, material):
    gem = DATA.item(material)
    m = gem and re.match(r'LV(\d+) Soul Gear Purify Gem', gem.name)
    if not m or int(m[1]) != info.need_level or not purified(info.id):
        return None

    def win(it):
        it.pop('rand', None)
        becomes(purified(info.id))(it)
    return Offer(PURIFY_COINS, 100, [(material, 1)], win)


def jade_offer(info, material):
    """"Use Refine Soul Jade to refine 3 ... to 1": the jade itself and two more."""
    following = next_level(info.id)
    if info.gear_slot == 14 and following and 'refine 3' in info.desc:
        return Offer(JADE_COINS * max(1, info.quality), 100, [(info.id, 2)], becomes(following))


def medal_offer(info, material):
    m = DATA.item(material)
    if info.gear_slot != 15 or not m:
        return None
    if m.name.strip() == 'Medal Upgrade Charm':
        better = next((i.id for i in DATA.item_infos.values() if i.gear_slot == 15 and i.name == info.name.replace('Badge: ', 'Badge: Holy ') and i.id != info.id), None)
        return better and Offer(MEDAL_COINS, 100, [(material, 1)], becomes(better))
    level = re.match(r'LV (\d+) Inspiration of Gods', info.name)
    if level and m.name.startswith("Inspirations of Gods' Fragment") and next_level(info.id):
        return Offer(MEDAL_COINS * int(level[1]), 100, [(material, int(level[1]))], becomes(next_level(info.id)))


def card_offer(info, material):
    """Growth Card + Quality Card = the Supreme Card with the growth of one and the quality of the other."""
    other = DATA.item(material)
    if not other or info.type != gear.MISC:
        return None
    pair = {}
    for c in (info, other):
        if 'Growth Card' in c.desc and (m := re.search(r'Growth: (\d+), Quality: Random', c.desc)):
            pair['growth'] = m[1]
        if 'Quality Card' in c.desc and (m := re.search(r'Growth: Random, Quality: (\w+)', c.desc)):
            pair['quality'] = m[1]
    if len(pair) < 2:
        return None
    best = next((i.id for i in DATA.item_infos.values() if 'Supreme Card' in i.desc and 'Growth: %(growth)s, Quality: %(quality)s' % pair in i.desc), None)
    return best and Offer(0, 100, [(material, 1)], becomes(best))       # the window shows no price


BACK_ESSENCE = {64040: 5, 64041: 9, 64042: 6, 64043: 8, 64044: 7}     # Eternal Essence -> featured RandAttr kind (STR/SPI/VIT/INT/DEX)
BACK_STATS = (5, 6, 7, 8, 9)
SOUL_COINS = 100000
# material id -> (from_level, to_level, {gear_slot: count}) from 61072..61074 and 61080..61082 tooltips
SOUL_RULES = {
    61072: (45, 60, {1: 5, 2: 20, 3: 25, 5: 23, 6: 10, 7: 12, 8: 10}),
    61073: (45, 60, {0: 50, 1: 5, 2: 20, 3: 25, 4: 30, 5: 23, 6: 10, 7: 12, 8: 10}),
    61074: (45, 60, {0: 20, 4: 10}),
    61080: (75, 90, {1: 5, 2: 20, 3: 25, 5: 25, 6: 10, 7: 20, 8: 10}),
    61081: (75, 90, {0: 40, 1: 5, 2: 20, 3: 25, 4: 25, 5: 25, 6: 10, 7: 20, 8: 10}),
    61082: (75, 90, {0: 25, 4: 15}),
}


def back_offer(info, material):
    """CDlgBackUpgrade (kind 1): Eternal * Essence (64040..64044) or Essence of Void improves Back Gear (slot 12)."""
    essence = DATA.item(material)
    if info.gear_slot != 12 or re.search('cannot be (altered|upgraded)', info.desc, re.I) or not essence:
        return None
    if material in BACK_ESSENCE:
        featured = BACK_ESSENCE[material]

        def win(it):
            rows = gear.random_rows()
            row_id = lambda k: next((r[0] for r in rows.get(k, ()) if r[2] <= 10 <= r[3]), next((r[0] for r in rows.get(k, ())), 6))
            picked = [featured] * 3 if random.random() < 0.25 else random.sample(BACK_STATS, random.randint(1, 3))
            it['rand'] = [[k, 10, row_id(k)] for k in picked]
        return Offer(FASHION_COINS, 100, [(material, 1)], win)
    if 'Essence of Void' in essence.name:
        pool = []
        for a, b, k1, k2, m1, m2, c, d, n, k3 in VOID.findall(clean(essence)):
            name = k3 or ('%s %s' % (k1 or m1, k2 or m2))
            pool.append((VOID_KIND[name], int(a or c or n), int(b or d or n)))
        if not pool:
            return None

        def win(it):
            rows = gear.random_rows()
            it['rand'] = [[k, random.randint(lo, hi), next((r[0] for r in rows.get(k, ()) if r[2] <= hi), 6)]
                          for k, lo, hi in random.sample(pool, random.randint(1, 3))]
        return Offer(FASHION_COINS, 100, [(material, 1)], win)
    return None


@cache
def soul_upgrade_target(item_id, to_level):
    """Find the purified Soul+ upgrade (LV45->LV60 or LV75->LV90) matching slot, class_mask, and sex."""
    a = DATA.item(item_id)
    if not a or not a.is_gear or not a.purified:
        return None
    return min((i.id for i in DATA.item_infos.values() if i.is_gear and i.purified and i.need_level == to_level
                and (i.gear_slot, i.class_mask, i.sex) == (a.gear_slot, a.class_mask, a.sex)), default=None)


def soul_offer(info, material):
    """CDlgStarUpgrade (kind 2) / CDlgEquipUpgrade2 (kind 5): LV45->LV60 and LV75->LV90 purified Soul Gear."""
    rule = SOUL_RULES.get(material)
    if not rule or not info.is_gear or not info.purified or info.need_level != rule[0]:
        return None
    need = rule[2].get(info.gear_slot)
    target = need and soul_upgrade_target(info.id, rule[1])
    return target and Offer(SOUL_COINS, 100, [(material, need)], becomes(target))


RULES = {0: (jewel_offer, talisman_offer), 1: (back_offer,), 2: (soul_offer,), 3: (fashion_offer,), 4: (chalice_offer,),
         5: (soul_offer,), 6: (purify_offer,), 7: (card_offer,), 8: (jade_offer,), 9: (medal_offer,)}


def offer(world, p, guid, materials, kind):
    key, it, worn, info = carried(world, p, guid, lambda i: True)
    if not it:
        return None, None, None, False
    rules = [*RULES.get(kind, ()), *((card_offer,) if kind == 0 else ())]          # the card window asks for the price with kind 0
    for m in materials if any(materials) else (0,):
        for rule in rules:
            o = rule(info, m)
            if o:
                return o, key, it, worn
    return None, key, it, worn


def upgrade_cost(world, p, pkt):
    guid, a, b, kind = pkt.get('QQQB', 0x0D)
    o, *_ = offer(world, p, guid, (a & 0xFFFF, b & 0xFFFF), kind)
    if not o:
        return quote(0, 0)
    goods = [*o.goods, (0, 0), (0, 0)][:2]
    return quote(o.coins, o.chance, *goods, tuple(world.bags.count(p, i) for i, _ in goods), o.note)


@on(13532)
def upgrade(world, p, pkt):
    guid, a, b, keep, kind = pkt.get('QHHBB', 0x0C)
    o, key, it, worn = offer(world, p, guid, (a, b), kind)
    result = lambda won: p.send(Writer(13534).u8(0 if kind == 8 else 1).u8(1 if won else 0).build())
    if not o:
        text(p, 'This cannot be upgraded with that.')
        return result(False)
    info = DATA.item(it['id'])
    # a jade is made of three of its own kind, one of them is the item in the window
    if kind == 8 and world.bags.count(p, info.id) < 3:
        text(p, 'You do not have the materials.')
        return result(False)
    single = it.get('count', 1) == 1
    out = becomes_item(o, it) if not single else None
    if out and not world.bags.fits(p, [(out, 1)]):
        return text(p, 'Your bag is full.')
    binds = any(is_bound(p, i) for i, _ in o.goods)
    saved = None
    if keep and it.get('fortify'):
        saved = charm_of(p, UPGRADE_CHARM) or charm_of(p, ATHENA)
    if kind == 8:
        if not world.events.add(p, A.COINS, -o.coins):
            text(p, 'You do not have enough coins.')
            return result(False)
        spare = [k for k, x in p.bags.items() if x['id'] == info.id and x is not it and k[0] != gear.STORAGE][:2]
        for k in spare:
            world.bags.take_slot(p, k, 1, R_COMBINE, quiet=False)
    elif not pay(world, p, o.coins, *o.goods):
        return result(False)
    won = random.random() * 100 < o.chance
    if not won:
        if o.lose and o.lose(it):
            drop(world, p, key, worn)
            scrap = chalice_scrap(info)
            world.bags.give_new(p, scrap, 1, R_COMBINE)
            text(p, 'The upgrade failed and the %s broke.' % info.name)
        else:
            changed(world, p, key, worn)
            text(p, 'The upgrade failed.')
        return result(False)
    if not single:                                         # one of a stack: Talismans and cards
        world.bags.take_slot(p, key)
        world.bags.give_new(p, out, 1, R_COMBINE, **({'bound': 1} if binds or it.get('bound') else {}))
        return result(True)
    if binds:
        it['bound'] = 1
    if it.get('fortify') and kind in (0, 1, 2) and info.is_gear:
        if saved:
            world.bags.take_slot(p, saved, 1, R_COMBINE, quiet=False)
        else:
            it['fortify'] = 0                              # ui_equip_upgrade_check
        it.pop('sealed', None)                             # the window: "Glow of Athena Can't Keep Gear Sealed"
    o.win(it)
    changed(world, p, key, worn)
    text(p, 'The upgrade succeeded: %s.' % DATA.item(it['id']).name.strip())
    result(True)


def becomes_item(o, it):
    probe = dict(it, count=1)
    o.win(probe)
    return probe['id']


def drop(world, p, key, worn):
    """An item is gone from the bag or the body."""
    if worn:
        del p.equipment[key]
        world.bags.show_gear(p, key)
        world.combat.changed(p)
    else:
        world.bags.take_slot(p, key)


# -- awakening
def most_awake(info):
    return 0 if info.id not in gear.up_table() else MAX_EXALT if info._u('I', 0xA8) else MAX_AWAKE


def awake_offer(p, it, info):
    row, level = gear.up_table().get(info.id), it.get('up', 0)
    if not row or level >= most_awake(info):
        return None
    material = row[1] or DEITY_DEBRIS                      # 4933 Exalt Shard for Exalted gear, else what "awakens LV100+ Soul Gear"
    return row[5] + row[6] * level, material, row[3] + row[4] * level, AWAKE_NOTES.get(level + 1, -1) if not row[1] else -1


def awake_cost(world, p, pkt):
    _, it, _, info = carried(world, p, pkt.get('Q', 0x0D))
    o = it and awake_offer(p, it, info)
    if not o:
        return quote(0, 0)
    coins, material, n, note = o
    return quote(coins, AWAKE_CHANCE, (material, n), have=(world.bags.count(p, material), 0), note=note)


@on(13550)
def awake(world, p, pkt):
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    o = it and awake_offer(p, it, info)
    if not o:
        return text(p, 'This gear cannot be awakened further.')
    coins, material, n, note = o
    level = it.get('up', 0) + 1
    if not DATA.item(info.id)._u('I', 0xA8) and p.level < AWAKE_LEVEL[level]:
        return text(p, 'You must be level %d to awaken this gear further.' % AWAKE_LEVEL[level])
    bound = is_bound(p, material)
    if not pay(world, p, coins, (material, n)):
        return
    if random.random() * 100 < AWAKE_CHANCE:
        it['up'] = level
        text(p, 'Awakening succeeded: level %d.' % level)
    if bound:
        it['bound'] = 1
    changed(world, p, key, worn)


# -- reforging
@cache
def reforge_rules():
    """gear id -> (material, count, seal, seal count, coins)"""
    return {int(r[0]): tuple(int(v) for v in r[1:6]) for r in DATA.rows('ReRandAttrCtrl')}


@on(13551)
def reforge(world, p, pkt):
    guid, *keep = pkt.get('QBB', 0x0C)
    done = lambda code: p.send(Writer(13551).u32(code).build())
    key, it, worn, info = carried(world, p, guid)
    if not it:
        return done(5)
    rule, field = reforge_rules().get(info.id), 'rand2' if info.purified else 'rand'
    old = it.get(field) or []
    if not rule or not old:
        return done(6)
    keep = [k for k in dict.fromkeys(keep) if k]
    if any(k not in [r[0] for r in old] for k in keep) or len(keep) >= len(old):
        return done(4)
    material, n, seal, seals, coins = rule
    if keep:                                               # a kept attribute doubles the price, the second one takes a Reforge Seal (0x7240C0)
        n, coins = 2 * n, 2 * coins
    goods = [(material, n)] + ([(seal, seals)] if len(keep) > 1 else [])
    if any(world.bags.count(p, i) < c for i, c in goods):
        return done(2)
    if p.attrs.get(A.COINS, 0) < coins:
        return done(1)
    bound = any(is_bound(p, i) for i, _ in goods)
    pay(world, p, coins, *goods)
    kept = [r for r in old if r[0] in keep]
    it[field] = kept + gear.reforged(info.id, len(old) - len(kept), kept)
    if bound:
        it['bound'] = 1
    changed(world, p, key, worn)
    done(0)


# -- sealing, astral weapons
@on(13558)
def seal(world, p, pkt):
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    if not it or not info.sealable or it.get('sealed') or it.get('fortify', 0) < forge.SEAL_LEVEL:
        return
    charm = next((i for i in SEAL_ITEMS if world.bags.count(p, i)), SEAL_ITEMS[0])
    bound = is_bound(p, charm)
    if pay(world, p, SEAL_COINS, (charm, 1)):
        it['sealed'] = 1
        if bound:
            it['bound'] = 1
        changed(world, p, key, worn)
        p.send(Writer(13557).u8(1).build())


@on(13567)
def astral(world, p, pkt):
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    if not it or it.get('astral') or not info.astral:
        return
    soul = next((i for i in info.astral[2] if i and world.bags.count(p, i)), info.astral[2][0])
    bound = is_bound(p, soul)
    if pay(world, p, ASTRAL_COINS, (soul, 1)):
        it['astral'] = 1
        if bound:
            it['bound'] = 1
        changed(world, p, key, worn)
        text(p, 'Your %s became an Astral Weapon.' % info.name.strip())


# -- soul transfer
def transfer_cost(world, p, pkt):
    target, source = (carried(world, p, g) for g in pkt.get('QQ', 0x0D))
    if not target[1] or not source[1] or not may_transfer(target, source):
        return quote(0, 0)
    return struct.pack('<IH6Ih', TRANSFER_COINS, 10000, 0, TRANSFER_GLOWS, 0, 0, 0, 0, -1)


def may_transfer(target, source):
    (a, b) = (x[3] for x in (target, source))
    return target[1] is not source[1] and a.transfers and b.transfers and a.gear_slot == b.gear_slot and not any(target[1].get('gems', ()))


@on(13542)
def transfer(world, p, pkt):
    target, source = (carried(world, p, g) for g in pkt.get('QQ', 0x0C))
    if not target[1] or not source[1] or not may_transfer(target, source):
        return text(p, 'These two cannot be used for a soul transfer.')
    glow = charm_of(p, ATHENA)
    if not glow:
        return text(p, 'You need a Glow of Athena.')
    if not world.events.add(p, A.COINS, -TRANSFER_COINS):
        return text(p, 'You do not have enough coins.')
    (key, it, worn, info), old = target, source[1]
    if p.bags[glow].get('bound') or old.get('bound'):
        it['bound'] = 1
    world.bags.take_slot(p, glow, 1, R_COMBINE, quiet=False)
    for k in MOVES:
        it.pop(k, None)
        if k in old:
            it[k] = old[k]
    it['fortify'] = min(it.get('fortify', 0), info.max_fortify)
    it.setdefault('gems', gear.sockets(info))
    if info.id not in gear.up_table():
        it.pop('up', None)
    drop(world, p, source[0], source[2])
    changed(world, p, key, worn)
    text(p, 'The soul was transferred.')


# -- taking gear apart
@on(13545)
def analyze_price(world, p, pkt):
    _, it, _, info = carried(world, p, pkt.get('Q', 0x0C))
    if it:
        p.send(Writer(13546).u32(ANALYZE_COINS if info.remains else 0).build())


@on(13543)
def analyze(world, p, pkt):
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    if not it or not info.remains or any(it.get('gems', ())):
        return p.send(Writer(13544).u8(0).build())
    n = ANALYZE_YIELD + it.get('fortify', 0) // 3
    if not world.bags.fits(p, [(info.remains, n)]) or not world.events.add(p, A.COINS, -ANALYZE_COINS):
        text(p, 'Deconstructing costs %d coins and a free bag slot.' % ANALYZE_COINS)
        return p.send(Writer(13544).u8(0).build())
    drop(world, p, key, worn)
    world.bags.give_new(p, info.remains, n, R_COMBINE)
    p.send(Writer(13544).u8(1).build())


def decompose_cost(world, p, pkt):
    _, it, _, info = carried(world, p, pkt.get('Q', 0x0D))
    return struct.pack('<I', info.sell_price * 10 if it else 0)


@on(13531)
def decompose(world, p, pkt):
    key, it, worn, info = carried(world, p, pkt.get('Q', 0x0C))
    gain = it and DECOMPOSE.get(min(5, info.quality))
    if not it or not gain or worn or any(it.get('gems', ())):
        return text(p, 'This item cannot be decomposed.')
    if not world.bags.fits(p, [gain]) or not world.events.add(p, A.COINS, -info.sell_price * 10):
        return text(p, 'Decomposing costs %d coins and a free bag slot.' % (info.sell_price * 10))
    world.bags.take_slot(p, key, 1, R_COMBINE, quiet=False)
    world.bags.give_new(p, *gain, R_COMBINE, **({'bound': 1} if it.get('bound') else {}))


# -- perfect gems
def socket_gem(it, socket):
    gems = it.get('gems', ()) if it else ()
    return DATA.item(gems[socket]) if socket < len(gems) and gems[socket] else None


def polish_cost(world, p, pkt):
    guid, socket = pkt.get('QB', 0x0D)
    _, it, _, _ = carried(world, p, guid)
    gem = socket_gem(it, socket)
    if not gem or socket in it.get('perfect', ()):
        return quote(0, 0)
    return quote(POLISH_COINS * forge.gem_level(gem), POLISH_CHANCE, (0, 1), have=(1 if charm_of(p, POLISHER, forge.gem_level(gem)) else 0, 0))


@on(13535)
def polish(world, p, pkt):
    guid, socket = pkt.get('QB', 0x0C)
    key, it, worn, _ = carried(world, p, guid)
    gem = socket_gem(it, socket)
    if not gem or socket in it.get('perfect', ()):
        return
    tool = charm_of(p, POLISHER, forge.gem_level(gem))
    if not tool:
        return text(p, 'You need a Gem Polisher for this gem.')
    if not world.events.add(p, A.COINS, -POLISH_COINS * forge.gem_level(gem)):
        return text(p, 'You do not have enough coins.')
    if p.bags[tool].get('bound'):
        it['bound'] = 1
    world.bags.take_slot(p, tool, 1, R_COMBINE, quiet=False)
    if random.random() * 100 < POLISH_CHANCE:
        it['perfect'] = sorted({*it.get('perfect', ()), socket})
        text(p, 'The gem is embedded perfectly now.')
    else:
        text(p, 'Polishing failed.')
    changed(world, p, key, worn)


def gem_up_cost(world, p, pkt):
    guid, socket = pkt.get('QB', 0x0D)
    _, it, _, _ = carried(world, p, guid)
    gem = socket_gem(it, socket) or next((DATA.item(g) for i, g in enumerate(it.get('gems', ()) if it else ()) if g and i in it.get('perfect', ())), None)
    return quote(GEM_UP_COINS * forge.gem_level(gem), 100) if gem else quote(0, 0)


@on(13548)
def gem_up(world, p, pkt):
    guid, socket, *stones = pkt.get('QB4Q', 0x0C)
    key, it, worn, _ = carried(world, p, guid)
    gem = socket_gem(it, socket)
    following = gem and gem._u('I', 0x9C)
    if not gem or socket not in it.get('perfect', ()) or not DATA.item(following):
        return text(p, 'Only a perfectly embedded gem can be raised.')
    used = [world.bags.by_guid(p, g) for g in dict.fromkeys(stones)]
    if len(used) != 4 or any(not x or x['id'] != gem.id for _, x in used):
        return text(p, 'This takes four gems of the same kind and level.')
    charm = charm_of(p, EMBED_UP, forge.gem_level(gem))
    if not charm:
        return text(p, 'You need a Perfect Embed Charm of this level.')
    if not world.events.add(p, A.COINS, -GEM_UP_COINS * forge.gem_level(gem)):
        return text(p, 'You do not have enough coins.')
    if any(x.get('bound') for _, x in used) or p.bags[charm].get('bound'):
        it['bound'] = 1
    for k in [charm, *(k for k, _ in used)]:
        world.bags.take_slot(p, k, 1, R_COMBINE, quiet=False)
    it['gems'][socket] = following
    changed(world, p, key, worn)
    text(p, 'The gem is now %s.' % DATA.item(following).name.strip())


# -- compasses: nine places per item, energy at +53
def compass(world, p, guid, kind):
    key, it = world.bags.by_guid(p, guid)
    if not it or DATA.item(it['id']).type != kind:
        return None, None
    it.setdefault('points', [None] * 9)
    it.setdefault('energy', RECALL[kind][2])
    return key, it


def recharge(world, p, guid, kind):
    key, it = compass(world, p, guid, kind)
    name, gain, most, answer = RECALL[kind]
    stone = next((k for k, x in p.bags.items() if k[0] != gear.STORAGE and DATA.item(x['id']).name.strip() == name), None)
    if not it or it['energy'] >= most:
        return
    if not stone:
        return text(p, 'You need a %s.' % name)
    world.bags.take_slot(p, stone, 1, R_COMBINE, quiet=False)
    it['energy'] = min(most, it['energy'] + gain)
    energy(world, p, key, it, answer)


def energy(world, p, key, it, answer):
    world.bags.show(p, key)
    w = Writer(answer)
    p.send((w.u64(it['guid']) if answer == 17022 else w.u64(0).u32(1)).u8(it['energy']).build())


@on(17017)
def record_place(world, p, pkt):
    guid, slot = pkt.get('QB', 0x0C)
    key, it = compass(world, p, guid, 24)
    if it and slot < 9:
        it['points'][slot] = [p.map_id, int(p.x), int(p.y)]
        world.bags.show(p, key)
        p.send(Writer(17018).u64(guid).u8(slot).u16(p.map_id).put('hh', int(p.x), int(p.y)).build())


def travel(world, p, key, it, place, cost, answer):
    if p.dead or p.duel:
        return
    if it['energy'] < cost:
        return text(p, 'The compass has no energy left.')
    it['energy'] -= cost
    energy(world, p, key, it, answer)
    p.send(Writer(answer - 2).raw(bytes(8)).build())
    world.teleport(p, *place)


@on(17019)
def compass_travel(world, p, pkt):
    guid, slot = pkt.get('QB', 0x0C)
    key, it = compass(world, p, guid, 24)
    if it and slot < 9 and it['points'][slot]:
        travel(world, p, key, it, it['points'][slot], 1, 17022)


@on(17021)
def compass_recharge(world, p, pkt):
    recharge(world, p, pkt.get('Q', 0x0C), 24)


@cache
def stations():
    """FieldSuperFly_Pose.slk: id -> (map, x, y, energy)"""
    return {int(r[0]): tuple(int(v) for v in r[2:6]) for r in DATA.rows('FieldSuperFly_Pose')}


@on(17026)
def record_station(world, p, pkt):
    guid, station, slot = pkt.get('QBH', 0x14)
    key, it = compass(world, p, guid, 28)
    if it and slot < 9 and station in stations():
        it['points'][slot] = [station, 0, 0]
        world.bags.show(p, key)
        p.send(Writer(17027).u64(0).u64(guid).raw(bytes(4)).u8(station).u16(slot).build())


@on(17028)
def station_travel(world, p, pkt):
    guid, slot = pkt.get('QB', 0x14)
    key, it = compass(world, p, guid, 28)
    if it and slot < 9 and it['points'][slot]:
        map_id, x, y, cost = stations()[it['points'][slot][0]]
        travel(world, p, key, it, (map_id, x, y), cost, 17031)


@on(17030)
def station_recharge(world, p, pkt):
    recharge(world, p, pkt.get('Q', 0x14), 28)


# -- set and grade bonuses, weapon experience
@cache
def set_bonuses():
    """set id -> [(pieces, attribute id, value)] from EquipSetAttr.slk"""
    out = {}
    for r in DATA.rows('EquipSetAttr'):
        if r[1] in gear.ATTR_ID:
            out.setdefault(int(r[0]), []).append((int(r[3]), gear.ATTR_ID[r[1]], int(r[2])))
    return out


GRADE_WORDS = {'Max HP': (A.MAX_HP,), 'Max MP': (A.MAX_MP,), 'Evasion': (A.DODGE,), 'Accuracy': (A.HIT,), 'Critstrike Chance': (A.CRIT,), 'Lucky Strike': (A.LUCKY_HIT,),
               'Physical Attack': (A.ATK_MIN, A.ATK_MAX), 'Magical Attack': (A.MAGIC_ATK,)}


@cache
def grades(table):
    """[(fortify level, [(attribute, percent, flat)])] from the texts of EquipGrade.slk / AmuletGrade.slk"""
    out = []
    for r in DATA.rows(table):
        mods = []
        for name, n, pct in re.findall(r'([A-Z][A-Za-z ]+?) \+(\d+)(%?)', clean(type('T', (), {'desc': DATA.text(r[1])}))):
            for a in GRADE_WORDS.get(name.strip(), ()):
                flat = not pct or a in (A.CRIT, A.LUCKY_HIT)
                mods.append((a, 0, int(n)) if flat else (a, int(n), 0))
        out.append((int(r[0]), mods))
    return out


def grade(p, slots, table):
    """Highest row whose fortify level every one of these pieces has."""
    low = min((p.equipment[s].get('fortify', 0) if s in p.equipment else 0) for s in slots)
    return max((g for g in grades(table) if g[0] <= low), key=lambda g: g[0])


def worn_bonuses(p):
    mods, sets = [], {}
    for slot, it in p.equipment.items():
        info = DATA.item(it['id'])
        if info and info.set_id and it.get('durability', 1) > 0:
            sets.setdefault(info.set_id, set()).add(slot)
    for sid, slots in sets.items():
        for pieces, kind, value in set_bonuses().get(sid, ()):
            if len(slots) >= pieces:
                mods += gear.bonus(kind, value)
    return mods + grade(p, WEAPON_SLOTS, 'EquipGrade')[1] + grade(p, JEWEL_SLOTS, 'AmuletGrade')[1]


def send_grades(world, p, *_):
    now = (grade(p, WEAPON_SLOTS, 'EquipGrade')[0], grade(p, JEWEL_SLOTS, 'AmuletGrade')[0])
    if now != getattr(p, 'gear_grades', None):
        p.gear_grades = now
        p.send(Writer(13556).u32(now[0]).u32(now[1]).build())


def weapon_exp(world, p, monster):
    """Weapons with a growth row (item.dat +1D0) gain levels by fighting; exp needed = level x that number (0x8BFF00)."""
    it = p.equipment.get(0)
    info = it and DATA.item(it['id'])
    if not info or not info.is_gear or not info.grows:
        return
    kind, _, most, step = info.grows
    level = it.get('grow') or 1
    it['grow'], it['grow_exp'] = level, it.get('grow_exp', 0) + WEAPON_EXP * monster.level
    if level < most and it['grow_exp'] >= level * step:
        it['grow_exp'] -= level * step
        it['grow'] = level + 1
        world.bags.refresh_gear(p, 0)
        text(p, 'Your weapon reached level %d.' % it['grow'])


NPC_SERVICES = [(re.compile(t, re.I), f) for t, f in (
    # what Johnny (dialogue 458), Leon (793) and Frado (114) say they do; medals and Astral Weapons after their items' texts
    (r'^fortifying gear', [22, 79, 80, 97, 72, 78, 107]),
    (r'^upgrade gear', [47, 56, 63, 60, 61, 69, 77]),
    (r'^other features of gear', [41, 42, 46]),
    (r'^gem, stardust', [70]),                             # Dyana: purifying
    (r'pet card meld', [71]))]                             # Cardie


def functions(npc):
    return [i for t, ids in NPC_SERVICES if t.search(npc.row_title) for i in ids]


def setup(world):
    forge.COSTS.update({0: decompose_cost, 1: upgrade_cost, 2: polish_cost, 5: transfer_cost, 6: gem_up_cost, 7: awake_cost})
    if worn_bonuses not in stats.SOURCES:
        stats.SOURCES.append(worn_bonuses)
    if functions not in npcs.EXTRA_FUNCTIONS:
        npcs.EXTRA_FUNCTIONS.append(functions)
    world.listen('login', lambda p: send_grades(world, p))
    world.listen('equip', lambda p, *a: send_grades(world, p))
    world.listen('unequip', lambda p, *a: send_grades(world, p))
    world.listen('fortify', lambda p, *a: send_grades(world, p))
    world.listen('kill', lambda p, m: weapon_exp(world, p, m))


@chat.command_('gear', 'gear [bag] LEVEL [AWAKENING]   (fortify what you wear or carry)')
def _gear(world, p, args, say):
    carry = args[0] == 'bag'
    levels = [int(a) for a in args[carry:]]
    for key, it in list((p.bags if carry else p.equipment).items()):
        info = DATA.item(it['id'])
        if info.max_fortify:
            it['fortify'] = max(0, min(info.max_fortify, levels[0]))
            if len(levels) > 1 and info.id in gear.up_table():
                it['up'] = max(0, min(most_awake(info), levels[1]))
            changed(world, p, key, not carry)
    send_grades(world, p)


@chat.command_('bag', 'bag clear   (empty the common tab)')
def _bag(world, p, args, say):
    if args == ['clear']:
        keys = [k for k in p.bags if k[0] == gear.COMMON]
        for k in keys:
            del p.bags[k]
        world.bags.show(p, *keys)


@chat.command_('talk', 'talk NPC   (open the dialogue of an NPC on this map)')
def _talk(world, p, args, say):
    npc = next((n for n in p.map.npcs.values() if ' '.join(args).lower() in n.name.lower()), None)
    if not npc:
        return say('No such NPC here.')
    p.x, p.y = p.map.grid.nearest_free(npc.x + 1, npc.y + 1)
    for pkt in P.positions([P.place(p)]):
        p.send(pkt)
    p.map.refresh(p)
    world.shops.talk(p, npc)
