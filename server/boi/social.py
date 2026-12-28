"""Parties, friends, trading, duels, titles and emotes. Layouts: docs/PROTOCOL.md "Social"."""
import struct
import time

from . import attrs as A
from . import gear
from . import items
from . import packets as P
from .data import DATA
from .handlers import on
from .wire import Writer, encode_text

NAME = 15
TEAM_MAX = 6
MEMBER_SIZE = 0xA6
FRIEND, ENEMY, DISCIPLE, MASTER, SPOUSE, BLOCKED, TEMPORARY = 0x001, 0x002, 0x004, 0x010, 0x080, 0x100, 0x200      # relation bits
FRIEND_MAX, BLOCK_MAX, ENEMY_MAX = 100, 30, 30
AMITY_KILL = 1                     # friendship two friends gain for a monster killed together; our own value
TRADE_ITEMS = 6
TRADE_PETS = 3
MOOD = 21
SHAKE_PAUSE = 5.0                  # seconds; our own value


def fixed(text, size):
    return encode_text(text, size - 1).ljust(size, b'\0')


def text(p, message):
    if p:
        p.send(P.system_text(message))


def near(a, b, reach=30.0):
    return b is not None and a.map is b.map and a.distance(b) <= reach


# ------------------------------------------------------------------ parties
class Team:
    def __init__(self, leader, name):
        self.leader, self.name, self.members, self.applicants = leader, name, [leader], {}


def member(p, leader):
    """0xA6-byte member record read by 0x64F930. +0x16 is whom the member follows (-1 nobody)."""
    b = bytearray(MEMBER_SIZE)
    struct.pack_into('<IHB15sI4I', b, 0, p.eid, p.level, p.profession, fixed(p.name, NAME), 0xFFFFFFFF, p.hp, p.mp, p.max_hp, p.max_mp)
    struct.pack_into('<H', b, 0x2E, p.map_id)
    struct.pack_into('<ff', b, 0x31, p.x, p.y)
    for i in range(0x1A):
        it = p.equipment.get(i)
        struct.pack_into('<I', b, 0x39 + 4 * i, it['id'] if it else items.NONE_ID)
    b[0xA1] = p.sex
    struct.pack_into('<H', b, 0xA2, 1)                     # realm line; 0 shows the member as offline
    return bytes(b)


def team_info(t):
    w = Writer(10026).u32(t.leader.eid).raw(fixed(t.name, 50)).u8(len(t.members))
    for q in t.members:
        w.raw(member(q, t.leader.eid))
    return w.build()


class Teams:
    def __init__(self, world):
        self.world, self.next_sync = world, 0
        world.listen('leave', self.leave)
        world.listen('tick', self.sync)

    def create(self, p, name=''):
        if not p.team:
            p.team = Team(p, name or "%s's Party" % p.name)
            p.send(team_info(p.team))
            p.map.broadcast(p, Writer(10027).u32(p.eid).u32(p.eid).build())
        return p.team

    def add(self, t, p):
        if p.team:
            return text(t.leader, 'Player is already in a party')
        if len(t.members) >= TEAM_MAX:
            return text(p, 'Party is full')
        t.applicants.pop(p.eid, None)
        for q in t.members:
            q.send(Writer(10010).raw(member(p, t.leader.eid)).build())
        t.members.append(p)
        p.team = t
        p.send(team_info(t))
        p.map.broadcast(p, Writer(10027).u32(t.leader.eid).u32(p.eid).build())

    def leave(self, p, kicked=False):
        t = p.team
        if not t:
            return
        if len(t.members) <= 1:
            return self.disband(t)
        pkt = Writer(10014 if kicked else 10012).u32(p.eid).build()
        for q in t.members:
            q.send(pkt)
        t.members.remove(p)
        p.team = None
        p.map.broadcast(p, Writer(10028).u32(0).u32(p.eid).build())
        if t.leader is p:
            self.lead(t, t.members[0])

    def lead(self, t, p):
        t.leader = p
        for q in t.members:
            q.send(Writer(10016).u32(p.eid).build())

    def disband(self, t):
        for q in t.members:
            q.team = None
            q.send(Writer(10005).build())
            q.map.broadcast(q, Writer(10028).u32(0).u32(q.eid).build())
        t.members = []

    def sync(self, now):
        """Members out of sight still need their HP bars and map markers."""
        if now < self.next_sync:
            return
        self.next_sync = now + 2
        for t in {q.team for q in self.world.players.values() if q.team}:
            for q in t.members:
                pkt = P.attributes(q.eid, {A.LEVEL: q.level, A.MAX_HP: q.max_hp, A.MAX_MP: q.max_mp, A.HP: q.hp, A.MP: q.mp})
                for r in t.members:
                    if r is not q:
                        r.send(pkt)


def leads(p):
    return p.team if p.team and p.team.leader is p else None


@on(13527)
def inspect(world, p, pkt):
    """u32 player; the See button of the player menu, friend list and guild window"""
    eid = pkt.get('I', 0x0C)
    q = next((q for q in world.players.values() if q.eid == eid), None)
    if q:
        p.send(P.inspect(q))


@on(10002)
def team_create(world, p, pkt):
    world.teams.create(p, pkt.cstr(0x0C, 50))


@on(10004)
def team_disband(world, p, pkt):
    if leads(p):
        world.teams.disband(p.team)


@on(10006)
def team_apply(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if not q or not q.team or p.team:
        return text(p, 'Target does not have a Party.')
    t = q.team
    t.applicants[p.eid] = p
    t.leader.send(Writer(10006, p.eid).u32(p.eid).raw(fixed(p.name, NAME)).u8(p.profession).u8(min(255, p.level)).u8(p.sex).build())


@on(10007)
def team_accept_applicant(world, p, pkt):
    q = leads(p) and p.team.applicants.get(pkt.get('I', 0x0C))
    if q and world.players.get(q.eid) is q:
        world.teams.add(p.team, q)


@on(10008)
def team_invite(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if not q or q is p or p.name in q.blocked_names():
        return
    if q.team:
        return text(p, 'Player is already in a party')
    if p.team and not leads(p):
        return text(p, 'Only the leader can invite other players')
    t = p.team
    if t and len(t.members) >= TEAM_MAX:
        return text(p, 'Party is full')
    q.invites['team'] = p.eid
    who = t.members if t else [p]
    w = Writer(10008, p.eid).u32(p.eid).raw(fixed(p.name, NAME)).raw(fixed(t.name if t else "%s's Party" % p.name, 50))
    for m in who:
        w.raw(member(m, p.eid))
    q.send(w.raw(bytes(MEMBER_SIZE * (TEAM_MAX - len(who)))).build())


@on(10009)
def team_answer(world, p, pkt):
    eid, yes = pkt.get('IB', 0x0C)
    q = world.players.get(eid)
    if not q or p.invites.get('team') != eid:
        return
    del p.invites['team']
    if not yes:
        return text(q, 'Invitation refused')
    if not q.team or leads(q):
        world.teams.add(world.teams.create(q), p)


@on(10011)
def team_leave(world, p, pkt):
    world.teams.leave(p)


def _mate(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    return q if leads(p) and q and q is not p and q.team is p.team else None


@on(10013)
def team_kick(world, p, pkt):
    q = _mate(world, p, pkt)
    if q:
        world.teams.leave(q, kicked=True)


@on(10015)
def team_promote(world, p, pkt):
    q = _mate(world, p, pkt)
    if q:
        world.teams.lead(p.team, q)


@on(10017)
def team_rename(world, p, pkt):
    if leads(p):
        p.team.name = pkt.cstr(0x0C, 50) or p.team.name
        for q in p.team.members:
            q.send(Writer(10018).raw(fixed(p.team.name, 50)).build())


@on(10030)
def team_clear_applicants(world, p, pkt):
    if leads(p):
        p.team.applicants.clear()


# ------------------------------------------------------------------ friends
class Friends:
    """p.friends: {role id: relation bits}. Names and levels come from the online player or the database.
    Friendship belongs to a pair and is shared; group and note are p.vars['friend_info'] = {role id: [group, note]}."""

    def __init__(self, world):
        self.world, self.extra, self.dirty = world, [], False        # extra: fn(role id) -> {role id: bits} of other systems
        self.titles = {}                                              # title -> fn(player) -> name shown in it
        self.points = world.db.load('friendship', {})                 # "low id:high id" -> friendship
        world.listen('login', self.login)
        world.listen('leave', self.left)
        world.listen('kill', self.killed)
        world.listen('death', self.murdered)

    def save(self):
        if self.dirty:
            self.dirty = False
            self.world.db.store('friendship', self.points)

    def left(self, p):
        p.vars['seen'] = int(time.time())
        self.tell(p, False)
        self.save()

    def amity(self, a, b):
        return self.points.get('%d:%d' % (min(a, b), max(a, b)), 0)

    def add_amity(self, a, b, n):
        """Both sides see the new value."""
        key = '%d:%d' % (min(a, b), max(a, b))
        self.points[key] = max(0, self.points.get(key, 0) + n)
        if not self.points[key]:
            del self.points[key]
        self.dirty = True
        for x, y in ((a, b), (b, a)):
            q = self.world.players.get(x)
            if q and self.bits(q, y):
                self.show(q, y)

    def bits(self, p, rid):
        out = p.friends.get(rid, 0)
        for fn in self.extra:
            out |= fn(p.eid).get(rid, 0)
        return out

    def everyone(self, p):
        ids = dict.fromkeys(p.friends)
        for fn in self.extra:
            ids.update(dict.fromkeys(fn(p.eid)))
        return list(ids)

    def info(self, p, rid):
        return p.vars.get('friend_info', {}).get(str(rid), [0, ''])

    def set_info(self, p, rid, group=None, note=None):
        old = self.info(p, rid)
        p.vars.setdefault('friend_info', {})[str(rid)] = [old[0] if group is None else group, old[1] if note is None else note]
        self.show(p, rid)

    def killed(self, p, monster):
        mates = [q for q in (p.team.members if p.team else ()) if q is not p and near(p, q, 45)]
        for q in mates:
            if p.eid < q.eid and self.bits(p, q.eid) & FRIEND and self.bits(q, p.eid) & FRIEND:      # every member gets its own kill event
                self.add_amity(p.eid, q.eid, AMITY_KILL)

    def murdered(self, p, killer):
        """Whoever kills a player outside a duel lands on the enemy list."""
        if isinstance(killer, type(p)) and killer is not p and not self.bits(p, killer.eid) & (ENEMY | BLOCKED):
            foes = [rid for rid, b in p.friends.items() if b & ENEMY]
            if len(foes) >= ENEMY_MAX:
                self.drop(p, foes[0], ENEMY)
            self.set(p, killer.eid, p.friends.get(killer.eid, 0) | ENEMY)

    def mood(self, rid):
        q = self.world.players.get(rid)
        r = q or self.world.db.role(rid)
        return (q.vars if q else r['state'].get('vars', {})).get('mood', '') if r else ''

    def card(self, rid):
        q = self.world.players.get(rid)
        if q:
            return q.name, q.level, q.sex, q.profession, 1
        r = self.world.db.role(rid)
        return (r['name'], r['level'], r['sex'], r['profession'], 0) if r else None

    def login(self, p):
        self.list(p)
        self.tell(p, True)

    def list(self, p):
        rows = [(rid, self.bits(p, rid), c) for rid in self.everyone(p) if (c := self.card(rid))]
        w = Writer(10510).u8(min(255, len(rows)))
        for rid, bits, (name, level, sex, prof, online) in rows[:255]:
            group, note = self.info(p, rid)
            w.u16(bits).u32(rid).raw(fixed(name, NAME)).u16(level).u8(sex).u8(prof).u32(0).u32(self.amity(p.eid, rid)).u8(0).u8(group).u8(0).u16(online)
            w.raw(fixed(note, NAME))
        p.send(w.build())

    def tell(self, p, online):
        for q in self.world.players.values():
            if self.bits(q, p.eid) & ~(BLOCKED | TEMPORARY) and q is not p:
                self.show(q, p.eid, online)

    def show(self, p, rid, online=None):
        """10508: one changed entry."""
        c = self.card(rid)
        if c:
            name, level, sex, prof, on = c
            group, note = self.info(p, rid)
            w = Writer(10508).u32(rid).u16(self.bits(p, rid)).u16(level).u8(prof).u8(sex).u32(0).u32(self.amity(p.eid, rid)).u16(on if online is None else int(online))
            q = self.world.players.get(rid)
            w.u8(group).u8(0).u8(0).raw(fixed(name, NAME)).raw(fixed(self.mood(rid), MOOD)).raw(fixed(note, NAME))
            p.send(w.u8(q.field_level if q else 0).build())

    def details(self, p, rid):
        """10515: what the tooltip of the friend list adds."""
        c = self.card(rid)
        if c and self.bits(p, rid):
            q = self.world.players.get(rid)
            g = self.world.guilds.of.get(rid)
            p.send(Writer(10515).u32(rid).u32(q.map_id if q else 0).raw(fixed(g['name'] if g else '', NAME)).raw(fixed(self.mood(rid), MOOD)).build())

    def changed(self, p, rid, bits):
        """Relation bits of another system ended."""
        if self.bits(p, rid):
            self.show(p, rid)
        else:
            p.send(Writer(10505).u32(rid).u16(bits).build())

    def drop(self, p, rid, bits):
        """Take some relation bits away; the entry goes when none is left."""
        p.friends[rid] = p.friends.get(rid, 0) & ~bits
        if not p.friends[rid]:
            del p.friends[rid]
        self.changed(p, rid, bits)

    def set(self, p, rid, bits):
        if sum(b & bits & (FRIEND | BLOCKED) != 0 for b in p.friends.values()) >= (FRIEND_MAX if bits & FRIEND else BLOCK_MAX):
            return text(p, 'Your list is full.')
        p.friends[rid] = bits
        c = self.card(rid)
        if bits & BLOCKED and c:
            p.blocked[rid] = c[0]
        self.show(p, rid)

    def remove(self, p, rid):
        bits = p.friends.pop(rid, None)
        p.blocked.pop(rid, None)
        if bits is not None:
            p.send(Writer(10505).u32(rid).u16(bits).build())
            if self.bits(p, rid):                      # still spouse, master or disciple
                self.show(p, rid)


@on(10502)
def friend_request(world, p, pkt):
    q = world.find(pkt.cstr(0x1A, NAME))
    if not q or q is p:
        return text(p, 'Character does not exist or is offline.')
    if p.name in q.blocked_names():
        return
    q.invites['friend%d' % p.eid] = p.eid
    q.send(Writer(10502, p.eid).u16(FRIEND).u32(p.eid).u16(p.level).u8(p.sex).u8(p.profession).u32(0).raw(fixed(p.name, NAME)).build())


@on(10503)
def friend_answer(world, p, pkt):
    """1 agree and add back, 2 agree, 3 refuse (buttons of ID_FRAME_request)."""
    code, rid = pkt.get('I', 0x0C), pkt.get('I', 0x12)
    q = world.players.get(rid)
    if p.invites.pop('friend%d' % rid, None) is None or not q:
        return
    if code == 3:
        return text(q, '%s refused your friend request.' % p.name)
    world.friends.set(q, p.eid, q.friends.get(p.eid, 0) & ENEMY | FRIEND)
    if code == 1:
        world.friends.set(p, rid, p.friends.get(rid, 0) & ENEMY | FRIEND)


@on(10504)
def friend_remove(world, p, pkt):
    world.friends.remove(p, pkt.get('I', 0x0C))


@on(10509)
def friend_list(world, p, pkt):
    world.friends.list(p)


@on(10511)
def friend_group(world, p, pkt):
    """u32 id, u8 group 0-3 (sender 0x6253B0)"""
    rid, group = pkt.get('IB', 0x0C)
    if rid in p.friends and group < 4:
        world.friends.set_info(p, rid, group=group)


@on(10514)
def friend_details(world, p, pkt):
    """u8 0, u32 -1, u32 id: the tooltip of an entry opens (0x621970)"""
    world.friends.details(p, pkt.get('I', 0x11))


@on(10533)
def enemy_state(world, p, pkt):
    """u32 id, once per enemy when their tab opens -> 10534 {u32 id, u8 online}"""
    rid = pkt.get('I', 0x0C)
    if p.friends.get(rid, 0) & ENEMY:
        p.send(Writer(10534).u32(rid).u8(1 if rid in world.players else 0).build())


@on(11033)
def friend_note(world, p, pkt):
    """char friend[15], char note[15] (0x601B80). The client sends it twice, once with a broken name."""
    name = pkt.cstr(0x0C, NAME)
    rid = next((rid for rid in p.friends if (c := world.friends.card(rid)) and c[0] == name), None)
    if rid:
        world.friends.set_info(p, rid, note=pkt.cstr(0x1B, NAME))


@on(11032)
def set_mood(world, p, pkt):
    """char[21] line under the own name in the friend window (0x601CB0)"""
    p.vars['mood'] = pkt.cstr(0x0C, MOOD)
    world.friends.tell(p, True)


@on(11034)
def shake_window(world, p, pkt):
    """u8 1, char name[14]: shakes the chat window of the other -> 11035 (0x7A9DD0, 0x698530)"""
    q = world.find(pkt.cstr(0x0D, 14))
    if q and q is not p and p.name not in q.blocked_names() and time.monotonic() > p.item_cooldowns.get('shake', 0):
        p.item_cooldowns['shake'] = time.monotonic() + SHAKE_PAUSE
        q.send(Writer(11035).u8(1).raw(fixed(p.name, NAME)).build())


@on(10506)
def friend_block(world, p, pkt):
    r = world.db.role_by_name(pkt.cstr(0x0C, NAME))
    if r and r['id'] != p.eid:
        world.friends.set(p, r['id'], p.friends.get(r['id'], 0) & ENEMY | BLOCKED)


# ------------------------------------------------------------------ trading
class Trade:
    def __init__(self, a, b):
        self.sides = {a: None, b: None}        # player -> (items [(key, item, count)], pets [dict], coins) once locked
        self.confirmed = set()

    def other(self, p):
        return next(q for q in self.sides if q is not p)


def trade_end(t, code=0, op=16511):
    for q in t.sides:
        q.trade = None
        q.send(Writer(op).u16(code).build())


def trade_drop(p, *_):
    if p.trade:
        trade_end(p.trade)


@on(16502)
def trade_request(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if not q or q is p or not near(p, q) or p.trade or q.trade or p.dead or q.dead or p.name in q.blocked_names():
        return
    q.invites['trade'] = p.eid
    q.send(Writer(16507, p.eid).u32(p.eid).raw(fixed(p.name, NAME)).build())


@on(16503)
def trade_answer(world, p, pkt):
    yes, eid = pkt.get('HI', 0x0C)
    q = world.players.get(eid)
    if p.invites.pop('trade', None) != eid or not q:
        return
    if yes != 1 or not near(p, q) or p.trade or q.trade:
        return q.send(Writer(16508).u16(2).u32(p.eid).raw(fixed(p.name, NAME)).build())
    p.trade = q.trade = Trade(p, q)
    for a, b in ((p, q), (q, p)):
        a.send(Writer(16508).u16(1).u32(b.eid).raw(fixed(b.name, NAME)).build())


@on(16504)
def trade_lock(world, p, pkt):
    """6 x {u8 bag, u64 guid, u8 count}, 3 pets at 0x49 (u8 n, 3 x u64 guid), u32 coins at 0x62."""
    from . import pets
    from .systems import pet_gear
    t = p.trade
    if not t or t.sides[p] is not None:
        return
    offer, seen = [], set()
    for i in range(min(TRADE_ITEMS, pkt.get('B', 0x0C))):
        _, guid, count = pkt.get('BQB', 0x0D + 10 * i)
        key, it = world.bags.by_guid(p, guid)
        info = it and DATA.item(it['id'])
        if not it or guid in seen or key[0] == gear.STORAGE or it.get('bound') or not info.tradeable or not 0 < count <= it['count']:
            text(p, 'Unable to trade bound items.')
            return trade_end(t, 3, 16513)
        seen.add(guid)
        offer.append((key, it, count))
    pet_offer, seen_pets = [], set()
    for i in range(min(TRADE_PETS, pkt.get('B', 0x49))):
        pguid = pkt.get('Q', 0x4A + 8 * i)
        if not pguid:
            continue
        d = world.pets.find(p, pguid)
        if not d or pguid in seen_pets or pets.locked(d) or pets.busy(p, d) or pet_gear.bound_gear(d):
            text(p, 'Unable to trade this pet right now.')
            return trade_end(t, 3, 16513)
        seen_pets.add(pguid)
        pet_offer.append(d)
    coins = pkt.get('I', 0x62)
    if coins > p.attrs.get(A.COINS, 0):
        return trade_end(t, 3, 16513)
    t.sides[p] = (offer, pet_offer, coins)
    p.send(Writer(16509).u16(0).build())
    w = Writer(16510).u8(len(offer))
    for i in range(TRADE_ITEMS):
        w.raw(items.pack(dict(offer[i][1], count=offer[i][2]), 0, i) if i < len(offer) else items.empty(0, i))
    w.u8(len(pet_offer))
    for i in range(TRADE_PETS):
        if i < len(pet_offer):
            w.u64(pet_offer[i]['guid']).raw(fixed(pet_offer[i]['name'], NAME))
        else:
            w.raw(bytes(0x17))
    t.other(p).send(w.u32(coins).build())


@on(16505)
def trade_cancel(world, p, pkt):
    trade_drop(p)


@on(16506)
def trade_confirm(world, p, pkt):
    from . import pets
    from .systems import pet_gear
    t = p.trade
    if not t or None in t.sides.values():
        return
    t.confirmed.add(p)
    if len(t.confirmed) < 2:
        return
    a, b = t.sides
    bags = world.bags
    ok = near(a, b) and all(
        q.attrs.get(A.COINS, 0) >= t.sides[q][2]
        and all(q.bags.get(k) is it and it['count'] >= n for k, it, n in t.sides[q][0])
        and all(d in q.pets and not pets.locked(d) and not pets.busy(q, d) and not pet_gear.bound_gear(d) for d in t.sides[q][1])
        for q in (a, b))
    ok = ok and all(
        bags.fits(taker, [(it['id'], n) for _, it, n in t.sides[giver][0]])
        and len(taker.pets) - len(t.sides[taker][1]) + len(t.sides[giver][1]) <= pets.max_pets(taker) + taker.vars.get('pet_room', 0)
        for giver, taker in ((a, b), (b, a)))
    if not ok:
        return trade_end(t, 4, 16513)
    moved = {q: [bags.take_slot(q, k, n) for k, _, n in t.sides[q][0]] for q in (a, b)}
    moved_pets = {q: list(t.sides[q][1]) for q in (a, b)}
    for q in (a, b):
        for d in moved_pets[q]:
            world.pets.drop(q, d)
    for giver, taker in ((a, b), (b, a)):
        for it in moved[giver]:
            bags.give(taker, it, 16)
        for d in moved_pets[giver]:
            world.pets.add(taker, d)
        if t.sides[giver][2]:
            world.events.add(giver, A.COINS, -t.sides[giver][2])
            world.events.add(taker, A.COINS, t.sides[giver][2])
    world.db.save_roles(a.to_role(), b.to_role())          # one transaction, so nothing can be duplicated
    trade_end(t, 0, 16513)


# ------------------------------------------------------------------ duels and PK mode
@on(17606)
def duel_request(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if q and q is not p and near(p, q) and not p.duel and not q.duel and not q.dead and p.name not in q.blocked_names():
        q.invites['duel'] = p.eid
        q.send(Writer(17606, p.eid).u32(p.eid).build())


@on(17607)
def duel_answer(world, p, pkt):
    eid, refused = pkt.get('IB', 0x0C)                    # 0 accepted, 1 refused, both ways
    q = world.players.get(eid)
    if p.invites.pop('duel', None) != eid or not q:
        return
    yes = refused == 0
    q.send(Writer(17607, p.eid).u32(p.eid).u8(0 if yes else 1).build())
    if yes and near(p, q) and not p.duel and not q.duel:
        p.duel, q.duel = q.eid, p.eid
        for a, b in ((p, q), (q, p)):
            a.send(Writer(17608).u32(b.eid).f32((p.x + q.x) / 2, (p.y + q.y) / 2, 0.0).build())


def duel_end(world, loser):
    winner = world.players.get(loser.duel)
    loser.duel = 0
    if winner:
        winner.duel = 0
        loser.map.broadcast(loser, Writer(17609).u32(winner.eid).u32(loser.eid).build())


@on(17602)
def pk_mode(world, p, pkt):
    """u8 on/off. Broadcasts 17605 (name color, preserving red infamy) and 17611 (PK mode icon)."""
    mode = pkt.get('B', 0x0C) if p.level >= 30 else 0
    if mode != p.pk_mode:
        p.pk_mode = mode
        p.map.broadcast(p, P.pk_color_packet(p))
        p.map.broadcast(p, Writer(17611, p.eid).u8(mode).build())


@on(17603)
def pk_protect(world, p, pkt):
    """Bits of PKState_Protect1-5: whom the player does not want to hit."""
    p.pk_protect = pkt.get('B', 0x0C)


# ------------------------------------------------------------------ titles and emotes
def grant_title(world, p, title):
    if title not in p.titles:
        p.titles.add(title)
        p.send(Writer(14003).u16(title).u8(1).build())
        if hasattr(world, 'quests'):
            world.quests.begin(p)
            world.quests.recheck(p)


def name_title(world, p):
    """"%s's Disciple" and the couple title carry a name."""
    fn = world.friends.titles.get(p.title)
    p.title_name = fn(p) if fn else ''


def title_packet(p, hide=0):
    """14005: u16 title, u8 hidden, u32, char name[] (0x6E7B50 reads it at +0x13 for titles 28 and 65)"""
    return Writer(14005, p.eid).u16(p.title or 0xFFFF).u8(hide).u32(0).raw(fixed(p.title_name, 64)).build()


def announce_title(world, p, hide=0):
    name_title(world, p)
    p.map.broadcast(p, title_packet(p, hide))


@on(14004)
def choose_title(world, p, pkt):
    title, hide = pkt.get('HB', 0x0C)
    if title in p.titles or title in (0, 0xFFFF):
        p.title = title if title != 0xFFFF else 0
        announce_title(world, p, hide)


ACTION_BOOKS = {
    61101: 57004, 61102: 57005, 61103: 57006, 61104: 57007, 61105: 57008, 61106: 57001, 61107: 57010,
    61108: 57011, 61109: 57012, 61110: 57013, 61111: 57014, 61112: 57015, 61113: 57016, 61114: 57017,
    61115: 57018, 61116: 57019, 61117: 57020, 61118: 57021, 61119: 57022, 61120: 57023, 61121: 57024,
    61122: 57025, 61123: 57026, 61124: 57027, 61125: 57028, 61126: 57002, 61127: 57031, 61128: 57032,
    61129: 57033, 61130: 57034, 61131: 57035, 61132: 57036, 61133: 57037, 61134: 57038, 61135: 57039,
}


def action_book(world, p, it, info, target):
    """Action Books (61101..61135): teach emotes (57001..57039) via S2C 22003 (0x66D200) and persist in 1013 +0xEA85."""
    eid = ACTION_BOOKS.get(info.id)
    if not eid:
        return False
    emotes = p.vars.setdefault('emotes', [])
    if eid in emotes:
        text(p, 'You have already learned this action.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    emotes.append(eid)
    p.send(Writer(22003).u16(0).u16(eid).build())
    em_info = DATA.item(eid)
    text(p, 'Learned action: %s.' % (em_info.name.strip() if em_info else str(eid)))
    return True


def is_paired_emote(eid):
    info = DATA.item(eid)
    return bool(info and info.type == 7 and len(info.raw) > 0xBD and info._u('B', 0xBD))


@on(22006)
def emote(world, p, pkt):
    eid, target, x, y, angle, flag = pkt.get('HIfffB', 0x0C)
    if is_paired_emote(eid):
        q = world.players.get(target)
        if not q or q is p or q.dead or not near(p, q, 12) or p.name in q.blocked_names():
            return p.send(Writer(22007).u16(9 if not q else 8 if q is p else 10).u32(p.eid).u32(target).u16(eid).u8(flag).u32(0).build())
        q.invites['emote'] = (p.eid, eid, x, y, angle)
        return q.send(Writer(22010).u32(p.eid).u16(eid).f32(x, y, angle).build())
    p.map.broadcast(p, Writer(22007).u16(0).u32(p.eid).u32(target).u16(eid).u8(flag).u32(0).build())


@on(22011)
def emote_answer(world, p, pkt):
    """MSG_EMOTE_INVITE_PLAY_EMOTE_RESULT (sender 0x6036C0): u8 accept, u32 inviter, u16 emote, 3 x f32 x/y/angle."""
    accept, inviter, eid, x, y, angle = pkt.get('BIHfff', 0x0C)
    saved = p.invites.pop('emote', None)
    q = world.players.get(inviter)
    if not saved or saved[0] != inviter or saved[1] != eid or not q or not near(p, q, 12):
        return
    if not accept:
        return q.send(Writer(22011).u8(0).u32(p.eid).u16(eid).f32(x, y, angle).build())
    q.map.broadcast(q, Writer(22007).u16(0).u32(q.eid).u32(p.eid).u16(eid).u8(0).u32(0).build())


@on(22008)
def emote_stop(world, p, pkt):
    p.map.broadcast(p, Writer(22009).u16(0).raw(pkt.raw[0x0C:0x12]).build())


@on(11021)
def follow(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if q and near(p, q, 45):
        p.send(Writer(11022).u32(q.eid).build())


def setup(world):
    from .bags import USES
    if action_book not in USES:
        USES.append(action_book)
    world.teams, world.friends = Teams(world), Friends(world)
    world.listen('title', lambda p, t: grant_title(world, p, t))
    world.listen('leave', trade_drop)
    world.listen('map', trade_drop)
    world.listen('leave', lambda p: p.duel and duel_end(world, p))
