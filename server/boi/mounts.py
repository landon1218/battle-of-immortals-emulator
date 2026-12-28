"""Mounts. Ride.slk is the source of nearly everything: 2 level, 3 gem, 5 success %, 7-9 skills, 24 can be made a scroll again, 25 kismet
needed for a sure upgrade, 26 kismet per attempt, 27 takes a passenger, 28 calls mount skill 9550 instead of 9556; the next level is the next row.

16003 {u16 mount, u8} choose, then skill 9550 / 9556 puts the player on it -> 16009 {u32 rider, u16 mount, u32 driver, u8 seat}; 16010 off (both ways)
16005 {u32 player} invite -> 16012 (header = who asks) -> 16006 {u8 yes, u32 who asked}: the guest gets 16009 with the driver's id
16004 {u16 mount, u8 1 = use the kismet} upgrade (0x86F7C0), 16002 {u16} release, 16014 {u16} level 4 back into a scroll (0x828CA0)
16016 {u16} -> 16017 {u16, u16 kismet, u16 needed}; 16018 {u16} -> 16019 {u16, u16 highest level}; 16020 {u16, u32} -> 16021 {u16, u32 lock}
16022, 16024 {u16} lock, unlock -> 16027 {u16, u32}: 0 open, FFFFFFFF locked, else when the lock ends (48 hours, from the question the client asks)
16013 {u16 n, u16 ids, u16 n, u32 locks} at login, 16007 / 16008 {u16} gained / lost."""
import random
import re
import time
from functools import cache

from . import attrs as A
from . import packets as P
from . import stats
from .bags import R_COMBINE
from .data import DATA
from .handlers import on
from .skills import BOOK, plain, stat_mods
from .social import near, text
from .wire import Writer

MIN_LEVEL = 25
MOUNT_SKILLS = (9550, 9556)
LOCK_TIME, MAX_LEVEL = 48 * 3600, 4
UNBIND = (60484, 60485)
CLASSLESS = 1                          # own: the token of a class without a common mount of its own gives a Charger
CLASSES = {'Berzerkers': 1, 'Champions': 2, 'Slayers': 3, 'Magi': 4, 'Heretics': 5, 'Summoners': 6}
# Mount skills from Ride.slk (all 18)
BLINK = 10.0
MOUNT_BUFF_SKILLS = (9601, 9943, 9947, 9952, 9957, 9946, 9960, 9944, 9948, 9953, 9958, 9950, 9955)
MOUNT_FIREWORKS = (9693, 9694, 9695)
MOUNT_PROC_AOE = {11944: (9944, 10000), 11948: (9948, 10000), 11953: (9953, 10000), 11958: (9958, 20000)}  # status -> (skill, flat dmg)
MOUNT_COUNTER, MOUNT_LIFE = 11950, 11955
MOUNT_PROC_CHANCE, MOUNT_PROC_CD = 20, 6.0
MOUNT_REACT_CHANCE = 30


class Mount:
    def __init__(self, r):
        self.id, self.name = int(r[0]), DATA.text(r[1]).strip()
        t = plain(DATA.text(r[17]))
        self.level, self.gem, self.count, self.rate = int(r[2]), int(r[3]), int(r[4]), int(r[5])
        self.skills = [int(x) for x in r[7:10] if int(x) > 0]
        self.scroll, self.luck, self.gain, self.seats = r[24] == '1', int(r[25]), int(r[26]), 1 if r[27] == '1' else 0
        m = re.search(r'Movement Speed by (\d+)%', t, re.I)
        self.speed = int(m[1]) if m else 30
        self.mods = [(a, pct, flat) for a, (pct, flat) in stat_mods(t).items() if a != A.SPEED]
        m = re.search(r'Usable by (\w+)', t)
        self.profession = CLASSES.get(m[1], 0) if m else 0


@cache
def mounts():
    return {m.id: m for m in map(Mount, DATA.rows('Ride'))}


def key(name):
    """"Bone Dragon" and the item "[Elite Mount]Bonedragon" are the same mount."""
    return re.sub(r'[^a-z0-9]', '', re.sub(r'\[.*?\]|\(.*?\)', '', name.lower()))


@cache
def by_name():
    out = {}
    for m in mounts().values():
        if m.name and m.name.isascii() and not m.name.startswith('N/A'):
            k = key(m.name)
            if k:
                out.setdefault(k, m)
    return out


def of_item(info):
    if info.type != 4 or not info.name or not info.name.isascii() or info.name.strip().startswith('N/A'):
        return None
    return by_name().get(key(info.name))


@cache
def scroll_of(mount_id):
    """The item that gives this mount, the tradeable one first."""
    same = [i for i in DATA.item_infos.values() if of_item(i) and of_item(i).id == mount_id]
    return min(same, key=lambda i: (not i.tradeable, i.id)) if same else None


@cache
def gems(gem):
    """Item ids that count as this gem: the bound ones first."""
    name = DATA.item(gem).name.replace('(Bound)', '').strip()
    same = [i for i in DATA.item_infos.values() if i.name.replace('(Bound)', '').strip() == name]
    return tuple(i.id for i in sorted(same, key=lambda i: '(Bound)' not in i.name))


def state(p, mount_id):
    """Kismet, highest level and lock of an owned mount."""
    return p.vars.setdefault('mount_state', {}).setdefault(str(mount_id), {'luck': 0, 'top': mounts()[mount_id].level, 'lock': 0})


def login(p):
    """16013: owned mounts and the lock of each."""
    n = len(p.mounts)
    p.send(Writer(16013).u16(n).put('%dH' % n, *p.mounts).u16(n).put('%dI' % n, *(state(p, m)['lock'] & 0xFFFFFFFF for m in p.mounts)).build())


# ------------------------------------------------------------------ riding
def riding_packet(p):
    driver = p.driver if getattr(p, 'driver', None) else p
    return Writer(16009, p.eid).u32(p.eid).u16(p.riding).u32(driver.eid).u8(0 if driver is p else 1).build()


def ride(world, p, mount):
    if p.dead or mount.id not in p.mounts:
        return
    if p.level < MIN_LEVEL:
        return text(p, 'You need to be level %d to ride.' % MIN_LEVEL)
    if mount.profession and mount.profession != p.profession:
        return text(p, 'Your class cannot use this mount.')
    p.driver = None
    p.riding, p.ride_speed = mount.id, mount.speed           # stats.recompute adds the speed
    p.map.broadcast(p, riding_packet(p))
    world.combat.changed(p)


def guests(p):
    return [q for q in p.map.players.values() if getattr(q, 'driver', None) is p] if p.map else []


def dismount(world, p, *_):
    if p.riding:
        for q in guests(p):
            dismount(world, q)
        p.driver = None
        p.riding = p.ride_speed = 0
        p.map.broadcast(p, Writer(16010, p.eid).build())
        world.combat.changed(p)


@on(16003)
def choose(world, p, pkt):
    """Mount button: u16 mount, u8. The client then casts skill 9550 or 9556, which does the mounting."""
    m = mounts().get(pkt.get('H', 0x0C))
    if m and m.id in p.mounts:
        p.vars['mount'] = m.id


def mount_skill(world, p, go):
    if p.riding:
        dismount(world, p)
        return False
    m = mounts().get(p.vars.get('mount') or (p.mounts[0] if p.mounts else 0))
    if not m or m.id not in p.mounts:
        text(p, 'You have no mount.')
        return False
    if go:
        ride(world, p, m)
    return True


@on(16010)
def ride_off(world, p, pkt):
    dismount(world, p)


# ------------------------------------------------------------------ two on one mount
@on(16005)
def invite(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    m = mounts().get(p.riding)
    if not m or getattr(p, 'driver', None) or not q or q is p or not near(p, q, 12) or q.riding or q.dead or p.name in q.blocked_names():
        return
    if not m.seats:
        return text(p, 'This mount carries only one rider.')
    if guests(p):
        return text(p, 'Your mount is full.')
    q.invites['mount'] = p.eid
    q.send(Writer(16012, p.eid).build())


@on(16006)
def answer(world, p, pkt):
    yes, eid = pkt.get('BI', 0x0C)
    q = world.players.get(eid)
    if p.invites.pop('mount', None) != eid or not q or not yes:
        return
    m = mounts().get(q.riding)
    if not m or not m.seats or guests(q) or p.riding or p.dead or p.trade or p.stall or not near(p, q, 12):
        return
    p.driver, p.riding, p.ride_speed = q, m.id, m.speed
    p.x, p.y = q.x, q.y
    p.map.broadcast(p, riding_packet(p))
    world.combat.changed(p)


def carry(world, now):
    """Guests are where their driver is."""
    for p in list(world.players.values()):
        d = getattr(p, 'driver', None)
        if d:
            if d.map is not p.map or not d.riding or d.dead:
                dismount(world, p)
            else:
                p.x, p.y, p.dx, p.dy = d.x, d.y, d.dx, d.dy


# ------------------------------------------------------------------ upgrading, releasing
def owned(p, pkt):
    m = mounts().get(pkt.get('H', 0x0C))
    return m if m and m.id in p.mounts else None


def free(p, m):
    t = state(p, m.id)['lock']
    if t == -1 or t > time.time():
        text(p, 'This mount is locked.')
        return False
    if p.riding == m.id and not getattr(p, 'driver', None):
        text(p, 'Dismount first.')
        return False
    return True


def become(world, p, m, new):
    """One mount turns into another; it keeps its place, kismet and history."""
    s = p.vars.setdefault('mount_state', {})
    s[str(new.id)] = s.pop(str(m.id), None) or {'luck': 0, 'top': m.level, 'lock': 0}
    s[str(new.id)]['top'] = max(s[str(new.id)]['top'], new.level)
    p.mounts[p.mounts.index(m.id)] = new.id
    if p.vars.get('mount') == m.id:
        p.vars['mount'] = new.id
    p.send(Writer(16008).u16(m.id).build())
    p.send(Writer(16007).u16(new.id).build())


def show_luck(p, m):
    p.send(Writer(16017).u16(m.id).u16(state(p, m.id)['luck']).u16(m.luck).build())


@on(16004)
def upgrade(world, p, pkt):
    m, sure = owned(p, pkt), pkt.get('B', 0x0E)
    if not m:
        return
    new = mounts().get(m.id + 1)
    if m.rate <= 0 or not new or new.level != m.level + 1:
        return text(p, 'Your mount cannot be fortified.')
    if new.id in p.mounts:
        return text(p, 'You already own a mount of the next level.')
    if not free(p, m):
        return
    s = state(p, m.id)
    if sure:
        if s['luck'] < m.luck:
            return
        s['luck'] = 0
        won = True
    else:
        gem = next((g for g in gems(m.gem) if world.bags.count(p, g) >= m.count), None)
        if not gem:
            return text(p, 'You need a %s.' % DATA.item(m.gem).name)
        world.bags.take(p, gem, m.count, R_COMBINE)
        s['luck'] = min(m.luck, s['luck'] + m.gain)
        won = random.random() * 100 < m.rate
    if won:
        become(world, p, m, new)
        text(p, 'Your mount has become a %s.' % new.name)
        m = new
    else:                                                    # "The Fortification Level will be reduced by 1 if the attempt fails"
        old = mounts().get(m.id - 1) if m.level else None
        if old and old.id not in p.mounts:
            become(world, p, m, old)
            m = old
        text(p, 'Fortifying your mount failed.')
    show_luck(p, m)


@on(16016)
def kismet(world, p, pkt):
    m = owned(p, pkt)
    if m:
        show_luck(p, m)


@on(16018)
def history(world, p, pkt):
    m = owned(p, pkt)
    if m:
        p.send(Writer(16019).u16(m.id).u16(state(p, m.id)['top']).build())


@on(16020)
def lock_time(world, p, pkt):
    m = owned(p, pkt)
    if m:
        p.send(Writer(16021).u16(m.id).u32(state(p, m.id)['lock'] & 0xFFFFFFFF).build())


@on(16022)
def lock(world, p, pkt):
    m = owned(p, pkt)
    if m:
        state(p, m.id)['lock'] = -1
        p.send(Writer(16027).u16(m.id).u32(0xFFFFFFFF).build())


@on(16024)
def unlock(world, p, pkt):
    m = owned(p, pkt)
    if m and state(p, m.id)['lock'] == -1:
        state(p, m.id)['lock'] = int(time.time()) + LOCK_TIME
        p.send(Writer(16027).u16(m.id).u32(state(p, m.id)['lock']).build())


def lose(p, m):
    p.mounts.remove(m.id)
    p.vars.get('mount_state', {}).pop(str(m.id), None)
    if p.vars.get('mount') == m.id:
        p.vars.pop('mount')
    p.send(Writer(16008).u16(m.id).build())


@on(16002)
def release(world, p, pkt):
    m = owned(p, pkt)
    if m and free(p, m):
        lose(p, m)


@on(16014)
def to_scroll(world, p, pkt):
    """"transform your +4 Mount to a +0 Mount Scroll", with a "+4 Mount Unbind Scroll\""""
    m = owned(p, pkt)
    if not m or not m.scroll or m.seats or m.level != MAX_LEVEL or not free(p, m):
        return
    unbind, item = next((i for i in UNBIND if world.bags.count(p, i)), None), scroll_of(m.id - MAX_LEVEL)
    if not unbind:
        return text(p, 'You need a %s.' % DATA.item(UNBIND[0]).name)
    if item and world.bags.give_new(p, item.id, 1, R_COMBINE):
        world.bags.take(p, unbind, 1, R_COMBINE)
        lose(p, m)


def learn(world, p, it, info, target):
    """Using a mount item adds the mount of that name; a Common Mount Token that of the player's class."""
    m = of_item(info)
    if info.name.strip() == 'Common Mount Token':
        m = next((x for x in mounts().values() if x.profession == p.profession and not x.level), mounts()[CLASSLESS])
    if not m:
        return False
    if m.id in p.mounts:
        text(p, 'You already own this mount.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    p.mounts.append(m.id)
    p.send(Writer(16007).u16(m.id).build())
    return True


# ------------------------------------------------------------------ what a mount does for its rider
def riding_mods(p):
    m = mounts().get(p.riding)
    return list(m.mods) if m and not getattr(p, 'driver', None) else []


def trick(skill, fn):
    """A mount skill: only for the rider of a mount that has it."""
    def act(world, p, go):
        m, now = mounts().get(p.riding), time.monotonic()
        sk = BOOK.get(skill, 1)
        if not go:
            if not m or skill not in m.skills or getattr(p, 'driver', None):
                text(p, 'Your mount cannot do that.')
                return False
            if now < p.cooldowns.get(skill, 0) - .15:
                from .combat import E_COOLDOWN
                world.combat.fail(p, sk, E_COOLDOWN)
                return False
            return True
        cd = max(1.0, (sk.cooldown if sk else 120000) / 1000)
        p.cooldowns[skill] = now + cd
        fn(world, p, skill)
    return act


def apply_mount_buff(world, p, skill):
    st = BOOK.item_status(skill, 1)
    if st:
        world.combat.add_status(p, p, st)


def fireworks(world, p, skill):
    sk = BOOK.get(skill, 1)
    if sk:
        for q in p.map.players.values():
            if q.distance(p) <= 35:
                text(q, '%s set off %s fireworks!' % (p.name, sk.name))


def blink(world, p, skill):
    x, y = p.x + p.dx * BLINK, p.y + p.dy * BLINK
    while not p.map.grid.line_free(p.x, p.y, x, y) and abs(x - p.x) + abs(y - p.y) > 1:
        x, y = p.x + (x - p.x) * .8, p.y + (y - p.y) * .8
    p.x, p.y = p.map.grid.nearest_free(x, y)
    p.map.moves[p.eid] = P.place(p)
    for pkt in P.positions([P.place(p)]):
        p.send(pkt)


def sanctuary(world, p, skill):
    st = BOOK.item_status(skill, 1)
    if st:
        world.combat.add_status(p, p, st)
    p.hp = min(p.max_hp, p.hp + p.max_hp * 3 // 10)
    for m in p.map.monsters.values():
        m.hate.pop(p.eid, None)
    p.map.broadcast(p, P.attributes(p.eid, {A.HP: p.hp}))


def on_blow(world, a, e, dmg):
    """Handle 2h mount offensive procs (Lightning/Raging Fire/Arcane Mystery/Heaven's Might) and 10s defensive reactions (Roaring Flame/Chance of Life)."""
    if dmg <= 0:
        return
    combat, now = world.combat, time.monotonic()
    # Offensive mount proc buffs on attacker
    if not a.dead and a.map and getattr(a, 'buffs', None):
        for st_id, (sk_id, flat_dmg) in MOUNT_PROC_AOE.items():
            if st_id in a.buffs and now >= getattr(a, 'cooldowns', {}).get(st_id, 0) and random.random() * 100 < MOUNT_PROC_CHANCE:
                if hasattr(a, 'cooldowns'):
                    a.cooldowns[st_id] = now + MOUNT_PROC_CD
                cx, cy = (e.x, e.y) if e.map is a.map else (a.x, a.y)
                near = [t for t in [*a.map.monsters.values(), *a.map.players.values(), *a.map.pets.values()]
                        if not t.dead and t.hp > 0 and combat.hostile(a, t) and (t.x - cx) ** 2 + (t.y - cy) ** 2 <= 64.0][:6]
                if near:
                    from .combat import BOTH, skill_packet
                    hits = []
                    for t in near:
                        t.hp = max(combat.floor(a, t), t.hp - flat_dmg)
                        hits.append((t, flat_dmg, 0))
                    sk = BOOK.get(sk_id, 1)
                    if sk:
                        a.map.broadcast(a, skill_packet(a, sk, BOTH, hits))
                    for t, d, _ in hits:
                        combat.provoke(a, t, d)
                        if t.hp <= 0:
                            combat.kill(a, t)
                break
    # Defensive mount reaction buffs on defender
    if not e.dead and e.hp > 0 and e.map and getattr(e, 'buffs', None):
        if MOUNT_COUNTER in e.buffs and a is not e and not a.dead and a.hp > 0 and random.random() * 100 < MOUNT_REACT_CHANCE:
            ret = max(1, int(dmg * 1.5))
            a.hp = max(combat.floor(e, a), a.hp - ret)
            sk = BOOK.get(9950, 1)
            if sk:
                from .combat import BOTH, skill_packet
                e.map.broadcast(e, skill_packet(e, sk, BOTH, [(a, ret, 0)]))
            combat.provoke(e, a, ret)
            if a.hp <= 0:
                combat.kill(e, a)
        if MOUNT_LIFE in e.buffs and e.hp < e.max_hp and random.random() * 100 < MOUNT_REACT_CHANCE:
            gain = min(e.max_hp - e.hp, 20000 + int(e.max_hp * 0.05))
            if gain > 0:
                e.hp += gain
                e.map.broadcast(e, P.attributes(e.eid, {A.HP: e.hp}))


def setup(world):
    from .combat import ACTIONS
    for s in MOUNT_SKILLS:
        ACTIONS[s] = mount_skill
    for s in MOUNT_BUFF_SKILLS:
        ACTIONS[s] = trick(s, apply_mount_buff)
    for s in MOUNT_FIREWORKS:
        ACTIONS[s] = trick(s, fireworks)
    ACTIONS[9605] = trick(9605, blink)
    ACTIONS[9602] = trick(9602, sanctuary)
    from .bags import USES
    if learn not in USES:
        USES.append(learn)
    if riding_mods not in stats.SOURCES:
        stats.SOURCES.append(riding_mods)
    world.listen('login', login)
    world.listen('map', lambda p: ride(world, p, mounts()[p.riding]) if p.riding and not getattr(p, 'driver', None) else None)
    world.listen('death', lambda p, k: dismount(world, p))
    world.listen('leave', lambda p: [dismount(world, q) for q in guests(p)])
    world.listen('tick', lambda now: carry(world, now))
    world.listen('blow', lambda a, e, dmg: on_blow(world, a, e, dmg))
    world.spawn_extras.append(lambda e: riding_packet(e) if getattr(e, 'riding', 0) else None)
