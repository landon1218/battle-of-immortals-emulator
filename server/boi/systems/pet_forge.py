"""Improving pets: grade, boost, reincarnation, crystallizing, skill slots, appraisal, retraining, soul transfer, sealing,
exaltation, exceed skills, awakening, fusion with the owner, the pet stash, locks. Melding is in pet_meld.py, gear in pet_gear.py.

Requests (every pet is a u64 guid at 0C):
17511 {pet, u8 grade, u8 1 = Pet Fortify Charm, u8 1 = luck} (sender 0x7FD4D0; rates PetStrengthen.slk), 17591 {pet} grade lock
17512 {pet, char name[32]} -> 17556 {char name[]} for the pet's entity
17521 {pet, u64 rebirth stone, u64 Gaia crystal} (0x7F0C60), 17589 / 17590 {pet} keep / bring back quality, growth, slots and skills
17522 {pet} crystallize (0x834A70)
17524 {pet, u64 0} open a slot (PetAddSkillHoleRate.slk: opened slots, stars, stones, rate), 17525 {pet, u16 slot, u64 emblem, u8 wanted type}
17528 {pet, u64 charm, u16 slot} skill back into its book
17530 {pet, other pet} and 17531 {pet, u8 catalyst} boost (PetGrowthStrengthen.slk; 0x808BA0, 0x809500)
17532 {pet, u64 stone} appraise (PetIdentify.slk), 17533 {pet, consumed pet} retrain, 17535 {pet, consumed pet} soul transfer (PetStarRelative.slk)
17536 {pet} exalt (0x5BF780: 150000 coins and 20000 exaltation per star) -> 17582 {u8 1}, 17537 {pet} seal, 17538 {pet, u32 skill}, 17539 {pet, u8 slot} exceed skills
17583 {pet} awaken, 17584 {pet} an hour less per charm, 17588 cancel (PetEvolution.slk) -> 17585, 17586 {u8 1}, 17587 {pet} done
17526 {pet, u8 from, u8 to} 0 bag 1 stash, 17527 one more stash slot (PetStorage.slk) -> 17557 record, 17558 {pet}, 17559 {u8 slots}
17523 {u32 owner, pet} -> 17555 record; 17562 {pet} -> 17563 {u8 1}; 17571 {pet}, 17574 fusion -> 17572 {u32 player, pet}, 17573, 17575 {u32 player}, 17576 {u32 energy, u32 0}
17023 {u32 n} n x 10000 exaltation for n Exalt Shards; 20413 / 20414 {pet} lock, unlock

What the texts of the client say and this file follows: NPC dialogues 145, 520, 1455 of strings/idx00004, item texts. Own values are below."""
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import npcs, stats
from ..bags import R_COMBINE
from ..chat import command_
from ..data import DATA
from ..handlers import HANDLERS, on
from ..items import new_guid
from ..pets import (ATTRS, LEVEL_GAP, QUALITY, SLOTS, books, busy, by_name, growth, kinds, locked, make, own, random_growth, random_slots, record,
                    skill_info, skill_table, star, upgrade)
from ..pets import stats as pet_stats
from ..skills import BOOK
from ..social import text
from ..wire import Writer

LEARN, FORTIFY, REBORN, CRYSTAL, REMOVE, CARVE, STASH, OPEN_SLOT, BOOST = 18, 19, 20, 21, 38, 39, 45, 57, 58
IDENTIFY, RETRAIN, TRANSFER, EXALT, SEAL, EXCEED, FORGET, SHARDS = 91, 92, 96, 98, 99, 100, 101, 90
# who offers what, from the NPC texts (145, 520, 522, 1314, 1448, 1455) and the item texts that name an NPC
SERVICES = {1530: [LEARN, FORTIFY, REBORN, CRYSTAL, REMOVE, CARVE, OPEN_SLOT, TRANSFER], 729: [IDENTIFY, RETRAIN, EXALT, SEAL, EXCEED, FORGET],
            1532: [4, 5, 93, 94, BOOST, STASH], 1531: [LEARN, REMOVE, CARVE, OPEN_SLOT], 1159: [CRYSTAL], 695: [84, 85, 86, 103], 1544: [71]}
RANGE = 18.0
MAX_GRADE, SEAL_GRADE = 15, 10
GEMS = {0: (60013, 60030, 63358), 5: (60014, 60031, 63359), 10: (60015, 60032)}      # from grade 0, 5, 10; the first of each is bound
CHARM_NAME, MEDALLION, REMOVAL, CATALYST = 'Pet Fortify Charm', 'Sealing Medallion', (64181, 64182, 64183, 64184), (64178, 64179, 64180)
STONES, EMBLEMS, GROWTH_STONES, HOLY = (2311, 2313, 2315), (2312, 2314, 2316), (64175, 64176, 64177), (4934, 4935, 4936)
APPRAISAL, AWAKENING, SHARD, FRUIT = (4925, 4926), (59982, 59983, 59984), 4933, 'Fruit of Growth'
RETRAIN_STONE = (4927, 4928, 4929)
STONE_TIER = {60492: 0, 60500: 0, 60493: 1, 60501: 1, 60508: 1, 60494: 2, 60502: 2, 60509: 2}
FIRST_STASH, MAX_STASH = 3, 10                                    # PetStorage.slk starts with the fourth slot
# --- own values: the client does not name these numbers
GRADE_DROP, LUCK_GAIN = 2, 1                                      # without a charm; luck per attempt (see docs/systems/pets_mounts.md)
REBORN_ODDS = ((45, 30, 16, 7, 2), (0, 55, 28, 13, 4), (0, 35, 35, 21, 9))      # quality by stone; "lowest quality is Great" is the item text
CRYSTAL_GEMS = ((60030, 1), (60030, 2), (60031, 1), (60031, 2), (60032, 1))     # "a type of Pet Gem depending on the Pet's Quality"
WASH_TIMES, POTENTIAL = 1, (10, 100)
AWAKEN_GROWTH, UNLOCK_DELAY = 12, 3 * 24 * 3600                   # growth per awakening level; "Lock will remain for 3 days"
FUSION_LEVEL, FUSION_SHARE, ENERGY = 60, .10, 100                 # the client wants a "Demigod" (scenario quests)
FUSION_TIERS = {'Basic': 3, 'Intermediate': 6, 'Advanced': 10}
FUSION_SKILLS = {'Fortitude': (A.MAX_HP,), 'Raging Strike': (A.ATK_MIN, A.ATK_MAX), 'Divinity': (A.MAGIC_ATK,), 'Haste': (A.ATTACK_SPEED,), 'Inner Peace': (A.MAX_MP,),
                 'Blazing Storm': (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK), 'Intimidation': (A.DEF, A.MAGIC_DEF), 'Sucker Punch': (A.CRIT,),
                 'Fortune': (A.LUCKY_HIT,), 'Healing Force': (A.HP_REGEN,)}
POINTS = {A.CRIT, A.LUCKY_HIT}                                    # already percentages: the bonus is added


@cache
def table(name, *keys):
    """rows of a table by their first column(s)"""
    n = len(keys) or 1
    return {tuple(int(x) for x in r[:n]) if n > 1 else int(r[0]): r for r in DATA.rows(name)}


def at(world, p, *functions):
    """An NPC with one of these services beside the player."""
    ok = not p.dead and any(p.distance(n) <= RANGE and set(functions) & set(world.shops.functions(n)) for n in p.map.npcs.values())
    if not ok:
        text(p, 'You are too far away from the NPC.')
    return ok


def ready(world, p, pkt, *functions, off=0x0C):
    """The pet of a request when it may be worked on, after telling the player why not."""
    d = world.pets.find(p, pkt.get('Q', off))
    if not d or functions and not at(world, p, *functions):
        return None
    why = busy(p, d)
    if why:
        text(p, why)
    return None if why else d


def pay(world, p, coins):
    if world.events.add(p, A.COINS, -int(coins)):
        return True
    text(p, 'You do not have enough coins.')
    return False


def holding(world, p, ids):
    """The first of these items in the bags (ids in the order they are used up)."""
    return next((i for i in ids if world.bags.count(p, i)), None)


@cache
def named(name):
    return tuple(i.id for i in DATA.item_infos.values() if i.name.strip() == name)


def take_some(world, p, ids, n):
    """n pieces from several item ids that count as the same thing, all or nothing."""
    if sum(world.bags.count(p, i) for i in ids) < n:
        return False
    for i in ids:
        k = min(n, world.bags.count(p, i))
        if k:
            world.bags.take(p, i, k, R_COMBINE)
            n -= k
    return True


# ------------------------------------------------------------------ grade
@on(17511)
def fortify(world, p, pkt):
    d = ready(world, p, pkt, FORTIFY)
    charm_wanted, luck = pkt.get('BB', 0x15)
    if not d:
        return
    g, top = d['fortify'], max(d['fortify'], d.get('top', 0))
    rows = table('PetStrengthen')
    if luck:
        if top >= MAX_GRADE or d.get('luck', 0) < int(rows[top + 1][4]):
            return
        if pay(world, p, int(rows[top + 1][3])):
            d.update(fortify=top + 1, top=top + 1, luck=0)
            text(p, 'Your pet has reached grade %d.' % d['fortify'])
            world.pets.refresh(p, d)
        return
    if g >= MAX_GRADE:
        return text(p, 'Pet has reached its MAX Grade level.')
    if g >= SEAL_GRADE and not d.get('sealed'):
        return text(p, 'Continuing to fortify this Pet carries huge risks. You can seal the Pet first.')
    charm = holding(world, p, named(CHARM_NAME)) if charm_wanted or d.get('sealed') else None
    if (charm_wanted or d.get('sealed')) and not charm:
        return text(p, 'When your Pet is sealed, you need to use a Pet Fortify Charm to fortify it.' if d.get('sealed') else 'The chosen charm is missing.')
    ids = GEMS[g - g % 5]
    gem = holding(world, p, ids)
    if not gem:
        return text(p, 'You need a %s.' % DATA.item(ids[-1]).name)
    if not pay(world, p, int(rows[g + 1][3])):
        return
    world.bags.take(p, gem, 1, R_COMBINE)
    if charm:
        world.bags.take(p, charm, 1, R_COMBINE)
    if random.random() * 100 < int(rows[g + 1][2]):
        d['fortify'] = g + 1
        text(p, 'Your pet has reached grade %d.' % d['fortify'])
    else:
        drop = 0 if charm and g == 6 else 1 if charm else GRADE_DROP
        d['fortify'] = max(SEAL_GRADE if d.get('sealed') else 0, g - drop)
        text(p, 'Fortifying failed.')
    d['top'], d['luck'] = max(top, d['fortify']), d.get('luck', 0) + LUCK_GAIN
    if gem == ids[0]:
        d['lock'] = -1                                 # "If you use a bound Pet Gem, your pet will be bound"
    world.pets.refresh(p, d)


@on(17591)
def lock_grade(world, p, pkt):
    d = own(world, p, pkt)
    if d:
        d['grade_lock'] = not d.get('grade_lock')
        world.pets.refresh(p, d)


@on(17537)
def seal(world, p, pkt):
    d = ready(world, p, pkt, SEAL)
    if not d or d.get('sealed'):
        return
    if d['fortify'] < SEAL_GRADE:
        return text(p, 'Pet Grade lower than LV10 cannot be sealed.')
    if not take_some(world, p, named(MEDALLION), 1):
        return text(p, 'You need a Sealing Medallion.')
    d['sealed'] = True
    text(p, 'Your pet is sealed. Its grade can no longer fall below 10.')
    world.pets.refresh(p, d)


# ------------------------------------------------------------------ boost
@on(17530)
def boost_with_pet(world, p, pkt):
    d, food = ready(world, p, pkt, BOOST), ready(world, p, pkt, off=0x14)
    if not d or not food or food is d:
        return
    level = d.get('boost', 0)
    row = table('PetGrowthStrengthen').get(level + 1)
    if not row:
        return
    if kinds()[food['type']].carry < kinds()[d['type']].carry:
        return text(p, "Pet's Summon level is too low.")
    if food.get('essence', 0) <= level:
        return text(p, "Pet's Growth Essence is too low.")
    if pay(world, p, int(row[6])):
        world.pets.drop(p, food)
        boosted(world, p, d, int(row[2]), 1)


@on(17531)
def boost_with_stones(world, p, pkt):
    d, catalyst = ready(world, p, pkt, BOOST), pkt.get('B', 0x14)
    row = d and table('PetGrowthStrengthen').get(d.get('boost', 0) + 1)
    if not row:
        return
    charm = holding(world, p, CATALYST) if catalyst else None
    if catalyst and not charm:
        return text(p, 'You need a Catalyst of Growth.')
    if sum(world.bags.count(p, i) for i in GROWTH_STONES) < int(row[5]):
        return text(p, 'Insufficient Magic Stones of Growth.')
    if pay(world, p, int(row[6])):
        take_some(world, p, GROWTH_STONES, int(row[5]))
        if charm:
            world.bags.take(p, charm, 1, R_COMBINE)
        boosted(world, p, d, int(row[3]) + (int(row[4]) if charm else 0), 1 if charm else 2)


def boosted(world, p, d, rate, drop):
    if random.random() * 10000 < rate:
        d['boost'] = d.get('boost', 0) + 1
        text(p, 'Your pet has been boosted to level %d.' % d['boost'])
    else:
        d['boost'] = max(0, d.get('boost', 0) - drop)
        text(p, 'Boosting your pet failed.')
    world.pets.refresh(p, d)


# ------------------------------------------------------------------ reincarnating, crystallizing
@on(17521)
def reincarnate(world, p, pkt):
    d = ready(world, p, pkt, REBORN)
    if not d:
        return
    if d.get('gen', 1) > 1:
        return text(p, 'Second-generation Pet cannot rebirth.')
    kind = kinds()[d['type']]
    (key, stone), (sex_key, crystal) = world.bags.by_guid(p, pkt.get('Q', 0x14)), world.bags.by_guid(p, pkt.get('Q', 0x1C))
    if not stone or stone['id'] not in STONE_TIER:
        return text(p, 'You need a Rebirth Stone.')
    if crystal and crystal['id'] not in (60011, 60012):
        crystal = None
    if not pay(world, p, kind.carry * 400):
        return
    world.bags.take_slot(p, key, 1, R_COMBINE)
    male = kind.male
    if crystal:
        male = min(100, male + 50) if crystal['id'] == 60011 else max(0, male - 50)
        world.bags.take_slot(p, sex_key, 1, R_COMBINE)
    reborn(d, random.choices(range(5), REBORN_ODDS[STONE_TIER[stone['id']]])[0], male)
    text(p, 'Your pet has been reborn. Quality: %s, growth: %d.' % (QUALITY[d['quality']], d['growth']))
    world.pets.refresh(p, d, heal=True)


def reborn(d, quality, male):
    kind = kinds()[d['type']]
    d.update(quality=quality, growth=random_growth(kind, quality) + 100 * d.get('fruits', 0), nature=random.randint(0, 7), level=1, exp=0, points={}, free=0,
             types=random_slots(quality), fortify=0, sex=0 if random.random() * 100 < male else 1, essence=min(10, quality * 2 + random.randint(0, 2)))
    d['skills'] = [0] * len(d['types'])
    for k in ('top', 'luck', 'sealed', 'grade_lock', 'boost', 'star', 'evo', 'evo_end', 'pot', 'wash', 'exceed'):
        d.pop(k, None)


@on(17589)
def keep(world, p, pkt):
    """"Storing current Pet stats (Completion, Base Growth, Skills, etc.)"""
    d = ready(world, p, pkt, REBORN)
    if d:
        d['saved'] = {'quality': d['quality'], 'growth': d['growth'], 'types': list(d['types']), 'skills': list(d['skills'])}
        text(p, "Your pet's stats have been stored.")
        world.pets.update(p, d)


@on(17590)
def bring_back(world, p, pkt):
    d = ready(world, p, pkt, REBORN)
    if d and d.get('saved'):
        d.update({k: list(v) if isinstance(v, list) else v for k, v in d.pop('saved').items()})
        text(p, "Your pet's stats have been restored.")
        world.pets.refresh(p, d)


@on(17522)
def crystallize(world, p, pkt):
    d = ready(world, p, pkt, CRYSTAL)
    if d and world.bags.give_new(p, *CRYSTAL_GEMS[d['quality']], R_COMBINE):
        world.pets.drop(p, d)


# ------------------------------------------------------------------ skill slots
@on(17524)
def open_slot(world, p, pkt):
    """"The system starts with the first sealed slot from the left"""
    d = ready(world, p, pkt, OPEN_SLOT)
    if not d:
        return
    n = len(d['types'])
    row = next((r for r in DATA.rows('PetAddSkillHoleRate') if (int(r[0]), int(r[1])) == (n, min(20, star(d)))), None)
    if n >= SLOTS or not row or not int(row[3]):
        return text(p, 'All skill slots of this pet are open.')
    if sum(world.bags.count(p, i) for i in STONES) < int(row[2]):
        return text(p, 'You need %s Seal Removal Stones.' % row[2])
    if not pay(world, p, int(table('PetSkillHoleMoney')[n][1])):
        return
    take_some(world, p, STONES, int(row[2]))
    if random.random() * 10000 < int(row[3]):
        d['types'].append(random.randint(1, 6))
        d['skills'].append(0)
        text(p, 'A new skill slot has been unlocked.')
    else:
        text(p, 'The skill slot could not be unlocked.')
    world.pets.refresh(p, d)


@on(17525)
def change_slot(world, p, pkt):
    """The window asks at which slot type to stop, so emblems are used until it comes up."""
    d = ready(world, p, pkt, CARVE)
    slot, guid, want = pkt.get('H', 0x14), pkt.get('Q', 0x16), pkt.get('B', 0x1E)
    _, emblem = world.bags.by_guid(p, guid)
    if not d or slot >= len(d['types']) or not emblem or emblem['id'] not in EMBLEMS or not 1 <= want <= 6:
        return
    used = 0
    while d['types'][slot] != want and take_some(world, p, (emblem['id'],), 1):
        used += 1
        d['types'][slot] = random.choice([t for t in range(1, 7) if t != d['types'][slot]])
        d['skills'][slot] = 0
    if used:
        text(p, 'The skill slot was changed with %d Universe Emblems.' % used)
        world.pets.refresh(p, d)


@on(17528)
def remove_skill(world, p, pkt):
    """Pet Skill Removal Charm: "Turns a Pet skill back into a Skillbook\""""
    d = ready(world, p, pkt, REMOVE)
    key, charm = world.bags.by_guid(p, pkt.get('Q', 0x14))
    slot = pkt.get('H', 0x1C)
    if not d or not charm or charm['id'] not in REMOVAL or slot >= len(d['skills']) or not d['skills'][slot]:
        return
    book = next((i for i, s in books().items() if s == d['skills'][slot]), None)
    if book and not world.bags.give_new(p, book, 1, R_COMBINE):
        return
    world.bags.take_slot(p, key, 1, R_COMBINE)
    d['skills'][slot] = 0
    world.pets.refresh(p, d)


@on(17538)
def exceed_learn(world, p, pkt):
    d, skill = ready(world, p, pkt, EXCEED), pkt.get('I', 0x14)
    _, exceed, grade = skill_info(skill)
    if not d or not exceed:
        return
    room = max(0, max(d['fortify'], d.get('top', 0)) - 9)              # a slot opens with every grade from 10 to 15
    if len(d.get('exceed', [])) >= min(6, room):
        return text(p, 'Pet Grade level lower than LV10 cannot activate Pet Soul!' if not room else 'No exceed skill slot is open.')
    if d['fortify'] < grade:
        return text(p, 'This skill needs fortify level %d, cannot learn!' % grade)
    if skill in d.get('exceed', []):
        return
    s = BOOK.get(skill, 1)
    if pay(world, p, s.coin_cost if s else 0):
        d.setdefault('exceed', []).append(skill)
        world.pets.refresh(p, d)


@on(17539)
def exceed_forget(world, p, pkt):
    d, slot = ready(world, p, pkt, FORGET), pkt.get('B', 0x14)
    if not d or slot >= len(d.get('exceed', [])):
        return
    if not take_some(world, p, HOLY, 1):
        return text(p, 'You need Bumiya Holy Water.')
    del d['exceed'][slot]
    world.pets.refresh(p, d)


# ------------------------------------------------------------------ characteristics
@on(17532)
def appraise(world, p, pkt):
    d = ready(world, p, pkt, IDENTIFY)
    if not d:
        return
    if d.get('pot'):
        return text(p, 'Pet is identified.')
    row = table('PetIdentify').get(min(15, star(d)))
    ids = tuple(map(int, row[1].split(';')))
    if sum(world.bags.count(p, i) for i in ids) < int(row[2]):
        return text(p, 'You need a Pet Appraisal Stone.')
    if pay(world, p, int(row[3])):
        take_some(world, p, ids, int(row[2]))
        d['pot'], d['wash'] = [random.randint(*POTENTIAL) for _ in range(6)], WASH_TIMES
        text(p, "Your pet's characteristics are known now.")
        world.pets.refresh(p, d)


@on(17533)
def retrain(world, p, pkt):
    """Rules of dialogue 1455 and window 0x5AEA10: both appraised, same type, the target has as many stars as the pet that disappears."""
    d, food = ready(world, p, pkt, RETRAIN), ready(world, p, pkt, off=0x14)
    if not d or not food or food is d:
        return
    if not d.get('pot') or not food.get('pot'):
        return text(p, 'Unidentified pets cannot be Retrained.')
    if kinds()[d['type']].job != kinds()[food['type']].job:
        return text(p, 'Pets types must be the same.')
    if star(d) < star(food):
        return text(p, "Retrained Pet's level must be lower than the target Pet's level.")
    if not d.get('wash'):
        return text(p, 'Remaining Pet Retrain times is 0.')
    if pay(world, p, int(table('PetStarRelative')[min(20, star(d))][1])):
        d['pot'], d['wash'] = list(food['pot']), d['wash'] - 1
        world.pets.drop(p, food)
        text(p, 'The characteristics have been transferred.')
        world.pets.refresh(p, d)


@on(17535)
def soul_transfer(world, p, pkt):
    """Growth, quality and mood move; the source disappears. The window shows the result the same way (0x5B1D30)."""
    d, source = ready(world, p, pkt, TRANSFER), ready(world, p, pkt, off=0x14)
    if not d or not source or source is d:
        return
    if d['type'] != source['type'] or d.get('gen', 1) != source.get('gen', 1):
        return text(p, 'Pets with the same types, generations and races can proceed Soul Transfer.')
    if pay(world, p, int(table('PetStarRelative')[min(20, star(d))][2])):
        d.update(growth=source['growth'] + 100 * (d.get('fruits', 0) - source.get('fruits', 0)), quality=source['quality'], nature=source.get('nature', 0))
        world.pets.drop(p, source)
        text(p, 'The soul has been transferred.')
        world.pets.refresh(p, d)


@on(17536)
def exalt(world, p, pkt):
    d = ready(world, p, pkt, EXALT)
    if not d or d.get('field'):
        return
    if not p.field_level:
        return text(p, 'You are not Exalted yet. Cannot proceed with Pet Exaltation.')
    if d['level'] < 130:
        return text(p, 'Pet must be at least LV130 to become Exalted.')
    need = 20000 * star(d)
    if p.attrs.get(A.FIELD_EXP, 0) < need:
        return text(p, 'You need %d Exaltation.' % need)
    if pay(world, p, 150000 * star(d)):
        world.events.add(p, A.FIELD_EXP, -need)
        d['field'], d['field_exp'] = 1, 0
        world.pets.refresh(p, d)
        p.send(Writer(17582).u8(1).build())


@on(17023)
def exalt_shards(world, p, pkt):
    """Window "Exchange" (0x596D10): 10000 exaltation for one Exalt Shard."""
    n = pkt.get('I', 0x0C)
    if 0 < n <= 99 and at(world, p, SHARDS) and p.attrs.get(A.FIELD_EXP, 0) >= n * 10000 and world.bags.give_new(p, SHARD, n, R_COMBINE):
        world.events.add(p, A.FIELD_EXP, -n * 10000)


# ------------------------------------------------------------------ awakening
@on(17583)
def awaken(world, p, pkt):
    d = ready(world, p, pkt)
    if not d:
        return
    if any(x.get('evo_end') for x in p.pets):
        return text(p, 'Awakening is only for one Pet at a time.')
    row = next((r for r in DATA.rows('PetEvolution') if (int(r[0]), int(r[1])) == (star(d), d.get('evo', 0) + 1)), None)
    if not row or star(d) >= kinds()[d['type']].top_star:
        return text(p, 'This pet cannot awaken any further.')
    if d.get('field', 0) < int(row[5]) if int(row[5]) else d['level'] < int(row[4]):
        return text(p, "Pet LV doesn't meet the requirement. Cannot start Awakening.")
    if not world.events.add(p, A.COINS, -int(row[3])):
        return text(p, 'Insufficient coins! Cannot start Awakening.')
    d['evo_end'] = int(time.time()) + int(row[2])
    world.pets.update(p, d)
    p.send(Writer(17585).u8(1).build())


@on(17584)
def hurry(world, p, pkt):
    d = own(world, p, pkt)
    left = d and d.get('evo_end', 0) - time.time()
    if not d or not d.get('evo_end'):
        return
    n = min(sum(world.bags.count(p, i) for i in AWAKENING), max(1, -int(-left // 3600)))
    if not n:
        return text(p, 'You need a Pet Awakening Charm.')
    take_some(world, p, AWAKENING, n)
    d['evo_end'] = max(1, d['evo_end'] - 3600 * n)
    world.pets.update(p, d)
    p.send(Writer(17586).u8(1).build())
    awakened(world, p)


@on(17588)
def cancel_awakening(world, p, pkt):
    for d in p.pets:
        if d.pop('evo_end', 0):
            world.pets.update(p, d)


def awakened(world, p):
    """Awakening levels that are over. Ten of them make a star."""
    for d in p.pets:
        if d.get('evo_end') and d['evo_end'] <= time.time():
            d['evo_end'], d['evo'] = 0, d.get('evo', 0) + 1
            d['growth'] += AWAKEN_GROWTH
            if d['evo'] >= 10:
                d['evo'], d['star'] = 0, d.get('star', 0) + 1
            world.pets.refresh(p, d)
            p.send(Writer(17587).u64(d['guid']).build())


# ------------------------------------------------------------------ stash, names, locks
def stash(p):
    return p.vars.setdefault('pet_stash', [])


@on(17526)
def store(world, p, pkt):
    guid, source, goal = pkt.get('QBB', 0x0C)
    if (source, goal) == (0, 1):
        d = ready(world, p, pkt, STASH)
        if d and len(stash(p)) >= p.vars.get('pet_stash_size', FIRST_STASH):
            return text(p, 'Pet Stash is at maximum.')
        if d:
            world.pets.drop(p, d)
            stash(p).append(d)
            p.send(record(Writer(17557), d, p.eid).build())
    elif (source, goal) == (1, 0) and at(world, p, STASH):
        d = next((d for d in stash(p) if d['guid'] == guid), None)
        if d and not world.pets.full(p):
            stash(p).remove(d)
            p.send(Writer(17558).u64(guid).build())
            world.pets.add(p, d)


@on(17527)
def bigger_stash(world, p, pkt):
    size = p.vars.get('pet_stash_size', FIRST_STASH)
    row = table('PetStorage').get(size + 1)
    if not row or not at(world, p, STASH):
        return
    need = [tuple(map(int, x.split(','))) for x in row[3].split('|')]              # one of several items does
    item = next(((i, n) for i, n in need if world.bags.count(p, i) >= n), None)
    if not item:
        return text(p, 'You need a Pet Stash Extension.')
    if pay(world, p, int(row[2])):
        world.bags.take(p, *item, R_COMBINE)
        p.vars['pet_stash_size'] = size + 1
        p.send(Writer(17559).u8(size + 1).build())


@on(17512)
def rename(world, p, pkt):
    d, name = own(world, p, pkt), pkt.cstr(0x14, 32).strip()
    if not d or not 0 < len(name) <= 20 or re.search(r'[^\w \-\']', name):
        return text(p, 'This name cannot be used.')
    d['name'] = name
    world.pets.update(p, d)
    if p.pet and p.pet.data is d:
        p.pet.name = name
        p.map.broadcast(p.pet, Writer(17556, p.pet.eid).raw(name.encode('gbk', 'replace') + b'\0').build())


def lock_pet(world, p, pkt):
    d = own(world, p, pkt)
    if d:
        d['lock'] = -1
        world.pets.update(p, d)


def unlock_pet(world, p, pkt):
    d = own(world, p, pkt)
    if d and locked(d) == 2:
        d['lock'] = int(time.time()) + UNLOCK_DELAY
        world.pets.update(p, d)


@on(17523)
def show(world, p, pkt):
    eid, guid = pkt.get('IQ', 0x0C)
    q = world.players.get(eid)
    d = q and world.pets.find(q, guid)
    if d:
        p.send(record(Writer(17555), d, q.eid).build())


@on(17562)
def upload(world, p, pkt):
    """Upload the pet's power. The ranking list always reads the pets as they are."""
    p.send(Writer(17563).u8(1 if own(world, p, pkt) else 2).build())


# ------------------------------------------------------------------ fusion: the pet lends its power to the owner
def fused(p):
    guid = p.vars.get('fusion')
    return next((d for d in p.pets if d['guid'] == guid), None) if guid else None


def fusion_level(d):
    """1-10, what the window shows; +215 of the record holds it raised by five."""
    return min(10, 1 + d['level'] // 20)


def fusion_skills(d):
    """PetUniteSkill.slk: type of pet and growth x quality factor (0x80FD10) -> two skills"""
    factor = (1, 1.35, 2, 2.7, 3.5)[d['quality']]
    value = (d['growth'] - 100 * d.get('fruits', 0)) * factor
    rows = sorted((int(r[1]), r[2]) for r in DATA.rows('PetUniteSkill') if int(r[0]) == kinds()[d['type']].job)
    row = next((ids for most, ids in rows if value < most), None)
    return [int(i) for i in row.split(';')] if row else []


def fusion_share(d):
    """hp, mp, attack, magic, two defences, hit, dodge, crit, two resistances: a share of the pet's own numbers"""
    s, k = pet_stats(d), FUSION_SHARE * (1 + fusion_level(d) * .05)
    share = lambda a: int(s.get(a, 0) * k)
    return [share(a) for a in (A.MAX_HP, A.MAX_MP, A.ATK_MAX, A.MAGIC_ATK, A.DEF, A.MAGIC_DEF, A.HIT, A.DODGE)] + [min(10, share(A.CRIT)), min(10, d['quality'] * 2), min(10, d['quality'] * 2)]


def fusion_bonus(p):
    d = fused(p)
    if not d:
        return []
    hp, mp, atk, mat, df, mdf, hit, dodge, crit, phys, magic = fusion_share(d)
    out = [(A.MAX_HP, 0, hp), (A.MAX_MP, 0, mp), (A.ATK_MIN, 0, atk), (A.ATK_MAX, 0, atk), (A.MAGIC_ATK, 0, mat), (A.DEF, 0, df), (A.MAGIC_DEF, 0, mdf),
           (A.HIT, 0, hit), (A.DODGE, 0, dodge), (A.CRIT, 0, crit), (A.PHYS_RES, 0, phys), (A.MAGIC_RES, 0, magic)]
    for sid in fusion_skills(d):
        s = BOOK.get(sid, 1)
        tier, _, name = s.name.strip().partition(' ') if s else ('', '', '')
        n = FUSION_TIERS.get(tier, 0)
        out += [(a, 0, n) if a in POINTS else (a, n, 0) for a in FUSION_SKILLS.get(name, ())]
    return out


def energy(p):
    p.send(Writer(17576).u32(p.vars.get('fusion_energy', ENERGY)).u32(0).build())


@on(17571)
def fuse(world, p, pkt):
    d = own(world, p, pkt)
    if not d or p.dead or d['guid'] == p.vars.get('fusion'):
        return
    if p.pet and p.pet.data is d:
        return text(p, 'You cannot perform Pet Fusion while Pet is summoned.')
    if p.level < FUSION_LEVEL:
        return text(p, 'You have to become a Demigod to perform Pet Fusion.')
    if d['loyal'] < 60 or d.get('evo_end') or p.vars.get('fusion_energy', ENERGY) <= 0:
        return text(p, 'Your pet cannot do that now.')
    part(world, p)
    p.vars['fusion'], d['fusion'] = d['guid'], fusion_level(d) + 5
    tell_fusion(world, p)


def tell_fusion(world, p):
    d = fused(p)
    if not d:
        return
    world.pets.update(p, d)
    v = fusion_share(d)
    p.map.broadcast(p, Writer(17572).u32(p.eid).u64(d['guid']).build())
    p.send(Writer(17573).put('6I3H2I', *v).build())
    energy(p)
    world.combat.changed(p)


def part(world, p, *_):
    if p.vars.pop('fusion', None):
        p.map.broadcast(p, Writer(17575).u32(p.eid).build())
        world.combat.changed(p)


@on(17574)
def end_fusion(world, p, pkt):
    part(world, p)


# ------------------------------------------------------------------ items used on the pet that is out
def pet_items(world, p, it, info, target):
    d = p.pet and p.pet.data
    name = info.name.strip()
    kind = 'fruit' if name == FRUIT else 'sex' if name in ('Male Gaia Potion', 'Female Gaia Potion') else 'wash' if info.id in RETRAIN_STONE else None
    if not kind:
        return False
    if not d:
        text(p, 'Please select a Pet first.')
        return False
    if kind == 'fruit' and d.get('fruits', 0) >= 3:
        text(p, 'Each Pet can eat three Fruits of Growth.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    if kind == 'fruit':
        d['fruits'], d['growth'] = d.get('fruits', 0) + 1, d['growth'] + 100
    elif kind == 'sex':
        d['sex'] = 0 if name.startswith('Male') else 1
    else:
        d['wash'] = min(255, d.get('wash', 0) + 1)
    world.pets.refresh(p, d)
    return True


# ------------------------------------------------------------------ time
class Clock:
    minute = 0.0


def tick(world, now):
    if now < Clock.minute:
        return
    first, Clock.minute = not Clock.minute, now + 5
    for p in list(world.players.values()):
        awakened(world, p)
        left = p.vars.get('fusion_energy', ENERGY)
        if p.vars.get('fusion'):                       # "1 energy is consumed for every min. this is active"
            p.fusion_time = getattr(p, 'fusion_time', 0) + 5
            if p.fusion_time >= 60:
                p.fusion_time, p.vars['fusion_energy'] = 0, max(0, left - 1)
                energy(p)
                if left <= 1:
                    part(world, p)
        elif left < ENERGY:                            # own: comes back at the same pace
            p.fusion_time = getattr(p, 'fusion_time', 0) + 5
            if p.fusion_time >= 60:
                p.fusion_time, p.vars['fusion_energy'] = 0, left + 1
                energy(p)


def greet(world, p):
    p.send(Writer(17559).u8(p.vars.get('pet_stash_size', FIRST_STASH)).build())
    energy(p)
    tell_fusion(world, p)


def setup(world):
    from ..bags import USES
    if pet_items not in USES:
        USES.append(pet_items)
    if fusion_bonus not in stats.SOURCES:
        stats.SOURCES.append(fusion_bonus)
    if services not in npcs.EXTRA_FUNCTIONS:
        npcs.EXTRA_FUNCTIONS.append(services)
    for op, fn in ((20413, lock_pet), (20414, unlock_pet)):              # the safety system may bring its own
        HANDLERS.setdefault(op, fn)
    world.spawn_extras.append(lambda e: Writer(17572).u32(e.eid).u64(e.vars['fusion']).build() if getattr(e, 'vars', {}).get('fusion') else None)
    world.listen('login', lambda p: greet(world, p))
    world.listen('tick', lambda now: tick(world, now))
    world.listen('death', lambda p, k: part(world, p))


def services(npc):
    return SERVICES.get(npc.npc_id, [])


# ------------------------------------------------------------------ GM commands
@command_('pet', 'pet NAME [LEVEL] [QUALITY 0-4]')
def _pet(world, p, args, say):
    nums = [int(a) for a in args if a.isdigit()]
    kind = by_name().get(' '.join(a for a in args if not a.isdigit()).lower())
    if not kind:
        return say('No such pet.')
    world.pets.add(p, make(kind, max(1, min(195, nums[0])) if nums else 1, max(0, min(4, nums[1])) if len(nums) > 1 else None))


@command_('petset', 'petset FIELD VALUE   (first pet: level, fortify, growth, quality, star, evo, luck, field, fruits, sex ...)')
def _petset(world, p, args, say):
    d = p.pet.data if p.pet else p.pets[0]
    d[args[0]] = int(args[1])
    world.pets.refresh(p, d, heal=True)
