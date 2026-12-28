"""Party extras: walking behind the leader, party name over the heads, party mode, the party platform, Rally Scrolls.

Layouts: docs/systems/social_extras.md (handlers 0x67DB50-0x67DE90, 0x6BBBF0, 0x692B00, 0x68E030, 0x4E30C0). While someone
follows, every client draws the row behind the leader itself (10033); the server only keeps the places up to date."""
import math
import time

from .. import packets as P
from ..bags import uses
from ..handlers import on
from ..social import NAME, TEAM_MAX, fixed, leads, text
from ..wire import Writer

FOLLOW_RANGE = 12.0                # tiles the client checks before it shows the question (0x67DB50)
GAP = 1.5                          # distance between two in the row; our own value
NORMAL, LEADING = 1, 2
TEXT_SIZE, PAGE = 40, 15           # the next-page button appears from 15 rows on (0x692B00)
AD_LIFE = 1800.0                   # seconds an advert stays on the platform; our own value
RALLY = {63670, 63671, 63672}
RALLY_TIME = 60                    # shown as countdown


class Extras:
    def __init__(self, world):
        self.world = world
        self.rows = {}                 # leader id -> [followers]
        self.trails = {}               # leader id -> [(x, y)] newest first
        self.asked = {}                # member -> leader who asked to follow
        self.ads = {}                  # role id -> {'aims': [(category, aim)], 'text', 'leader', 'until'}
        self.rallies = {}              # member -> (caller, map, x, y, until)
        world.listen('tick', self.tick)
        world.listen('leave', self.gone)
        world.listen('map', self.arrived)
        world.listen('death', lambda p, k: self.stop(p))

    # -- walking behind the leader
    def start(self, p, leader):
        row = self.rows.setdefault(leader.eid, [])
        if p in row or len(row) >= TEAM_MAX - 1:
            return
        row.append(p)
        p.led_by, p.moving, p.auto, p.casting = leader.eid, False, None, None
        for q in p.team.members:
            q.send(Writer(10021).u32(p.eid).build())
        self.show(p, len(row))

    def show(self, p, place):
        leader = self.world.players.get(p.led_by)
        if leader and leader.map is p.map:
            p.map.broadcast(p, Writer(10033).u32(leader.eid).u32(p.eid).u8(place).build())

    def stop(self, p):
        """p stops following, or stops leading a row."""
        led = self.rows.pop(p.eid, [])
        for q in led:
            self.free(q, p.eid)
        if led and p.team:
            for q in p.team.members:
                q.send(Writer(10023).build())
        self.trails.pop(p.eid, None)
        if p.led_by:
            row = self.rows.get(p.led_by, [])
            if p in row:
                row.remove(p)
            leader = p.led_by
            self.free(p, leader)
            if not row:
                self.rows.pop(leader, None), self.trails.pop(leader, None)

    def free(self, p, leader):
        p.led_by = 0
        p.map.broadcast(p, Writer(10034).u32(leader).u32(p.eid).build())
        for q in (p.team.members if p.team else [p]):
            q.send(Writer(10022).u32(p.eid).build())
        for pkt in P.positions([P.place(p)]):
            p.map.broadcast(p, pkt)

    def tick(self, now):
        for lid, row in list(self.rows.items()):
            leader = self.world.players.get(lid)
            if not leader or not row or not leader.team:
                for q in list(row):
                    self.stop(q)
                self.rows.pop(lid, None)
                continue
            trail = self.trails.setdefault(lid, [(leader.x, leader.y)])
            if math.dist(trail[0], (leader.x, leader.y)) > .3:
                trail.insert(0, (leader.x, leader.y))
                del trail[80:]
            for i, q in enumerate(list(row)):
                if q.team is not leader.team or q.dead or q.duel:
                    self.stop(q)
                elif q.map is leader.map:
                    q.x, q.y = self.along(trail, GAP * (i + 1))

    @staticmethod
    def along(trail, d):
        for a, b in zip(trail, trail[1:]):
            n = math.dist(a, b)
            if n >= d:
                k = d / n
                return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k
            d -= n
        return trail[-1]

    def arrived(self, p):
        """The leader changed the map: the row comes along."""
        row = self.rows.get(p.eid)
        if row:
            self.trails[p.eid] = [(p.x, p.y)]
            for q in row:
                if q.map is not p.map:
                    self.world.teleport(q, p.map_id, p.x, p.y)
        if p.led_by:
            row = self.rows.get(p.led_by, [])
            leader = self.world.players.get(p.led_by)
            if leader and leader.map is not p.map and p in row:
                return                                 # went through first; the leader is still loading
            if p in row:
                self.show(p, row.index(p) + 1)

    def gone(self, p):
        self.stop(p)
        self.ads.pop(p.eid, None), self.asked.pop(p.eid, None), self.rallies.pop(p.eid, None)

    def seen(self, e):
        """Snapshot extra: someone who comes into view walks in a row or shows a party name."""
        if getattr(e, 'led_by', 0):
            row = self.rows.get(e.led_by, [])
            if e in row:
                return Writer(10033).u32(e.led_by).u32(e.eid).u8(row.index(e) + 1).build()
        if getattr(e, 'show_team', 0) and e.team:
            return team_name(e)

    # -- platform
    def advert(self, rid):
        ad = self.ads.get(rid)
        if ad and ad['until'] < time.monotonic():
            del self.ads[rid]
            ad = None
        return ad


def team_name(p):
    """10036: u32 id, u8 shown, char name[] (0x602E80)"""
    return Writer(10036).u32(p.eid).u8(1 if getattr(p, 'show_team', 0) and p.team else 0).raw(fixed(p.team.name if p.team else '', 50)).build()


def setup(world):
    x = world.team_extras = Extras(world)
    world.spawn_extras.append(x.seen)


# ------------------------------------------------------------------ follow the leader
@on(10019)
def ask_follow(world, p, pkt):
    """The leader's button; members near enough get the question. 10032 names those who are too far away."""
    if not leads(p):
        return
    far = []
    for q in p.team.members:
        if q is not p and not q.led_by:
            if q.map is p.map and max(abs(q.x - p.x), abs(q.y - p.y)) < FOLLOW_RANGE * 2.56:
                world.team_extras.asked[q.eid] = p.eid
                q.send(Writer(10019, p.eid).build())
            else:
                far.append(q.eid)
    if far:
        p.send(id_list(10032, far))


def id_list(op, ids):
    """Stream read by 0x647B50"""
    w = Writer(op).u16(len(ids))
    for i in ids:
        w.u32(i)
    return w.build()


@on(10020)
def accept_follow(world, p, pkt):
    lid = world.team_extras.asked.pop(p.eid, None)
    q = world.players.get(lid)
    if q and p.team and p.team.leader is q and q.map is p.map and not p.dead and not p.stall:
        if p.riding:
            from ..mounts import dismount
            dismount(world, p)
        world.team_extras.start(p, q)


@on(10022)
def stop_follow(world, p, pkt):
    world.team_extras.stop(p)


@on(10029)
def show_team_name(world, p, pkt):
    """Check box "show party name": u8"""
    p.show_team = pkt.get('B', 0x0C)
    p.map.broadcast(p, team_name(p))


@on(10063)
def team_mode(world, p, pkt):
    """u8 1 common / 2 leading, u32 leader. "Leading" is the mode for guiding beginners (Alms)."""
    mode = pkt.get('B', 0x0C)
    if leads(p) and mode in (NORMAL, LEADING):
        p.team.mode = mode
        for q in p.team.members:
            q.send(Writer(10062).u8(mode).build())


# ------------------------------------------------------------------ party platform
@on(10066)
def advertise(world, p, pkt):
    """u32 id, u8 lines, u16 category x 2, u16 aim x 2, char text[40], u8 1 = the leader looks for members"""
    n = pkt.get('B', 0x10)
    a, b, x, y = pkt.get('4H', 0x11)
    leader = pkt.get('B', 0x41)
    if leader and not leads(p):
        return
    aims = [(c, k) for c, k in ((a, x), (b, y))[:max(1, min(2, n))] if k]
    if not aims:
        return
    world.team_extras.ads[p.eid] = {'aims': aims, 'text': pkt.cstr(0x19, TEXT_SIZE), 'leader': bool(leader), 'until': time.monotonic() + AD_LIFE}
    aims += [(0, 0)] * (2 - len(aims))
    p.send(Writer(23004).u8(1).u8(1 if leader else 0).u16(aims[0][0]).u16(aims[1][0]).u16(aims[0][1]).u16(aims[1][1]).build())


@on(23005)
def withdraw(world, p, pkt):
    world.team_extras.ads.pop(p.eid, None)


def person(w, q, message=''):
    return w.string(q.name).string(message).u8(q.profession).u16(q.level).u8(1).u32(q.eid)


@on(10067)
def search(world, p, pkt):
    """u8 0 players / 1 parties, u8 page, u16 aim, u8 lowest, u8 highest level -> 23003 / 23002"""
    parties, page, aim, low, high = pkt.get('BBHBB', 0x0C)
    x, hits = world.team_extras, []
    for rid in list(x.ads):
        ad, q = x.advert(rid), world.players.get(rid)
        if not ad or not q or ad['leader'] != bool(parties) or not low <= min(q.level, 255) <= (high or 255):
            continue
        if ad['leader'] != bool(leads(q)) or not ad['leader'] and q.team:
            continue
        if any(k == aim or aim % 100 == 0 and k // 100 == aim // 100 for _, k in ad['aims']):
            hits.append((q, ad))
    hits = hits[page * PAGE:(page + 1) * PAGE]
    w = Writer(23002 if parties else 23003).u8(len(hits))
    for q, ad in hits:
        if parties:
            w.string(q.team.name).string(ad['text']).u16(q.level).u8(len(q.team.members)).u32(q.eid)
            for m in q.team.members:
                person(w, m)
        else:
            person(w, q, ad['text'])
    p.send(w.build())


# ------------------------------------------------------------------ Rally Scroll
@uses
def rally_scroll(world, p, it, info, target):
    """Opens the question of the client (10069); the scroll is used up when the call goes out."""
    if info.id not in RALLY:
        return False
    if not p.team or len(p.team.members) < 2:
        text(p, 'You need a party to use a Rally Scroll.')
    else:
        p.send(Writer(10069).u64(it['guid']).build())
    return False


@on(10070)
def rally(world, p, pkt):
    key, it = world.bags.by_guid(p, pkt.get('Q', 0x0C))
    if not it or it['id'] not in RALLY or not p.team or p.dead or getattr(p.map, 'game', None) is not None:
        return
    world.bags.take_slot(p, key, 1, quiet=False)
    until = time.monotonic() + RALLY_TIME
    tx, ty = int(p.x / 2.56), int(p.y / 2.56)
    for q in p.team.members:
        if q is not p:
            world.team_extras.rallies[q.eid] = (p.eid, p.map_id, p.x, p.y, until)
            q.send(Writer(10071).raw(fixed(p.name, NAME)).u16(p.level).u16(p.profession).u8(1).u16(p.map_id).put('hh', tx, ty).build())


@on(10072)
def rally_accept(world, p, pkt):
    call = world.team_extras.rallies.pop(p.eid, None)
    p.send(Writer(10074).build())
    if call and time.monotonic() <= call[4] + 2 and not p.dead and getattr(p.map, 'game', None) is None:
        world.team_extras.stop(p)
        world.teleport(p, *call[1:4])


@on(10073)
def rally_refuse(world, p, pkt):
    call = world.team_extras.rallies.pop(p.eid, None)
    p.send(Writer(10074).build())
    q = call and world.players.get(call[0])
    if q:
        text(q, '%s declined the gathering.' % p.name)


# ------------------------------------------------------------------ click-to-walk marks
@on(1343)
def walk_mark(world, p, pkt):
    """u16 x, u16 y of a click on the ground; other clients turn the character that way early (0x6D7920)"""
    x, y = pkt.get('HH', 0x0C)
    p.map.broadcast(p, Writer(1343, p.eid).u16(x).u16(y).build(), include_self=False)
