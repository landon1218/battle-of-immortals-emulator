"""Clans ("battle teams" in the client's code): founding, inviting, leaving, the Battle window, looking at someone else's record.

C>S 22302 (33) create: name[15] @0C, u32 0 @1C, u8 kind 2 @20 (0x612BB0) -> 22304 u16 code: 0 ok, 1000 taken, 1001 bad, 1002 error, 1004 too short
C>S 22307 (31) invite: name[15] @0C, u32 team @1B (0x612CD0) -> 22308 {team name[15] @0C, inviter[15] @1B, u32 team @2A}
C>S 22309 (17) answer: u8 yes @0C, u32 team @0D (0x67AD80)
C>S 22310 / 22311 (20) expel / new leader: u32 member, u32 team;  22312 / 22313 (16) leave / disband: u32 team
S>C 22322 {u32 member, u32 team} joined, 22323 the same left, 22324 {u32 team, u32 member, u8 online, u8 tell}, 22326 {u32 team} gone,
    22327 {u32 member, u32 team} new leader
S>C 22325 stream u32 team, team (0x608AA0): u32 id, u8 kind, str name, u32 leader, u8, u32, u32 wins, u32 losses, u32 score, u8, u32 x 3,
    u16 n, n x member (0x671700): u32 id, str name, u8, u8 class, u32, u32 wins, u32 losses, u32 score, u8 online
C>S 22216 (16) u32 player + 22336 (22) u8 1, u32 player, u8 2, u32 0: record of another player (0x861770)
    -> 22217 stream u32 score, u32 wins, u32 losses, u32 ability, u32 (0x869B40) and 22337 stream team (0x869C00)
C>S 22218 (12) teams of the cup -> 22219 stream u8 stage, u8 round, u16 n groups; there is no cup, so none
C>S 22206 (24) login to the cross-realm battlefield server, only after 22203; there is none here

This client version hides the buttons Add member, Leave and Disband of the Battle window (moved off the screen in battle_main.ui), so the same
is offered by the guild coordinators' dialogue and "/clan" style commands are not needed. Own values: cost, level, size, points of a battle."""
import logging
import re

from .. import attrs as A
from .. import npcs
from ..handlers import on
from ..social import text
from ..wire import Writer
from .battlefield import ABILITY, LOSSES, SCORE, WINS

log = logging.getLogger('clan')
KIND, COST, MIN_LEVEL, SIZE = 2, 100000, 60, 10
NAME = re.compile(r'^[A-Za-z0-9\u4e00-\u9fff ]{3,14}$')
OK, TAKEN, BAD, ERROR, SHORT = 0, 1000, 1001, 1002, 1004
WIN_POINTS, LOSS_POINTS = 30, -10
KEY = 'clans'


class Clans:
    def __init__(self, world):
        self.world = world
        d = world.db.load(KEY, {'next': 1, 'all': {}})
        self.next, self.all = d['next'], {int(k): v for k, v in d['all'].items()}
        world.listen('login', self.login)
        world.listen('leave', self.logout)
        world.listen('arena', self.fought)

    def save(self):
        self.world.db.store(KEY, {'next': self.next, 'all': self.all})

    def of(self, rid):
        return next((t for t in self.all.values() if str(rid) in t['members']), None)

    def online(self, t):
        return [q for rid in t['members'] if (q := self.world.players.get(int(rid)))]

    def tell(self, t, pkt):
        for q in self.online(t):
            q.send(pkt)

    def show(self, t):
        self.tell(t, team_out(Writer(22325).u32(t['id']), t, self.world).build())

    @staticmethod
    def member(p):
        return {'name': p.name, 'prof': p.profession, 'wins': 0, 'losses': 0, 'score': 0}

    # -- life of a clan
    def create(self, p, name):
        if len(name) < 3:
            return SHORT
        if not NAME.match(name):
            return BAD
        if any(t['name'].lower() == name.lower() for t in self.all.values()):
            return TAKEN
        if self.of(p.eid) or p.level < MIN_LEVEL:
            text(p, 'You already belong to a clan.' if self.of(p.eid) else 'You need to be level %d to found a clan.' % MIN_LEVEL)
            return ERROR
        if not self.world.events.add(p, A.COINS, -COST):
            text(p, 'Founding a clan costs %d coins.' % COST)
            return ERROR
        t = {'id': self.next, 'name': name, 'leader': p.eid, 'members': {str(p.eid): self.member(p)}, 'wins': 0, 'losses': 0, 'score': 0}
        self.next += 1
        self.all[t['id']] = t
        self.save()
        log.info('%s founded the clan %s', p.name, name)
        return OK

    def join(self, t, p):
        t['members'][str(p.eid)] = self.member(p)
        self.save()
        self.show(t)
        self.tell(t, Writer(22322).u32(p.eid).u32(t['id']).build())

    def remove(self, t, rid):
        """Leave or expelled; the clan ends with its last member."""
        pkt = Writer(22323).u32(rid).u32(t['id']).build()
        self.tell(t, pkt)
        t['members'].pop(str(rid), None)
        if not t['members']:
            del self.all[t['id']]
        elif t['leader'] == rid:
            self.promote(t, int(next(iter(t['members']))))
        self.save()
        if t['members']:
            self.show(t)

    def promote(self, t, rid):
        t['leader'] = rid
        self.save()
        self.show(t)
        self.tell(t, Writer(22327).u32(rid).u32(t['id']).build())

    def disband(self, t):
        self.tell(t, Writer(22326).u32(t['id']).build())
        del self.all[t['id']]
        self.save()

    # -- events
    def login(self, p):
        t = self.of(p.eid)
        if t:
            p.send(team_out(Writer(22325).u32(t['id']), t, self.world).build())
            self.state(t, p, 1)

    def logout(self, p):
        t = self.of(p.eid)
        if t:
            self.state(t, p, 0)

    def state(self, t, p, online):
        for q in self.online(t):
            if q is not p:
                q.send(Writer(22324).u32(t['id']).u32(p.eid).u8(online).u8(1).build())

    def fought(self, p, won):
        """A battle of a member counts for the clan too."""
        t = self.of(p.eid)
        if t:
            for d in (t, t['members'][str(p.eid)]):
                d['wins'], d['losses'] = d['wins'] + bool(won), d['losses'] + (not won)
                d['score'] = max(0, d['score'] + (WIN_POINTS if won else LOSS_POINTS))
            self.save()
            self.show(t)


def team_out(w, t, world):
    if not t:
        return w.u32(0).u8(KIND).string('').u32(0).u8(0).u32(0).u32(0).u32(0).u32(0).u8(0).u32(0).u32(0).u32(0).u16(0)
    w.u32(t['id']).u8(KIND).string(t['name']).u32(t['leader']).u8(1).u32(0).u32(t['wins']).u32(t['losses']).u32(t['score']).u8(0).u32(0).u32(0).u32(0)
    w.u16(len(t['members']))
    for rid, m in t['members'].items():
        w.u32(int(rid)).string(m['name']).u8(0).u8(m['prof']).u32(0).u32(m['wins']).u32(m['losses']).u32(m['score']).u8(1 if int(rid) in world.players else 0)
    return w


def mine(world, p, team_id, leader=False):
    """The player's clan if the packet names it (and the player leads it)."""
    t = world.clans.of(p.eid)
    return t if t and t['id'] == team_id and (not leader or t['leader'] == p.eid) else None


@on(22302)
def create(world, p, pkt):
    code = world.clans.create(p, pkt.cstr(0x0C, 15).strip())
    p.send(Writer(22304).u16(code).build())
    if code == OK:
        world.clans.show(world.clans.of(p.eid))


@on(22307)
def invite(world, p, pkt):
    t, q = mine(world, p, pkt.get('I', 0x1B), True), world.find(pkt.cstr(0x0C, 15))
    if not t:
        return
    if not q or world.clans.of(q.eid):
        return text(p, 'This player is offline or already in a clan.')
    if len(t['members']) >= SIZE:
        return text(p, 'A clan has at most %d members.' % SIZE)
    q.invites['clan'] = t['id']
    q.send(Writer(22308).fixed(t['name'], 15).fixed(p.name, 15).u32(t['id']).build())


@on(22309)
def answer(world, p, pkt):
    yes, team = pkt.get('BI', 0x0C)
    if p.invites.pop('clan', None) != team:
        return
    t = world.clans.all.get(team)
    if yes and t and not world.clans.of(p.eid) and len(t['members']) < SIZE:
        world.clans.join(t, p)
    elif t and (q := world.players.get(t['leader'])):
        text(q, '%s did not join the clan.' % p.name)


@on(22310)
def expel(world, p, pkt):
    member, team = pkt.get('II', 0x0C)
    t = mine(world, p, team, True)
    if t and member != p.eid and str(member) in t['members']:
        world.clans.remove(t, member)


@on(22311)
def new_leader(world, p, pkt):
    member, team = pkt.get('II', 0x0C)
    t = mine(world, p, team, True)
    if t and member != p.eid and str(member) in t['members']:
        world.clans.promote(t, member)


@on(22312)
def leave(world, p, pkt):
    t = mine(world, p, pkt.get('I', 0x0C))
    if t:
        world.clans.remove(t, p.eid)


@on(22313)
def disband(world, p, pkt):
    t = mine(world, p, pkt.get('I', 0x0C), True)
    if t:
        world.clans.disband(t)


@on(22216)
def record(world, p, pkt):
    """Values of someone else's Battle page; offline characters show zeros."""
    q = world.players.get(pkt.get('I', 0x0C))
    a = q.attrs if q else {}
    p.send(Writer(22217).u32(a.get(SCORE, 0)).u32(a.get(WINS, 0)).u32(a.get(LOSSES, 0)).u32(a.get(ABILITY, 0)).u32(0).build())


@on(22336)
def team_of(world, p, pkt):
    p.send(team_out(Writer(22337), world.clans.of(pkt.get('I', 0x0D)), world).build())


@on(22218)
def cup(world, p, pkt):
    p.send(Writer(22219).u8(0).u8(0).u16(0).build())


@on(22206)
def zone_login(world, p, pkt):
    """Only follows a 22203 from us, which is never sent."""


def options(world, p, npc):
    """Leave and disband, whose buttons are hidden in this client; next to the function "Create Clan" (76)."""
    t = world.clans.of(p.eid)
    if not t or not re.search(r'coordinator|guild administrator', npc.row_title, re.I):
        return []
    out = [('Leave the clan %s' % t['name'], lambda: world.clans.remove(t, p.eid))]
    if t['leader'] == p.eid:
        out.append(('Disband the clan %s' % t['name'], lambda: world.clans.disband(t)))
        mates = [q for q in (p.team.members if p.team else []) if q is not p and not world.clans.of(q.eid)]
        out += [('Invite %s to the clan' % q.name, lambda q=q: ask(p, q, t)) for q in mates]
    return out


def ask(p, q, t):
    if len(t['members']) < SIZE:
        q.invites['clan'] = t['id']
        q.send(Writer(22308).fixed(t['name'], 15).fixed(p.name, 15).u32(t['id']).build())


def setup(world):
    world.clans = Clans(world)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
