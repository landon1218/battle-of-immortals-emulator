"""Working on gear and materials: fortifying, gems, merging.

Fortifying follows the client: rate and fee from the window's own code (0x713D30) and EquipLevelup.slk, the effect of
the charms from their tooltips. Combining gems: rates from the window (0x763420), the rest from the talisman's text."""
import random
import re
import struct
from collections import Counter
from functools import cache

from . import attrs as A
from . import gear
from .bags import R_COMBINE, uses
from .data import DATA
from .handlers import on
from .skills import STATS
from .social import text
from .wire import Writer

MAX_FORTIFY, SEAL_LEVEL = 20, 10
COSTS = {}                                         # kind of 13533 -> fn(world, player, packet) -> bytes after the kind
CRYSTAL_POINTS = {'fortify crystal': 10, 'major fortify crystal': 100, 'super fortify crystal': 1000}
INLAYS = {}                                        # item.dat +96 of what goes into gear (0 gem, 1 Talisman, 3 Ethereal Seal, 4 carving) -> fn
EMBED_CHANCE, SAFE_LEVEL = 50, 2                   # percent from gem level 3 on, 100 below (0x764C40)
EMBED_KIND = 1                                     # item.dat +98 of an Embed Charm: 100 %
PERFECT_CHANCE = 10                                # percent for a perfect embed; own value, the texts only say "a chance"
COMBINE_CHANCE = {3: .5, 4: .75, 5: 1.0}           # shown by the client (0x763420)
REMOVAL_KIND = 2                                   # +94 the highest gem level it takes out
TALISMAN = 4                                       # item.dat +98 of a Gem Talisman, +94 the highest gem level it works for
NO_AID, CHARM, PROTECT, SURE = 0, 1, 2, 3          # boxes No, wanbi, baodi, tiepian of the fortify window
CHARM_KIND, PROTECT_KIND, SURE_KIND = 0, 13, 12    # item.dat +98 of type 14; +94 is the level the item is made for


@cache
def levels():
    """level -> (points needed, fee factor per gear tier, fee factor per level, base fee)"""
    f = lambda v: struct.unpack('<f', struct.pack('<I', int(v)))[0]
    return {int(r[0]): (int(r[1]), f(r[2]), f(r[3]), f(r[4])) for r in DATA.rows('EquipLevelup')}


def fortify_rate(level, counts):
    points = sum(n * w for n, w in zip(counts, CRYSTAL_POINTS.values()))
    return min(100, int(points ** .5 * 100 / levels()[level][0]))


def fortify_fee(level, tier):
    _, per_tier, per_level, base = levels()[level]
    return int(per_tier ** tier * per_level ** level * base)


@cache
def merges():
    """item -> (count, result, coins) from ItemMerge.slk"""
    return {int(r[0]): (int(r[2]), int(r[3]), int(r[4])) for r in DATA.rows('ItemMerge')}


@cache
def crystals():
    """Three lists of item ids, one per crystal kind."""
    out = [[], [], []]
    for i in DATA.item_infos.values():
        if i.type == gear.CRYSTAL and i.name.lower().strip() in CRYSTAL_POINTS:
            out[list(CRYSTAL_POINTS).index(i.name.lower().strip())].append(i.id)
    return out


@cache
def gem_effect(item_id):
    """[(attribute, percent, flat)] from the tooltip: 'Embedding Effect: Ice Attack +12' or 'Increases Evasion by 675'."""
    info = DATA.item(item_id)
    out = []
    for what, n, pct in re.findall(r'(?:Embedding Effect:\s*|Increases? )([A-Za-z .]+?)\s*(?:\+|by )\s*([\d,]+)(%?)', info.desc if info else ''):
        what, n = what.lower().strip(), int(n.replace(',', ''))
        for phrase, ids in STATS:
            if phrase in what:
                out += [(a, n, 0) if pct else (a, 0, n) for a in ids]
                break
    return out


def by_guid(world, p, guid):
    """An item in the bags or worn: (key or slot, item, worn)"""
    key, it = world.bags.by_guid(p, guid)
    if it:
        return key, it, False
    return next(((s, i, True) for s, i in p.equipment.items() if i['guid'] == guid), (None, None, False))


def changed(world, p, key, worn):
    world.bags.refresh_gear(p, key) if worn else world.bags.show(p, key)


def is_bound(p, item_id):
    """bags.take() uses bound stacks first; what they go into becomes bound. Untradeable material binds as well (0x721C60)."""
    return not DATA.item(item_id).tradeable or any(it['id'] == item_id and it.get('bound') for (b, _), it in p.bags.items() if b != gear.STORAGE)


def charm_of(p, kind, level=0):
    """Slot of a charm (type 14, item.dat +98) for at least this level (+94), the weakest that will do, bound ones first."""
    fit = [(DATA.item(it['id'])._u('I', 0x94), not it.get('bound'), k) for k, it in p.bags.items()
           if k[0] != gear.STORAGE and DATA.item(it['id']).type == gear.CHARM and DATA.item(it['id'])._u('B', 0x98) == kind]
    return next((k for n, _, k in sorted(fit) if n >= level), None)


def aid_item(world, p, aid, level):
    kind = {CHARM: CHARM_KIND, PROTECT: PROTECT_KIND, SURE: SURE_KIND}.get(aid)
    for (b, _), it in p.bags.items():
        info = DATA.item(it['id'])
        if b != gear.STORAGE and info.type == gear.CHARM and info._u('B', 0x98) == kind and (aid == CHARM or info._u('I', 0x94) == level + 1):
            return info.id
    return None


@on(13506)
def fortify(world, p, pkt):
    """u64 gear, u16 x 3 crystals of each kind, u8 aid, u8 wanted level, u8 bind confirmed"""
    guid, *counts, aid, _, ask = pkt.get('Q3H3B', 0x0C)
    key, it, worn = by_guid(world, p, guid)
    info = it and DATA.item(it['id'])
    if not it or not info.is_gear or not 0 < sum(counts) <= 6:
        return
    level = it.get('fortify', 0)
    if level >= info.max_fortify or level not in levels():
        return text(p, 'This gear cannot be fortified further.')
    if level >= SEAL_LEVEL and info.sealable and not it.get('sealed'):
        return text(p, 'You must seal this gear before fortifying it any further.')
    plan = []                                      # (item id, count) really in the bags
    for kind, n in enumerate(counts):
        for item_id in crystals()[kind]:
            have = min(n, world.bags.count(p, item_id))
            if have:
                plan.append((item_id, have))
                n -= have
        if n > 0:
            return text(p, 'Not enough Fortify Crystals.')
    charm = aid_item(world, p, aid, level)
    if aid != NO_AID and not charm:
        return text(p, 'The chosen charm is missing.')
    if it.get('sealed') and aid == NO_AID:
        return text(p, 'A Fortify Charm is required to fortify sealed gear.')
    binds = not it.get('bound') and any(is_bound(p, i) for i, _ in plan + ([(charm, 1)] if charm else []))
    if binds and ask:                              # the client asks and sends the same again with 0 (0x7263F0)
        return p.send(Writer(13507).u8(1).u8(1).build())
    if not world.events.add(p, A.COINS, -fortify_fee(level, info.tier)):
        return text(p, 'You do not have enough coins.')
    for item_id, n in plan + ([(charm, 1)] if charm else []):
        world.bags.take(p, item_id, n, R_COMBINE)
    won = aid == SURE or random.random() * 100 < fortify_rate(level, counts)
    if won:
        it['fortify'] = level + 1
    elif aid == NO_AID:
        it['fortify'] = 0
    elif aid == CHARM and level not in (0, 5, 8) and not (it.get('sealed') and level <= SEAL_LEVEL):
        it['fortify'] = level - 1
    if binds:
        it['bound'] = 1
    changed(world, p, key, worn)
    p.send(Writer(13507).u8(1 if won else 0).u8(0).build())
    world.emit('fortify', p, it)


def pick(p, slot, test):
    """The packets name bag slots without a tab; take the tab that holds the right kind of item."""
    return next(((t, slot) for t in (gear.COMMON, gear.MATERIAL) if (it := p.bags.get((t, slot))) and test(DATA.item(it['id']))), None)


@on(13519)
def inlay(world, p, pkt):
    """Two bag slots, gear and gem in either order, u32 1 = use an Embed Charm. Talismans and carvings come the same way."""
    a, b, charm = pkt.get('HHI', 0x0C)
    is_gear, is_gem = lambda i: i.is_gear, lambda i: i.type == gear.SEAL
    g, s = pick(p, a, is_gear) or pick(p, b, is_gear), pick(p, a, is_gem) or pick(p, b, is_gem)
    if not g or not s:
        return
    it, gem = p.bags[g], DATA.item(p.bags[s]['id'])
    allowed = gem._u('I', 0xB0)
    slot = DATA.item(it['id']).gear_slot
    if allowed and not allowed >> (slot - 3 if slot >= 17 else slot) & 1:          # 0x4000 emblems, 0x8000 and up Ethereal Adornments
        return text(p, 'This does not fit this gear.')
    INLAYS.get(gem._u('B', 0x96), lambda *a: None)(world, p, g, s, charm)


def embed_fee(info, gem):
    """GemMoney.slk: gear tier x gem level (0x5CE450); the enchant window shows the same."""
    row = _fees().get(info.tier) or max(_fees().values())
    return row[max(1, min(len(row), gem_level(gem))) - 1]


@cache
def _fees():
    return {int(r[0]): [int(v) for v in r[1:]] for r in DATA.rows('GemMoney')}


def embed(world, p, g, s, use_charm):
    it, gem = p.bags[g], DATA.item(p.bags[s]['id'])
    gems, helper = it.setdefault('gems', []), charm_of(p, EMBED_KIND) if use_charm else None
    if None not in gems:
        return text(p, 'This gear has no free socket.')
    if use_charm and not helper:
        return text(p, 'You do not have an Embed Charm.')
    fee = embed_fee(DATA.item(it['id']), gem)
    if p.attrs.get(A.COINS, 0) < fee:
        return text(p, 'You do not have enough coins.')
    bound = p.bags[s].get('bound') or helper and p.bags[helper].get('bound')
    if helper:
        world.bags.take_slot(p, helper)
    world.bags.take_slot(p, s)
    if gem_level(gem) > SAFE_LEVEL and not helper and random.random() * 100 >= EMBED_CHANCE:
        return text(p, 'Embedding failed. The gem was lost.')      # "but refunds you the fee paid", says the window
    world.events.add(p, A.COINS, -fee)
    n = gems.index(None)
    gems[n] = gem.id
    if random.random() * 100 < PERFECT_CHANCE:
        it['perfect'] = sorted({*it.get('perfect', ()), n})
        text(p, 'The gem was embedded perfectly.')
    if bound:
        it['bound'] = 1
    world.bags.show(p, g)


def enchant(world, p, g, s, _):
    """A Talisman gives one attribute; the next one replaces it."""
    it, t = p.bags[g], p.bags[s]
    if not gear.talisman(t['id']):
        return text(p, 'Gear cannot be enchanted with this.')
    if not world.events.add(p, A.COINS, -embed_fee(DATA.item(it['id']), DATA.item(t['id']))):
        return text(p, 'You do not have enough coins.')
    out = world.bags.take_slot(p, s)
    it['charm'] = out['id']
    if out.get('bound'):
        it['bound'] = 1
    world.bags.show(p, g)


def carve(world, p, g, s, _):
    """Engraving Blade (type SEAL, +96 == 4) carved onto an Emblem (Badge_Carve.UI, 0x5D0E90)."""
    it, t = p.bags[g], p.bags[s]
    if not gear.engraving(t['id']):
        return text(p, 'This Emblem cannot be carved with that.')
    if not world.events.add(p, A.COINS, -embed_fee(DATA.item(it['id']), DATA.item(t['id']))):
        return text(p, 'You do not have enough coins.')
    out = world.bags.take_slot(p, s)
    it['charm'] = out['id']
    if out.get('bound'):
        it['bound'] = 1
    world.bags.show(p, g)


INLAYS.update({0: embed, 1: enchant, 4: carve})


@on(13520)
def take_out(world, p, pkt):
    """Two bag slots (gear, removal charm) and the socket."""
    a, b, socket = pkt.get('HHB', 0x0C)
    is_gear, is_charm = lambda i: i.is_gear, lambda i: i.type == gear.CHARM and i._u('B', 0x98) in (REMOVAL_KIND, 0x17)            # 0x17 Ethereal Seal Remover
    g, c = pick(p, a, is_gear) or pick(p, b, is_gear), pick(p, a, is_charm) or pick(p, b, is_charm)
    gems = g and p.bags[g].get('gems', [])
    if not g or not c or socket >= len(gems) or not gems[socket] or not world.bags.fits(p, [(gems[socket], 1)]):
        return
    if DATA.item(p.bags[c]['id'])._u('I', 0x94) < gem_level(DATA.item(gems[socket])):
        return text(p, 'This Removal Charm is too weak for the gem.')
    if world.bags.take_slot(p, c):
        gem, gems[socket] = gems[socket], None
        p.bags[g]['perfect'] = [i for i in p.bags[g].get('perfect', ()) if i != socket]
        world.bags.give_new(p, gem, 1, R_COMBINE)
        world.bags.show(p, g)


def gem_level(info):
    return info._u('H', 0x94)


def combine(world, p, used, talisman):
    """used: [(bag key, item)], one entry per gem. "Has a chance to fail, destroying all materials."""
    infos = [DATA.item(it['id']) for _, it in used]
    if len(used) not in COMBINE_CHANCE or any(i.type != gear.SEAL or not DATA.item(i._u('I', 0x9C)) for i in infos):
        return text(p, 'Combining takes three to five gems.')
    if len({(gem_level(i), i._u('B', 0x96)) for i in infos}) != 1:
        return text(p, 'The gems must have the same level.')
    need = Counter(k for k, _ in used)
    if any(p.bags[k]['count'] < n for k, n in need.items()):
        return text(p, 'Not enough gems to combine.')
    charm = talisman and DATA.item(talisman[1]['id'])
    kind = 0x18 if infos[0]._u('B', 0x96) == 3 else TALISMAN              # Ethereal Seal Combiner
    if not charm or charm.type != gear.CHARM or charm._u('B', 0x98) != kind or charm._u('I', 0x94) < gem_level(infos[0]):
        return text(p, 'You need a Gem Talisman for gems of this level.')
    results = [i._u('I', 0x9C) for i in infos]                     # gems of different kinds give one of their kinds
    won = random.random() < COMBINE_CHANCE[len(used)]
    bound = any(it.get('bound') for _, it in [*used, talisman])
    world.bags.take_slot(p, talisman[0], 1, R_COMBINE, quiet=False)
    for k, n in need.items():
        world.bags.take_slot(p, k, n, R_COMBINE, quiet=False)
    if won:
        world.bags.give_new(p, random.choice(results), 1, R_COMBINE, **({'bound': 1} if bound else {}))
    else:
        text(p, 'Combining failed. The materials were lost.')


@on(13526)
def combine_window(world, p, pkt):
    """5 x u64 gem (0 = empty slot), u64 talisman (sender 0x76D8A0)"""
    *gems, charm = pkt.get('6Q', 0x0C)
    used = [world.bags.by_guid(p, g) for g in gems if g]
    talisman = world.bags.by_guid(p, charm)
    if all(it for _, it in used):
        combine(world, p, used, talisman if talisman[1] else None)


@on(13533)
def cost(world, p, pkt):
    """The windows ask what a service costs before enabling their button. u8 kind; 0-7 = the window (senders of 0x34DD).
    Answer {u8 kind, u32 coins, u16 chance * 100, ...}; systems register theirs in COSTS, the rest are free."""
    kind = pkt.get('B', 0x0C)
    body = COSTS[kind](world, p, pkt) if kind in COSTS else b''
    p.send(Writer(13533).u8(kind).raw(body.ljust(32, b'\0')).build())


@uses
def merge(world, p, it, info, target):
    """Shards and similar: using a stack merges it (ItemMerge.slk)."""
    n, result, coins = merges().get(info.id, (0, 0, 0))
    if not n or not DATA.item(result):
        return False
    if world.bags.count(p, info.id) < n:
        text(p, 'You need %d of these.' % n)
        return False
    if p.attrs.get(A.COINS, 0) < coins or not world.bags.fits(p, [(result, 1)]):
        text(p, 'Merging costs %d coins and a free bag slot.' % coins)
        return False
    world.events.add(p, A.COINS, -coins)
    world.bags.take(p, info.id, n, R_COMBINE)
    return world.bags.give_new(p, result, 1, R_COMBINE)
