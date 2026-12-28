"""Learning skills and spending attribute points."""
from . import attrs as A
from . import packets as P
from . import stats
from .bags import R_COMBINE, uses
from .handlers import on
from .skills import BOOK
from .wire import Writer

LEARNED, FORGOTTEN = 1, 2
CLASS_SKILLBOOKS = {
    44525: {1: 8034, 2: 8164, 3: 8266, 4: 8335, 5: 8433, 6: 12052},   # Luck Resistance
    59284: {1: 8026, 2: 8124, 3: 8223, 4: 8323, 5: 8425, 6: 12019},   # Master Skill - Sacred Armor
}
FIXED_SKILLBOOKS = {
    59273: (1, 8022), 59274: (2, 8121), 59275: (3, 8221), 59276: (4, 8322), 59277: (5, 8422), 59321: (6, 12020),
    59278: (1, 8025), 59279: (2, 8123), 59280: (3, 8222), 59281: (4, 8321), 59282: (5, 8426), 59322: (6, 12021),
    64256: (1, 8021), 64257: (2, 8120), 64258: (3, 8220), 64259: (4, 8320), 64260: (5, 8421), 64299: (6, 12033),
    64261: (0, 8501),                                                 # Skillbook of Stealth (all classes LV55+)
}
SKILLBOOK_PAGES = {64251: 64256, 64252: 64257, 64253: 64258, 64254: 64259, 64255: 64260, 64298: 64299}
CREATOR_FORCE = 44705                                                 # +5 Exalted Skill Points


@uses
def character_skillbook(world, p, it, info, target):
    """Character skillbooks (type 4), 20-page skillbook merges, and Force of the Creator (+5 Exalted Skill Points)."""
    if info.id == CREATOR_FORCE:
        if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
            return False
        world.events.add(p, A.FIELD_POINTS, 5)
        p.send(P.system_text('Gained 5 Exalted Skill Points.'))
        return True
    if info.id in SKILLBOOK_PAGES:
        if world.bags.count(p, info.id) < 20:
            p.send(P.system_text('You need 20 pages to combine this skillbook.'))
            return False
        out_id = SKILLBOOK_PAGES[info.id]
        if not world.bags.fits(p, [(out_id, 1)]):
            p.send(P.system_text('Your bag is full.'))
            return False
        world.bags.take(p, info.id, 20, R_COMBINE)
        world.bags.give_new(p, out_id, 1, R_COMBINE)
        return True
    if info.id in CLASS_SKILLBOOKS:
        sid = CLASS_SKILLBOOKS[info.id].get(p.profession)
        req_prof = p.profession
    elif info.id in FIXED_SKILLBOOKS:
        req_prof, sid = FIXED_SKILLBOOKS[info.id]
    else:
        return False
    if not sid or (req_prof and req_prof != p.profession):
        p.send(P.system_text('This skillbook is not for your class.'))
        return False
    s = BOOK.get(sid, 1)
    if s and p.level < s.need_level:
        p.send(P.system_text('This skill needs level %d.' % s.need_level))
        return False
    if sid in p.skills:
        p.send(P.system_text('You already know this skill.'))
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    set_skill(world, p, sid, 1)
    p.send(P.system_text('Learned skill: %s.' % (s.name if s else str(sid))))
    return True


def learned(p, op, skill_id, level, error=0):
    return Writer(11016, p.eid).u8(op).u8(error).u16(skill_id).u16(level).u32(0).u32(0).build()


def set_skill(world, p, skill_id, level):
    p.skills[skill_id] = level
    p.send(learned(p, LEARNED, skill_id, level))
    world.combat.changed(p)


def new_skills(world, p):
    for sid in stats.known_skills(p.profession, p.level):
        if sid not in p.skills and sid not in p.vars.get('merged', ()):          # merged: became an exalted skill
            set_skill(world, p, sid, 1)


def setup(world):
    world.listen('level', lambda p: new_skills(world, p))
    world.listen('login', lambda p: new_skills(world, p))
    world.listen('login', world.events.free_levels)


@on(11015)
def learn(world, p, pkt):
    """Skill window or trainer: raise one class skill by a level for experience and coins (skill.slk)."""
    skill_id = pkt.get('H', 0x0C)
    level = p.skills.get(skill_id, 0) + 1
    from .systems import guild_build
    if (skill_id, level) in guild_build.skills():
        return guild_build.learn(world, p, skill_id, level)
    s = BOOK.get(skill_id, level)
    if not s or s.profession != p.profession:
        return
    if p.level < s.need_level:
        return p.send(P.system_text('This skill needs level %d.' % s.need_level))
    if p.attrs.get(A.EXP, 0) < s.exp_cost or p.attrs.get(A.COINS, 0) < s.coin_cost:
        return p.send(P.system_text('Not enough experience or coins to learn this skill.'))
    from .systems.field_level import POINTS, raise_cost
    points, coins = raise_cost(skill_id, level)                  # exalted skills, zero for all others
    if p.attrs.get(POINTS, 0) < points or p.attrs.get(A.COINS, 0) < s.coin_cost + coins:
        return p.send(P.system_text('Raising this skill costs %d Exalted Skill Points and %d coins.' % (points, coins)))
    if points:
        world.events.add(p, POINTS, -points)
    world.events.add(p, A.EXP, -s.exp_cost)
    world.events.add(p, A.COINS, -s.coin_cost - coins)
    set_skill(world, p, skill_id, level)


@on(11005)
def spend_points(world, p, pkt):
    """5 x u16: strength, vitality, dexterity, intellect, spirit (sender 0x6AE400)."""
    want = pkt.get('5H', 0x0C)
    if not 0 < sum(want) <= p.attrs.get(A.FREE_POINTS, 0):
        return
    for a, n in zip((A.STR, A.VIT, A.DEX, A.INT, A.SPI), want):
        p.points[a] = p.points.get(a, 0) + n
    world.events.add(p, A.FREE_POINTS, -sum(want))
    world.combat.changed(p)
