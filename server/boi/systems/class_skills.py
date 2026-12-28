"""Class skills whose tooltip needs more than the general rules of skills.py. Numbers are read from the tooltips; where a text gives
none ("a chance", "heavy damage", "moves you forward") the value is our own and stands here."""
import random
import re
import time

from .. import attrs as A
from ..chat import command_
from .. import combat, gear
from .. import packets as P
from ..combat import BOTH, MISS, skill_packet, status_packet
from ..entities import Monster, Player
from ..skills import BOOK
from ..wire import Writer

COUNTER_CHANCE = .3          # "Attackers have a chance to take damage"
SHURA = 260                  # % physical attack, "heavy damage"
BLINK = 9.0                  # world units of Telekinesis
SACRED = [i for ids in BOOK.by_profession.values() for i in ids if BOOK.get(i, 10) and BOOK.get(i, 10).name.strip() == 'Sacred Armor']


def number(s, pattern, default=0.0):
    m = re.search(pattern, s.text)
    return float(m[1].replace(',', '')) if m else default


def around(world, p, x, y, reach, most):
    m = p.map
    near = [e for e in [*m.monsters.values(), *m.players.values(), *m.pets.values()] if not e.dead and e.hp > 0 and world.combat.hostile(p, e)
            and (e.x - x) ** 2 + (e.y - y) ** 2 <= reach ** 2]
    return sorted(near, key=lambda e: (e.x - x) ** 2 + (e.y - y) ** 2)[:most]


def strike(world, p, s, hits):
    """Show and settle damage worked out here. hits: [(target, damage, kind)]"""
    c, done = world.combat, []
    for e, dmg, kind in hits:
        dmg = max(0, int(dmg))
        e.hp = max(c.floor(p, e), e.hp - dmg)
        done.append((e, dmg, kind))
    p.map.broadcast(p, skill_packet(p, s, BOTH, done))
    for e, dmg, kind in done:
        world.emit('blow', p, e, dmg)
        c.provoke(p, e, max(1, dmg))
        if e.hp <= 0:
            c.kill(p, e)


def show(p, s, who=()):
    p.map.broadcast(p, skill_packet(p, s, BOTH, [(e, 0, 0) for e in who]))


def status(world, p, e, status_id, level, seconds=None):
    st = BOOK.status(status_id, level)
    if st:
        world.combat.add_status(e, p, st, None if seconds is None else int(seconds * 1000))


def friends(world, p, s, n):
    return [e for e in world.combat.allies(p, None, type('S', (), {'max_targets': n, 'area': 15.0, 'range': 15.0}))][:n]


# -- Berzerker
def blade_shield(world, p, t, s):
    show(p, s)
    status(world, p, p, 10025, s.level, number(s, r'Duration: ([\d.]+)', 10))
    if 10025 in p.buffs:
        p.buffs[10025].charges = int(number(s, r'up to (\d+) attacks', 12))


# -- Champion
def challenge(world, p, t, s):
    dmg = p.attrs.get(A.DEF, 0) * number(s, r'equal to ([\d.]+)%') / 100
    foes = around(world, p, p.x, p.y, 15.0, 20)
    strike(world, p, s, [(e, dmg, 0) for e in foes])
    for e in foes:
        if isinstance(e, Monster) and not e.dead:                # "Attracts monster attacks"
            e.hate[p.eid] = max(e.hate.values(), default=0) + 1
            status(world, p, e, 10105, s.level)


# -- Slayer
def shadow_ward(world, p, t, s):
    show(p, s)
    status(world, p, p, combat.SHADOW_WARD, s.level, number(s, r'for ([\d.]+) sec', 3))


def soul_burn(world, p, t, s):
    if t is None or t.dead or not world.combat.hostile(p, t):
        return
    drained = min(t.mp, int(number(s, r'draining ([\d,]+) MP', 1500)))
    t.mp -= drained
    if isinstance(t, Player):
        t.send(P.attributes(t.eid, {A.MP: t.mp}))
    strike(world, p, s, [(t, drained, 0)])


# -- Magus
def telekinesis(world, p, t, s):
    show(p, s)
    for k in range(int(BLINK), 0, -1):                              # the farthest free spot ahead
        x, y = p.x + p.dx * k, p.y + p.dy * k
        if p.map.grid.free(x, y):
            p.x, p.y = x, y
            break
    p.map.moves[p.eid] = P.place(p)
    for pkt in P.positions([P.place(p)]):
        p.send(pkt)


def magic_aura(world, p, t, s):
    show(p, s)
    status(world, p, p, 10322, s.level, number(s, r'for ([\d.]+) sec', 4))


def soak(t, dmg):
    """Magic Aura: "The shield absorbs 1 point of damage at the cost of 1 MP"."""
    if 10322 not in t.buffs or t.mp <= 0:
        return dmg
    used = min(int(dmg), t.mp)
    t.mp -= used
    if isinstance(t, Player):
        t.send(P.attributes(t.eid, {A.MP: t.mp}))
    return dmg - used


# -- Heretic
def revive(world, p, t, s):
    if not isinstance(t, Player) or not t.dead or t.map is not p.map or p.distance(t) > s.range + 3 or world.combat.hostile(p, t):
        return world.combat.fail(p, s, combat.E_CANNOT)
    show(p, s, [t])
    world.combat.revive(t, t.x, t.y)
    t.hp = min(t.max_hp, int(t.max_hp * number(s, r'([\d.]+)% Max HP') / 100 + number(s, r'additional ([\d,]+) HP')))
    t.mp = min(t.max_mp, max(t.mp, int(t.max_mp * number(s, r'([\d.]+)% Max MP') / 100)))
    t.map.broadcast(t, P.attributes(t.eid, {A.HP: t.hp, A.MP: t.mp}))
    t.send(Writer(18604, t.eid).u32(t.eid).build())                 # closes the death window


# -- Summoner
def shura(world, p, t, s):
    if t is None:
        return
    c = world.combat
    s.phys, s.max_targets = SHURA, 10
    hits = [(e, *c.hit(p, e, s)) for e in around(world, p, t.x, t.y, 10.0, 10)]
    strike(world, p, s, hits)
    slow = next((i for i in sorted(BOOK._status_names.get('reduce attack speed', ()))), 10633)
    for e, _, kind in hits:
        if not kind & MISS and not e.dead:
            status(world, p, e, slow, 1, 15)


def purify(world, p, t, s):
    who = friends(world, p, s, 3)
    show(p, s, who)
    for e in who:
        for sid, b in list(e.buffs.items()):
            st = BOOK.status(b.id, b.level)
            if b.source != e.eid and st and (st.stun or st.root or st.silence or st.dot or any(pct < 0 or flat < 0 for pct, flat in st.mods.values())):
                world.combat.remove_status(e, sid)


def aura(world, p, t, s):
    """Nebula, Endless Nightmare: a cursed place that lasts; everyone inside carries the status."""
    x, y = (t.x, t.y) if t is not None else (p.x, p.y)
    show(p, s)
    lasts = number(s, r'aura lasts for ([\d.]+) sec', 20)
    AURAS.append([p, p.map, x, y, s, time.monotonic() + lasts, 0.0])


AURAS = []


def repulse(world, p, t, s):
    foes = [e for e in around(world, p, p.x, p.y, 8.0, 40) if isinstance(e, Player)][:6]
    show(p, s, foes)
    for e in foes:
        d = max(.1, p.distance(e))
        for k in (6, 4, 2):
            x, y = e.x + (e.x - p.x) / d * k, e.y + (e.y - p.y) / d * k
            if e.map.grid.line_free(e.x, e.y, x, y):
                e.x, e.y = x, y
                break
        e.map.moves[e.eid] = P.place(e)
        for pkt in P.positions([P.place(e)]):
            e.send(pkt)
        status(world, p, e, 10631, 1, number(s, r'for ([\d.]+) sec', 1.3))


def tortoise(world, p, t, s):
    show(p, s)
    status(world, p, p, 14020, s.level, number(s, r'for ([\d.]+) sec\. Does not', 30))
    if 14020 in p.buffs:
        p.buffs[14020].charges = int(number(s, r'up to (\d+) attacks', 5))


# -- LV100 skills whose skill.slk tooltips are "NULL" (effects from their status.slk rows 10027/10261/10326/10333/10428)
def kamikaze_impact(world, p, t, s):
    """8027 Berzerker: AOE physical impact around caster + status 10027 (-50% speed, -30% attack, 5s)."""
    foes = around(world, p, p.x, p.y, 6.0, 6)
    s.phys = 240 + 15 * s.level
    hits = [(e, *world.combat.hit(p, e, s)) for e in foes]
    strike(world, p, s, hits)
    for e, _, kind in hits:
        if not kind & MISS and not e.dead:
            status(world, p, e, 10027, s.level, 5)


def thundercrack(world, p, t, s):
    """8157 Champion: AOE light-element lightning slam around target/caster + brief stun."""
    cx, cy = (t.x, t.y) if t is not None else (p.x, p.y)
    foes = around(world, p, cx, cy, 6.0, 6)
    s.phys, s.element = 220 + 15 * s.level, 'light'
    hits = [(e, *world.combat.hit(p, e, s)) for e in foes]
    strike(world, p, s, hits)
    for e, _, kind in hits:
        if not kind & MISS and not e.dead:
            status(world, p, e, 10631, 1, 2)


def flashbite(world, p, t, s):
    """8260 Slayer: shadow-step dash onto hostile target, heavy physical burst + status 10261 Flashbite Stun (5s)."""
    if t is None or t.dead or not world.combat.hostile(p, t):
        return
    d = max(.01, p.distance(t))
    k = max(0, d - 1.5) / d
    p.x, p.y = p.map.grid.nearest_free(p.x + (t.x - p.x) * k, p.y + (t.y - p.y) * k)
    p.map.moves[p.eid] = P.place(p)
    for pkt in P.positions([P.place(p)]):
        p.send(pkt)
    s.phys = 260 + 20 * s.level
    dmg, kind = world.combat.hit(p, t, s)
    strike(world, p, s, [(t, dmg, kind)])
    if not kind & MISS and not t.dead:
        status(world, p, t, 10261, s.level, 5)


def demon_possession(world, p, t, s):
    """8326 Magus: stasis immunity (10326) + rapid HP/MP recovery (10333) for 4s."""
    show(p, s, [p])
    status(world, p, p, 10326, s.level, 4)
    status(world, p, p, 10333, s.level, 4)


def repel(world, p, t, s):
    """8428 Heretic: CC immunity ward (10428: +100% Stun/Freeze/Silence/Sleep Res, -10% Phys/Magic Res, 10s) for party."""
    who = friends(world, p, s, 6)
    show(p, s, who)
    for e in who:
        status(world, p, e, 10428, s.level, 10)


# -- Exalted skills needing special formulas
def crimson_wrath(world, p, t, s):
    """8035 Berzerker Exalted: 100% phys + N% of STR bonus; +M% damage when HP < 10%."""
    if t is None or t.dead or not world.combat.hostile(p, t):
        return
    dmg, kind = world.combat.hit(p, t, s)
    if not (kind & MISS):
        dmg += int(p.attrs.get(A.STR, 0) * number(s, r'equal to ([\d.]+)% of Strength', 300) / 100)
        if p.hp < p.max_hp * 0.1:
            dmg = int(dmg * (1 + number(s, r'increased by ([\d.]+)%', 16) / 100))
    strike(world, p, s, [(t, dmg, kind)])


def confession_exalted(world, p, t, s):
    """8431 Heretic Exalted: AOE dual Light+Dark magic damage (N% + flat) + 7s silence (10431)."""
    cx, cy = (t.x, t.y) if t is not None else (p.x, p.y)
    foes = around(world, p, cx, cy, 9.0, 8)
    s.magic = number(s, r'dealing ([\d.]+)%', 105)
    s.flat = number(s, r'plus ([\d,]+)', 3100)
    s.element = 'light'
    hits = [(e, *world.combat.hit(p, e, s)) for e in foes]
    strike(world, p, s, hits)
    dur = number(s, r'for ([\d.]+) sec', 7)
    for e, _, kind in hits:
        if not (kind & MISS) and not e.dead:
            status(world, p, e, 10431, s.level, dur)


def guardians_gift(world, p, t, s):
    """12053 Summoner Exalted: status 14053 (buffs) + periodic HP/MP recovery every 5s for 30s."""
    show(p, s, [p])
    dur = number(s, r'Lasts for ([\d.]+) sec', 30)
    status(world, p, p, 14053, s.level, dur)
    amt = number(s, r'recover ([\d,]+) HP', 2000)
    st = BOOK.status(14053, s.level)
    if st and 14053 in p.buffs:
        st.hot = st.mot = (amt, False, 5.0)
        p.buffs[14053].tick = 5.0
        p.buffs[14053].next_tick = time.monotonic() + 5.0


def stealth(world, p, t, s):
    """8501 Stealth (Skillbook of Stealth): 5s untargetable/immune stealth broken by any skill cast."""
    show(p, s, [p])
    st = BOOK.status(10501, s.level)
    if st:
        st.immune = True
        world.combat.add_status(p, p, st, st.duration or 5000)


SKILLS = {8025: blade_shield, 8027: kamikaze_impact, 8035: crimson_wrath, 8105: challenge, 8157: thundercrack, 8222: shadow_ward, 8219: soul_burn,
          8260: flashbite, 8314: telekinesis, 8322: magic_aura, 8326: demon_possession, 8427: revive, 8428: repel, 8431: confession_exalted,
          8501: stealth, 12002: shura, 12016: purify, 12036: purify, 12011: aura, 12045: aura, 12013: repulse, 12020: tortoise, 12053: guardians_gift}


# -- passives & Emblem Engraving active procs
SLOW_PASSIVES = (8106, 8156, 8165, 8337, 8409, 8436)
ENGRAVE_SELF_BUFF = {10113, 10114, 10115, 10116}
ENGRAVE_SELF_HEAL = {10119, 10120}
ENGRAVE_CHANCE, ENGRAVE_CD = 15, 20


def engrave_proc(world, a, t, now):
    """Active Emblem Engraving Blades (10101..10125) proc on hitting a hostile target."""
    if not isinstance(a, Player) or a.dead or t is a or t.map is not a.map:
        return
    emblem = a.equipment.get(21)
    eng = emblem and emblem.get('charm') and gear.engraving(emblem['charm'])
    if not eng or not (10101 <= eng[1] <= 10125):
        return
    sid = eng[1]
    if now < a.cooldowns.get(sid, 0) or random.random() * 100 >= ENGRAVE_CHANCE:
        return
    st = BOOK.status(sid + 2000, 1)
    if not st:
        return
    a.cooldowns[sid] = now + ENGRAVE_CD
    if sid in ENGRAVE_SELF_HEAL:
        m = re.search(r'recover hp by ([\d,]+)', st.text, re.I)
        amt = int(m[1].replace(',', '')) if m else 10000
        gain = min(a.max_hp - a.hp, amt)
        if gain > 0:
            a.hp += gain
            a.map.broadcast(a, status_packet(a, a.eid, st.id, 1, 3, -gain))
            a.send(P.attributes(a.eid, {A.HP: a.hp}))
        return
    m = re.search(r'lasts? (\d+) sec', st.text, re.I)
    dur_ms = int(m[1]) * 1000 if m else 10000
    if sid in ENGRAVE_SELF_BUFF:
        world.combat.add_status(a, a, st, dur_ms)
    else:
        foes = around(world, a, t.x, t.y, 8.0, 6) if 'nearby' in st.text.lower() else ([t] if not t.dead else [])
        for foe in foes:
            world.combat.add_status(foe, a, st, dur_ms)


def armour(a, t):
    """Sacred Armor: "Reduces all damage received by N%"."""
    if not isinstance(t, Player):
        return 1
    return 1 - max((number(BOOK.get(i, t.skills[i]), r'received by ([\d.]+)%') for i in SACRED if i in t.skills), default=0) / 100


def struck(world):
    def blow(a, t, dmg):
        now = time.monotonic()
        if dmg > 0:
            engrave_proc(world, a, t, now)
        if not isinstance(t, Player) or t.dead or dmg <= 0 or a is t:
            return
        if 8014 in t.skills and now >= t.cooldowns.get(8014, 0) and a.map is t.map and not a.dead and random.random() < COUNTER_CHANCE:
            t.cooldowns[8014] = now + 2
            s = BOOK.get(8014, t.skills[8014])
            back = int(t.attrs.get(A.STR, 0) * number(s, r'equal to ([\d.]+)%') / 100)
            a.hp = max(world.combat.floor(t, a), a.hp - back)
            a.map.broadcast(a, skill_packet(t, s, BOTH, [(a, back, 0)]))
            if a.hp <= 0:
                world.combat.kill(t, a)
        if 12005 in t.skills and now >= t.cooldowns.get(12005, 0):
            s = BOOK.get(12005, t.skills[12005])
            if random.random() * 100 < number(s, r'has an? ([\d.]+)% chance'):
                t.cooldowns[12005] = now + 30
                gain = min(t.max_hp - t.hp, int(t.max_hp * number(s, r'recover ([\d.]+)%') / 100 + number(s, r'additional ([\d,]+)')))
                t.hp += gain
                t.map.broadcast(t, skill_packet(t, s, BOTH, [(t, -gain, 0)]))
        if a.map is t.map and not a.dead:
            for sid in SLOW_PASSIVES:
                if sid in t.skills and now >= t.cooldowns.get(sid, 0):
                    s = BOOK.get(sid, t.skills[sid])
                    if s and random.random() * 100 < number(s, r'(\d+)% chance', 10):
                        t.cooldowns[sid] = now + 4
                        dur = number(s, r'for ([\d.]+) sec', 5)
                        st = BOOK.status(sid + 2000, s.level) or BOOK.status(10633, 1)
                        if st:
                            world.combat.add_status(a, t, st, int(dur * 1000))
                            if st.id in a.buffs and not a.buffs[st.id].mods:
                                spd = number(s, r'(?:movement(?: and attack)? |target\'s )speed by (\d+)%', 20)
                                a.buffs[st.id].mods = {A.SPEED: (-spd, 0.0), A.ATTACK_SPEED: (-spd, 0.0)}
                                world.combat.changed(a)
    return blow


def tick(world, now):
    for a in AURAS[:]:
        p, m, x, y, s, ends, due = a
        if now >= ends or p.map is not m or p.dead:
            AURAS.remove(a)
        elif now >= due:
            a[6] = now + 2
            for e in around(world, p, x, y, 8.0, 6):
                status(world, p, e, s.status_id, s.level, 3)


def setup(world):
    AURAS.clear()
    combat.SPECIAL.update(SKILLS)
    if armour not in combat.DAMAGE:
        combat.DAMAGE.append(armour)
        combat.SOAK.append(soak)
    world.listen('blow', struck(world))
    world.listen('tick', lambda now: tick(world, now))


@command_('cast', 'cast ID|all   (use a class skill, or all of them one after another, on the nearest monster)')
def cast(world, p, args, say):
    ids = [int(args[0])] if args[0] != 'all' else [i for i in BOOK.by_profession.get(p.profession, ()) if i in p.skills and not BOOK.get(i, p.skills[i]).passive]
    c = world.combat

    def step(k):
        if k >= len(ids) or not p.map or p.dead:
            return say('Done.')
        s = BOOK.get(ids[k], p.skills.get(ids[k], 1))
        foes = [m for m in p.map.monsters.values() if not m.dead and m.row.fights]
        t = min(foes, key=p.distance, default=None)
        p.cooldowns.clear()
        p.hp, p.mp, p.sp, p.casting = p.max_hp, p.max_mp, p.max_sp, None
        say('%d %s' % (s.id, s.name))
        c.use(p, t.eid if t is not None and s.target == 100 else p.eid, s.id)
        c.pending.append((time.monotonic() + max(1.6, s.cast_ms / 1000 + 1), lambda: step(k + 1)))
    step(0)
