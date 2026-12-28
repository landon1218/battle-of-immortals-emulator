"""Relics and Artifacts ("magic weapon" in the client): owning, equipping, refining, their skills.

MagicWeapon.slk: 0 id, 1 name, 2 column of MagicWeaponExp.slk, 3 highest level, 4 character level, 6 / 7 materials and counts per step, 8 "steps;minutes",
9 / 10 skills and first levels, 18 1 = Artifact, 19 Relics it is made of. MagicWeaponExp.slk: level -> minutes of refining for the next level.
Record (0x7CF420): u32 relic, u8 level, u32 minutes refined, u8.
18007 u8 n + n records    18008 one new record    18009 one changed record    18010 {u32 player, u32 relic} wears    18011 {u32 player} takes off
18012 {u32 relic} refining runs    18013 stopped    18014 {u32 relic} gone    18015 stop, nothing refining    (handler 0x7D1940)
18002 {u32} equip   18003 take off   18004 {u32} refine   18005 {u32} stop   18016 {u32} compose an Artifact   18018 {u32} take it apart
18020 {u32 player} comes with 13527; the See window has no parser for 18021, it takes the relic from 13528 (0x882230).
Players near see it through the u32 at +34 of the player block (0x6E8358).

A relic skill 93xx shows status 113xx: "Passive Skill" ones all the time, "Active Skill" ones when cast from the special skill slot, "Trigger Skill"
ones on a blow. The numbers come from the texts of skill.slk (column 33) and status.slk. Dying takes the relic off (tooltip)."""
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import packets as P
from .. import stats
from ..bags import R_COMBINE, uses
from ..chat import command_
from ..combat import ACTIONS, BOTH, skill_packet, status_packet
from ..data import DATA
from ..entities import Buff, Monster, Player
from ..handlers import on
from ..skills import BOOK, STATUS_OFFSET, plain
from ..social import text
from ..wire import Writer

RESIST = (A.STUN_RES, A.FREEZE_RES, A.SILENCE_RES, A.SLEEP_RES)
WORDS = {'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6}
QUEST_RELICS = {1341: 11006}                   # Quest-trump-1341.s: "You've acquired the [Relic] -- Mastership!"
ITEM_RELICS = {44059: 11025}                   # item whose text names no relic; "Wrath of the Earth" is taken as Earth Fury
# not in the client, own values
FOREVER = 30 * 86400.0                         # how long a passive status is announced
TRIGGER_CHANCE = 10.0                          # percent per blow, then the cooldown of the "(Damage)" skill
SONG_LEVEL = 35                                # Siren's Call gives its EXP x character level / this ("the higher your level, the better")
SWAP = 6.0                                     # seconds between changes, the client blocks its own list as long (0x7D1940)


def ints(s):
    return [int(i) for i in str(s).split(';') if i.strip().lstrip('-').isdigit()]


@cache
def relics():
    out = {}
    for r in DATA.rows('MagicWeapon'):
        steps = ints(r[8])
        out[int(r[0])] = {'name': DATA.text(r[1]).strip(), 'column': int(r[2]), 'most': int(r[3]), 'level': int(r[4]),
                          'materials': [(i, n) for i, n in zip(ints(r[6]), ints(r[7])) if i and n], 'minutes': steps[1] if len(steps) > 1 else 0,
                          'skills': [i for i in ints(r[9]) if i], 'artifact': int(r[18] or 0) == 1, 'parts': [i for i in ints(r[19]) if i]}
    return out


@cache
def minutes():
    return {int(r[0]): [int(v) for v in r[1:6]] for r in DATA.rows('MagicWeaponExp')}


def needed(relic, level):
    row = minutes().get(level)
    return row[relics()[relic]['column'] - 1] if row else 0


@cache
def skill_text(skill, level):
    return next((plain(DATA.text(r[33])) for r in DATA.rows('skill') if int(r[0]) == skill and int(r[2]) == level), '')


def state(p):
    return p.vars.setdefault('relics', {'own': {}, 'worn': 0, 'refining': 0})


def own(p):
    return state(p)['own']


def level_of(p, relic):
    """An Artifact is as strong as the weakest Relic inside it."""
    r = relics()[relic]
    if r['artifact']:
        return max(1, min((own(p).get(str(i), [1])[0] for i in r['parts']), default=1))
    return own(p).get(str(relic), [1])[0]


def locked(p, relic):
    """Already combined into an Artifact."""
    return any(relic in relics()[int(a)]['parts'] for a in own(p))


def record(w, p, relic):
    return w.u32(relic).u8(level_of(p, relic)).u32(own(p).get(str(relic), [1, 0])[1]).u8(0)


def show_all(p):
    w = Writer(18007).u8(len(own(p)))
    for i in own(p):
        record(w, p, int(i))
    p.send(w.build())


def give(world, p, relic, level=1):
    if relic not in relics() or str(relic) in own(p):
        return False
    own(p)[str(relic)] = [level, 0]
    p.send(record(Writer(18008), p, relic).build())
    text(p, 'You received the Relic %s.' % relics()[relic]['name'])
    return True


# -- wearing
def passive(skill, level):
    return skill_text(skill, level).startswith(('Passive', 'Increases Character'))


def status_mods(st):
    """What status texts say that skills.stat_mods does not catch."""
    mods, t = dict(st.mods), st.text.lower()
    m = re.search(r'stun, freeze, silence,? and sleep resistance by (\d+)%', t)
    if m:
        mods.update({a: (0.0, float(m[1])) for a in RESIST})
    m = re.search(r'increases speed by (\d+)%', t)
    if m:
        mods[A.SPEED] = (float(m[1]), 0.0)
    m = re.search(r'grants (\d+)% increase to magic defense', t)
    if m:
        mods[A.MAGIC_DEF] = (float(m[1]), 0.0)
    m = re.search(r'all elemental penetration by (\d+)%', t)
    if m:
        mods.update({a: (0.0, float(m[1]) * 100) for a in (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)})
    m = re.search(r'sacred armor by (\d+)%', t)                     # chance to take no Holy Strike; counts as holy defence
    if m:
        mods[A.HOLY_DEF] = (0.0, float(m[1]))
    return mods


def charges(st):
    m = re.search(r'(?:withstand|blocks) (\w+) attacks?', st.text.lower())
    return (int(m[1]) if m[1].isdigit() else WORDS.get(m[1], 1)) if m else 0


def put_status(world, e, source, sid, level, seconds=None):
    st = BOOK.status(sid, level)
    if not st:
        return
    ms = int(FOREVER * 1000) if seconds is None and not st.duration else int((seconds or st.duration / 1000) * 1000)
    if st.stun or st.root or st.dot:
        return world.combat.add_status(e, source, st, ms)
    b = Buff(sid, st.level, time.monotonic() + ms / 1000, source.eid, status_mods(st))
    b.charges, b.shield = max(st.absorb, charges(st)), st.shield
    e.buffs[sid] = b
    e.map.broadcast(e, status_packet(e, source.eid, sid, st.level, 0, 0, ms))
    world.combat.changed(e)


def cleanse(world, e):
    for sid, b in list(e.buffs.items()):
        st = BOOK.status(sid, b.level)
        if st and (st.stun or st.root or st.silence or st.no_attack or st.dot):
            world.combat.remove_status(e, sid)


def put_on(world, p, relic):
    r, level = relics()[relic], level_of(p, relic)
    state(p)['worn'] = p.relic = relic
    p.relic_level = level
    p.map.broadcast(p, Writer(18010).u32(p.eid).u32(relic).build())
    for s in r['skills']:
        if passive(s, 1):
            put_status(world, p, p, s + STATUS_OFFSET, level)


def take_off(world, p):
    relic = state(p)['worn']
    if not relic:
        return
    for s in relics()[relic]['skills']:
        world.combat.remove_status(p, s + STATUS_OFFSET)
    state(p)['worn'] = p.relic = 0
    p.map.broadcast(p, Writer(18011).u32(p.eid).build())


@on(18002)
def equip(world, p, pkt):
    relic = pkt.get('I', 0x0C)
    now = time.monotonic()
    if str(relic) not in own(p) or p.dead or now < getattr(p, 'relic_swap', 0) - .5:
        return
    if locked(p, relic):
        return text(p, 'Already combined into Artifact, can not be equipped!')
    if p.level < relics()[relic]['level']:
        return text(p, 'You need to be level %d to equip this Relic.' % relics()[relic]['level'])
    p.relic_swap = now + SWAP
    take_off(world, p)
    put_on(world, p, relic)


@on(18003)
def unequip(world, p, pkt):
    take_off(world, p)


@on(18020)
def look(world, p, pkt):
    """Sent along with 13527, whose answer already holds the relic."""


# -- refining
def pay_step(world, p, relic):
    need = relics()[relic]['materials']
    if any(world.bags.count(p, i) < n for i, n in need):
        return False
    for i, n in need:
        world.bags.take(p, i, n, R_COMBINE)
    return True


def stop(world, p):
    if state(p)['refining']:
        state(p)['refining'] = 0
        p.send(Writer(18013).build())


@on(18004)
def refine(world, p, pkt):
    relic = pkt.get('I', 0x0C)
    if str(relic) not in own(p) or state(p)['refining']:
        return
    r, level = relics()[relic], level_of(p, relic)
    if locked(p, relic) or r['artifact']:
        return text(p, 'Already combined into Artifact, can not be refined')
    if level >= r['most'] or not r['materials']:
        return text(p, 'This Relic cannot be refined further.')
    if not state(p).get('paid') and not pay_step(world, p, relic):
        return text(p, 'You do not have enough materials to refine this Relic.')
    state(p).update(refining=relic, paid=state(p).get('paid') or r['minutes'])
    p.send(Writer(18012).u32(relic).build())


@on(18005)
def stop_refining(world, p, pkt):
    stop(world, p)


def minute(world, p):
    """One minute of refining, and the EXP of Siren's Call."""
    s = state(p)
    relic = s['refining']
    if relic:
        it = own(p)[str(relic)]
        it[1] += 1
        s['paid'] = s.get('paid', 0) - 1
        up = it[1] >= needed(relic, it[0])
        if up:
            it[0], it[1] = it[0] + 1, 0
            text(p, '%s reached level %d.' % (relics()[relic]['name'], it[0]))
            p.send(record(Writer(18009), p, relic).build())
            if s['worn'] == relic or relics().get(s['worn'], {}).get('artifact'):
                put_on(world, p, s['worn'])
        if it[0] >= relics()[relic]['most']:
            s['paid'] = 0
            stop(world, p)
        elif s['paid'] <= 0:
            s['paid'] = relics()[relic]['minutes'] if pay_step(world, p, relic) else 0
            if not s['paid']:
                stop(world, p)
        if up and s['refining']:
            p.send(Writer(18012).u32(relic).build())
    b = p.buffs.get(9302 + STATUS_OFFSET)
    m = b and re.search(r'extra (\d+) EXP', BOOK.status(b.id, b.level).text)
    if m and not p.dead:
        world.events.gain_exp(p, int(m[1]) * max(1.0, p.level / SONG_LEVEL))


# -- Artifacts
@on(18016)
def compose(world, p, pkt):
    relic = pkt.get('I', 0x0C)
    r = relics().get(relic)
    if not r or not r['artifact'] or str(relic) in own(p):
        return
    if any(str(i) not in own(p) or own(p)[str(i)][0] < relics()[i]['most'] or locked(p, i) for i in r['parts']):
        return text(p, 'All of these Relics must be refined to their highest level: %s.' % ', '.join(relics()[i]['name'] for i in r['parts']))
    if state(p)['worn'] in r['parts']:
        take_off(world, p)
    if state(p)['refining'] in r['parts']:
        stop(world, p)
    give(world, p, relic)
    show_all(p)


@on(18018)
def analyze(world, p, pkt):
    relic = pkt.get('I', 0x0C)
    if str(relic) not in own(p) or not relics()[relic]['artifact']:
        return
    if state(p)['worn'] == relic:
        take_off(world, p)
    del own(p)[str(relic)]
    p.send(Writer(18014).u32(relic).build())
    show_all(p)


# -- skills
def cast(skill):
    """An active relic skill; combat.ACTIONS calls it once to ask and once to do."""
    def fn(world, p, go):
        relic, now = state(p)['worn'], time.monotonic()
        if not relic or skill not in relics()[relic]['skills'] or now < p.cooldowns.get(skill, 0) - .15:
            return False
        level = level_of(p, relic)
        s, t = BOOK.get(skill, level), skill_text(skill, level).lower()
        if not go:
            return True
        p.cooldowns[skill] = now + s.cooldown / 1000
        m = re.search(r'(?:from|up to) (\d+) (?:nearby )?friendly', t)
        who = [p]
        if m:
            mates = set(p.team.members) if p.team else set()
            who += [q for q in p.map.players.values() if q in mates and q is not p and not q.dead and p.distance(q) < 15][:int(m[1]) - 1]
        for e in who:
            if 'remove' in t:
                cleanse(world, e)
            if skill == 9353:                                       # Ice Purity shows status 11354
                put_status(world, e, p, 11354, level)
            elif skill == 9318:
                put_status(world, p.last_target if isinstance(p.last_target, Player) and not p.last_target.dead else p, p, 11318, level, 5)
            else:
                put_status(world, e, p, skill + STATUS_OFFSET, level)
                if skill == 9344:                                   # Purified Heart has a second status with the defence
                    put_status(world, e, p, 11347, level)
        return True
    return fn


def trigger(world, a, t, dmg):
    """'Has a chance to deal 9000 Fire Damage to nearby targets, and also inflict a burn effect.'"""
    if not isinstance(a, Player) or not getattr(a, 'relic', 0) or a.dead or dmg <= 0 or getattr(a, 'relic_busy', False):
        return
    level = level_of(a, a.relic)
    for skill in relics()[a.relic]['skills']:
        words = skill_text(skill, level)
        if not words.startswith(('Trigger', 'Attack 10')):
            continue
        s, now = BOOK.get({9345: 9348}.get(skill, skill + 1), level), time.monotonic()
        if now < a.cooldowns.get(s.id, 0) or random.random() * 100 >= TRIGGER_CHANCE:
            continue
        a.cooldowns[s.id] = now + s.cooldown / 1000
        flat, pct = re.search(r'deal ([\d,]+) \w+ damage', words.lower()), re.search(r'(\d+)% (?:normal damage|of your attack)', words.lower())
        power = int(flat[1].replace(',', '')) if flat else max(a.attrs.get(A.ATK_MAX, 0), a.attrs.get(A.MAGIC_ATK, 0)) * int(pct[1]) // 100 if pct else 0
        near = [e for e in [*a.map.monsters.values(), *a.map.players.values(), *a.map.pets.values()]
                if not e.dead and e.hp > 0 and world.combat.hostile(a, e) and t.distance(e) <= 7][:10]
        hits = []
        a.relic_busy = True
        try:
            for e in near:
                e.hp = max(world.combat.floor(a, e), e.hp - power)
                hits.append((e, power, 0))
            a.map.broadcast(a, skill_packet(a, s, BOTH, hits))
            for e in near:
                world.combat.provoke(a, e, max(1, power))
                if e.hp <= 0:
                    world.combat.kill(a, e)
                elif skill != 9355:
                    st = BOOK.status({9345: 11348}.get(skill, skill + STATUS_OFFSET + 1), level)
                    if st:
                        put_status(world, e, a, st.id, level)
        finally:
            a.relic_busy = False


# -- how one gets them
@cache
def granting():
    """item -> (relic, items needed)"""
    out = {i: (r, 1) for i, r in ITEM_RELICS.items()}
    names = {r['name'].lower(): i for i, r in relics().items() if not r['name'].startswith('Test')}
    for info in DATA.item_infos.values():
        d = plain(info.desc)
        if info.type != 4 or not re.search(r'[Rr]elic|Obtains:', d) or not re.search('[Rr]ight-click', d) or 'Material for' in d:
            continue
        m = re.search(r'Combine (\d+) pieces into a relic \[(.+?)\]', d)
        if m:
            out[info.id] = names[m[2].lower()], int(m[1])
            continue
        m = re.search(r'acquire relic \[(.+?)\]|Obtains: ([^.]+?)\. Right', d)
        name = (m[1] or m[2] if m else info.name).strip().lower()
        if name in names:
            out[info.id] = names[name], 1
    return out


@uses
def relic_item(world, p, it, info, target):
    relic, n = granting().get(info.id, (0, 0))
    if not relic:
        return False
    if str(relic) in own(p):
        text(p, 'You already own this Relic.')
        return False
    if world.bags.count(p, info.id) < n:
        text(p, 'You need %d of these.' % n)
        return False
    world.bags.take(p, info.id, n, R_COMBINE)
    return give(world, p, relic)


@command_('relic', 'relic ID [LEVEL]   (11001-11028)')
def _relic(world, p, args, say):
    relic, level = int(args[0]), int(args[1]) if len(args) > 1 else 1
    if relic not in relics():
        return say(', '.join('%d %s' % (i, r['name']) for i, r in relics().items() if not r['name'].startswith('Test')))
    level = max(1, min(relics()[relic]['most'], level))
    if not give(world, p, relic, level):
        own(p)[str(relic)] = [level, 0]
        p.send(record(Writer(18009), p, relic).build())


def setup(world):
    for r in relics().values():
        for s in r['skills']:
            if skill_text(s, 1).startswith('Active'):
                ACTIONS[s] = cast(s)
                for level in range(1, 11):                          # 9303 holds its five minutes of effect where others hold the cast time
                    if (row := BOOK.skills.get((s, level))):
                        row.cast_ms = 0
    last = [time.monotonic()]

    def tick(now):
        if now - last[0] >= 60:
            last[0] = now
            for p in list(world.players.values()):
                if p.ready and 'relics' in p.vars:
                    minute(world, p)

    def login(p):
        if 'relics' not in p.vars:
            return
        show_all(p)
        if state(p)['worn']:
            put_on(world, p, state(p)['worn'])
        if state(p)['refining']:
            p.send(Writer(18012).u32(state(p)['refining']).build())

    world.listen('tick', tick)
    world.listen('login', login)
    world.listen('death', lambda p, killer: take_off(world, p))
    world.listen('blow', lambda a, b, dmg: trigger(world, a, b, dmg))
    world.listen('quest', lambda p, q: q.id in QUEST_RELICS and give(world, p, QUEST_RELICS[q.id]))
