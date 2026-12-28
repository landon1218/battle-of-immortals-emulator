"""Skills and status effects.

skill.slk / status.slk hold ids, cooldowns, MP costs, ranges and durations, but the effect values exist only
in the English tooltips ("dealing 104% physical damage plus 9 bonus damage"). This module turns those
sentences into numbers, so the server uses the values the game showed to its players.

Column numbers were identified by comparing rows with their tooltips (docs/PROGRESS.md):
skill 0 id, 1 name, 2 level, 3 profession, 5 target type, 18 action ms, 19 cooldown ms, 21 cast ms, 22 role level,
23 exp cost, 24 coin cost, 25 range, 26 MP cost, 36 tooltip. status 0 id, 1 name, 2 level, 6 duration ms, 12 text."""
import re
from collections import defaultdict
from functools import cached_property

from . import attrs as A
from .data import DATA, cached

TARGET_ENEMY, TARGET_SELF, TARGET_FRIEND, TARGET_PARTY = 100, 1, 27, 11
STATUS_OFFSET = 2000          # class skill 8xxx applies status 10xxx (121 of 149 names match)
NORMAL_ATTACKS = range(9501, 9525)
CLASS_ATTACK = {1: 9501, 2: 9513, 3: 9514, 4: 9511, 5: 9512, 6: 9524}      # the client's own default hot keys, 0x534780
DEFAULT_KEYS = {1: (8001, 8002), 2: (8101, 8102), 3: (8201, 8202), 4: (8301, 8302, 8304), 5: (8401, 8402), 6: (12001, 12002)}

# Skills whose tooltip only says "heavy damage": (at level 1, more per level) for physical %, magical % and bonus damage. The XP skills
# follow those of the Berzerker (105% and 1400, 15% and 1000 more per level) and the Slayer, whose tooltips do tell.
UNTOLD = {8010: ((150, 10), (0, 0), (0, 0)), 8102: ((105, 15), (0, 0), (1400, 1000)), 8302: ((0, 0), (105, 15), (1200, 1000)),
          8402: ((0, 0), (105, 15), (1400, 1000)), 12002: ((0, 0), (105, 15), (1400, 1000))}

_MARK = re.compile(r'\{?<?#(?:FF|ff)[0-9A-Fa-f]{6}=|#\}|\\n')
_NUM = r'(\d[\d,]*(?:\.\d+)?)'

# stat phrase -> attribute ids. Order matters: longer phrases first, matched text is consumed.
STATS = [
    ('physical and magical defense', (A.DEF, A.MAGIC_DEF)), ('physical and magic defense', (A.DEF, A.MAGIC_DEF)),
    ('physical defense and magical defense', (A.DEF, A.MAGIC_DEF)), ('physical defense and magic defense', (A.DEF, A.MAGIC_DEF)),
    ('physical and magical attack', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)), ('physical and magic attack', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)),
    ('magical and physical attack', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)), ('physical attack and magic attack', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)),
    ('physical magic attack', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)),
    ('attack and defense', (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK, A.DEF, A.MAGIC_DEF)),
    ('max physical attack', (A.ATK_MAX,)), ('physical attack', (A.ATK_MIN, A.ATK_MAX)), ('magical attack', (A.MAGIC_ATK,)),
    ('magic attack', (A.MAGIC_ATK,)), ('physical defense', (A.DEF,)), ('magical defense', (A.MAGIC_DEF,)), ('magic defense', (A.MAGIC_DEF,)),
    ("pet's attack", (A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)),
    ('fire attack and ice attack', (A.FIRE_ATK, A.ICE_ATK)), ('fire and ice attack', (A.FIRE_ATK, A.ICE_ATK)),
    ('ice and fire attack', (A.FIRE_ATK, A.ICE_ATK)), ('ice attack and light attack', (A.ICE_ATK, A.LIGHT_ATK)),
    ('ice and light attack', (A.ICE_ATK, A.LIGHT_ATK)), ('dark and ice attack', (A.DARK_ATK, A.ICE_ATK)),
    ('light and dark attack', (A.LIGHT_ATK, A.DARK_ATK)),
    ('all elemental attacks', (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK)),
    ('four elemental attack', (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK)),
    ('elemental attacks', (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK)),
    ('elemental attack penetration', (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)),
    ('elemental attack', (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK)),
    ('element attacks', (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK)),
    ('fire attack', (A.FIRE_ATK,)), ('ice attack', (A.ICE_ATK,)), ('light attack', (A.LIGHT_ATK,)), ('dark attack', (A.DARK_ATK,)),
    ('all elemental penetration', (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)),
    ('elemental penetration', (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)),
    ('physical penetration', (A.PHYS_SUB,)), ('magic attack penetration', (A.MAGIC_SUB,)), ('magic penetration', (A.MAGIC_SUB,)),
    ('fire penetration', (A.FIRE_SUB,)), ('ice penetration', (A.ICE_SUB,)), ('light penetration', (A.LIGHT_SUB,)), ('dark penetration', (A.DARK_SUB,)),
    ('light and dark defense', (A.LIGHT_DEF, A.DARK_DEF)), ('fire defense', (A.FIRE_DEF,)), ('ice defense', (A.ICE_DEF,)),
    ('fire resistance', (A.FIRE_DEF,)), ('ice resistance', (A.ICE_DEF,)), ('light resistance', (A.LIGHT_DEF,)), ('dark resistance', (A.DARK_DEF,)),
    ('elemental resistances', (A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF)),
    ('elemental defenses', (A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF)),
    ('sacred armor', (A.HOLY_DEF,)),
    ('holy strike', (A.HOLY_HIT,)), ('divine strike', (A.HOLY_HIT,)), ('lucky strike', (A.LUCKY_HIT,)),
    ('physical and magic resistance', (A.PHYS_RES, A.MAGIC_RES)), ('physical and magical resistance', (A.PHYS_RES, A.MAGIC_RES)),
    ('physical resistance', (A.PHYS_RES,)), ('magic resistance', (A.MAGIC_RES,)),
    ('freeze and stun resistances', (A.STUN_RES, A.FREEZE_RES)), ('stun-res and freeze-res', (A.STUN_RES, A.FREEZE_RES)),
    ('stun, freeze, silence, and sleep resistance', (A.STUN_RES, A.FREEZE_RES, A.SILENCE_RES, A.SLEEP_RES)),
    ('heal taken effect', (A.BE_HEALED_ADD,)), ('healing effect', (A.HEAL_ADD,)), ('movement speed', (A.SPEED,)), ('attack speed', (A.ATTACK_SPEED,)), ('attack rate', (A.ATTACK_SPEED,)),
    ('critical reduction', (A.CRIT_HURT_SUB,)), ('critical block', (A.CRIT_ODDS_SUB,)), ('crit block', (A.CRIT_ODDS_SUB,)),
    ('critstrike bonus', (A.CRIT_HURT_ADD,)), ('critstrike rate', (A.CRIT,)), ('critical strike', (A.CRIT,)), ('critstrike', (A.CRIT,)),
    ('accuracy and evasion', (A.HIT, A.DODGE)), ('evasion', (A.DODGE,)), ('accuracy', (A.HIT,)),
    ('max hp and mp', (A.MAX_HP, A.MAX_MP)), ('max hp', (A.MAX_HP,)), ('max mp', (A.MAX_MP,)),
    ("pet's hp", (A.MAX_HP,)), ('hp regen', (A.HP_REGEN,)),
    ('luck resistance', (A.LUCKY_RES,)),
    ('vitality, spirit, strength, intellect, and dexterity', (A.STR, A.VIT, A.DEX, A.INT, A.SPI)),
    ('basic attributes', (A.STR, A.VIT, A.DEX, A.INT, A.SPI)), ('all attributes', (A.STR, A.VIT, A.DEX, A.INT, A.SPI)),
    ('strength', (A.STR,)), ('stength', (A.STR,)), ('intellect', (A.INT,)), ('vitality', (A.VIT,)), ('dexterity', (A.DEX,)), ('spirit', (A.SPI,)),
]
# stats that already are percentages: "by 5%" adds five points instead of scaling
POINT_STATS = {A.CRIT, A.CRIT_ODDS_SUB, A.HOLY_HIT, A.LUCKY_HIT, A.PHYS_RES, A.MAGIC_RES, A.STUN_RES, A.FREEZE_RES, A.SILENCE_RES, A.SLEEP_RES, A.LUCKY_RES}
# stats stored as percent x 100 on the character sheet and in combat: "by 5%" adds 500
PCT100_STATS = {A.HEAL_ADD, A.BE_HEALED_ADD, A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF, A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB, A.PHYS_SUB, A.MAGIC_SUB}


def plain(text):
    return re.sub(r'\s+', ' ', _MARK.sub(' ', text)).strip()


def _f(s):
    return float(s.replace(',', ''))


def _ms(n, unit):
    return int(_f(n) * (60000 if unit.startswith('min') else 3600000 if unit.startswith('h') else 1000))


def stat_mods(text):
    """'Increases X by 5% and Y by 10' -> {attribute: (percent, flat)}; reductions are negative."""
    out, t = {}, text.lower().replace('defence', 'defense')
    # each clause starts at a verb and inherits it until the next one
    for m in re.finditer(r'(increas\w*|improves?|reduc(?!tion)\w*|decreas\w*|slows?|lower\w*)(.*?)(?=increas|improves|reduc(?!tion)|decreas|slows|lower|\. |$)', t):
        sign = 1 if m[1].startswith(('inc', 'imp')) else -1
        clause = m[2]
        for phrase, ids in STATS:
            while True:
                k = clause.find(phrase)
                if k < 0:
                    break
                tail = clause[k + len(phrase):]
                v = re.match(r'[^\d]{0,24}?by (?:up to )?' + _NUM + r'(%?)(?:(?: plus| \+)(?: an additional)? ' + _NUM + r'(%?))?', tail) \
                    or re.search(r'by ' + _NUM + r'(%?)', tail)
                clause = clause[:k] + ' ' * len(phrase) + tail
                if not v:
                    continue
                pct = flat = 0.0
                parts = [(v[1], v[2])] + ([(v[3], v[4])] if v.re.groups > 2 and v[3] else [])
                for n, p in parts:
                    if p:
                        pct += _f(n)
                    else:
                        flat += _f(n)
                for a in ids:
                    if a not in out:
                        if a in PCT100_STATS:
                            out[a] = (0.0, sign * (pct * 100 + flat))
                        elif a in POINT_STATS:
                            out[a] = (0.0, sign * (pct + flat))
                        else:
                            out[a] = (sign * pct, sign * flat)
        # standalone "increases hp by N" / "increases attributes by N%" when not matched by a longer phrase
        for pat, ids in ((r'\bhp\b(?!\s*(?:regen|recov))[^.\d]{0,16}?by ' + _NUM + r'(%?)', (A.MAX_HP,)),
                         (r'\battributes?\b[^.\d]{0,12}?by ' + _NUM + r'(%?)', (A.STR, A.VIT, A.DEX, A.INT, A.SPI))):
            mm = re.search(pat, clause)
            if mm:
                n, p = _f(mm[1]), bool(mm[2])
                for a in ids:
                    out.setdefault(a, (sign * n, 0.0) if p else (0.0, sign * n))
    for phrase, ids in STATS:                      # 'Strength increased by 5%' or 'Physical Defense +5%'
        for m in re.finditer(re.escape(phrase) + r'(?: is| are)? (increased|reduced|decreased) by ' + _NUM + '(%?)', t):
            v = _f(m[2]) * (1 if m[1] == 'increased' else -1)
            for a in ids:
                if a in PCT100_STATS:
                    out.setdefault(a, (0.0, v * 100 if m[3] else v))
                elif a in POINT_STATS or not m[3]:
                    out.setdefault(a, (0.0, v))
                else:
                    out.setdefault(a, (v, 0.0))
        for m in re.finditer(re.escape(phrase) + r'\s*([+-])\s*' + _NUM + '(%?)', t):
            v = _f(m[2]) * (1 if m[1] == '+' else -1)
            for a in ids:
                if a in PCT100_STATS:
                    out.setdefault(a, (0.0, v * 100 if m[3] else v))
                elif a in POINT_STATS or not m[3]:
                    out.setdefault(a, (0.0, v))
                else:
                    out.setdefault(a, (v, 0.0))
    return out


_WORD_NUM = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10}


class Status:
    """One status.slk row."""
    __slots__ = ('id', 'name', 'level', 'duration', 'text', 'mods', 'stun', 'root', 'silence', 'no_attack', 'dot', 'hot', 'mot', 'reduce', 'immune', 'absorb', 'shield')

    def __init__(self, r):
        self.id, self.level, self.duration = int(r[0]), int(r[2] or 1), int(r[6] or 0)
        self.name, self.text = DATA.text(r[1]), plain(DATA.text(r[12]))
        t = self.text.lower()
        self.mods = stat_mods(self.text)
        self.stun = bool(re.search(r'\bstun(ned)?\b(?!-)|\bfrozen\b|\bsleep\b|unable to move or attack|can\'t move, attack', t)) and 'resistance' not in t
        self.root = self.stun or 'unable to move' in t or 'cannot move' in t
        self.silence = self.stun or 'silence' in t and 'resistance' not in t
        self.no_attack = self.stun or 'cannot attack' in t or 'not attack' in t
        self.immune = 'immune to all damage' in t or 'be damaged' in t or re.search(r'\bimmune to damage\b', t) is not None
        m = re.search(r'reduces (?:all )?damage(?: taken| received)? by ' + _NUM + '%', t)
        self.reduce = _f(m[1]) if m else 0.0
        proc = 'while attacking' in t or 'chance to' in t
        m = None if proc else re.search(
            r'(?:negates damage|withstands?|absorbs up to|blocks(?: damage)?) (?:' + _NUM + r'|(one|two|three|four|five|six|seven|eight|nine|ten)) (?:times|incoming attacks|attacks)', t)
        self.absorb = int(_f(m[1])) if m and m[1] else _WORD_NUM.get(m[2], 0) if m and m[2] else 0
        m = None if proc else re.search(r'(?:can )?absorbs? ' + _NUM + r' (?:points of )?damage', t)
        self.shield = int(_f(m[1])) if m else 0
        self.dot = self._periodic(t, r'(?:lose[sd]?|takes?|deals?|receives?|damage)\s+' + _NUM + r'(%?)(?: of current)?[a-z ]*?(?:hp|damage)?[a-z ]*? every ' + _NUM + ' sec') \
            or self._periodic(t, _NUM + r'(%?) (?:\w+ )?damage[a-z ]*? every ' + _NUM + ' sec')
        self.hot = self._periodic(t, r'recovers? ' + _NUM + r'(%?) hp[a-z0-9 ]*? every ' + _NUM + ' sec') \
            or self._periodic(t, r'recovers? hp by ' + _NUM + r'(%?)[a-z0-9 ]*? every ' + _NUM + ' sec') \
            or self._every_sec(t, r'recovers? (?:own )?hp by ' + _NUM + r'(%?)')
        self.mot = self._periodic(t, r'recovers? ' + _NUM + r'(%?) mp[a-z0-9 ]*? every ' + _NUM + ' sec') \
            or self._periodic(t, r'(?:recovers?|and) mp by ' + _NUM + r'(%?)[a-z0-9 ]*? every ' + _NUM + ' sec') \
            or self._every_sec(t, r'(?:recovers? (?:own )?|and )mp by ' + _NUM + r'(%?)')

    @staticmethod
    def _every_sec(t, pattern):
        if 'every second' not in t and 'every 1 sec' not in t:
            return None
        m = re.search(pattern, t)
        return (_f(m[1]), bool(m[2]), 1.0) if m else None

    @staticmethod
    def _periodic(t, pattern):
        """-> (amount, is percent, period in seconds)"""
        m = re.search(pattern, t)
        return (_f(m[1]), bool(m[2]), max(1.0, _f(m[3]))) if m else None


class Skill:
    __slots__ = ('id', 'name', 'level', 'profession', 'target', 'action_ms', 'cooldown', 'cast_ms', 'need_level', 'exp_cost', 'coin_cost',
                 'range', 'mp', 'text', 'passive', 'xp', 'phys', 'magic', 'flat', 'element', 'max_targets', 'area', 'heal', 'heal_max_pct',
                 'heal_attack_pct', 'maxhp_pct', 'maxmp_pct', 'curhp_pct', 'ignore_def', 'chance', 'mods', 'status_id', 'buff_ms', 'dash')

    def __init__(self, r):
        n = lambda k: int(r[k] or 0)
        self.id, self.name, self.level, self.profession, self.target = n(0), DATA.text(r[1]), n(2), n(3), n(5)
        self.action_ms, self.cooldown, self.cast_ms, self.need_level = n(18), n(19), n(21), n(22)
        self.exp_cost, self.coin_cost, self.mp = n(23), n(24), n(26)
        self.range = n(25) + 2.0      # tooltip metres are always range + 2
        raw = DATA.text(r[36])
        self.text = t = '' if raw.startswith('HP Recovery Level') else plain(raw)
        low = t.lower()
        self.passive, self.xp = 'passive skill' in low or low.startswith('passive'), 'xp skill' in low
        self.status_id = 0
        self.dash = self.target == TARGET_ENEMY and bool(re.search(r'\b(charge|leap|dash)\b', low))

        def num(p, default=0.0):
            m = re.search(p, low)
            return _f(next(g for g in m.groups() if g)) if m else default

        self.phys = num(_NUM + r'% (?:of )?(?:your |normal )*(?:physical (?:damage|attack|to\b))')
        self.magic = num(_NUM + r'% (?:of )?(?:your )?magic(?:al)? (?:damage|attack)')
        if re.search(r'(increas\w*|reduc\w*)[^.]*?(physical|magic(al)?) attack', low) and not re.search(r'deal|damage', low):
            self.phys = self.magic = 0.0
        self.flat = num(r'(?:plus|and|dealing|with|additional|deals)(?: an additional| up to)? ' + _NUM +
                        r'(?: bonus| hp)? ?(?:fire|ice|light|dark|poison|magic|physical)? ?damage|physical attack plus ' + _NUM + '|' + _NUM + ' bonus damage')
        if not self.phys and not self.magic:               # "deals 258% damage" does not say which kind: that of the class
            strength = num(r'\bdeal(?:s|ing) ' + _NUM + '% damage') or num(r'causes up to ' + _NUM + '% damage') / 2
            self.phys, self.magic = (0.0, strength) if self.profession >= 4 else (strength, 0.0)
        if self.id in UNTOLD:
            self.phys, self.magic, self.flat = (a + b * (self.level - 1) for a, b in UNTOLD[self.id])
        m = re.search(r'(fire|ice|light|dark) (?:damage|attack)', low)
        self.element = m[1] if m and (self.phys or self.magic or self.flat) else ''
        self.max_targets = int(num(r'up to ' + _NUM + r' (?:\w+ ){0,3}?(?:targets|enemies|foes|allies|players|friendly)', 1)) or 1
        if self.max_targets == 1 and re.search(r'nearby|in all directions|all enemies|enemies within|your enemies', low):
            self.max_targets = 8
        self.area = 0.0 if self.max_targets == 1 else max(5.0, self.range if self.target != TARGET_ENEMY else 5.0)
        self.heal = num(r'(?:recover\w*|heal\w*)(?: up to \d+ \w+ for| one ally by)? ' + _NUM + r'(?![\d.,]* ?%)(?: hp| allies)?', 0.0) if re.search(r'heal|recover', low) else 0.0
        m = re.search(r'for ' + _NUM + ' hp', low)
        if m:
            self.heal = _f(m[1])
        self.heal_max_pct = num(r'recover ' + _NUM + '% of max hp')
        self.heal_attack_pct = num(_NUM + r'% (?:of your )?light attack')
        self.maxhp_pct = num(_NUM + '% of your max hp')
        self.maxmp_pct = num(_NUM + '% of your max mp')
        self.curhp_pct = num(r"target's current hp by " + _NUM + '%')     # flat is then the cap
        self.ignore_def = 'ignoring their defense' in low
        self.chance = num(_NUM + '% chance to', 100.0)         # of the status; see below for buffs
        own_text = re.sub(r'\bwhen (?:[\w ]{0,20}?is )?attack(?:ed|ing)\b.*', '', t, flags=re.I)
        self.mods = stat_mods(own_text) if self.passive else {}
        m = re.search(r'(?:for|lasts for|duration:?) ' + _NUM + r' (sec|min|hour)', low)
        self.buff_ms = _ms(m[1], m[2]) if m else 0
        if self.id in NORMAL_ATTACKS:
            self.phys, self.flat, self.magic, self.text = 100.0, 0.0, 0.0, ''
            self.max_targets, self.area, self.passive, self.mods = 1, 0.0, False, {}
        if self.friendly and not self.damages:
            self.chance = 100.0            # "14% chance to slow attackers" is about what a shield does, not about getting it

    @property
    def damages(self):
        return bool(self.phys or self.magic or self.flat or self.maxhp_pct or self.maxmp_pct) and self.target not in (TARGET_FRIEND, TARGET_PARTY) and not self.heals

    @property
    def heals(self):
        return bool(self.heal or self.heal_max_pct or self.heal_attack_pct) and not (self.phys or self.magic)

    @property
    def friendly(self):
        return self.target in (TARGET_SELF, TARGET_FRIEND, TARGET_PARTY)


# What monsters' own skills do. Their tooltips are placeholders, so the strength is our own value: (physical %, magical %, element, area).
# Skill 86xx puts status 106xx on the target, as for the class skills (names and texts match: Stun, Freeze, Sleep, Poison ...).
MONSTER_BLOWS = {8601: (160, 0, '', 0), 8602: (160, 0, '', 0), 8603: (150, 0, '', 0), 8604: (150, 0, '', 0), 8605: (140, 0, '', 0),
                 8606: (0, 140, 'fire', 0), 8607: (0, 140, 'ice', 0), 8608: (0, 140, 'light', 0), 8609: (0, 140, 'dark', 0),
                 8610: (130, 0, '', 0), 8611: (130, 0, '', 0), 8612: (110, 0, '', 0), 8613: (0, 110, 'fire', 0), 8614: (0, 110, 'dark', 0),
                 8615: (130, 0, '', 6), 8616: (120, 0, '', 9), 8617: (130, 0, '', 6), 8618: (0, 120, 'fire', 6), 8619: (0, 120, 'ice', 6),
                 8620: (0, 120, 'light', 6), 8621: (0, 120, 'dark', 6), 8622: (110, 0, '', 6), **{i: (80, 0, '', 0) for i in range(8631, 8642)}, 8643: (80, 0, '', 0)}
BOSS_BLOWS = (8616, 8617, 8618, 8619, 8620, 8621, 8615)          # what a boss without a skill of its own gets, see combat.special
BOSS_CURSES = (8631, 8632, 8634, 8635, 8636, 8639, 8643)


class SkillBook:
    @cached_property
    def statuses(self):
        return cached('statuses_v6', DATA.sources('status'), lambda: {(s.id, s.level): s for s in map(Status, DATA.rows('status'))})

    @cached_property
    def _status_names(self):
        out = defaultdict(set)
        for (sid, _), s in self.statuses.items():
            out[s.name.strip().lower()].add(sid)
        return out

    @cached_property
    def skills(self):
        return cached('skills_v4', DATA.sources('status', 'skill'), self._parse)

    def _parse(self):
        out = {}
        for r in DATA.rows('skill'):
            s = Skill(r)
            guess = s.id + STATUS_OFFSET
            if 8000 <= s.id < 9000 and any((guess, l) in self.statuses for l in (s.level, 1)):
                s.status_id = guess
            elif 8000 <= s.id < 13000:
                same = [i for i in self._status_names.get(s.name.strip().lower(), ()) if i != s.id]
                s.status_id = min(same) if same else 0
            if s.status_id and not self._related(s):
                s.status_id = 0
            if s.id in MONSTER_BLOWS:
                s.phys, s.magic, s.element, s.area = MONSTER_BLOWS[s.id]
                s.flat, s.max_targets, s.chance, s.heal = 0.0, 8 if s.area else 1, 60, 0.0
                s.status_id = guess if (guess, 1) in self.statuses else 0
            out[s.id, s.level] = s
        known = {}                                        # the words of one level may fail the test below; a skill has one status
        for s in out.values():
            if s.status_id:
                known.setdefault(s.id, s.status_id)
        for s in out.values():
            if not s.status_id and s.id in known and s.text:
                s.status_id = known[s.id]
        return out

    def _related(self, s):
        """A status belongs to a skill only when the tooltip mentions what the status does."""
        st = self.status(s.status_id, s.level)
        if not st:
            return False
        words = lambda t: {w[:4] for w in re.findall('[a-z]{4,}', t.lower())} - {'incr', 'redu', 'dama', 'ever', 'skil', 'targ', 'your', 'from'}
        numbers = lambda t: set(re.findall(r'\d+', t))
        body = re.sub(r'(Cost: [\d,]+ MP|Cooldown: [\d.]+ \w+\.?|Range: \d+ meters)', '', s.text)
        own = s.status_id == s.id + STATUS_OFFSET
        return bool(not st.text and own or words(st.text) & words(body) or own and numbers(st.text) & numbers(body))

    def get(self, skill_id, level=1):
        s = self.skills.get((skill_id, level)) or self.skills.get((skill_id, 1))
        if s:
            return s
        return next((v for (i, _), v in self.skills.items() if i == skill_id), None)

    def status(self, status_id, level=1):
        return self.statuses.get((status_id, level)) or self.statuses.get((status_id, 1))

    def item_status(self, skill_or_status_id, level=1):
        """item.dat +0xA6 holds a skill id (e.g. 9564 -> status 11564); try direct status id then +2000."""
        return self.status(skill_or_status_id, level) or self.status(skill_or_status_id + STATUS_OFFSET, level)

    def pet_status(self, skill_id, level=1):
        """Pet skills < 1000 map to status id + 4000; 9000..9499 map to status id + 2000."""
        if skill_id < 1000:
            return self.status(skill_id + 4000, level)
        return self.status(skill_id + STATUS_OFFSET, level) or self.status(skill_id, level)

    @cached_property
    def by_profession(self):
        """profession -> {skill id: highest level} for learnable class skills"""
        out = defaultdict(dict)
        for (sid, lvl), s in self.skills.items():
            if 1 <= s.profession <= 6 and (8000 <= sid < 9000 or 12000 <= sid < 13000) and s.text and (sid, 1) in self.skills:
                out[s.profession][sid] = max(lvl, out[s.profession].get(sid, 0))
        return dict(out)


BOOK = SkillBook()
