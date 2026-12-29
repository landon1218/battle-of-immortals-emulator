"""Pets: catching, hatching eggs, summoning, fighting beside the owner, growth.  Mounts are in mounts.py.

The record (CPetData 0x54D5B0) and all messages are the client's. Which numbers a pet has at a level, the catch
chance and how often a catchable pet shows up were server data; those are our own, close to monster.slk values."""
import itertools
import math
import difflib
import random
import re
import struct
import time
from functools import cache

from . import attrs as A
from . import packets as P
from .data import DATA
from .entities import Entity
from .handlers import on
from .items import new_guid
from .skills import BOOK, plain, stat_mods
from .social import text
from .wire import Writer

VERSION = 0x73
_ids = itertools.count(0x40000000)
CATCH_CHANCE, WILD_CHANCE, WILD_LIFE = .55, .08, 60.0
POINTS_PER_LEVEL = 3
LEVEL_GAP = 12                     # from the summon tooltip
ATTRS = (A.STR, A.VIT, A.DEX, A.INT, A.SPI)
CATCH_SKILL = 9905
SLOTS = 6
QUALITY = ('Common', 'Great', 'Amazing', 'Superb', 'Perfect')
LOYAL_START, LOYAL_SUMMON, LOYAL_DEATH, LICENSE, LICENSE_GAIN = 80, 60, 5, 60017, 10      # 60 and the licence come from tooltips
QUALITY_ODDS = (40, 30, 18, 9, 3)  # Common .. Perfect
GROWTH = (900, 90, 500)            # own: lowest growth, more per star, width of the range. The pet cards name 2200-2700 as rare
POTENTIAL_STEP = 20                # own: 100 points of an appraised characteristic are 20 % more of it
EXTRA_STATS = []                   # fn(record) -> [(attribute, percent, flat)] of other systems (pet gear)
RECORD_EXTRA = []                  # fn(record) -> {field: value} for record(), see pet_gear


class Kind:
    """Row of Pet.slk (loader 0x4AE3F0, columns checked in the pet window 0x80FD10): 10 race, 11 % male, 13 level to carry it,
    14 attack skill, 16 type (0-4, for retraining and fusion skills), 17 can be melded, 18 magic pet, 19 stars, 21 exalted level, 23 most stars."""

    def __init__(self, r):
        self.id, self.name = int(r[0]), DATA.text(r[1]).strip()
        self.race, self.male, self.carry, self.attack, self.job = int(r[10]), int(r[11]), int(r[13]), int(r[14]), int(r[16])
        self.meld, self.magic = r[17] == '1', r[18] == '1'
        self.star, self.field, self.top_star = int(r[19]), int(r[21]), int(r[23])
        self.gen = 3 if self.name.endswith(' 3G') else 2 if re.search(r'\bMuta(nt|ted) ', self.name) else 1

    @property
    def growth(self):
        lo = GROWTH[0] + GROWTH[1] * self.star
        return lo, lo + GROWTH[2]


@cache
def kinds():
    return {k.id: k for k in map(Kind, DATA.rows('Pet'))}


@cache
def by_name():
    out = {}
    for k in kinds().values():
        if k.name and k.name.isascii() and not k.name.startswith('N/A'):
            out.setdefault(k.name.lower(), k)
    return out


def plain_name(name):
    """'Devourer Plant - LV5' -> 'devourer plant'; '[Common Pet Egg] Koala' -> 'koala'"""
    name = re.sub(r'\[.*?\]|\(.*?\)|\s*-?\s*LV\d+|\begg\b|\bpet\b', '', name, flags=re.I)
    return ' '.join(name.split()).lower()


@cache
def books():
    return {int(r[0]): int(r[1]) for r in DATA.rows('PetSkillBook')}


@cache
def exp_table():
    return {int(r[0]): int(r[1]) for r in DATA.rows('PetExp')}


def random_growth(kind, quality):
    """Better quality leans to the upper end of the pet's range."""
    lo, hi = kind.growth
    return int(lo + (hi - lo) * random.random() ** (1 - quality * .15))


def random_slots(quality):
    """Types of the opened skill slots, see SLOT_* in systems/pet_forge.py; the others are sealed."""
    return [random.randint(1, 6) for _ in range(1 + quality // 2)]


def make(kind, level=1, quality=None):
    q = random.choices(range(5), QUALITY_ODDS)[0] if quality is None else quality
    d = {'guid': new_guid(), 'type': kind.id, 'name': kind.name, 'level': level, 'exp': 0, 'quality': q, 'growth': random_growth(kind, q),
         'loyal': LOYAL_START, 'points': {}, 'free': POINTS_PER_LEVEL * (level - 1), 'types': random_slots(q), 'fortify': 0, 'hp': 1, 'mp': 1}
    d['skills'] = [0] * len(d['types'])
    d.update(gen=kind.gen, sex=0 if random.random() * 100 < kind.male else 1, nature=random.randint(0, 7), essence=min(10, q * 2 + random.randint(0, 2)))
    s = stats(d)
    d['hp'], d['mp'] = s[A.MAX_HP], s[A.MAX_MP]
    return d


def upgrade(d):
    """Records written by older versions of this server."""
    if 'types' not in d:
        n = min(SLOTS, max(d.pop('slots', 1), len(d['skills'])))
        d['skills'] = (d['skills'] + [0] * n)[:n]
        d['types'] = [skill_info(s)[0] or random.randint(1, 6) for s in d['skills']]
        d['growth'] = d['growth'] * 10 if d['growth'] < 400 else d['growth']
        d.setdefault('sex', d['guid'] & 1)
        d.setdefault('nature', d['guid'] % 5)
        d['loyal'] = max(d['loyal'], LOYAL_START)
        fill = stats(d)
        d['hp'], d['mp'] = fill[A.MAX_HP], fill[A.MAX_MP]
    return d


@cache
def skill_table():
    """skill -> (slot type 1-6 or 0, exceed skill, grade needed) from PetSkill.slk"""
    return {int(r[0]): (int(r[3]), r[6] == '1', int(r[7])) for r in DATA.rows('PetSkill')}


def skill_info(skill):
    return skill_table().get(skill, (0, False, 0))


@cache
def grade_bonus():
    f = lambda v: struct.unpack('<f', struct.pack('<I', int(v)))[0]
    return {t: {int(r[0]): f(r[1]) for r in DATA.rows(t)} for t in ('PetStrengthen', 'PetGrowthStrengthen')}


def grade_of(d):
    """The grade that counts: a locked one is the highest ever reached."""
    return max(d['fortify'], d.get('top', 0)) if d.get('grade_lock') else d['fortify']


def star(d):
    return kinds()[d['type']].star + d.get('star', 0)


def growth(d):
    """What the pet window shows: growth raised by the boost level."""
    return d['growth'] * (1 + grade_bonus()['PetGrowthStrengthen'].get(d.get('boost', 0), 0))


# Fortify elemental shields & Pet Gear +10 passives whose descriptions omit numbers
PET_SHIELD_PASSIVES = {
    199: {A.MAX_HP: (0.0, 5000.0)},
    200: {A.ATK_MIN: (0.0, 150.0), A.ATK_MAX: (0.0, 150.0), A.MAGIC_ATK: (0.0, 150.0)},
    9036: {A.FIRE_DEF: (0.0, 500.0)}, 9037: {A.ICE_DEF: (0.0, 500.0)}, 9038: {A.LIGHT_DEF: (0.0, 500.0)}, 9039: {A.DARK_DEF: (0.0, 500.0)},
    9136: {A.FIRE_DEF: (0.0, 1000.0)}, 9137: {A.ICE_DEF: (0.0, 1000.0)}, 9138: {A.LIGHT_DEF: (0.0, 1000.0)}, 9139: {A.DARK_DEF: (0.0, 1000.0)},
}
# Pet Gear +10 active buff/debuff default mods where tooltips omit explicit numbers
PET_GEAR_MODS = {
    135: {A.FIRE_DEF: (0.0, -600.0), A.ICE_DEF: (0.0, -600.0), A.LIGHT_DEF: (0.0, -600.0), A.DARK_DEF: (0.0, -600.0)},
    136: {A.MAGIC_DEF: (-15.0, 0.0)}, 147: {A.MAGIC_DEF: (-15.0, 0.0)},
    137: {A.DEF: (-15.0, 0.0)}, 148: {A.DEF: (-15.0, 0.0)},
    138: {A.PHYS_RES: (0.0, 10.0), A.MAGIC_RES: (0.0, 10.0)},
    139: {A.DEF: (0.0, 350.0), A.MAGIC_DEF: (0.0, 350.0)},
    140: {A.FIRE_DEF: (0.0, 800.0), A.ICE_DEF: (0.0, 800.0), A.LIGHT_DEF: (0.0, 800.0), A.DARK_DEF: (0.0, 800.0)},
    149: {A.FIRE_DEF: (0.0, 400.0), A.ICE_DEF: (0.0, 400.0), A.LIGHT_DEF: (0.0, 400.0), A.DARK_DEF: (0.0, 400.0)},
    150: {A.DEF: (0.0, 250.0), A.MAGIC_DEF: (0.0, 250.0)},
}
PET_GEAR_ATTACKS = {190: (180.0, 0.0, 1, 0.0), 191: (0.0, 180.0, 1, 0.0), 192: (180.0, 0.0, 1, 0.0), 193: (150.0, 0.0, 4, 6.0)}
# Real pet eggs whose item.dat name differs from Pet.slk name
EGG_ALIASES = {
    62503: 1240, 62512: 2770, 62514: 2750, 62536: 1163, 62537: 3002, 62539: 2002,
    62540: 2893, 62541: 2894, 62542: 2895, 62544: 2896, 62545: 2901, 62554: 3033,
    62556: 4252, 62562: 2750, 62567: 3093, 62569: 15155, 62586: 15122, 62587: 15123,
    62594: 15143, 62595: 15144, 62597: 15154, 62598: 15155, 62599: 15155,
}
PET_STAT_MAP = {'strength': A.STR, 'vitality': A.VIT, 'dexterity': A.DEX, 'intellect': A.INT, 'spirit': A.SPI}
PET_PROC_ATTACK = {34: (20, 0, 120, 9), 63: (20, 120, 0, 3), 94: (20, 200, 200, 5)}       # sid -> (chance %, phys %, magic %, max_targets)
PET_COUNTER_AOE = {77: (20, 150, 5), 71: (20, 120, 3)}                                    # sid -> (chance %, phys %, max_targets)
PET_RETALIATE = {9060: 15, 9160: 30}                                                       # sid -> chance %
PET_LIFESTEAL = {9083: 10, 9183: 20}                                                       # sid -> heal % of damage dealt
PET_FUN_SKILLS = {1, 2, 7, 8, 9}                                                           # visual emote skills (zippo, rock/paper/scissors)


@cache
def skill_mods(skill):
    """A passive/fortify pet skill as {attribute: (percent, flat)}; checks skillbook, pet status (+4000/+2000), and skill.slk."""
    if skill in PET_SHIELD_PASSIVES:
        return dict(PET_SHIELD_PASSIVES[skill])
    slot_type, _, _ = skill_info(skill)
    book = next((i for i, s in books().items() if s == skill), None)
    info, s, st = DATA.item(book) if book else None, BOOK.get(skill, 1), BOOK.pet_status(skill, 1)
    is_passive = slot_type in (4, 5) or (info and re.search(r'Passive Skill|Fortify Skill', info.desc)) or (s and s.passive)
    if not is_passive:
        return {}
    out = {}
    for txt in (plain(info.desc) if info else '', st.text if st else '', s.text if s else ''):
        if txt:
            for a, val in stat_mods(txt).items():
                out.setdefault(a, val)
    # "Increases HP by 100 and Crit Block by 200": flat >= 50 on crit block is Crit Damage Reduction
    if A.CRIT_ODDS_SUB in out and out[A.CRIT_ODDS_SUB][1] >= 50:
        out[A.CRIT_HURT_SUB] = out.pop(A.CRIT_ODDS_SUB)
    return out


class PetSkillSpec:
    """Parsed active pet skill behavior from PetSkill.slk, PetSkillBook.slk, status.slk, and skill.slk."""
    __slots__ = ('id', 'slot_type', 'manual', 'kind', 'phys', 'magic', 'element', 'stat_mult', 'sum_mult', 'mp_ratio',
                 'hp_cost_pct', 'ignore_def', 'max_targets', 'area', 'drain_mp', 'drain_sp', 'status', 'duration_ms',
                 'heal_hp', 'heal_mp', 'heal_spi_pct', 'heal_flat', 'hot_hp', 'hot_mp', 'mods', 'boss_immune', 'cooldown', 'mp', 'range')

    def __init__(self, sid):
        self.id = sid
        self.slot_type, _, _ = skill_info(sid)
        book = next((i for i, s in books().items() if s == sid), None)
        info, sk, st = DATA.item(book) if book else None, BOOK.get(sid, 1), BOOK.pet_status(sid, 1)
        desc = plain(info.desc) if info else (sk.text if sk else '')
        st_text = st.text if st else ''
        low = (desc + ' ' + st_text).lower()
        self.manual = self.slot_type == 6 or 'manual cast' in low
        self.cooldown = max(1500, sk.cooldown if sk else 10000)
        m = re.search(r'cooldown:\s*(\d+)\s*sec', low)
        if m:
            self.cooldown = max(self.cooldown, int(m[1]) * 1000)
        self.mp = sk.mp if sk else 0
        self.range = max(5.0, sk.range if sk else 5.0)
        self.status = st
        self.duration_ms = st.duration if st and st.duration else 15000
        m = re.search(r'(?:for|lasts(?: for)?)\s+(\d+)\s*(sec|min)', low)
        if m:
            self.duration_ms = int(m[1]) * (60000 if m[2] == 'min' else 1000)
        self.mods = dict(st.mods) if st and st.mods else stat_mods(desc)
        self.boss_immune = 'cannot be used on bosses' in low
        self.phys = self.magic = self.sum_mult = self.mp_ratio = self.hp_cost_pct = 0.0
        self.stat_mult = None
        self.element = ''
        self.ignore_def = 'ignor' in low and 'defense' in low
        self.drain_mp = 'decreases mp' in low
        self.drain_sp = 'decreases xp' in low
        self.heal_hp = self.heal_mp = self.heal_spi_pct = self.heal_flat = self.hot_hp = self.hot_mp = 0.0
        m = re.search(r'(?:up to |to |for |protect |enchant |trap |buffs |increases )(\d+)\s+(?:nearby\s+)?(?:targets|enemies|foes|allies|friendly|monsters)', low)
        self.max_targets = int(m[1]) if m else (6 if any(w in low for w in ('nearby', 'multi-target', 'in an area')) else 1)
        self.area = max(6.0, self.range) if self.max_targets > 1 else 0.0

        # Categorize: fun, pet-gear overrides, self_vitalize, self_energize, support (friendly heal/buff), debuff, attack
        if 190 <= sid <= 198:
            self.cooldown = 15000 if sid <= 195 else 20000
        if sid in PET_GEAR_MODS and not self.mods:
            self.mods = dict(PET_GEAR_MODS[sid])
        if sid in PET_FUN_SKILLS:
            self.kind = 'fun'
            return
        if sid in PET_GEAR_ATTACKS:
            self.kind = 'attack'
            self.phys, self.magic, self.max_targets, self.area = PET_GEAR_ATTACKS[sid]
            return
        if sid == 197:
            self.kind = 'support'
            return
        if sid == 198:
            self.kind, self.hot_hp, self.hot_mp = 'support', 2000.0, 100.0
            return
        if sid in (9042, 9142):
            self.kind, self.heal_spi_pct, self.heal_flat = 'self_hp', (50.0 if sid == 9042 else 100.0), (50.0 if sid == 9042 else 150.0)
            return
        if sid in (9043, 9143):
            self.kind, self.heal_spi_pct, self.heal_flat = 'self_mp', (50.0 if sid == 9043 else 200.0), (50.0 if sid == 9043 else 150.0)
            return
        if sid in (9044, 9144):
            self.kind, self.hot_hp, self.max_targets, self.area = 'support', (120.0 if sid == 9044 else 240.0), (1 if sid == 9044 else 12), (0.0 if sid == 9044 else 12.0)
            return
        if sid in (9045, 9145):
            self.kind, self.hot_mp, self.max_targets, self.area = 'support', (60.0 if sid == 9045 else 120.0), (1 if sid == 9045 else 12), (0.0 if sid == 9045 else 12.0)
            return
        friendly_words = ('friendly', 'allies', 'owner', 'master', 'protect', 'self-heal', 'assisting skill', 'increases physical and magic resistance',
                          'increases physical and magic defense', 'increases 4 elemental', 'increases elemental resistance', 'advanced defense', 'for one attack', 'for one strike')
        if self.slot_type == 3 or (self.slot_type in (1, 2, 6) and any(w in low for w in friendly_words) and not re.search(r'deals?\s+\d|causes?\s+damage|attacking \d|spray poison', low)):
            self.kind = 'support'
            m = re.search(r'instantly recovers (\d+) mp', low)
            if m:
                self.heal_mp = float(m[1])
            m = re.search(r'recover (\d+) mp per sec', low)
            if m:
                self.hot_mp = float(m[1])
            m = re.search(r'recover (\d+) mp and hp every', low)
            if m:
                self.hot_hp = self.hot_mp = float(m[1])
            return
        if self.slot_type == 2 or (self.slot_type in (1, 6) and not re.search(r'deal|damage|attack|double damage|ignores|cost of its own hp|decreases (?:mp|xp)|spray poison|whirling|pierces', low)):
            self.kind = 'debuff'
            return
        # Active attack skill
        self.kind = 'attack'
        m = re.search(r'(\d+)%\s+(?:of\s+)?(?:your\s+)?physical\s+damage', low)
        if m:
            self.phys = float(m[1])
        m = re.search(r'(\d+)%\s+(?:of\s+)?(?:your\s+)?magic(?:al)?\s+damage', low)
        if m:
            self.magic = float(m[1])
        m = re.search(r'(\d+)%\s+attack\s+damage', low)
        if m:
            self.phys = self.magic = float(m[1])
        if 'double damage' in low:
            self.phys = self.magic = 200.0
        m = re.search(r'(\d+)\s+times\s+(?:the\s+)?(?:sum\s+of\s+)?(?:the\s+)?pet\'?s\s+(strength|vitality|dexterity|intellect|spirit)(?:\s+and\s+(strength|vitality|dexterity|intellect|spirit))?', low)
        if m:
            attrs = [PET_STAT_MAP[m[2]]] + ([PET_STAT_MAP[m[3]]] if m[3] else [])
            self.stat_mult = (float(m[1]), tuple(attrs))
        elif re.search(r'(\d+)%\s+of\s+the\s+pet\'?s\s+(strength|vitality|dexterity|intellect|spirit)(?:\s+and\s+(strength|vitality|dexterity|intellect|spirit))?', low):
            m = re.search(r'(\d+)%\s+of\s+the\s+pet\'?s\s+(strength|vitality|dexterity|intellect|spirit)(?:\s+and\s+(strength|vitality|dexterity|intellect|spirit))?', low)
            attrs = [PET_STAT_MAP[m[2]]] + ([PET_STAT_MAP[m[3]]] if m[3] else [])
            self.stat_mult = (float(m[1]) / 100.0, tuple(attrs))
        elif 'sum of' in low and 'attribute' in low or 'total number of atrribute' in low or 'lv1 attributes' in low:
            m = re.search(r'(\d+)\s+times', low)
            self.sum_mult = float(m[1]) if m else 4.0
        elif 'proportional to the pet\'s mp' in low:
            self.mp_ratio = 0.6 if sid >= 9100 else 0.35
        elif 'cost of its own hp' in low:
            self.hp_cost_pct = 20.0 if sid >= 9100 else 12.0
        for el in ('fire', 'ice', 'light', 'dark'):
            if re.search(r'\b' + el + r'\b', low):
                self.element = el
                break
        if not (self.phys or self.magic or self.stat_mult or self.sum_mult or self.mp_ratio or self.hp_cost_pct or self.drain_mp or self.drain_sp):
            if 'magic' in low:
                self.magic = 160.0
            elif 'physical' in low:
                self.phys = 160.0
            else:
                self.phys = self.magic = 150.0


@cache
def pet_skill_spec(sid):
    return PetSkillSpec(sid)


def all_skills(d):
    """Regular slots, exceed skills, and Pet Gear +10 unlocked skills."""
    from .systems import pet_gear
    return [s for s in (*d['skills'], *d.get('exceed', ()), *pet_gear.pet_skills(d)) if s]


def active_skills(d):
    """Non-passive learned skills (regular + exceed + pet gear +10) of a pet record."""
    out = []
    for sid in all_skills(d):
        if not sid or sid in PET_PROC_ATTACK or sid in PET_COUNTER_AOE or sid in PET_RETALIATE or sid in PET_LIFESTEAL:
            continue
        slot_type, _, _ = skill_info(sid)
        if slot_type == 4 or (slot_type == 5 and sid not in (9042, 9142, 9043, 9143)) or slot_type == 0:
            continue
        out.append(sid)
    return out


def stats(d):
    """Level curve close to monster.slk (level 11: 300 HP, level 80: 9800), scaled by growth, grade, points, characteristics and gear."""
    pot = d.get('pot') or [0] * 6                                       # str, vit, dex, int, spi, growth
    n = d['level']
    k = .7 * growth(d) / 1000 * (1 + pot[5] * POTENTIAL_STEP / 10000) * (1 + grade_bonus()['PetStrengthen'].get(grade_of(d), 0)) \
        * (1 + d.get('field', 0) * .01)
    kind = kinds()[d['type']]
    lead = (6, 9, 8, 10, 7) if kind.magic else (10, 9, 8, 6, 7)
    base = {a: (b + n * b // 4) * (1 + pot[i] * POTENTIAL_STEP / 10000) + d['points'].get(str(a), 0) for i, (a, b) in enumerate(zip(ATTRS, lead))}
    atk = (10 + 2.2 * n + .12 * n * n) * k                              # some 15 blows for a monster of its level
    s = {**base, A.MAX_HP: (60 + 14 * n + 1.35 * n * n + base[A.VIT] * 4) * k, A.MAX_MP: (80 + 12 * n + base[A.SPI] * 3) * k,
         A.HIT: (20 + 3.4 * n + .02 * n * n + base[A.DEX] * .3) * k, A.DODGE: (8 + 2.4 * n + base[A.DEX] * .2) * k, A.CRIT: 5 + d['quality'],
         A.DEF: (3 + n + .013 * n * n + base[A.VIT] * .1) * k, A.MAGIC_DEF: (3 + .9 * n + .012 * n * n + base[A.SPI] * .1) * k}
    power = atk + base[A.INT if kind.magic else A.STR] * .15 * k
    s.update({A.MAGIC_ATK: power} if kind.magic else {A.ATK_MIN: power * .9, A.ATK_MAX: power * 1.15, A.MAGIC_ATK: 0})
    mods = [(a, pct, flat) for sid in all_skills(d) for a, (pct, flat) in skill_mods(sid).items()]
    for extra in EXTRA_STATS:
        mods += extra(d)
    for a, _, flat in mods:
        if a in s or a not in (A.MAX_HP, A.MAX_MP):
            s[a] = s.get(a, 0) + flat
    for a, pct, _ in mods:
        if pct and a in s:
            s[a] *= max(0, 1 + pct / 100)
    return {a: int(v) for a, v in s.items()}


def max_pets(p):
    """CUIPetMgr::CheckMaxPetCount (0x6AA070)"""
    return 3 + sum(p.level >= n for n in (31, 61, 91, 121, 151))


def locked(d):
    """0 free, 1 the lock runs out at a known time, 2 locked (0x596040, +21C)"""
    t = d.get('lock', 0)
    return 2 if t == -1 else 1 if t > time.time() else 0


def busy(p, d):
    """Why nothing may be done with this pet now, or None."""
    if p.pet and p.pet.data is d or d['guid'] == p.vars.get('fusion'):
        return 'Unable to perform this action. Pet in combat.'
    if locked(d):
        return 'Pet is locked.'
    if d.get('evo_end') or p.stall and d['guid'] in p.stall.pets:
        return 'This pet is busy.'
    return None


def grade(d):
    """One number for the ranking list. Our own measure."""
    s = stats(d)
    return int(s[A.MAX_HP] / 10 + s[A.MAGIC_ATK] + (s.get(A.ATK_MIN, 0) + s.get(A.ATK_MAX, 0)) / 2 + (s[A.DEF] + s[A.MAGIC_DEF]) / 5 + d['growth'])


class Pet(Entity):
    """A pet on the map. owner is None while it is wild."""

    def __init__(self, owner, data, x, y):
        super().__init__(next(_ids), x, y)
        self.owner, self.data, self.name = owner, data, data['name']
        self.kind = kinds()[data['type']]
        self.stats, self.assist, self.next_attack, self.path_to = stats(data), True, 0.0, None
        self.next_step, self.speed, self.ends, self.casting = 0.0, 4.6, 0.0, None
        self.cooldowns = {}

    level = property(lambda s: s.data['level'])
    hp = property(lambda s: s.data['hp'], lambda s, v: s.data.__setitem__('hp', v))
    mp = property(lambda s: s.data['mp'], lambda s, v: s.data.__setitem__('mp', v))
    max_hp = property(lambda s: s.stats[A.MAX_HP])
    max_mp = property(lambda s: s.stats[A.MAX_MP])


def spawn(e):
    """1046 with the pet flag: fighter, guid, type, owner, two bytes, title, buffs."""
    w = P._fighter(P._base(Writer(1046, e.eid), P.F_PET, e), e)
    w.u64(e.data['guid']).u32(e.data['type']).u32(e.owner.eid if e.owner else 0).u8(0).u8(0).u16(0)
    return P._buffs(w, e).build()


def _attr(w, v):
    return w.u32(int(v)).u32(0).u32(0).u32(0).f32(1.0)              # base, three additions, factor


def _attrf(w, v):
    return w.f32(float(v), 0.0, 0.0, 0.0, 1.0)                      # the five attributes are floats


def _attr16(w, v):
    return w.u16(int(v)).u16(0).u16(0).u16(0).f32(1.0)


def record(w, d, owner_id, brief=False):
    """CPetData, version 0x73, in the order of the client's own writer. brief: the form inside other packets, without the derived values (last
    argument 0 of 0x54D5B0). Offsets behind the fields: docs/systems/pets_mounts.md."""
    s, k, x = stats(d), kinds()[d['type']], {}
    for extra in RECORD_EXTRA:
        x.update(extra(d))
    w.u64(d['guid']).u32(owner_id).u16(VERSION).u32(d['type']).string(d['name'], 30).u8(k.race).u16(d['growth']).u8(d['fortify']).u8(d['quality'])
    w.u8(d.get('sex', 0)).u8(d['level']).u32(d['exp']).u8(d.get('gen', 1)).u8(0).u8(d.get('nature', 0)).u8(d['loyal']).f32(4.6)
    for a in ATTRS:
        _attrf(w, s[a])
    w.u32(d['hp']).u32(d['mp'])
    for a in (A.MAX_HP, A.MAX_MP, A.HIT, A.DODGE):
        _attr(w, s[a])
    _attr(w, s.get(A.ATK_MAX, 0))
    _attr(w, s[A.MAGIC_ATK])
    _attr16(w, s[A.CRIT])
    w.u16(d['free']).u8(0).u32(0).u8(0).u32(0).u8(0).u8(0).u8(0).u8(0)
    types = d['types']
    w.u16(len(types)).put('%dI' % len(types), *d['skills'])
    w.u32(0).u8(d.get('fruits', 0)).u16(len(types)).raw(bytes(types))
    lo, hi = k.growth
    w.u8(d.get('fusion', 0)).u32(0).u32(d.get('lock', 0) & 0xFFFFFFFF).u8(0).u8(d.get('essence', 0)).u8(d.get('boost', 0)).u32(0)
    pot = d.get('pot') or [0] * 6
    w.u16(lo).u16(hi).u8(1 if d.get('pot') else 0).u8(d.get('wash', 0)).put('6H', pot[0], pot[1], pot[3], pot[2], pot[4], pot[5])
    _attr16(w, 0)
    exceed = d.get('exceed', [])
    w.u8(1 if d.get('field') else 0).u8(d.get('field', 0)).u32(d.get('field_exp', 0)).u8(1 if d.get('sealed') else 0).u8(max(d['fortify'], d.get('top', 0)))
    w.u16(len(exceed)).put('%dI' % len(exceed), *exceed).u8(d.get('evo', 0)).u8(d.get('star', 0)).u32(d.get('evo_end', 0)).u32(d.get('luck', 0))
    if brief:
        gear = sorted(x.get('gear', {}).items())
        w.u16(0x2F52).u8(len(gear))
        for slot, raw in gear:
            w.u8(slot).raw(raw)
    else:
        _attr(w, s[A.DEF])
        _attr(w, s[A.MAGIC_DEF])
        v = lambda a: max(-32768, min(32767, s.get(a, 0)))
        w.put('4h', *map(v, (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK))).put('4h', *map(v, (A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF)))
        w.put('4h', *map(v, (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)))
        w.put('7i', *(s.get(a, 0) for a in (A.PHYS_RES, A.MAGIC_RES, A.CRIT_HURT_SUB, A.CRIT_ODDS_SUB, A.CRIT_HURT_ADD, A.HOLY_DEF)), 0)
        w.u16(0).put('2I7H', *([0] * 9 if not d.get('field') else field_share(s)))
        for slot, raw in sorted(x.get('gear', {}).items()):
            w.u16(slot).raw(raw)
        w.u16(4)                                                         # ends the equipment list
    saved = d.get('saved') or {'quality': 0, 'growth': 0, 'types': [], 'skills': []}
    w.u8(saved['quality']).u16(saved['growth']).u16(len(saved['types'])).raw(bytes(saved['types']))
    return w.u16(len(saved['skills'])).put('%dI' % len(saved['skills']), *saved['skills']).u8(1 if d.get('grade_lock') else 0)


def field_share(s):
    """The part of the numbers that exaltation gave, one percent per exalted level: hp, mp, hit, dodge, str, magic, two defences, crit."""
    keys = (A.MAX_HP, A.MAX_MP, A.HIT, A.DODGE, A.ATK_MAX, A.MAGIC_ATK, A.DEF, A.MAGIC_DEF)
    return [min(65535, s.get(k, 0) // 100) for k in keys] + [0]


class Pets:
    def __init__(self, world):
        self.world, self.next_regen = world, 0
        self.catching = {}                 # player id -> (pet entity, time it is decided)
        for name, fn in (('login', self.login), ('leave', self.recall), ('map', self.follow_map), ('kill', self.kill),
                         ('tick', self.tick), ('death', lambda p, k: self.recall(p)), ('blow', self.on_blow)):
            world.listen(name, fn)

    def login(self, p):
        """17540: pets carried and pets in the pet stash (vars), 17560 room for more of them."""
        w = Writer(17540)
        for group in (p.pets, p.vars.get('pet_stash', ())):
            w.u8(len(group))
            for d in group:
                record(w, upgrade(d), p.eid)
        p.send(w.build())
        p.send(Writer(17560).u8(p.vars.get('pet_room', 0)).build())

    def full(self, p):
        """True, and a word to the player, when no more pets fit."""
        if len(p.pets) < max_pets(p) + p.vars.get('pet_room', 0):
            return False
        text(p, 'Pet Bag is full.')
        return True

    def update(self, p, d):
        p.send(record(Writer(17541), d, p.eid).build())

    def add(self, p, d):
        if self.full(p):
            return False
        p.pets.append(upgrade(d))
        p.send(record(Writer(17543), d, p.eid).build())
        self.world.quests.recheck(p)
        return True

    def drop(self, p, d):
        """The pet is gone for good (released, sold, used up)."""
        p.pets.remove(d)
        p.send(Writer(17544).u64(d['guid']).build())

    def find(self, p, guid):
        return next((d for d in p.pets if d['guid'] == guid), None)

    # -- on the map
    def summon(self, p, d):
        kind = kinds()[d['type']]
        if p.dead or not p.ready:
            return
        if p.level < kind.carry:
            return text(p, 'This pet needs a level %d owner.' % kind.carry)
        if d['level'] > p.level + LEVEL_GAP:
            return text(p, 'This pet is too strong for you.')
        if d['loyal'] < LOYAL_SUMMON:
            return text(p, 'Your pet is not loyal enough to follow you. Use a Trainer License.')
        if d.get('evo_end') or d['guid'] == p.vars.get('fusion'):
            return text(p, 'Unable to perform this action. The pet is transforming.')
        self.recall(p)
        d['hp'] = max(1, d['hp'])
        p.pet = Pet(p, d, *p.map.grid.nearest_free(p.x + 1.5, p.y))
        p.send(Writer(17545).u64(d['guid']).build())
        p.map.add(p.pet)
        for q in p.map.players.values():
            p.map.refresh(q)

    def recall(self, p, *_):
        if p.pet:
            pet, p.pet = p.pet, None
            pet.map.remove(pet)
            p.send(Writer(17546).build())

    def follow_map(self, p):
        """The owner changed maps: bring the pet along."""
        pet = p.pet
        if pet and pet.map is not p.map:
            pet.map.remove(pet)
            pet.x, pet.y, pet.path_to = *p.map.grid.nearest_free(p.x + 1.5, p.y), None
            p.map.add(pet)
            for q in p.map.players.values():
                p.map.refresh(q)

    def died(self, pet):
        if not pet.owner:
            return pet.map.remove(pet)
        pet.data['loyal'] = max(0, pet.data['loyal'] - LOYAL_DEATH)
        pet.data['hp'] = max(1, pet.max_hp // 10)
        self.update(pet.owner, pet.data)
        self.recall(pet.owner)

    # -- growth
    def gain_exp(self, p, amount):
        d = p.pet and p.pet.data
        if not d or d['level'] >= min(200, p.level + LEVEL_GAP):
            return
        d['exp'] += int(amount * max(0.0, float(self.world.config.get('pet_exp_rate', 1.0))))
        table, up = exp_table(), False
        while (need := table.get(d['level'] + 1)) and d['exp'] >= need and d['level'] < p.level + LEVEL_GAP:
            d['exp'] -= need
            d['level'] += 1
            d['free'] += POINTS_PER_LEVEL
            up = True
        if up:
            self.refresh(p, d, heal=True)
        else:
            self.update(p, d)

    def refresh(self, p, d, heal=False):
        """Numbers changed: recompute, tell the owner and everyone near."""
        s = stats(d)
        if heal:
            d['hp'], d['mp'] = s[A.MAX_HP], s[A.MAX_MP]
        if p.pet and p.pet.data is d:
            p.pet.stats = s
            p.map.broadcast(p.pet, P.attributes(p.pet.eid, {A.LEVEL: d['level'], A.MAX_HP: s[A.MAX_HP], A.MAX_MP: s[A.MAX_MP], A.HP: d['hp'], A.MP: d['mp']}))
        self.update(p, d)

    def kill(self, p, mo):
        self.gain_exp(p, (mo.row.exp or mo.level * 4 + 6) * .6)
        kind = by_name().get(plain_name(mo.name))
        if kind and mo.row.kind == 'normal':
            wanted = any(self.world.quests.all[q].pet == kind.id for q in p.quests)
            if wanted or random.random() < WILD_CHANCE:
                w = Pet(None, make(kind, max(1, mo.level)), *mo.map.grid.nearest_free(mo.x + 1, mo.y))
                w.ends = time.monotonic() + WILD_LIFE
                mo.map.add(w)
                for q in mo.map.players.values():
                    mo.map.refresh(q)

    # -- catching
    def catch(self, p, pet):
        s = BOOK.get(CATCH_SKILL, 1)
        if pet.owner or pet.dead or p.distance(pet) > 10 or p.eid in self.catching:
            return
        if self.full(p):
            return
        if p.level < pet.kind.carry:
            return text(p, 'You need to be level %d to catch this pet.' % pet.kind.carry)
        from .combat import cast_packet
        p.casting = token = object()
        p.cast_skill, p.cast_on = s, pet
        p.map.broadcast(p, cast_packet(p, s, pet))
        self.catching[p.eid] = (pet, time.monotonic() + s.cast_ms / 1000, token)

    def decide(self, p, pet, token):
        from .combat import RESULT, skill_packet
        if p.casting is not token or pet.map is not p.map or pet.eid not in p.map.entities:
            return text(p, 'The catch was interrupted.')
        p.casting = None
        p.map.broadcast(p, skill_packet(p, BOOK.get(CATCH_SKILL, 1), RESULT, [(pet, 0, 0)]))
        if random.random() > CATCH_CHANCE:
            return text(p, 'The pet escaped your grasp. Try again.')
        if self.add(p, pet.data):
            pet.map.remove(pet)

    # -- pet combat skills (manual + auto + reactive procs)
    def _pet_status_obj(self, spec):
        """Return a Status-compatible object for applying a pet skill's buff/debuff."""
        if spec.status and (spec.status.mods or spec.status.stun or spec.status.root or spec.status.silence or spec.status.no_attack
                            or spec.status.dot or spec.status.hot or spec.status.mot or spec.status.reduce or spec.status.absorb or spec.status.shield):
            return spec.status
        if not (spec.mods or spec.hot_hp or spec.hot_mp):
            return None
        class SynthStatus:
            id = spec.status.id if spec.status else (spec.id + 4000 if spec.id < 1000 else spec.id + 2000)
            level, duration, mods = 1, spec.duration_ms, spec.mods
            stun = root = silence = no_attack = immune = False
            reduce = 0.0
            absorb = shield = 0
            dot = None
            hot = (spec.hot_hp, False, 3.0) if spec.hot_hp else None
            mot = (spec.hot_mp, False, 3.0) if spec.hot_mp else None
        return SynthStatus()

    def _pet_skill_obj(self, pet, spec):
        """Build a lightweight Skill-compatible object for Combat.hit()."""
        sk = BOOK.get(spec.id, 1)
        class PetCast:
            id = spec.id
            level = 1
            element = spec.element
            ignore_def = spec.ignore_def
            curhp_pct = maxhp_pct = maxmp_pct = 0.0
            phys = spec.phys if (spec.phys and not pet.kind.magic or spec.phys and not spec.magic) else (spec.phys if not spec.magic else 0.0)
            magic = spec.magic if (spec.magic and pet.kind.magic or spec.magic and not spec.phys) else 0.0
            flat = 0.0
        if spec.stat_mult:
            mult, attrs = spec.stat_mult
            PetCast.phys = PetCast.magic = 0.0
            PetCast.flat = sum(self.world.combat.stat(pet, a) for a in attrs) * mult
        elif spec.sum_mult:
            PetCast.phys = PetCast.magic = 0.0
            PetCast.flat = sum(self.world.combat.stat(pet, a) for a in ATTRS) * spec.sum_mult
        elif spec.mp_ratio:
            PetCast.phys = PetCast.magic = 0.0
            PetCast.flat = max(20.0, pet.mp * spec.mp_ratio)
        elif spec.hp_cost_pct:
            cost = max(1, int(pet.max_hp * spec.hp_cost_pct / 100))
            pet.hp = max(1, pet.hp - cost)
            PetCast.phys = PetCast.magic = 0.0
            PetCast.flat = cost * 2.0
        return PetCast, sk

    def cast_skill(self, pet, sid, target=None, x=None, y=None, manual=False):
        """Execute a learned pet skill (manual cast from 11002 or automatic cast from think()). Returns True if cast."""
        from .combat import BOTH, MISS, skill_packet
        combat, m, p = self.world.combat, pet.map, pet.owner
        if not m or not p or pet.dead or pet.hp <= 0 or combat.flag(pet, 'stun'):
            return False
        now = time.monotonic()
        if now < pet.cooldowns.get(sid, 0) - .1:
            return False
        spec = pet_skill_spec(sid)
        sk = BOOK.get(sid, 1)
        if not sk or pet.mp < spec.mp:
            return False
        if spec.kind == 'fun':
            pet.cooldowns[sid] = now + spec.cooldown / 1000
            m.broadcast(pet, skill_packet(pet, sk, BOTH))
            return True
        if spec.kind == 'self_hp':
            gain = min(pet.max_hp - pet.hp, int(combat.stat(pet, A.SPI) * spec.heal_spi_pct / 100 + spec.heal_flat))
            if gain <= 0:
                return False
            pet.hp += gain
            pet.mp = max(0, pet.mp - spec.mp)
            pet.cooldowns[sid] = now + spec.cooldown / 1000
            m.broadcast(pet, skill_packet(pet, sk, BOTH, [(pet, -gain, 0)]))
            m.broadcast(pet, P.attributes(pet.eid, {A.HP: pet.hp, A.MP: pet.mp}))
            return True
        if spec.kind == 'self_mp':
            gain = min(pet.max_mp - pet.mp, int(combat.stat(pet, A.SPI) * spec.heal_spi_pct / 100 + spec.heal_flat))
            if gain <= 0:
                return False
            pet.mp += gain
            pet.cooldowns[sid] = now + spec.cooldown / 1000
            m.broadcast(pet, skill_packet(pet, sk, BOTH, [(pet, 0, 0)]))
            m.broadcast(pet, P.attributes(pet.eid, {A.MP: pet.mp}))
            return True
        if spec.kind == 'support':
            if sid in (197, 198):
                allies = [pet]
            elif spec.max_targets > 1:
                mates = set(p.team.members) if p.team else {p}
                allies = [q for q in m.players.values() if q in mates and not q.dead and pet.distance(q) <= max(12.0, spec.area)]
                allies = ([p] + [q for q in allies if q is not p])[:spec.max_targets]
            else:
                allies = [p]
            st = self._pet_status_obj(spec)
            if not manual and st and all(st.id in q.buffs for q in allies) and not spec.heal_hp and not spec.heal_mp:
                return False
            pet.mp = max(0, pet.mp - spec.mp)
            pet.cooldowns[sid] = now + spec.cooldown / 1000
            hits = []
            for q in allies:
                if spec.heal_hp:
                    g = min(q.max_hp - q.hp, int(spec.heal_hp))
                    q.hp += g
                    hits.append((q, -g, 0))
                if spec.heal_mp:
                    g = min(q.max_mp - q.mp, int(spec.heal_mp))
                    q.mp += g
                    q.send(P.attributes(q.eid, {A.MP: q.mp}))
                if st:
                    combat.add_status(q, pet, st, spec.duration_ms)
            m.broadcast(pet, skill_packet(pet, sk, BOTH, hits))
            m.broadcast(pet, P.attributes(pet.eid, {A.MP: pet.mp}))
            return True
        # Hostile debuff or attack
        t = target if target and not target.dead and target.hp > 0 and target.map is m and combat.hostile(pet, target) else None
        if not t and not spec.area:
            return False
        if t and pet.distance(t) > spec.range + 4.0:
            return False
        if spec.area:
            cx, cy = (x, y) if (x and t is None) else ((t.x, t.y) if t else (pet.x, pet.y))
            near = [e for e in [*m.monsters.values(), *m.players.values(), *m.pets.values()]
                    if not e.dead and e.hp > 0 and combat.hostile(pet, e) and (e.x - cx) ** 2 + (e.y - cy) ** 2 <= spec.area ** 2]
            near.sort(key=lambda e: (e is not t, (e.x - cx) ** 2 + (e.y - cy) ** 2))
            targets = near[:spec.max_targets]
        else:
            targets = [t]
        if spec.boss_immune:
            targets = [e for e in targets if hasattr(e, 'row') and e.row.kind != 'boss' and e.row.rank < 5]
        if not targets:
            return False
        st = self._pet_status_obj(spec)
        if spec.kind == 'debuff':
            if not manual and st and all(st.id in e.buffs for e in targets):
                return False
            pet.mp = max(0, pet.mp - spec.mp)
            pet.cooldowns[sid] = now + spec.cooldown / 1000
            pet.face(targets[0].x, targets[0].y)
            m.broadcast(pet, skill_packet(pet, sk, BOTH, [(e, 0, 0) for e in targets], x, y))
            if st:
                for e in targets:
                    combat.add_status(e, pet, st, spec.duration_ms)
                    combat.provoke(pet, e, 1)
            m.broadcast(pet, P.attributes(pet.eid, {A.MP: pet.mp}))
            return True
        # Attack skill
        cast_obj, _ = self._pet_skill_obj(pet, spec)
        pet.mp = max(0, pet.mp - spec.mp)
        pet.cooldowns[sid] = now + spec.cooldown / 1000
        pet.face(targets[0].x, targets[0].y)
        hits = []
        for e in targets[:32]:
            if e.dead or e.hp <= 0:
                continue
            if spec.drain_mp:
                loss = min(e.mp, max(50, int(e.max_mp * (0.2 if sid >= 9100 else 0.1))))
                e.mp -= loss
                hits.append((e, 0, 0))
            elif spec.drain_sp:
                e.sp = max(0, e.sp - (200 if sid >= 9100 else 100))
                hits.append((e, 0, 0))
            else:
                dmg, kind = combat.hit(pet, e, cast_obj)
                e.hp = max(combat.floor(pet, e), e.hp - dmg)
                hits.append((e, dmg, kind))
        m.broadcast(pet, skill_packet(pet, sk, BOTH, hits, x, y))
        if st:
            for e, _, k in hits:
                if not (k & MISS) and e.hp > 0:
                    combat.add_status(e, pet, st, spec.duration_ms)
        for e, dmg, kind in hits:
            if dmg > 0 or kind & MISS:
                self.world.emit('blow', pet, e, dmg)
                combat.provoke(pet, e, max(dmg, 1))
                if e.hp <= 0:
                    combat.kill(pet, e)
                elif combat.floor(pet, e) == e.hp:
                    self.world.events.duel_won(e)
        m.broadcast(pet, P.attributes(pet.eid, {A.HP: pet.hp, A.MP: pet.mp}))
        return True

    def cast_manual(self, p, target_id, skill_id, x=None, y=None):
        """Handle C2S 11002 sent for the player's active pet."""
        pet = p.pet
        if not pet or skill_id not in all_skills(pet.data):
            return
        t = p.map.entities.get(target_id) if target_id else p.last_target
        self.cast_skill(pet, skill_id, t, x, y, manual=True)

    def on_blow(self, a, e, dmg):
        """Reactive pet passives: Retaliate, Counter AOE, Blood Suck lifesteal, and on-attack AOE procs (e.g. Flame)."""
        if dmg <= 0:
            return
        combat, now = self.world.combat, time.monotonic()
        # Pet dealt damage -> Blood Suck & on-attack procs
        if isinstance(a, Pet) and a.owner and not a.dead and a.map:
            known = all_skills(a.data)
            for sid, pct in PET_LIFESTEAL.items():
                if sid in known and a.hp < a.max_hp:
                    gain = min(a.max_hp - a.hp, max(1, int(dmg * pct / 100)))
                    a.hp += gain
                    a.map.broadcast(a, P.attributes(a.eid, {A.HP: a.hp}))
                    break
            for sid, (chance, phys, magic, max_t) in PET_PROC_ATTACK.items():
                if sid in known and now >= a.cooldowns.get(sid, 0) and random.random() * 100 < chance:
                    self._proc_aoe(a, sid, phys, magic, max_t, e)
                    break
        # Pet received damage -> Retaliate & Counter AOE
        if isinstance(e, Pet) and e.owner and not e.dead and e.hp > 0 and e.map and a is not e and not a.dead and a.hp > 0:
            known = all_skills(e.data)
            for sid, chance in PET_RETALIATE.items():
                if sid in known and random.random() * 100 < chance:
                    reflect = max(1, int(sum(combat.stat(e, attr) for attr in ATTRS)))
                    a.hp = max(combat.floor(e, a), a.hp - reflect)
                    sk = BOOK.get(sid, 1)
                    if sk:
                        from .combat import BOTH, skill_packet
                        e.map.broadcast(e, skill_packet(e, sk, BOTH, [(a, reflect, 0)]))
                    combat.provoke(e, a, reflect)
                    if a.hp <= 0:
                        combat.kill(e, a)
                    break
            for sid, (chance, phys, max_t) in PET_COUNTER_AOE.items():
                if sid in known and now >= e.cooldowns.get(sid, 0) and random.random() * 100 < chance:
                    self._proc_aoe(e, sid, phys, 0, max_t, a)
                    break

    def _proc_aoe(self, pet, sid, phys, magic, max_targets, focus):
        from .combat import BOTH, skill_packet
        combat, m, sk = self.world.combat, pet.map, BOOK.get(sid, 1)
        if not sk or not m:
            return
        pet.cooldowns[sid] = time.monotonic() + max(6.0, sk.cooldown / 1000)
        cx, cy = (focus.x, focus.y) if focus and focus.map is m else (pet.x, pet.y)
        near = [e for e in [*m.monsters.values(), *m.players.values(), *m.pets.values()]
                if not e.dead and e.hp > 0 and combat.hostile(pet, e) and (e.x - cx) ** 2 + (e.y - cy) ** 2 <= 64.0]
        if not near:
            return
        class ProcHit:
            id, level, element, ignore_def = sid, 1, '', False
            curhp_pct = maxhp_pct = maxmp_pct = flat = 0.0
        ProcHit.phys = phys if not pet.kind.magic or not magic else 0.0
        ProcHit.magic = magic if pet.kind.magic or not phys else 0.0
        hits = []
        for t in near[:max_targets]:
            d, k = combat.hit(pet, t, ProcHit)
            t.hp = max(combat.floor(pet, t), t.hp - d)
            hits.append((t, d, k))
        m.broadcast(pet, skill_packet(pet, sk, BOTH, hits))
        for t, d, _ in hits:
            combat.provoke(pet, t, max(d, 1))
            if t.hp <= 0:
                combat.kill(pet, t)

    # -- behaviour
    def think(self, m, pet, now):
        if not pet.owner:
            if now >= pet.ends:
                m.remove(pet)
            return
        p, combat = pet.owner, self.world.combat
        if pet.buffs:
            combat.tick_statuses(pet, now)
            if pet.dead or pet.hp <= 0:
                return
        if combat.flag(pet, 'stun'):
            return
        t = p.last_target
        if not t or t.dead or t.hp <= 0 or t.map is not m or not combat.hostile(p, t) or p.distance(t) > 25:
            t = p.last_target = None
        # Auto-cast support/vitalize/energize skills even while idling/fighting
        if now >= pet.next_attack:
            for sid in active_skills(pet.data):
                spec = pet_skill_spec(sid)
                if spec.manual:
                    continue
                if spec.kind == 'self_hp' and pet.hp < pet.max_hp * 0.7 and self.cast_skill(pet, sid):
                    pet.next_attack = now + 1.4
                    return
                if spec.kind == 'self_mp' and pet.mp < pet.max_mp * 0.6 and self.cast_skill(pet, sid):
                    pet.next_attack = now + 1.4
                    return
                if spec.kind == 'support' and self.cast_skill(pet, sid):
                    pet.next_attack = now + 1.4
                    return
        goal, reach = (t, max(2.4, BOOK.get(pet.kind.attack, 1).range - 1)) if t and pet.assist else (p, 3.0)
        d = pet.distance(goal)
        if d > 40:                         # lost: appear beside the owner
            pet.x, pet.y, pet.path_to = *m.grid.nearest_free(p.x + 1.5, p.y), None
            m.moves[pet.eid] = P.place(pet)
        elif d > reach:
            if now >= pet.next_step and not combat.flag(pet, 'root'):
                pet.next_step = now + .4
                k = (d - reach * .7) / d
                m.walk(pet, pet.x + (goal.x - pet.x) * k, pet.y + (goal.y - pet.y) * k, max(4.6, p.speed) if goal is p else 4.6)
        elif goal is not p:
            m.halt(pet)
            if now >= pet.next_attack and not combat.flag(pet, 'no_attack'):
                # Try learned auto Attack / Auxiliary debuff / Exceed active skills before falling back to basic attack
                for sid in active_skills(pet.data):
                    spec = pet_skill_spec(sid)
                    if not spec.manual and spec.kind in ('debuff', 'attack') and self.cast_skill(pet, sid, t):
                        pet.next_attack = now + 1.4
                        return
                s = BOOK.get(pet.kind.attack, 1)
                pet.next_attack = now + max(1.4, s.cooldown / 1000)
                pet.face(t.x, t.y)
                combat.resolve(pet, t, s, None, None, 2)

    def tick(self, now):
        for eid, (pet, when, token) in list(self.catching.items()):
            if now >= when:
                del self.catching[eid]
                p = self.world.players.get(eid)
                if p:
                    self.decide(p, pet, token)
        if now >= self.next_regen:
            self.next_regen = now + 5
            for p in self.world.players.values():
                if p.pet:
                    upd = {}
                    if p.pet.hp < p.pet.max_hp:
                        p.pet.hp = min(p.pet.max_hp, p.pet.hp + max(1, p.pet.max_hp // 40))
                        upd[A.HP] = p.pet.hp
                    if p.pet.mp < p.pet.max_mp:
                        p.pet.mp = min(p.pet.max_mp, p.pet.mp + max(5, p.pet.max_mp // 20))
                        upd[A.MP] = p.pet.mp
                    if upd:
                        p.map.broadcast(p.pet, P.attributes(p.pet.eid, upd))


def own(world, p, pkt):
    return world.pets.find(p, pkt.get('Q', 0x0C))


@on(17504)
def catch(world, p, pkt):
    e = p.map.entities.get(pkt.get('I', 0x0C))
    if isinstance(e, Pet):
        world.pets.catch(p, e)


@on(17505)
def summon(world, p, pkt):
    d = own(world, p, pkt)
    if d:
        world.pets.summon(p, d)


@on(17506)
def release(world, p, pkt):
    d = own(world, p, pkt)
    if d:
        if locked(d) or d.get('evo_end') or d['guid'] == p.vars.get('fusion'):
            return text(p, 'Pet is locked.')
        if p.pet and p.pet.data is d:
            world.pets.recall(p)
        world.pets.drop(p, d)


@on(17507)
def rest(world, p, pkt):
    world.pets.recall(p)


@on(17508)
def mode(world, p, pkt):
    if p.pet:
        p.pet.assist = pkt.get('H', 0x0C) != 0


@on(17509, 17520)
def feed(world, p, pkt):
    """Feeding uses the best remedy in the bag; the Trainer button uses a Trainer License (+10 loyalty)."""
    d = own(world, p, pkt)
    if not d:
        return
    if pkt.op == 17509:
        for item in (6032, 6031, 6030, 6029):
            if world.bags.take(p, item, 1):
                return heal_pet(world, p, d, DATA.item(item))
        return text(p, "You don't have a Pet Remedy in your bag.")
    if d['loyal'] >= 100:
        return
    if not world.bags.take(p, LICENSE, 1):
        return text(p, 'You need a Trainer License. Reis in Atlantis sells them.')
    d['loyal'] = min(100, d['loyal'] + LICENSE_GAIN)
    world.pets.update(p, d)


def heal_pet(world, p, d, info):
    s = stats(d)
    d['hp'], d['mp'] = min(s[A.MAX_HP], d['hp'] + info.heal_hp), min(s[A.MAX_MP], d['mp'] + info.heal_mp)
    d['loyal'] = min(100, d['loyal'] + 1)
    world.pets.refresh(p, d)


@on(17510)
def spend(world, p, pkt):
    d, want = own(world, p, pkt), pkt.get('5H', 0x14)
    if d and 0 < sum(want) <= d['free']:
        for a, n in zip(ATTRS, want):
            d['points'][str(a)] = d['points'].get(str(a), 0) + n
        d['free'] -= sum(want)
        world.pets.refresh(p, d)


@on(17513)
def learn(world, p, pkt):
    """u64 pet, u64 skill book, u16 slot (sender 0x80A3A0, which already checks the grade)"""
    d, guid, slot = own(world, p, pkt), pkt.get('Q', 0x14), pkt.get('H', 0x1C)
    key, it = world.bags.by_guid(p, guid)
    skill = it and books().get(it['id'])
    if not d or not skill:
        return
    if d.get('evo_end'):
        return text(p, 'A pet cannot learn skills while it is awakening.')
    kind, exceed, grade = skill_info(skill)
    if slot >= len(d['types']):
        return text(p, 'Select the skill slot you want to revise.')
    if exceed or kind and kind != d['types'][slot]:
        return text(p, 'The Skillbook must match the type of the skill slot.')
    if d['fortify'] < grade:
        return text(p, 'This skill needs fortify level %d, cannot learn!' % grade)
    if skill in d['skills']:
        return text(p, 'Your pet already knows this skill.')
    if world.bags.take_slot(p, key):
        d['skills'][slot] = skill
        world.pets.refresh(p, d)


def hatch(world, p, it, info, target):
    """Pet eggs name their pet; the cards of Cardie also say its growth and quality."""
    if info.type != 4:
        return False
    card = re.search(r'to get a (?:rare )?(.+?) Pet\b', plain(info.desc)) if 'Card' in info.name else None
    # the texts write "Pingo Swordman", the pet is called Pingo Swordsman
    if info.id in EGG_ALIASES:
        kind = kinds().get(EGG_ALIASES[info.id])
    elif card:
        kind = by_name().get((difflib.get_close_matches(card[1].lower(), by_name(), 1, .9) or [''])[0])
    elif re.search(r'\bEgg\b|\[.*Pet.*\]', info.name):
        kind = by_name().get(plain_name(info.name))
    else:
        kind = None
    if not kind or world.pets.full(p):
        return False
    d = make(kind, quality=max(1, info.quality))
    if card:
        n, q = re.search(r'Growth: (\d+)', info.desc), re.search('Quality: (' + '|'.join(QUALITY) + ')', info.desc)
        d = make(kind, quality=QUALITY.index(q[1]) if q else None)
        d['growth'] = int(n[1]) if n else d['growth']
    return bool(world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0])) and world.pets.add(p, d)


def remedy(world, p, it, info, target):
    if info.type != 0 or 'Pet' not in info.name or not p.pet or not (info.heal_hp or info.heal_mp):
        return False
    if world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        heal_pet(world, p, p.pet.data, info)
        return True
    return False


def setup(world):
    from .bags import USES
    world.pets = Pets(world)
    for fn in (hatch, remedy):
        if fn not in USES:
            USES.append(fn)
