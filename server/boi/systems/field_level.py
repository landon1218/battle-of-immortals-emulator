"""Exalted levels ("field level" in the client's code), exalted skills, the rebirth point.

Attributes: 209 exalted level, 210 exaltation, 211 exalted skill points, 212 exaltation needed for the next level (window ID_FRAME_Field, 0x5B1A70).
The window shows the row of the class table (sWarriorField.slk ...) for the level; columns by 0x59A910: 1 vitality, 2 spirit, 3 strength,
4 intellect, 5 dexterity, 6 crit, 7 / 8 hp / mp regeneration, 9 / 10 max hp / mp, 11 / 12 attack, 13 magic attack, 14 / 15 / 16 defence.

11039 (12) C>S  level-up button, enabled by the client when 210 >= 212 (0x596770)
11040 (16) C>S  learn an exalted skill: u32 skill @0C (0x597420, sent when the bar of the window is full); row of MergeFieldSkill.slk:
                skill, class, level, exalted level, exaltation, coins, old skills, their levels. "Your original skills will never be used again."
11041      S>C  u64 exaltation gained, u64 new amount (0x7022xx)
11012 (12) C>S  NPC function 6 "Rebirth"
1365  (12) C>S  Accept of the "exalted sprint" window (CDlg_ID_FRAME_Fieldlevel_Sprint)

A character becomes exalted with quest 298 ("be qualified for Exaltation"). Own values: what a level needs is PetFieldExp.slk (the client
has no table for characters), exaltation per monster, one exalted point per level, what raising an exalted skill costs, the sprint."""
import logging
from functools import cache

from .. import attrs as A
from .. import npcs, stats
from ..chat import command_, who
from ..data import DATA
from ..handlers import on
from ..skills import BOOK
from ..social import text
from ..training import FORGOTTEN, learned, set_skill
from ..wire import Writer

log = logging.getLogger('field')
POINTS, NEXT = 211, 212
EXALT_QUEST, MIN_LEVEL, MAX_FIELD = 298, 120, 60             # "Can be upgraded to Exalted LV60 at most", tooltip of the button
MONSTER_LEVEL, MONSTER_SHARE = 120, 1.0        # monsters from this level on give this share of their experience as exaltation
SPRINT_GAP, SPRINT_DAYS, SPRINT_BONUS = 10, 7, 1.0      # exalted levels behind the best of the server, how long, extra exaltation
TABLES = {1: 'sWarriorField', 2: 'sKnightField', 3: 'sRobberField', 4: 'sTaoistField', 5: 'sPriestField', 6: 'sSummonerField'}
COLUMNS = {1: A.VIT, 2: A.SPI, 3: A.STR, 4: A.INT, 5: A.DEX, 6: A.CRIT, 7: A.HP_REGEN, 8: A.MP_REGEN, 9: A.MAX_HP, 10: A.MAX_MP, 11: A.ATK_MIN,
           12: A.ATK_MAX, 13: A.MAGIC_ATK, 14: A.DEF, 15: A.MAGIC_DEF, 16: A.HOLY_DEF}
LEARN, REBIRTH = 95, 6                         # NPC functions


@cache
def table(profession):
    """exalted level -> [(attribute, percent, flat)]"""
    return {int(r[0]): [(a, 0, int(r[c])) for c, a in COLUMNS.items() if int(r[c])] for r in DATA.rows(TABLES[profession])}


@cache
def costs():
    return {int(r[0]): int(r[1]) for r in DATA.rows('PetFieldExp')}


def need(level):
    """Exaltation for the step from this level to the next."""
    return costs().get(level + 1, max(costs().values()))


@cache
def merges():
    """exalted skill -> (class, level, exalted level, exaltation, coins, [(old skill, level)])"""
    ints = lambda s: [int(x) for x in str(s).split(';') if x]
    return {int(r[0]): (*map(int, r[1:6]), list(zip(ints(r[6]), ints(r[7])))) for r in DATA.rows('MergeFieldSkill')}


def bonuses(p):
    return table(p.profession).get(min(p.field_level, MAX_FIELD), []) if p.field_level and p.profession in TABLES else []


stats.SOURCES.append(bonuses)


def set_level(world, p, level):
    p.attrs[A.FIELD_LEVEL] = max(0, min(MAX_FIELD, level))
    p.attrs[NEXT] = need(p.field_level) if p.field_level else 0
    p.attrs.setdefault(A.FIELD_EXP, 0)
    p.attrs.setdefault(POINTS, 0)
    show = {k: p.attrs[k] for k in (A.FIELD_LEVEL, A.FIELD_EXP, POINTS, NEXT)}
    world.combat.changed(p)
    from .. import packets as P
    p.map.broadcast(p, P.attributes(p.eid, show))
    world.emit('field_level', p)


def exalt(world, p):
    """The step from an ordinary to an exalted character."""
    if not p.field_level and p.level >= MIN_LEVEL:
        set_level(world, p, 1)
        text(p, 'You have become Exalted!')
        return True
    return False


def gain(world, p, amount):
    """Exaltation from monsters, quests, packs. Only for exalted characters."""
    amount = int(amount)
    if amount <= 0 or not p.field_level:
        return 0
    if (p.vars.get('sprint') or 0) > world_day():
        amount = int(amount * (1 + SPRINT_BONUS))
    p.attrs[A.FIELD_EXP] = p.attrs.get(A.FIELD_EXP, 0) + amount
    p.send(Writer(11041, p.eid).u64(amount).u64(p.attrs[A.FIELD_EXP]).build())
    return amount


def world_day():
    import datetime
    return datetime.date.today().toordinal()


def killed(world, p, mo):
    if p.field_level and mo.level >= MONSTER_LEVEL and mo.row.fights:
        gain(world, p, mo.row.exp * MONSTER_SHARE)


def quest_done(world, p, q):
    if q.id == EXALT_QUEST:
        exalt(world, p)
    gain(world, p, q.field_exp)


def login(world, p):
    if p.field_level:
        p.attrs[NEXT] = need(p.field_level)
    if behind(world, p) >= SPRINT_GAP and (p.vars.get('sprint') or 0) <= world_day() and p.field_level:
        text(p, 'Your Exalted level is far behind the best of the realm. Accept the sprint in the Exalted window for double Exaltation.')


def behind(world, p):
    best = max((v for _, _, _, a, _, _ in world.rankings.everyone() if (v := a.get(A.FIELD_LEVEL, 0))), default=0)
    return best - p.field_level


@on(11039)
def level_up(world, p, pkt):
    lvl = p.field_level
    if not lvl or lvl >= MAX_FIELD or p.attrs.get(A.FIELD_EXP, 0) < need(lvl):
        return
    p.attrs[A.FIELD_EXP] -= need(lvl)
    p.attrs[POINTS] = p.attrs.get(POINTS, 0) + 1
    set_level(world, p, lvl + 1)
    p.hp, p.mp = p.max_hp, p.max_mp
    log.info('%s is now exalted level %d', p.name, p.field_level)


@on(11040)
def learn(world, p, pkt):
    sid = pkt.get('I', 0x0C)
    row = merges().get(sid)
    if not row or row[0] != p.profession or p.skills.get(sid):
        return
    _, level, field, exaltation, coins, old = row
    if p.level < level or p.field_level < field:
        return text(p, 'You need Exalted level %d to learn this skill.' % field)
    if any(p.skills.get(o, 0) < l for o, l in old):
        return text(p, 'Your original skills are not high enough: ' + ', '.join('%s LV%d' % (BOOK.get(o, 1).name, l) for o, l in old))
    if p.attrs.get(A.FIELD_EXP, 0) < exaltation or p.attrs.get(A.COINS, 0) < coins:
        return text(p, 'Not enough Exaltation or coins to learn this skill.')
    world.events.add(p, A.FIELD_EXP, -exaltation)
    world.events.add(p, A.COINS, -coins)
    for o, _ in old:
        forget(world, p, o)
    set_skill(world, p, sid, 1)
    log.info('%s learned %s', p.name, BOOK.get(sid, 1).name)


def forget(world, p, sid):
    level = p.skills.pop(sid, 0)
    if level:
        p.vars.setdefault('merged', []).append(sid)              # training.new_skills must not give it back
        p.send(learned(p, FORGOTTEN, sid, level))
        s = BOOK.get(sid, level)
        if s and s.passive:
            world.combat.changed(p)


def raise_cost(sid, level):
    """(exalted skill points, coins) for level 2-10 of an exalted skill; skill.slk has zeros there. Own rule."""
    row = merges().get(sid)
    return (1, row[4] * level // 10) if row and level > 1 else (0, 0)


@on(1365)
def sprint(world, p, pkt):
    if p.field_level and behind(world, p) >= SPRINT_GAP and (p.vars.get('sprint') or 0) <= world_day():
        p.vars['sprint'] = world_day() + SPRINT_DAYS
        text(p, 'Exalted sprint: double Exaltation for %d days.' % SPRINT_DAYS)
    else:
        text(p, 'The sprint is for Exalted characters at least %d levels behind the best of the realm.' % SPRINT_GAP)


@on(11012)
def rebirth(world, p, pkt):
    """The NPC the player stands at becomes the place where they revive when a map has no graveyard, and after "leave the dungeon"."""
    near = min(p.map.npcs.values(), key=p.distance, default=None)
    if near and p.distance(near) <= npcs.RANGE and p.map.key is None:
        p.vars['rebirth'] = [p.map_id, p.x, p.y]
        text(p, 'Your rebirth point is now here.')


def services(npc):
    t = npc.row_title.lower()
    return ([LEARN] if t.startswith('skill trainer') else []) + ([REBIRTH] if 'remedy trader' in t or 'healer' in t else [])


@command_('exalt', 'exalt [LEVEL] [EXALTATION]')
def _exalt(world, p, args, say):
    if p.level < MIN_LEVEL:
        return say('Exaltation starts at level %d (.level 120).' % MIN_LEVEL)
    set_level(world, p, int(args[0]) if args else max(1, p.field_level))
    if len(args) > 1:
        gain(world, p, int(args[1]))


class Field:
    """world.field: for the other systems."""

    def __init__(self, world):
        self.world = world

    def gain(self, p, amount):
        return gain(self.world, p, amount)

    def exalt(self, p):
        return exalt(self.world, p)


def setup(world):
    world.field = Field(world)
    world.listen('kill', lambda p, mo: killed(world, p, mo))
    world.listen('quest', lambda p, q: quest_done(world, p, q))
    world.listen('login', lambda p: login(world, p))
    if services not in npcs.EXTRA_FUNCTIONS:
        npcs.EXTRA_FUNCTIONS.append(services)
