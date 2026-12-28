"""The ZEN mall (Shopping_Center.UI).

16802 -> 16804 {u32 n, n x {u32 slot, u8 kind, u16 tab mask, u16 sub-tab, u32 flags, u32 price, u16 percent, u32 item, u32 1 = once per
person, u8 can be bought, u16 k, k x u8 customer group}} (reader 0x85BF90, merge 0x876CC0, filter 0x4C1630). Slots are the 600 rows of
ShopCenter.slk; the price shown is price * percent / 100. 23502 -> 23503 {u32 error, u32 ZEN, u32, u32 Perfect Coupons}.
16803 {u32 slot, u16 count, u32 price the client saw} buys -> 16805 {u16 code eMsgResBuyResult%d, u32 slot}.
24652 -> 24653 {u8 customer group}: only offers whose list holds the group are shown (0x8768B0).
Money (0x8382B0): kind 1 is the Bonus Marketplace (eShopTypeString_5-8), 2 Battlefield Coins, 3 Battlefield ZEN, else ZEN; in the Credits tab (0x80) sub-tab 0 Credit, 1 Salary, 2 Bonus.
Flags from 8 up put an offer into the shop strip of other windows (0x8768B0): 8 bag, 0x10 combine gems, 0x2000 glow, 0x4000 bless, 0x20000 embed gem,
0x40000 upgrade gem, 0x80000 asteroids, 0x100000 pet appraisal, 0x200000 pet inheritance, 0x400000 pet sealing, 0x1000000 seal gear.

What was sold and for how much was only on the server: we sell curated essentials plus what item.dat calls "Marketplace Item" at our own prices."""
import re
from functools import cache

from . import attrs as A
from . import forge, gear, mounts, pets
from . import packets as P
from .data import DATA
from .handlers import on
from .skills import BOOK
from .systems.packs import contents
from .wire import Writer

ZEN_SHOP = 0
HOT, SALE, NEW = 1, 2, 4                           # badge labels in flags
# In-window "Related Commodities" shop strip bits (0x8768B0)
IN_BAG, IN_COMBINE, IN_GLOW, IN_BLESS = 0x8, 0x10, 0x2000, 0x4000
IN_EMBED, IN_UPGEM, IN_ASTEROID = 0x20000, 0x40000, 0x80000
IN_APPRAISE, IN_INHERIT, IN_PET_SEAL, IN_GEAR_SEAL = 0x100000, 0x200000, 0x400000, 0x1000000
SLOTS = 600
PACKS = (1024, 0)                                  # tab mask and sub-tab as the client's own list filters them
NEW_TAB, POPULAR, HOT_PACKS = (1, 0), (1, 1), (1, 2)
UTILITY, SPECIAL = (2, 0), (2, 1)
FORTIFY, GEMS = (4, 0), (4, 1)
MALE, FEMALE, MISC = (8, 0), (8, 1), (8, 2)
RIDES, MOUNT_GEMS = (16, 0), (16, 1)
EGGS, BOOKS = (32, 0), (32, 1)
REMEDIES, BUFFS = (64, 0), (64, 1)
CREDIT, SALARY, BONUS = (128, 0), (128, 1), (128, 2)
GEAR_PRICE = 300                                   # of gear inside a pack
LIMITS = {RIDES: 40, EGGS: 40, BOOKS: 60, PACKS: 32, MALE: 24, FEMALE: 24, MISC: 12, BUFFS: 24, REMEDIES: 18, GEMS: 36, SPECIAL: 28}
PRICE = {FORTIFY: 20, GEMS: 40, REMEDIES: 5, BUFFS: 15, UTILITY: 60, MALE: 300, FEMALE: 300, MISC: 200, RIDES: 800, EGGS: 400, BOOKS: 80, MOUNT_GEMS: 60, PACKS: 0, SPECIAL: 30}
CODES = {None: 2, A.ZEN: 2, A.CREDIT: 6, A.SALARY: 7, A.BONUS: 11, 107: 13, 113: 14}      # money -> "not enough" of eMsgResBuyResult
SECOND_MONEY = {CREDIT: A.CREDIT, SALARY: A.SALARY, BONUS: A.BONUS}
CREDIT_EVERY = 10                                  # ZEN spent for one Credit

# Curated premium essentials guaranteed to be stocked in ZEN tabs and in-window shop strips:
# (item_id, (tab, sub), price, flags, percent)
CURATED = [
    # Functional -> Utility (VIP, Teleport, Social, Wedding, Bag, EXP, Tech)
    (63751, UTILITY, 300, NEW | IN_BAG, 100),                          # Platinum Noble Card (7 Days)
    (63752, UTILITY, 900, HOT | NEW | IN_BAG, 100),                    # Platinum Noble Card (30 Days)
    (69,    UTILITY, 150, HOT | IN_BAG, 100),                          # Bag Expansion
    (60025, UTILITY, 25,  IN_BAG, 100),                                # Crystal Orb of Teleportation
    (63670, UTILITY, 40,  0, 100),                                     # Rally Scroll
    (3501,  UTILITY, 400, NEW, 100),                                   # Name-Changing Elixir
    (3507,  UTILITY, 500, NEW, 100),                                   # Gaia Elixir (Change Sex)
    (44271, UTILITY, 200, NEW, 100),                                   # Exalted Compass
    (52100, UTILITY, 200, 0, 100),                                     # Seed of Love
    (52010, UTILITY, 300, 0, 100),                                     # Garden of Gentleness Book
    (52014, UTILITY, 1200, NEW, 100),                                  # Luxury Wedding Set
    (52021, UTILITY, 2000, NEW, 100),                                  # Extravagant Wedding Pack
    (52001, UTILITY, 80,  0, 100),                                     # Champagne Tower Order
    (52012, UTILITY, 20,  0, 100),                                     # Easy Firework
    (17,    UTILITY, 15,  0, 100),                                     # Fresh Flower
    (63756, UTILITY, 50,  NEW, 100),                                   # Easter Egg
    # Functional -> Special (Lottery, Stardust, Starword, Reforge, Exalt, Ethereal)
    (2000,  SPECIAL, 30,  HOT | NEW, 100),                             # Wonderland Coin
    (2001,  SPECIAL, 50,  0, 100),                                     # Wonderland Coin
    (2002,  SPECIAL, 80,  0, 100),                                     # Wonderland Coin
    (63757, SPECIAL, 60,  NEW, 100),                                   # Easter Card (Raffle Wheel)
    (63753, SPECIAL, 80,  NEW, 100),                                   # Noble Box (Raffle 12-Covers)
    (44140, SPECIAL, 60,  0, 100),                                     # Christmas Card (Raffle Wheel)
    (44522, SPECIAL, 90,  0, 100),                                     # [Treasure] Golden Wonderland Sticker (Raffle)
    (64297, SPECIAL, 120, HOT | NEW, 100),                             # Deluxe Purse (Gaya Coins)
    (2445,  SPECIAL, 40,  0, 100),                                     # Stardust Merge Stone
    (2446,  SPECIAL, 40,  0, 100),                                     # Stardust Catalyst
    (2456,  SPECIAL, 50,  0, 100),                                     # Stardust Charm
    (2449,  SPECIAL, 60,  0, 100),                                     # Starword Recharger
    (3506,  SPECIAL, 50,  0, 100),                                     # Reforge Seal
    (59122, SPECIAL, 35,  0, 100),                                     # Holy Water
    (4933,  SPECIAL, 40,  0, 100),                                     # Exalt Shard
    (2503,  SPECIAL, 60,  0, 100),                                     # Ethereal Seal Remover
    (2506,  SPECIAL, 60,  0, 100),                                     # Ethereal Seal Combiner
    (2509,  SPECIAL, 60,  0, 100),                                     # Ethereal Seal Converter
    (5635,  SPECIAL, 45,  0, 100),                                     # Common Asteroid
    # Forge -> Fortify (Crystals, Charms, Glow, Bless, Seal Gear, Hammers)
    (1,     FORTIFY, 20,  IN_BAG, 100),                                # Fortify Crystal
    (2,     FORTIFY, 60,  HOT | IN_BAG, 100),                          # Major Fortify Crystal
    (3,     FORTIFY, 300, HOT, 100),                                   # Super Fortify Crystal
    (2401,  FORTIFY, 400, IN_GEAR_SEAL, 100),                          # F-Protect +10 (Seal Gear)
    (2467,  FORTIFY, 120, IN_BLESS, 100),                              # Glow of Athena
    (2241,  FORTIFY, 30,  IN_GLOW, 100),                               # LV1 Gem Polisher
    (2242,  FORTIFY, 60,  IN_GLOW, 100),                               # LV2 Gem Polisher
    (2243,  FORTIFY, 120, IN_GLOW, 100),                               # LV3 Gem Polisher
    (2320,  FORTIFY, 45,  IN_BLESS, 100),                              # Upgrade Charm
    (2331,  FORTIFY, 80,  0, 100),                                     # Hephaestus' Hammer +1
    (2335,  FORTIFY, 350, SALE, 90),                                   # Hephaestus' Hammer +5
    # Forge -> Gems (Embed, Combine, Upgrade, Remove, Asteroids)
    (2213,  GEMS,    40,  HOT | IN_EMBED | IN_BAG, 100),               # Embed Charm
    (2126,  GEMS,    30,  IN_COMBINE, 100),                            # LV1 Gem Talisman
    (2127,  GEMS,    60,  IN_COMBINE, 100),                            # LV2 Gem Talisman
    (2128,  GEMS,    120, IN_COMBINE, 100),                            # LV3 Gem Talisman
    (2471,  GEMS,    40,  IN_UPGEM, 100),                              # LV1 Perfect Embed Charm
    (2472,  GEMS,    80,  IN_UPGEM, 100),                              # LV2 Perfect Embed Charm
    (2473,  GEMS,    160, IN_UPGEM, 100),                              # LV3 Perfect Embed Charm
    (2500,  GEMS,    50,  IN_EMBED, 100),                              # Removal Charm
    (2485,  GEMS,    60,  IN_ASTEROID, 100),                           # Asteroid Transmute Charm
    (2488,  GEMS,    60,  IN_ASTEROID, 100),                           # Asteroid Synthesis Charm
    # Pets -> Upgrades & Eggs (Fortify, Rebirth, Appraisal, Retrain, Seal, Slots, Growth, Awaken)
    (60013, EGGS,    25,  HOT, 100),                                   # Low Pet Fortify Gem
    (60014, EGGS,    75,  HOT, 100),                                   # Medium Pet Fortify Gem
    (60015, EGGS,    200, 0, 100),                                     # High Pet Fortify Gem
    (4909,  EGGS,    120, HOT, 100),                                   # Pet Fortify Charm
    (60500, EGGS,    30,  0, 100),                                     # Basic Rebirth Stone
    (60501, EGGS,    80,  0, 100),                                     # Medium Rebirth Stone
    (60502, EGGS,    200, 0, 100),                                     # Advanced Rebirth Stone
    (63360, EGGS,    150, HOT, 100),                                   # Fruit of Growth
    (2311,  EGGS,    80,  0, 100),                                     # Seal Removal Stone (unlock pet skill slot)
    (2312,  EGGS,    60,  0, 100),                                     # Universe Emblem (alter pet skill slot)
    (64181, EGGS,    60,  0, 100),                                     # Pet Skill Removal Charm
    (64175, EGGS,    40,  0, 100),                                     # Pet Growth Stone
    (64178, EGGS,    60,  0, 100),                                     # Pet Growth Catalyst
    (4925,  EGGS,    80,  IN_APPRAISE, 100),                           # Pet Appraisal Stone
    (4927,  EGGS,    80,  IN_INHERIT, 100),                            # Pet Retrain Stone
    (4910,  EGGS,    180, IN_PET_SEAL, 100),                           # Sealing Medallion
    (4936,  EGGS,    90,  0, 100),                                     # Bumiya Holy Water (forget exceed skill)
    (59982, EGGS,    60,  0, 100),                                     # Pet Awakening Charm
    # Potions -> Buffs (Deities, Blessings, Food)
    (6034,  BUFFS,   35,  HOT, 100),                                   # Blood of Deities (+10% Max HP 1h)
    (6035,  BUFFS,   35,  0, 100),                                     # Flesh of Deities (+10% Max MP 1h)
    (6101,  BUFFS,   15,  0, 100),                                     # Potion of Blessings LV1
    (6103,  BUFFS,   35,  0, 100),                                     # Potion of Blessings LV3
    (6106,  BUFFS,   80,  0, 100),                                     # Potion of Blessings LV6
    (6023,  BUFFS,   20,  0, 100),                                     # Ostrich Meat (5000 HP HoT)
    (6028,  BUFFS,   20,  0, 100),                                     # Litchi (5000 MP MoT)
]

# What the other money buys, (item, price): our own choice and prices. A full day online earns 1400 Salary.
EXTRA = {
    SALARY: [(1, 40), (12, 90), (2, 450), (2213, 180), (2223, 500), (59837, 400), (59838, 900), (59122, 30),
             (63359, 600), (60505, 700), (51801, 300), (59234, 200), (71, 3000), (6005, 10), (6010, 10),
             (60025, 100), (60013, 120), (2000, 150), (69, 600)],
    CREDIT: [(2, 40), (3, 180), (2213, 25), (2223, 30), (59838, 60), (59839, 180), (63359, 45), (60505, 50),
             (2001, 25), (64350, 120), (63751, 200), (4909, 80), (63360, 100)],
    BONUS:  [(59839, 100), (60505, 40), (63359, 40), (64350, 80), (71, 150), (63752, 600), (2467, 80), (4910, 100)],
}
BATTLE = {
    107: [(6005, 5), (6010, 5), (6034, 25), (6035, 25), (1, 20), (2213, 80), (2223, 200), (51801, 100)],
    113: [(2, 40), (2213, 25), (2223, 30), (59122, 5), (6034, 15), (4909, 60)],
}     # attribute -> goods
KINDS = {107: 2, 113: 3, A.CREDIT: 1, A.SALARY: 1, A.BONUS: 1}      # 1 = Bonus Marketplace
TOP = ('Fortify Charm', 'Major Fortify Crystal', 'Super Fortify Crystal', 'Embed Charm', 'Double EXP Stone',
       'Bag Expansion', 'Platinum Noble Card (30 Days)', 'Pet Fortify Charm', 'Fruit of Growth', 'Wonderland Coin')
NEW_SPOTLIGHT = (63752, 63751, 3507, 52014, 52021, 63756, 2000, 2213, 2467, 4909, 63360, 6034)


class Offer:
    def __init__(self, slot, item, tab, sub, price, flags=0, percent=100, money=A.ZEN):
        self.slot, self.item, self.tab, self.sub, self.price, self.flags, self.percent = slot, item, tab, sub, price, flags, percent
        self.money = money

    cost = property(lambda s: s.price * s.percent // 100)


def price(info, place):
    if place == PACKS:                             # four fifths of what is inside
        goods = [(DATA.item(v), n) for kind, v, n, _ in contents(info.id)[0] if kind == 'item']
        return max(20, sum(n * (GEAR_PRICE if i.is_gear else price(i, HOME.get(i.id) or place_of(i) or SPECIAL)) for i, n in goods if place_of(i) != PACKS) * 4 // 5)
    grade = re.search(r'(?:LV\.? ?|\+)(\d+)', info.name)
    n = PRICE[place] * (int(grade[1]) if grade and place not in (EGGS, RIDES) else 1)
    return n * {'Major': 5, 'Super': 25}.get(info.name.split()[0], 1) if info.type == gear.CRYSTAL else n


def strip_flags(info, place):
    """Add in-window shop strip flags so related commodities appear in Forge/Gem/Pet/Gear windows."""
    f = 0
    if info.type == gear.CHARM:
        k = info._u('B', 0x98)
        if k == forge.TALISMAN:
            f |= IN_COMBINE
        elif k == forge.EMBED_KIND:
            f |= IN_EMBED
        elif k == 6:
            f |= IN_GLOW
        elif k in (5, 14):
            f |= IN_BLESS
        elif k == 16:
            f |= IN_UPGEM
        elif k in (18, 19):
            f |= IN_ASTEROID
        elif k == 20:
            f |= IN_PET_SEAL
        elif k == 22:
            f |= IN_EMBED
        elif k == forge.PROTECT_KIND and info._u('I', 0x94) >= 10:
            f |= IN_GEAR_SEAL
    return f


@cache
def offers():
    """slot -> Offer"""
    out, seen, used = {}, set(), {}
    reserve = sum(len(g) for g in EXTRA.values()) + sum(len(g) for g in BATTLE.values()) + len(NEW_SPOTLIGHT) + 20
    zen_cap = SLOTS - reserve

    def add(info, place, cost=None, flags=0, percent=100, money=A.ZEN):
        if len(out) < SLOTS:
            slot = len(out) + 1
            p = cost if cost is not None else price(info, HOME.get(info.id, place))
            out[slot] = Offer(slot, info, *place, p, flags, percent, money)

    # 1. Curated essentials first so they never get crowded out
    curated_ids = {}
    for iid, place, cost, flags, pct in CURATED:
        info = DATA.item(iid)
        if not info or len(out) >= zen_cap:
            continue
        seen.add(info.name.strip())
        HOME[info.id] = place
        curated_ids[info.id] = (cost, flags, pct)
        add(info, place, cost, flags | strip_flags(info, place), pct)

    # 2. Auto-discovered Marketplace items from item.dat across every tab
    for info in DATA.item_infos.values():
        if len(out) >= zen_cap:
            break
        name = info.name.strip()
        if not name or not name.isascii() or name.startswith('N/A') or name in seen or re.search(r'\(Bound\)|ntradable|Trial|Create Pet|Test Item', name):
            continue
        place = place_of(info)
        if place and used.get(place, 0) < LIMITS.get(place, SLOTS):
            seen.add(name)
            used[place] = used.get(place, 0) + 1
            HOME[info.id] = place
            add(info, place, flags=strip_flags(info, place))

    # 3. Hot -> New (1, 0), Hot -> Popular (1, 1), Hot -> Packs (1, 2)
    for iid in NEW_SPOTLIGHT:
        info = DATA.item(iid)
        if info and iid in curated_ids:
            cost, _, pct = curated_ids[iid]
            add(info, NEW_TAB, cost, NEW, pct)
    seen_top = set()
    for o in list(out.values()):
        nm = o.item.name.strip()
        if nm in TOP and nm not in seen_top and o.money == A.ZEN and (o.tab, o.sub) != NEW_TAB:
            seen_top.add(nm)
            add(o.item, POPULAR, o.price, HOT | IN_BAG, o.percent)
    for o in [o for o in out.values() if (o.tab, o.sub) == PACKS][:8]:
        add(o.item, HOT_PACKS, o.price, HOT)

    # 4. Bonus Marketplace (Credit / Salary / Bonus) and Battlefield shops
    for place, goods in EXTRA.items():
        for item, cost in goods:
            if DATA.item(item) and len(out) < SLOTS:
                add(DATA.item(item), place, cost, money=SECOND_MONEY[place])
    for money, goods in BATTLE.items():
        for item, cost in goods:
            if DATA.item(item) and len(out) < SLOTS:
                add(DATA.item(item), (0, 0), cost, money=money)
    return out


HOME = {}                                          # item id -> the tab that sets its price


def place_of(info):
    """(tab mask, sub-tab), or None for things that do nothing here yet"""
    if info.type == gear.MISC:                     # only the item texts say what these are
        if pets.by_name().get(pets.plain_name(info.name)) and re.search(r'\bEgg\b|\[.*Pet.*\]', info.name):
            return EGGS
        if mounts.of_item(info):
            return RIDES
    if info.id in pets.books():
        return BOOKS
    if info.type == 25:                            # Platinum Noble Cards
        return UTILITY
    if 'Marketplace Item' not in (info.desc or ''):
        return None
    if info.type == gear.CRYSTAL:
        return FORTIFY
    if info.type == gear.CHARM:
        kind = info._u('B', 0x98)
        if kind in (forge.CHARM_KIND, forge.PROTECT_KIND, forge.SURE_KIND, 5, 6, 14, 15):
            return FORTIFY
        if kind in (forge.EMBED_KIND, forge.TALISMAN, forge.REMOVAL_KIND, 16, 18, 19, 22, 23, 24, 25) or 'Removal' in info.name:
            return GEMS
        if kind in (8, 9, 10, 11):
            return SPECIAL
        if kind == 20:
            return EGGS
        return None
    if info.type == gear.SEAL:
        return GEMS if forge.gem_effect(info.id) else None
    if info.type == gear.CONSUMABLE:
        if info.heal_hp or info.heal_mp:
            return REMEDIES
        return BUFFS if info.status[0] and BOOK.item_status(*info.status) else None
    if info.type == gear.ARMOUR:
        return {0: MALE, 1: FEMALE}.get(info.sex, MISC)
    if re.match('Double EXP (Stone|Orb)|Bag Expansion|Tech Seed|Tech Stone|Crystal Orb of Tele|Fresh Flower|Rally Scroll|Gaia Elixir', info.name):
        return UTILITY
    if 'Mount Gem' in info.name and 'Pack' not in info.name:
        return MOUNT_GEMS
    if re.search(r'Pet Gem$|Pet Essence$|Fruit of Growth|Rebirth Stone|Pet Fortify', info.name):
        return EGGS
    if contents(info.id)[0]:
        return PACKS if re.search(r'Pack|Set|Bundle|Chest', info.name) else SPECIAL
    if re.match(r'Wonderland Coin|Easter (Egg|Card)|Salary Card|Reforge Seal', info.name):
        return SPECIAL
    return None


@cache
def listing():
    w = Writer(16804).u32(len(offers()))
    for o in offers().values():
        w.u32(o.slot).u8(KINDS.get(o.money, ZEN_SHOP)).u16(o.tab).u16(o.sub).u32(o.flags).u32(o.price).u16(o.percent).u32(o.item.id).u32(0).u8(1).u16(1).u8(0)
    return w.build()


@on(16802)
def catalogue(world, p, pkt):
    p.send(listing())


@on(23502)
def balance(world, p, pkt):
    p.send(Writer(23503).u32(0).u32(p.attrs.get(A.ZEN, 0)).u32(0).u32(p.vars.get('coupons', 0)).build())


@on(24652)
def customer_group(world, p, pkt):
    p.send(Writer(24653).u8(0).build())


@on(16803)
def buy(world, p, pkt):
    slot, count, seen = pkt.get('IHI', 0x0C)
    o = offers().get(slot)
    done = lambda code: p.send(Writer(16805).u16(code).u32(slot).build())
    if not o or not 0 < count <= 99:
        return done(3)
    if seen != o.cost:
        return p.send(P.system_text('The price has changed. Please open the shop again.'))
    if p.attrs.get(o.money, 0) < o.cost * count:
        return done(CODES[o.money])
    if not world.bags.fits(p, [(o.item.id, count)]) or not world.bags.give_new(p, o.item.id, count):
        return done(5)
    world.events.add(p, o.money, -o.cost * count)
    done(0)
    if o.money == A.ZEN:
        from .systems.bonuses import spent
        spent(p, o.cost * count)
        world.invites.purchase(p, o.cost * count)
        world.events.add(p, A.CREDIT, o.cost * count // CREDIT_EVERY)
        balance(world, p, pkt)
