"""Derived character attributes.

The client never computes these: it shows whatever attributes the server sends. The original formulas are
not in the client, so everything in this file is our own balance, tuned against monster.slk (level 1 monsters:
74 HP, 2 attack; level 80: 9816 HP, 324 attack) and the MP costs of the class skills."""
from functools import cache

from . import attrs as A
from . import gear
from .data import DATA
from .skills import BOOK

MAX_LEVEL = 200
FREE_POINTS_PER_LEVEL = 5
#             HP/lvl MP/lvl atk  matk  def  mdef hit dodge crit
GROWTH = {1: (62, 18, 4.2, 0.0, 13, 9, 3.4, 2.4, 3),
          2: (74, 20, 3.4, 0.0, 17, 12, 3.2, 2.2, 2),
          3: (54, 18, 3.9, 0.0, 11, 9, 3.8, 3.4, 5),
          4: (42, 34, 1.6, 4.4, 8, 13, 3.4, 2.2, 3),
          5: (48, 32, 1.6, 3.9, 9, 14, 3.3, 2.3, 2),
          6: (52, 28, 2.4, 3.6, 10, 12, 3.4, 2.4, 3)}
PER_POINT = {A.STR: {A.ATK_MIN: .6, A.ATK_MAX: .8, A.DEF: .5}, A.INT: {A.MAGIC_ATK: .8, A.MAX_MP: 3}, A.VIT: {A.MAX_HP: 12, A.DEF: 1},
             A.DEX: {A.HIT: .8, A.DODGE: .6}, A.SPI: {A.MAGIC_DEF: 1.2, A.MAX_MP: 6}}
ZEROS = (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB, A.PHYS_SUB, A.MAGIC_SUB, A.CRIT_ODDS_SUB, A.CRIT_HURT_ADD, A.CRIT_HURT_SUB,
         A.HEAL_ADD, A.BE_HEALED_ADD)
OWN_RULES = set()      # skills whose effect a system adds through SOURCES
SOURCES = []            # fn(player) -> [(attribute, percent, flat)] of other systems
BASE_SPEED = 4.6       # world units per second, the constructor default of the client's player object


def mob_exp(level):
    """Fit of monster.slk exp for normal monsters (18 at 3, 26 at 5, 34 at 7, 42 at 9, 50 at 11)."""
    return 4 * level + 6


def exp_to_next(level):
    """PetExp.slk. The client has no such table for characters, but the scenario quests hand out just what this one
    asks for (levels 1-4: 25, 100, 210, 356 against 25, 100, 200, 350)."""
    return _exp_table().get(level + 1) or max(_exp_table().values())


@cache
def _exp_table():
    return {int(r[0]): int(r[1]) & 0xFFFFFFFF for r in DATA.rows('PetExp')}


def usual_hp(level):
    """Life of an average character of a level in average gear, a yardstick for monsters' blows."""
    return 180 + 60 * level * (1 + min(level, 100) / 50)


def fresh_attrs(profession):
    a = {A.LEVEL: 1, A.EXP: 0, A.FREE_POINTS: 0, A.COINS: 1000, A.SP: 0, A.ENERGY: 6000}
    for s in (A.STR, A.INT, A.VIT, A.DEX, A.SPI):
        a[s] = 10
    return a


def known_skills(profession, level=1):
    """Class skills are learned by themselves at their level (hint in the skill window); trainers raise them.
    The "Exalted" ones come from skill books."""
    return [i for i in BOOK.by_profession.get(profession, ()) if (s := BOOK.get(i, 1)) and s.need_level <= level and 'Exalted' not in s.name]


def recompute(p):
    """Rebuild every derived attribute of a player. Returns the attributes whose value changed."""
    old, a, lvl = dict(p.attrs), p.attrs, p.level
    hp, mp, atk, matk, df, mdf, hit, dodge, crit = GROWTH.get(p.profession, GROWTH[1])
    v = {A.MAX_HP: 180 + hp * lvl, A.MAX_MP: 260 + mp * lvl, A.MAX_SP: 1000, A.ATK_MIN: 8 + atk * lvl, A.ATK_MAX: 12 + atk * 1.25 * lvl,
         A.MAGIC_ATK: 6 + matk * lvl if matk else 0, A.DEF: 40 + df * lvl, A.MAGIC_DEF: 30 + mdf * lvl, A.HIT: 20 + hit * lvl,
         A.DODGE: 6 + dodge * lvl, A.CRIT: crit, A.HP_REGEN: 4 + lvl * .8, A.MP_REGEN: 6 + lvl * .7, A.HOLY_HIT: 0, A.LUCKY_HIT: 0,
         A.FIRE_ATK: 0, A.ICE_ATK: 0, A.LIGHT_ATK: 0, A.DARK_ATK: 0, A.FIRE_DEF: 0, A.ICE_DEF: 0, A.LIGHT_DEF: 0, A.DARK_DEF: 0, A.HOLY_DEF: 0,
         A.PHYS_RES: 0, A.MAGIC_RES: 0, A.STUN_RES: 0, A.SLEEP_RES: 0, A.SILENCE_RES: 0, A.FREEZE_RES: 0, A.LUCKY_RES: 0,
         **dict.fromkeys(ZEROS, 0),
         A.SPEED: BASE_SPEED * 100, A.ATTACK_SPEED: 100}
    base = {s: 10 + 2 * (lvl - 1) + p.points.get(s, 0) for s in PER_POINT}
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
    for s, gains in PER_POINT.items():
        for k, n in gains.items():
            if k != A.MAGIC_ATK or matk:
                v[k] += (base[s] - 10) * n * .5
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
