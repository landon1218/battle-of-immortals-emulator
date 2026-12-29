"""Derived character attributes.

The client never computes these: it shows whatever attributes the server sends. Levels, conversion factors and experience are those of
the original server; where its tables are absent (boi/real.py), the same curves run through a few of their points."""
from functools import cache

from . import attrs as A
from . import gear
from .data import DATA
from .real import REAL
from .skills import BOOK

MAX_LEVEL = 200
PRIMARY = (A.STR, A.VIT, A.DEX, A.INT, A.SPI)
CURVE_LEVELS = (1, 10, 30, 50, 100, 150)
# strength, constitution, agility, intelligence, energy, life, mana at those levels. The Summoner is younger than the server's tables
# and grows like the Heretic
CURVES = {1: ((7, 5, 4, 2, 2, 612, 153), (25, 16, 13, 4, 7, 753, 188), (54, 37, 28, 8, 17, 1239, 309), (74, 53, 38, 12, 27, 1965, 491),
              (124, 93, 63, 22, 52, 4830, 1207), (174, 133, 88, 32, 77, 9195, 2298)),
          2: ((4, 8, 3, 2, 3, 735, 275), (15, 30, 7, 4, 8, 903, 338), (36, 64, 15, 8, 20, 1486, 557), (52, 84, 23, 12, 32, 2358, 884),
              (92, 134, 43, 22, 62, 5796, 2173), (132, 184, 63, 32, 92, 11034, 4137)),
          3: ((4, 2, 10, 2, 2, 520, 214), (20, 7, 28, 4, 6, 640, 263), (46, 19, 57, 8, 14, 1053, 433), (62, 31, 77, 12, 22, 1670, 687),
              (102, 61, 127, 22, 42, 4105, 1690), (142, 91, 177, 32, 62, 7815, 3218)),
          4: ((2, 2, 2, 9, 5, 367, 612), (4, 7, 6, 31, 17, 451, 753), (8, 17, 14, 66, 40, 743, 1239), (12, 27, 22, 86, 58, 1179, 1965),
              (22, 52, 42, 136, 103, 2898, 4830), (32, 77, 62, 186, 148, 5517, 9195)),
          5: ((1, 4, 1, 5, 9, 428, 735), (4, 14, 4, 16, 27, 527, 903), (8, 33, 10, 37, 56, 867, 1486), (12, 47, 16, 53, 76, 1375, 2358),
              (22, 82, 31, 93, 126, 3381, 5796), (32, 117, 46, 133, 176, 6436, 11034))}
CURVES[6] = CURVES[5]
PLAIN = (2, 7, 23, 47, 143, 288)       # attack, defence and dodge without anything else at the same levels; accuracy is 10 higher
#             life per point of constitution, mana per energy, attack and accuracy per strength, dodge per agility, level constant of crits
CONVERT = {1: (20, 15, 1, 1, .1, 200), 2: (25, 20, 1, .5, .1, 200), 3: (18, 18, 1, 0, 1, 100), 4: (15, 22, .5, 2, .1, 200), 5: (16, 25, .5, 2, .1, 150),
           6: (16, 25, .5, 2, .1, 150)}
BASE_CRIT = {3: 3}
FREE_FROM, FREE_POINTS_PER_LEVEL = 20, 2         # points to give out begin with this level
ZEROS = (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB, A.PHYS_SUB, A.MAGIC_SUB, A.CRIT_ODDS_SUB, A.CRIT_HURT_ADD, A.CRIT_HURT_SUB,
         A.HEAL_ADD, A.BE_HEALED_ADD)
OWN_RULES = set()      # skills whose effect a system adds through SOURCES
SOURCES = []            # fn(player) -> [(attribute, percent, flat)] of other systems
BASE_SPEED = 4.6       # world units per second, the constructor default of the client's player object


def mob_exp(level):
    """Fit of monster.slk exp for normal monsters (18 at 3, 26 at 5, 34 at 7, 42 at 9, 50 at 11)."""
    return 4 * level + 6


def free_points(level):
    """Points to give out that come with this level."""
    return FREE_POINTS_PER_LEVEL if level >= FREE_FROM else 0


def exp_to_next(level):
    """CostExp of the original class tables, PetExp.slk without them. The client has no such table for
    characters, but the scenario quests hand out just what is asked for (levels 1-4: 25, 100, 210, 356 against 25, 100, 200, 350)."""
    return _exp_table().get(level + 1) or max(_exp_table().values())


@cache
def _exp_table():
    rows = REAL.classes.get('1')
    return {int(r[0]) + 1: int(r[1]['CostExp']) for r in rows} if rows else {int(r[0]): int(r[1]) & 0xFFFFFFFF for r in DATA.rows('PetExp')}


@cache
def growth(profession, level):
    """-> [strength, constitution, agility, intelligence, energy, life, mana, plain attack] of a naked character."""
    rows = {int(r[0]): r[1] for r in REAL.classes.get(str(5 if profession == 6 else profession), ())}
    top = CURVE_LEVELS[-1]                             # the table's last levels hold leftovers
    if rows and level <= top:
        r = rows[level]
        return [r.get(k, 0) for k in ('Strength', 'Constitution', 'Agility', 'Intelligence', 'Energy', 'HPMax', 'MPMax', 'PhysicsAttackMax')]
    k = next((k for k in range(1, len(CURVE_LEVELS)) if level <= CURVE_LEVELS[k]), len(CURVE_LEVELS) - 1)
    lo, hi = CURVE_LEVELS[k - 1:k + 1]
    curve = CURVES.get(profession, CURVES[1])
    return [a + (b - a) * (level - lo) / (hi - lo) for a, b in zip((*curve[k - 1], PLAIN[k - 1]), (*curve[k], PLAIN[k]))]


def usual_hp(level):
    """Life of an average character of a level in average gear, a yardstick for monsters' blows."""
    g = growth(1, max(1, level))
    return (g[5] + g[1] * 20) * 1.4


def fresh_attrs(profession):
    return {A.LEVEL: 1, A.EXP: 0, A.FREE_POINTS: 0, A.COINS: 1000, A.SP: 0, A.ENERGY: 6000,
            **{s: int(n) for s, n in zip(PRIMARY, growth(profession, 1))}}


def known_skills(profession, level=1):
    """Class skills are learned by themselves at their level (hint in the skill window); trainers raise them.
    The "Exalted" ones come from skill books."""
    return [i for i in BOOK.by_profession.get(profession, ()) if (s := BOOK.get(i, 1)) and s.need_level <= level and 'Exalted' not in s.name]


def recompute(p):
    """Rebuild every derived attribute of a player. Returns the attributes whose value changed."""
    old, a, lvl = dict(p.attrs), p.attrs, p.level
    *base, hp, mp, plain = growth(p.profession, lvl)
    base = {s: n + p.points.get(s, 0) for s, n in zip(PRIMARY, base)}
    per_vit, per_spi, strong, aim, swift, crit_level = CONVERT.get(p.profession, CONVERT[1])
    v = {A.MAX_HP: hp, A.MAX_MP: mp, A.MAX_SP: 1000, A.ATK_MIN: plain, A.ATK_MAX: plain, A.MAGIC_ATK: plain, A.DEF: plain, A.MAGIC_DEF: plain,
         A.HIT: plain + 10, A.DODGE: plain, A.CRIT: BASE_CRIT.get(p.profession, 1), A.HP_REGEN: 4 + lvl * .8, A.MP_REGEN: 6 + lvl * .7,
         A.HOLY_HIT: 0, A.LUCKY_HIT: 0,
         A.FIRE_ATK: 0, A.ICE_ATK: 0, A.LIGHT_ATK: 0, A.DARK_ATK: 0, A.FIRE_DEF: 0, A.ICE_DEF: 0, A.LIGHT_DEF: 0, A.DARK_DEF: 0, A.HOLY_DEF: 0,
         A.PHYS_RES: 0, A.MAGIC_RES: 0, A.STUN_RES: 0, A.SLEEP_RES: 0, A.SILENCE_RES: 0, A.FREEZE_RES: 0, A.LUCKY_RES: 0,
         **dict.fromkeys(ZEROS, 0),
         A.SPEED: BASE_SPEED * 100, A.ATTACK_SPEED: 100}
    mods = []                                          # (attribute, percent, flat)
    for it in p.equipment.values():
        info = DATA.item(it['id'])
        if info:
            mods += gear.mods(it, info)
    for sid, sl in p.skills.items():
        s = BOOK.get(sid, sl)
        if s and s.passive and sid not in OWN_RULES:
            mods += [(k, pct, flat) for k, (pct, flat) in s.mods.items()]
    for b in p.buffs.values():
        mods += [(k, pct, flat) for k, (pct, flat) in b.mods.items()]
    mods.append((A.SPEED, p.ride_speed + (gear.mount_speed(p) if p.riding else 0), 0))
    for source in SOURCES:
        mods += source(p)
    for k, _, flat in mods:
        if k in base:
            base[k] += flat
        elif k in v:
            v[k] += flat
    for k, pct, _ in mods:
        if k in base:
            base[k] *= 1 + pct / 100
    for k, n in ((A.MAX_HP, base[A.VIT] * per_vit), (A.MAX_MP, base[A.SPI] * per_spi), (A.ATK_MIN, base[A.STR] * strong), (A.ATK_MAX, base[A.STR] * strong),
                 (A.MAGIC_ATK, base[A.INT]), (A.HIT, base[A.STR] * aim + base[A.DEX]), (A.DODGE, base[A.DEX] * swift),
                 (A.CRIT, 5 * base[A.DEX] / (base[A.DEX] + crit_level))):
        v[k] += n
    for k, pct, _ in mods:
        if k in v:
            v[k] *= max(0, 1 + pct / 100)
    a.update({k: int(x) for k, x in base.items()})
    a.update({k: int(x) for k, x in v.items()})
    a[A.NEXT_EXP] = exp_to_next(lvl)
    a[A.HP], a[A.MP] = min(a.get(A.HP, a[A.MAX_HP]), a[A.MAX_HP]), min(a.get(A.MP, a[A.MAX_MP]), a[A.MAX_MP])
    p.speed = a[A.SPEED] / 100
    p.attack_speed = max(20, a[A.ATTACK_SPEED]) / 100
    return {k: n for k, n in a.items() if old.get(k) != n and k < 1000}
