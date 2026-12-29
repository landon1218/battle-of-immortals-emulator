"""GM utility commands and `.kit` testing kits to play, spawn, and verify every system in the game.

Everything here is gated behind `p.gm` via `chat.command_`. Type `.gmhelp` or `.kit` in chat to see available commands and kits."""
import time

from .. import attrs as A
from .. import bags, combat, forge, gear, mall, mounts, packets as P, pets, stats, technology
from ..chat import COMMANDS, command_, who
from ..data import DATA
from ..skills import BOOK
from ..social import FRIEND, grant_title
from ..training import set_skill
from ..wire import Writer

CLASSES = {1: 'Berzerker', 2: 'Champion', 3: 'Slayer', 4: 'Magus', 5: 'Heretic', 6: 'Summoner'}
BATTLE_COINS, BATTLE_ZEN = 107, 113

# Named teleport shortcuts for `.tp PLACE`
PLACES = {
    'atlantis':   (475, 175.0, 155.0, 'Atlantis'),
    'camp':       (128, 170.0, 155.0, 'Expedition Camp'),
    'camp1':      (147, 170.0, 155.0, 'Expedition Camp (1)'),
    'camp2':      (148, 170.0, 155.0, 'Expedition Camp (2)'),
    'trials':     (116, 150.0, 150.0, 'Hall of Trials'),
    'garden':     (208, 166.0, 190.0, 'Garden of Gentleness'),
    'arena':      (259, 160.0, 160.0, "Champion's Arena"),
    'warsoul':    (567, 160.0, 160.0, 'Warsoul Arena'),
    'fort':       (25,  160.0, 160.0, 'Fort Glacier'),
    'pyramid':    (145, 156.0, 177.0, 'Pyramid Hall'),
    'olympus':    (44,  188.0, 108.0, 'Olympus'),
    'wonderland': (154, 169.0, 157.0, 'Wonderland'),
    'starway':    (186, 164.0, 161.0, 'Outer Starway'),
    'sunken':     (537, 244.0, 279.0, 'Sunken Atlantis'),
    'sea':        (86,  160.0, 160.0, 'Sea of Atlantis'),
    'beast':      (291, 160.0, 160.0, 'Ancient Beast Island'),
    'nordic':     (21,  160.0, 160.0, 'Nordic Lands'),
    'bermuda':    (7,   160.0, 160.0, 'Bermuda Islands'),
    'angkor':     (88,  160.0, 160.0, 'Angkor Jungle'),
}

# Representative mounts and pets for testing kits
KIT_MOUNTS = (1, 2, 3, 4, 10, 20, 30)
KIT_PETS = ('Tiamat', 'Anubis', 'Athena', 'Odin', 'Latamantis', 'Scorpion')


def _set_level(world, p, level):
    n = max(1, min(stats.MAX_LEVEL, int(level)))
    if n > p.level:
        p.attrs[A.FREE_POINTS] = p.attrs.get(A.FREE_POINTS, 0) + sum(map(stats.free_points, range(p.level + 1, n + 1)))
    p.attrs[A.LEVEL], p.attrs[A.EXP] = n, 0
    world.combat.changed(p)
    p.hp, p.mp, p.sp = p.max_hp, p.max_mp, p.max_sp
    p.map.broadcast(p, P.attributes(p.eid, {k: p.attrs[k] for k in (A.LEVEL, A.EXP, A.FREE_POINTS, A.HP, A.MP, A.SP, A.MAX_HP, A.MAX_MP)}))
    world.emit('level', p)


def _learn_all_skills(world, p, include_exalted=False):
    for sid, top in BOOK.by_profession.get(p.profession, {}).items():
        lvl = max((l for l in range(1, top + 1) if (s := BOOK.get(sid, l)) and s.need_level <= p.level), default=0)
        if lvl > p.skills.get(sid, 0):
            s = BOOK.get(sid, lvl)
            if include_exalted or 'Exalted' not in s.name:
                set_skill(world, p, sid, lvl)


def _expand_bags(p):
    for tab in range(4):
        if p.bag_sizes[tab] < bags.MAX_SIZE:
            p.bag_sizes[tab] = bags.MAX_SIZE
            p.send(Writer(1288).u16(0).u8(tab).u8(bags.MAX_SIZE).build())


def _give_items(world, p, items_list):
    given, skipped = 0, 0
    for iid, count in items_list:
        info = DATA.item(iid)
        if not info:
            continue
        if world.bags.give_new(p, iid, count):
            given += 1
        else:
            skipped += 1
    return given, skipped


def _equip_best(world, p, level=None, fortify=0, sockets_open=False, sealed=False):
    """Equip one strong class-appropriate item per gear slot up to level."""
    lvl = max(1, min(stats.MAX_LEVEL, int(level or p.level)))
    best = {}
    for info in DATA.item_infos.values():
        if not info.is_gear or info.equip_slot is None or info.equip_slot > 12:
            continue
        if info.need_level > lvl or not info.durability:
            continue
        if info.class_mask and not (info.class_mask >> p.profession & 1):
            continue
        if info.sex not in (p.sex, 255) and info.sex <= 1:
            continue
        if not info.name or info.name.startswith(('N/A', '(', '[')) or 'Test' in info.name:
            continue
        slot = info.equip_slot
        score = (info.need_level, info.quality, sum(info.base.values()))
        if slot not in best or score > best[slot][0]:
            best[slot] = (score, info)
    slots_touched = []
    for slot, (_, info) in best.items():
        it = world.new_item(info.id, 1)
        if fortify:
            it['fortify'] = min(fortify, info.max_fortify)
        if sealed and info.sealable:
            it['sealed'] = 1
        if sockets_open and not it.get('gems'):
            it['gems'] = [None, None, None]
        p.equipment[slot] = it
        slots_touched.append(slot)
    if slots_touched:
        world.bags.refresh_gear(p, *slots_touched)
    return len(slots_touched)


def _unlock_mount(p, mount_id):
    if mount_id in mounts.mounts() and mount_id not in p.mounts:
        p.mounts.append(mount_id)
        p.send(Writer(16007).u16(mount_id).build())
        return True
    return False


def _grant_noble(world, p, days=30):
    from . import noble
    s, now = noble.platinum(p), time.time()
    s['ends'] = max(s['ends'], now) + days * 86400
    s['revives'] = noble.MAX_REVIVES
    if noble.TITLE not in p.titles:
        grant_title(world, p, noble.TITLE)
    noble.show(p)
    noble.gift(world, p)


def _give_pet(world, p, name_or_id, level=None, quality=4, sex=None):
    kinds = pets.kinds()
    row = None
    if isinstance(name_or_id, int):
        row = kinds.get(name_or_id)
    else:
        q = str(name_or_id).lower()
        row = next((r for r in kinds.values() if q in r.name.lower()), None)
    if not row:
        row = next(iter(kinds.values()))
    d = pets.make(row, max(1, level or p.level), max(0, min(4, quality)))
    if sex in (0, 1):
        d['sex'] = sex
    if len(p.pets) >= pets.max_pets(p) + p.vars.get('pet_room', 0):
        p.vars['pet_room'] = p.vars.get('pet_room', 0) + 4
    world.pets.add(p, d)
    return d


def _give_currencies(world, p, coins=0, zen=0, credit=0, salary=0, bonus=0, coupons=0, bcoins=0, bzen=0):
    for attr, amt in ((A.COINS, coins), (A.ZEN, zen), (A.CREDIT, credit), (A.SALARY, salary),
                      (A.BONUS, bonus), (BATTLE_COINS, bcoins), (BATTLE_ZEN, bzen)):
        if amt:
            world.events.add(p, attr, amt)
    if coupons:
        p.vars['coupons'] = max(0, p.vars.get('coupons', 0) + coupons)
    if zen or coupons:
        mall.balance(world, p, None)


# ------------------------------------------------------------------ passive GM hooks (god mode & speed)
def _gm_soak(t, dmg):
    return 0 if getattr(t, 'vars', {}).get('gm_god') else dmg


def _gm_speed(p):
    pct = p.vars.get('gm_speed', 0)
    return [(A.SPEED, pct, 0)] if pct else []


def setup(world):
    if _gm_soak not in combat.SOAK:
        combat.SOAK.append(_gm_soak)
    if _gm_speed not in stats.SOURCES:
        stats.SOURCES.append(_gm_speed)


# ------------------------------------------------------------------ testing kits (.kit NAME)
def _kit_starter(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 30))
    _learn_all_skills(world, p)
    n = _equip_best(world, p, p.level, fortify=5, sockets_open=True)
    _give_currencies(world, p, coins=500_000, zen=10_000, salary=5_000)
    _give_items(world, p, [(6003, 50), (6008, 50), (6020, 20), (6025, 20), (6034, 5), (6035, 5), (60025, 10), (69, 2)])
    _unlock_mount(p, 1)
    _give_pet(world, p, 'Scorpion', level=30, quality=3)
    say('Starter kit ready: LV%d, %d gear pieces (+5), skills, mount, pet, potions, 500k coins, 10k ZEN.' % (p.level, n))


def _kit_pvp(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 90))
    _learn_all_skills(world, p)
    n = _equip_best(world, p, p.level, fortify=10, sockets_open=True)
    _give_currencies(world, p, coins=5_000_000, zen=50_000, bcoins=10_000, bzen=1_000)
    _give_items(world, p, [(6005, 99), (6010, 99), (6034, 20), (6035, 20), (6023, 20), (6028, 20), (60, 20), (63670, 10), (60025, 20)])
    _give_pet(world, p, 'Anubis', level=90, quality=4)
    _unlock_mount(p, 10)
    say('PvP kit ready: LV%d, %d gear pieces (+10), 10k Battle Coins, 1k Battle ZEN, buffs, revives. Try .arena now / .warsoul now / .fort start / .war fight.' % (p.level, n))


def _kit_pet(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 70))
    _give_currencies(world, p, coins=10_000_000, zen=20_000)
    p1 = _give_pet(world, p, 'Anubis', level=p.level, quality=4, sex=0)
    p2 = _give_pet(world, p, 'Anubis', level=p.level, quality=4, sex=1)
    books = list(pets.books())[:6]
    _give_items(world, p, [
        (60013, 20), (60014, 20), (60015, 20), (4909, 20),         # Pet Fortify Gems + Charm
        (60500, 10), (60501, 10), (60502, 10),                     # Rebirth Stones
        (63360, 5), (2311, 10), (2312, 10), (64181, 5),            # Fruit, Slot Unlock/Alter, Skill Removal
        (64175, 10), (64178, 10), (4925, 5), (4927, 5),            # Boost, Appraisal, Retrain
        (4910, 5), (4933, 20), (4936, 5), (59982, 10),             # Seal, Exalt Shard, Bumiya, Awaken
        (6032, 30),                                                # Pet Remedy
    ] + [(b, 1) for b in books])
    from . import pet_gear
    pet_gear._petgear(world, p, ['100'], lambda *_: None)
    say('Pet kit ready: 2 Anubis (M+F for melding: %s/%s), all fortify/rebirth/seal/awaken/slot items, 6 skill books, LV100 pet gear.' % (p1['name'], p2['name']))


def _kit_mount(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 60))
    _give_currencies(world, p, coins=5_000_000, zen=20_000)
    added = sum(_unlock_mount(p, mid) for mid in KIT_MOUNTS)
    gems = [i.id for i in DATA.item_infos.values() if 'Mount Gem' in i.name and 'Pack' not in i.name and '(Bound)' not in i.name][:4]
    _give_items(world, p, [(g, 20) for g in gems])
    say('Mount kit ready: unlocked %d mounts + %d types of Mount Gems.' % (added, len(gems)))


def _kit_forge(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 80))
    _give_currencies(world, p, coins=20_000_000, zen=30_000)
    _equip_best(world, p, p.level, fortify=0, sockets_open=True)
    # Also put one socketed sword in common bag for immediate drag-and-drop forging/embedding
    weapon = next((i for i in DATA.item_infos.values() if i.type == gear.WEAPON and i.need_level <= p.level
                   and (not i.class_mask or i.class_mask >> p.profession & 1) and i.quality >= 2 and i.durability), None)
    if weapon:
        world.bags.give(p, world.new_item(weapon.id, 1, gems=[None, None, None]))
    _give_items(world, p, [
        (1, 50), (2, 50), (3, 30), (2401, 10), (2467, 10),         # Fortify Crystals, F-Protect +10, Glow of Athena
        (2213, 20), (2500, 10), (2126, 10), (2127, 10), (2128, 10),# Embed Charm, Removal, Gem Talismans
        (2471, 10), (2472, 10), (2241, 10), (2242, 10),            # Perfect Embed, Gem Polishers
        (2320, 10), (2331, 5), (2335, 5), (3506, 10), (59122, 20), # Upgrade, Hammers, Reforge Seal, Holy Water
        (5141, 10), (5142, 5),                                     # Ice Gems for embedding/combining
    ])
    say('Forge kit ready: socketed weapon in bag + crystals, charms, gems, talismans, removers, polishers, hammers, reforge seals.')


def _kit_mall(world, p, say):
    _expand_bags(p)
    _give_currencies(world, p, coins=50_000_000, zen=100_000, credit=50_000, salary=50_000,
                     bonus=50_000, coupons=50_000, bcoins=10_000, bzen=1_000)
    _give_items(world, p, [(63752, 1), (3501, 1), (44271, 1), (64297, 5), (2000, 10), (2001, 10), (2002, 10),
                           (63756, 1), (63757, 5), (63753, 5), (44495, 5), (69, 4)])
    say('Premium Shop kit ready: 100k ZEN, 50k Credit/Salary/Bonus/Coupons, 10k Battle Coins, 1k Battle ZEN, 50M Coins, Noble Card, Name Elixir, Exalted Compass, Deluxe Purses, Raffle Cards.')


def _kit_marriage(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 60))
    _give_currencies(world, p, coins=5_000_000, zen=10_000)
    _give_items(world, p, [(52100, 2), (52010, 2), (52014, 1), (52021, 1), (52001, 5), (52012, 10), (17, 20), (63670, 5), (60025, 10)])
    say('Marriage & Social kit ready: Seed of Love, Garden Book, Wedding Packs, Feast/Fireworks, Flowers, Rally Scroll. Use .amity PLAYER 15000 to bond!')


def _kit_guild(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 60))
    _give_currencies(world, p, coins=50_000_000, zen=20_000)
    say('Guild kit ready: LV%d, 50M coins, 20k ZEN. Use .guild level 5 / .guild fund 500000 / .war fight / .fort start.' % p.level)


def _kit_quest(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 70))
    _give_currencies(world, p, coins=2_000_000, zen=5_000)
    _give_items(world, p, [(12260, 1), (6212, 5), (6353, 5), (60025, 20), (6003, 50), (6008, 50)])
    say('Quest kit ready: LV%d, Pure Devil Fruit (Demigod), Mermaid/Highfly Potions, Teleport Orbs. Use .take ID / .quest ID / .tp camp|trials.' % p.level)


def _kit_dungeon(world, p, say):
    _expand_bags(p)
    _set_level(world, p, 120)
    _learn_all_skills(world, p)
    n = _equip_best(world, p, 120, fortify=12, sockets_open=True, sealed=True)
    _give_currencies(world, p, coins=20_000_000, zen=20_000)
    _give_items(world, p, [(6005, 99), (6010, 99), (6034, 20), (6035, 20), (60, 30), (60025, 20)])
    _give_pet(world, p, 'Athena', level=120, quality=4)
    say('Dungeon kit ready: LV120, %d +12 sealed gear pieces, all skills, buffs, revives, Athena pet. Try .dungeon specter / .dungeon stairs 10 / .boss.' % n)


def _kit_craft(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 60))
    _give_currencies(world, p, coins=5_000_000, zen=10_000)
    s = technology.state(p)
    s['points'] = max(s.get('points', 0), 50_000)
    technology.show_points(p)
    seeds = [i.id for i in DATA.item_infos.values() if i.name.strip() in ('Tech Seed', 'Tech Stone')][:2]
    ores = [i.id for i in DATA.item_infos.values() if i.name.strip() in ('Copper Ore', 'Iron Ore', 'Silver Ore', 'Gold Ore')][:4]
    _give_items(world, p, [(i, 20) for i in seeds] + [(i, 50) for i in ores])
    say('Crafting kit ready: 50,000 Tech Points, Tech Seeds/Stones, and gathering ores.')


def _kit_cosmos(world, p, say):
    from . import cosmos
    _expand_bags(p)
    _set_level(world, p, max(p.level, 100))
    _give_currencies(world, p, coins=20_000_000, zen=20_000)
    cosmos._cosmos(world, p, ['10', '20'], lambda *_: None)
    cosmos.gain_deity(world, p, 50_000)
    _give_items(world, p, [(12260, 1), (5635, 20), (2485, 10), (2488, 10), (5141, 10)])
    say('Cosmos kit ready: Demigod Title 21, Deity Rank 10, Star Panel LV20, 50k Deity, Asteroids + Transmute/Synthesis Charms.')


def _kit_endgame(world, p, say):
    from . import cosmos, field_level, relics, tarot
    _expand_bags(p)
    _set_level(world, p, 120)
    field_level.set_level(world, p, 30)
    field_level.gain(world, p, 500_000)
    world.events.add(p, field_level.POINTS, 50)
    _learn_all_skills(world, p, include_exalted=True)
    n = _equip_best(world, p, 120, fortify=15, sockets_open=True, sealed=True)
    cosmos._cosmos(world, p, ['15', '30'], lambda *_: None)
    cosmos.gain_deity(world, p, 100_000)
    relics.give(world, p, 11001, 10)
    for cid in list(tarot.cards())[:12]:
        tarot.gain(world, p, cid)
    _grant_noble(world, p, 30)
    _give_currencies(world, p, coins=100_000_000, zen=100_000, credit=50_000, salary=50_000,
                     bonus=50_000, coupons=50_000, bcoins=10_000, bzen=1_000)
    _give_items(world, p, [(2445, 10), (2446, 10), (2449, 10), (2456, 10), (2503, 10), (2506, 10), (2509, 10), (4933, 50), (6034, 20), (6035, 20), (60, 30)])
    _give_pet(world, p, 'Odin', level=120, quality=4)
    _unlock_mount(p, 20)
    say('Endgame kit ready: LV120, Exalted 30, Demigod 15, %d +15 sealed gear, Relic, 12 Fate Cards, Platinum Noble, Odin pet, mount, Stardust/Ethereal items.' % n)


def _kit_lottery(world, p, say):
    _expand_bags(p)
    _give_currencies(world, p, coins=10_000_000, zen=20_000)
    _give_items(world, p, [(2000, 20), (2001, 20), (2002, 20), (63756, 1), (63757, 10), (63753, 10), (64297, 10)])
    say('Lottery & Events kit ready: 60 Wonderland Coins, Easter Egg, 20 Raffle Cards (Wheel & Noble Box), 10 Deluxe Purses, 10M coins. Try .raffle / .quiz / .event loki / talk to Gaya (1574) or Lucky Easter Egg (1198).')


def _kit_engrave(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 90))
    _give_currencies(world, p, coins=20_000_000, zen=20_000)
    _give_items(world, p, [
        (20868, 1), (55001, 1), (55013, 1), (55019, 1), (55028, 1), (55031, 1), (55034, 1),   # Emblem LV5 + active/passive Engraving Blades
        (36301, 1), (64040, 2), (64041, 2), (64042, 2), (64043, 2), (64044, 2),               # Back Gear + Eternal Essences
        (19601, 1), (61073, 50), (61074, 20), (31006, 1), (61072, 20),                        # LV45 Purified Soul Gear + Basic Soulgems/Soulcrystals
        (5502, 1), (5504, 1), (5506, 1), (5508, 1), (36578, 1),                               # CC-duration Talismans + Mantle of Haste
    ])
    say('Engrave & Upgrade kit ready: Emblem LV5 + 6 Engraving Blades, Back Gear + Eternal Essences, LV45 Soul Gear + Soulgems, CC Talismans, Mantle of Haste.')


def _kit_books(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 115))
    _give_currencies(world, p, coins=10_000_000, zen=20_000)
    class_books = {1: (59273, 59278, 64256), 2: (59274, 59279, 64257), 3: (59275, 59280, 64258),
                   4: (59276, 59281, 64259), 5: (59277, 59282, 64260), 6: (59321, 59322, 64299)}.get(p.profession, ())
    _give_items(world, p, [
        (44525, 1), (59284, 1), (64261, 1), (44705, 2),                       # Luck Res, Sacred Armor, Stealth, Force of Creator
        *((b, 1) for b in class_books),
        *((i, 1) for i in range(61101, 61111)),                               # 10 Action Books (Emotes)
        (54087, 2), (54054, 2), (54070, 2), (54101, 2), (54074, 6),           # Fatecharms
        (6064, 10), (6067, 1), (60001, 2), (63299, 5),                        # Energy Potions, Scroll of Binding, Impact Crystal
    ])
    say('Books & Utilities kit ready: class/master/stealth skillbooks, Force of Creator, 10 Action Books, Fatecharms, Energy Potions, Scroll of Binding, Impact Crystal.')


def _kit_petgear(world, p, say):
    from . import pet_gear
    _expand_bags(p)
    _set_level(world, p, max(p.level, 130))
    _give_currencies(world, p, coins=20_000_000, zen=20_000)
    _give_pet(world, p, 'Odin', level=130, quality=4)
    pet_gear._petgear(world, p, ['100'], lambda *_: None)
    _give_items(world, p, [
        (4676, 30), (4677, 30), (4678, 30), (4679, 30), (4906, 10), (4908, 5),   # Pet Gear Fortify, Conduit, Unbind
        (4913, 10), (4914, 10), (44250, 2), (44251, 2),                          # Glyphs + Upgrade Scrolls
        (64182, 3), (64183, 3),                                                  # Skill Removal Charms
        (62503, 1), (62537, 1), (62545, 1), (62554, 1), (62597, 1),              # Rare Pet Eggs
    ])
    say('Pet Gear & Eggs kit ready: LV130 Odin, LV100 Pet Gear, Fortify/Conduit/Glyphs + Upgrade Scrolls, Removal Charms, 5 rare Pet Eggs.')


def _kit_events(world, p, say):
    _expand_bags(p)
    _set_level(world, p, max(p.level, 90))
    _give_currencies(world, p, coins=10_000_000, zen=20_000)
    _give_items(world, p, [
        (5702, 20), (44533, 1), (4972, 1), (12827, 3), (12880, 2), (44138, 1),
        (44702, 2), (50026, 2), (59226, 1), (59130, 1), (59155, 1), (59269, 1),
        (59221, 1), (59227, 1), (59259, 1), (59555, 2), (63425, 1), (44713, 3),
        (53310, 1), (53863, 1),
    ])
    say('Event Rewards kit ready: Asteroid Fragments x20, Consumption 1st Prize, Adornment Box, Celesoul, Zodiac Chest, Starword Scroll, Core of Odin x3 & more.')


def _kit_full(world, p, say):
    _kit_endgame(world, p, lambda *_: None)
    _kit_mount(world, p, lambda *_: None)
    _kit_craft(world, p, lambda *_: None)
    _give_items(world, p, [(2000, 20), (63756, 1), (52100, 1), (60025, 20), (63670, 5), (2213, 20), (2, 30), (4909, 10)])
    say('FULL testing kit ready: LV120, Exalted 30, Demigod 15, +15 gear, all skills, Platinum Noble, mounts, pets, crafting, mall currencies & essentials!')


KITS = {
    'starter':  (_kit_starter,  'LV30 gear, skills, mount, pet, potions, starter cash'),
    'pvp':      (_kit_pvp,      'LV90 +10 gear, battle currencies, buffs, revives, pet'),
    'pet':      (_kit_pet,      '2 Anubis (M+F), pet fortify/rebirth/seal/awaken/books/gear'),
    'mount':    (_kit_mount,    '7 mounts unlocked + Mount Gems'),
    'forge':    (_kit_forge,    'Socketed gear + crystals, gems, charms, polishers, hammers'),
    'mall':     (_kit_mall,     '100k ZEN, 50k Credit/Salary/Bonus/Coupons, Noble Card, Battle funds'),
    'marriage': (_kit_marriage, 'LV60, Seed of Love, Garden Book, Wedding Packs, flowers'),
    'guild':    (_kit_guild,    'LV60, 50M coins, 20k ZEN for guilds, territories & forts'),
    'quest':    (_kit_quest,    'LV70, Demigod Fruit, Mermaid/Highfly Potions, Tele Orbs'),
    'dungeon':  (_kit_dungeon,  'LV120 +12 sealed gear, all skills, revives, Athena pet'),
    'craft':    (_kit_craft,    '50k Tech Points, Tech Seeds/Stones, gathering ores'),
    'cosmos':   (_kit_cosmos,   'Demigod Rank 10, Star Panel LV20, Deity, Asteroids & charms'),
    'endgame':  (_kit_endgame,  'LV120, Exalted 30, Demigod 15, +15 gear, Relic, Tarot, Noble'),
    'lottery':  (_kit_lottery,  'Wonderland Coins, Easter Egg, coins for lottery & events'),
    'engrave':  (_kit_engrave,  'Emblem + Engraving Blades, Back/Soul Gear upgrades, CC Talismans'),
    'books':    (_kit_books,    'Character Skillbooks, Action Books, Fatecharms, Energy & Binding'),
    'petgear':  (_kit_petgear,  'LV130 Odin, LV100 Pet Gear, Glyphs + Scrolls, Rare Pet Eggs'),
    'events':   (_kit_events,   'Asteroid Fragments, Consumption 1st Prize, Zodiac & Event Packs'),
    'full':     (_kit_full,     'Everything combined for all-around play & verification'),
}


@command_('kit', 'kit NAME|list   (starter pvp pet mount forge mall marriage guild quest dungeon craft cosmos endgame lottery engrave books petgear events full)')
def _kit(world, p, args, say):
    name = (args[0].lower() if args else 'list')
    if name in ('list', 'help', '?'):
        say('Testing kits (.kit NAME): ' + ', '.join(KITS))
        for k, (_, desc) in KITS.items():
            say('  .kit %-9s - %s' % (k, desc))
        return
    entry = KITS.get(name)
    if not entry:
        return say('Unknown kit %r. Available: %s' % (name, ', '.join(KITS)))
    entry[0](world, p, say)


# ------------------------------------------------------------------ GM utility commands
@command_('gmhelp', 'gmhelp [FILTER]   (search or list all GM commands)')
def _gmhelp(world, p, args, say):
    filt = ' '.join(args).lower().strip()
    hits = [(k, u) for k, (_, u) in sorted(COMMANDS.items()) if not filt or filt in k or filt in u.lower()]
    if not hits:
        return say('No GM commands match %r.' % filt)
    say('GM commands (%d):' % len(hits))
    for _, usage in hits[:30]:
        say('  .' + usage)
    if len(hits) > 30:
        say('... (%d more; use .gmhelp KEYWORD to filter)' % (len(hits) - 30))


@command_('god', 'god [on|off]   (toggle GM invincibility)')
def _god(world, p, args, say):
    cur = bool(p.vars.get('gm_god'))
    want = not cur if not args else args[0].lower() in ('1', 'on', 'true', 'yes')
    p.vars['gm_god'] = want
    if want:
        p.hp, p.mp, p.sp = p.max_hp, p.max_mp, p.max_sp
        p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp, A.SP: p.sp}))
    say('God mode: %s' % ('ON' if want else 'OFF'))


@command_('speed', 'speed [PERCENT]   (extra move speed %, 0 resets)')
def _speed(world, p, args, say):
    pct = max(0, min(500, int(args[0]))) if args else (0 if p.vars.get('gm_speed') else 150)
    p.vars['gm_speed'] = pct
    world.combat.changed(p)
    say('GM speed bonus: +%d%% (speed %.1f)' % (pct, p.speed))


@command_('currency', 'currency coins|zen|credit|salary|bonus|coupons|bcoins|bzen|all AMOUNT')
def _currency(world, p, args, say):
    kind, amt = args[0].lower(), int(args[1])
    table = {'coins': A.COINS, 'zen': A.ZEN, 'credit': A.CREDIT, 'salary': A.SALARY, 'bonus': A.BONUS,
             'bcoins': BATTLE_COINS, 'bzen': BATTLE_ZEN}
    if kind == 'all':
        _give_currencies(world, p, coins=amt, zen=amt, credit=amt, salary=amt, bonus=amt, coupons=amt, bcoins=amt, bzen=min(amt, 1000))
        return say('Added %d to all currencies.' % amt)
    if kind == 'coupons':
        p.vars['coupons'] = max(0, p.vars.get('coupons', 0) + amt)
        mall.balance(world, p, None)
        return say('Perfect Coupons: %d' % p.vars['coupons'])
    attr = table.get(kind)
    if not attr:
        return say('Unknown currency. Use: coins, zen, credit, salary, bonus, coupons, bcoins, bzen, all')
    world.events.add(p, attr, amt)
    if attr == A.ZEN:
        mall.balance(world, p, None)
    say('%s is now %d.' % (kind, p.attrs.get(attr, 0)))


@command_('noble', 'noble [DAYS]   (activate Platinum Noble VIP)')
def _noble(world, p, args, say):
    days = max(1, min(90, int(args[0]))) if args else 30
    _grant_noble(world, p, days)
    say('Platinum Noble active for %d days (24 free revives + daily gift mailed).' % days)


@command_('title', 'title ID|all   (grant title; equip if single ID)')
def _title(world, p, args, say):
    if args[0].lower() == 'all':
        ids = [int(r[0]) for r in DATA.rows('designation') if r[0].isdigit()]
        for tid in ids:
            grant_title(world, p, tid)
        return say('Granted %d titles.' % len(ids))
    tid = int(args[0])
    grant_title(world, p, tid)
    p.title = tid
    from ..social import announce_title
    announce_title(world, p)
    say('Granted and equipped title %d.' % tid)


@command_('mount', 'mount ID|all   (unlock a mount or starter collection)')
def _mount(world, p, args, say):
    if not args or args[0].lower() == 'all':
        n = sum(_unlock_mount(p, mid) for mid in list(mounts.mounts())[:20])
        return say('Unlocked %d mounts (total owned: %d).' % (n, len(p.mounts)))
    mid = int(args[0])
    if mid not in mounts.mounts():
        return say('No mount id %d.' % mid)
    _unlock_mount(p, mid)
    say('Unlocked mount %d (%s).' % (mid, mounts.mounts()[mid].name))


@command_('buff', 'buff STATUS_ID [LEVEL] [SECONDS]')
def _buff(world, p, args, say):
    sid = int(args[0])
    lvl = int(args[1]) if len(args) > 1 else 1
    sec = int(args[2]) if len(args) > 2 else None
    st = BOOK.item_status(sid, lvl)
    if not st:
        return say('Unknown status %d.' % sid)
    world.combat.add_status(p, p, st, None if sec is None else sec * 1000)
    say('Applied status %d (%s).' % (st.id, st.name))


@command_('unbuff', 'unbuff   (remove all active buffs/debuffs)')
def _unbuff(world, p, args, say):
    n = len(p.buffs)
    for sid in list(p.buffs):
        world.combat.remove_status(p, sid)
    say('Cleared %d buffs.' % n)


@command_('amity', 'amity PLAYER AMOUNT   (befriend and add Friendship/Amity)')
def _amity(world, p, args, say):
    q = who(world, p, args[0])
    amt = int(args[1]) if len(args) > 1 else 15000
    f = world.friends
    if not (f.bits(p, q.eid) & FRIEND):
        f.set(p, q.eid, FRIEND)
    if not (f.bits(q, p.eid) & FRIEND):
        f.set(q, p.eid, FRIEND)
    f.add_amity(p.eid, q.eid, amt)
    f.show(p, q.eid), f.show(q, p.eid)
    say('Friendship with %s is now %d.' % (q.name, f.amity(p.eid, q.eid)))


@command_('respec', 'respec   (refund all spent attribute points)')
def _respec(world, p, args, say):
    refund = sum(p.points.values())
    p.points.clear()
    p.attrs[A.FREE_POINTS] = p.attrs.get(A.FREE_POINTS, 0) + refund
    world.combat.changed(p)
    p.send(P.attributes(p.eid, {A.FREE_POINTS: p.attrs[A.FREE_POINTS]}))
    say('Refunded %d attribute points.' % refund)


@command_('nocd', 'nocd   (reset all cooldowns and fill XP energy)')
def _nocd(world, p, args, say):
    p.cooldowns.clear()
    p.item_cooldowns.clear()
    p.sp = p.max_sp
    p.send(P.attributes(p.eid, {A.SP: p.sp}))
    say('All cooldowns cleared and XP energy filled (%d).' % p.sp)


@command_('gearset', 'gearset [LEVEL] [FORTIFY]   (equip full class gear set)')
def _gearset(world, p, args, say):
    lvl = int(args[0]) if args else p.level
    fort = int(args[1]) if len(args) > 1 else 0
    n = _equip_best(world, p, lvl, fortify=fort, sockets_open=True, sealed=fort >= 10)
    say('Equipped %d LV%d pieces (+%d) for %s.' % (n, lvl, fort, CLASSES.get(p.profession, '?')))


@command_('class', 'class 1-6   (1 Berzerker 2 Champion 3 Slayer 4 Magus 5 Heretic 6 Summoner)')
def _class(world, p, args, say):
    from ..entities import default_hotkeys
    prof = int(args[0])
    if prof not in CLASSES:
        return say('Choose 1-6: ' + ', '.join('%d=%s' % kv for kv in CLASSES.items()))
    p.profession = p.role['profession'] = prof
    p.skills.clear()
    p.hotkeys = default_hotkeys(prof)
    _learn_all_skills(world, p)
    world.combat.changed(p)
    world.db.save_roles(p.to_role())
    world.respawn(p)
    say('Switched to %s (%d) and learned class skills.' % (CLASSES[prof], prof))


@command_('tp', 'tp PLACE|list   (atlantis camp trials garden arena warsoul fort pyramid olympus ...)')
def _tp(world, p, args, say):
    key = args[0].lower() if args else 'list'
    if key not in PLACES:
        return say('Places: ' + ', '.join(sorted(PLACES)))
    mid, x, y, title = PLACES[key]
    world.teleport(p, mid, x, y)
    say('Teleported to %s (map %d).' % (title, mid))


@command_('pk', 'pk [VALUE|clear]   (set or clear open-world PK infamy)')
def _pk(world, p, args, say):
    if not args or args[0].lower() == 'clear':
        p.vars['pk_value'] = 0
    else:
        p.vars['pk_value'] = max(0, int(args[0]))
    p.map.broadcast(p, P.pk_color_packet(p))
    say('PK value is now %d.' % p.vars['pk_value'])


@command_('bagexpand', 'bagexpand   (expand all bag tabs to max size)')
def _bagexpand(world, p, args, say):
    _expand_bags(p)
    say('All 4 bag tabs expanded to %d slots.' % bags.MAX_SIZE)


@command_('searchnpc', 'searchnpc TEXT   (find NPC IDs, maps and titles)')
def _searchnpc(world, p, args, say):
    q = ' '.join(args).lower()
    hits = [n for n in DATA.npcs.values() if q in (n.name + ' ' + n.title).lower()][:12] if q else []
    say('; '.join('%d %s [%s] map %d' % (n.id, n.name, n.title or '-', n.map) for n in hits) or 'No NPCs found.')


@command_('searchmob', 'searchmob TEXT   (find monster IDs and levels)')
def _searchmob(world, p, args, say):
    q = ' '.join(args).lower()
    hits = [m for m in DATA.monsters.values() if q in m.name.lower()][:12] if q else []
    say('; '.join('%d %s (LV%d)' % (m.id, m.name, m.level) for m in hits) or 'No monsters found.')


@command_('searchmap', 'searchmap TEXT   (find map IDs by name)')
def _searchmap(world, p, args, say):
    q = ' '.join(args).lower()
    hits = [(mid, nm) for mid, nm in DATA.maps.items() if q in nm.lower()][:12] if q else []
    say('; '.join('%d %s' % h for h in hits) or 'No maps found.')


@command_('searchquest', 'searchquest TEXT   (find quest IDs and levels)')
def _searchquest(world, p, args, say):
    q = ' '.join(args).lower()
    hits = [x for x in world.quests.all.values() if not x.closed and q in x.name.lower()][:12] if q else []
    say('; '.join('%d %s (LV%d)' % (x.id, x.name.strip(), x.level) for x in hits) or 'No quests found.')


@command_('raffle', 'raffle [wheel|covers]   (open a free Raffle window)')
def _raffle(world, p, args, say):
    from . import raffle
    kind = raffle.COVERS if args and args[0].lower().startswith('c') else raffle.WHEEL
    world.raffle.open(p, None, kind, 0)
    say('Opened free %s raffle.' % ('Noble 12-Cover' if kind == raffle.COVERS else 'Wheel'))


@command_('mallbuy', 'mallbuy ITEM_ID [COUNT]   (buy an offer directly from Marketplace)')
def _mallbuy(world, p, args, say):
    iid = int(args[0])
    cnt = max(1, min(99, int(args[1]) if len(args) > 1 else 1))
    o = next((x for x in mall.offers().values() if x.item.id == iid), None)
    if not o:
        return say('Item %d is not in the Marketplace.' % iid)
    from ..wire import Packet
    mall.buy(world, p, Packet(Writer(16803, p.eid).u32(o.slot).u16(cnt).u32(o.cost).build()))
    say('Requested Marketplace slot %d (%s x%d, cost %d).' % (o.slot, o.item.name.strip(), cnt, o.cost * cnt))


@command_('clean', 'clean   (clear all bags, buffs and PK infamy)')
def _clean(world, p, args, say):
    touched = list(p.bags)
    p.bags.clear()
    world.bags.show(p, *touched)
    for sid in list(p.buffs):
        world.combat.remove_status(p, sid)
    p.vars['pk_value'] = 0
    say('Cleared bags (%d slots), buffs, and PK infamy.' % len(touched))


@command_('verify', 'verify   (run live server health check across all systems)')
def _verify(world, p, args, say):
    from ..handlers import HANDLERS
    offers = mall.offers()
    tabs_ok = all(any((o.tab, o.sub) == t and o.money == m for o in offers.values())
                  for m, t in ((A.ZEN, mall.NEW_TAB), (A.ZEN, mall.POPULAR), (A.ZEN, mall.HOT_PACKS),
                               (A.ZEN, mall.UTILITY), (A.ZEN, mall.SPECIAL), (A.ZEN, mall.FORTIFY),
                               (A.ZEN, mall.GEMS), (A.ZEN, mall.RIDES), (A.ZEN, mall.EGGS),
                               (A.ZEN, mall.BOOKS), (A.ZEN, mall.REMEDIES), (A.ZEN, mall.BUFFS),
                               (A.ZEN, mall.PACKS), (A.CREDIT, mall.CREDIT), (A.SALARY, mall.SALARY), (A.BONUS, mall.BONUS)))
    strips_ok = all(any(o.flags & bit for o in offers.values()) for bit in (
        mall.IN_BAG, mall.IN_COMBINE, mall.IN_GLOW, mall.IN_BLESS, mall.IN_EMBED, mall.IN_UPGEM,
        mall.IN_ASTEROID, mall.IN_APPRAISE, mall.IN_INHERIT, mall.IN_PET_SEAL, mall.IN_GEAR_SEAL))
    say('Handlers: %d | GM cmds: %d | Kits: %d | Quests: %d' % (len(HANDLERS), len(COMMANDS), len(KITS), len(world.quests.all)))
    say('Mall: %d/%d offers | All tabs: %s | All 11 strips: %s' % (len(offers), mall.SLOTS, 'OK' if tabs_ok else 'MISSING', 'OK' if strips_ok else 'MISSING'))
    say('Maps loaded: %d | Online players: %d | Active pets: %d' % (len(world.maps), len(world.players), len(p.pets)))
