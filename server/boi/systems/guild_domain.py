"""Territory War: 33 territories (Domain.slk), declaring, battles with war vehicles, foraging. The rules are the client's own help text
(DomainIntro.slk) and Upth's speech.

Phases the client knows (0x7956C0): 2 declaring, 3 preparing, 4 fighting, 5 foraging, anything else idle. Week: declare Friday 12:00-22:00,
fight Saturday 21:00-22:00 (defenders enter from 20:00), forage Sunday 12:00 - Friday 12:00.

S>C 23602 (0x78DA40): u32, u8 phase, u16 n {u32 id, territory}, u32, u32, u16 n {u32 id being declared}; 23603 one territory: u32 id, territory;
23604 u8 phase, u32; 23623 only the last list; 23605 (0x74A7D0) own declaration: u32 territory, u32, str, u32; 23611 answer to 23610, the
window "Enter Territory War": u32 territory @0C, u32 "Current Map", u32 "Execution Left", u16 "Execution Cost" @18.
Territory (0x7699A0): u32 id, u8 state (1 declaring, 2 fighting, 3 decided, 4 held), u32, u32 owner guild, str its name, u16 n {u32 guild,
str name} attackers, u8 1 = the owner's chosen base, u8 1 = successfully defended, u64.
21507 crystals and gates, 21508 own members: u16 n {u32 id, str name, u32, u32 guild, f32 x, f32 y, u8}; 21511 vehicles: u16 most, then the same
list; 21509 the battle is over: u8, u32 winner guild @0D (opens the result window with 10 s to go); 21506 leave.
C>S 23607 {u32 territory, u8} enter: 0-2 attacker entrance A, B, C, 3 defender entrance, foraging sends 0; 23608 {u32 territory, u32 coins, u8 1} declare; 23609 {u32} cancel;
23610 {u32} details; 23612 {u32} choose the base; 23615 own declaration.

Vehicles (Vehicle.slk, monster rows of kind vehicle) are 1046 snapshots with flag 0x200, the text after the monster id is the driver's name.
23530 {u32 vehicle} get in -> 23522 {u32 vehicle, u32 type, u8 seat}; 23531 {u32 vehicle, u8} get out -> 23523 {u8 1}; 23532 {u8 seat, u8} ->
23524 {u8 seat, u8 ok}; 23526 stream {u32 vehicle, str driver}; 23527 {u32 vehicle, u32 guild}.

The area map of all three battlefields names the places: the defender's keep in the north with the Territory Crystal, energy crystals in the four
corners; the attacker's keep in the south. A neutral energy crystal is touched (skill 9914) to win it, an enemy's has to be broken first.

OWN: exact spots, what an energy crystal is good for (a new vehicle now and then), its life, movement without an arsenal and per battle, rewards."""
import datetime
import random
import time
from functools import cache

from .. import attrs as A
from .. import combat, npcs, stats
from .. import packets as P
from ..chat import command_
from ..data import DATA
from ..entities import Monster, Npc, Player
from ..guild import LEADER, building
from ..handlers import on
from ..skills import BOOK
from ..social import text
from ..wire import Writer
from . import dungeons
from .guild_build import ARSENAL, MANOR

IDLE, DECLARE, PREPARE, FIGHT, FORAGE = 1, 2, 3, 4, 5
DECLARING, FIGHTING, DECIDED, HELD = 1, 2, 3, 4
JUNIOR, SENIOR, ADVANCED = 0, 1, 2
WAR_LEVEL = 75
BATTLE_TIME = 3600                                   # "The battle lasts for 1 Hr."
ATTACKERS = 6                                       # guilds that may declare war on one territory
MOVEMENT = {0: 4, 1: 6, 2: 8, 3: 10, 4: 12, 5: 14}   # a week, by arsenal (building text; 4 without one is ours)
MOVEMENT_COST = 2
LEADERSHIP = {JUNIOR: 100, SENIOR: 100, ADVANCED: 1000}
CRYSTAL, ATTACKER_CRYSTAL = 59228, 59227
# world units, read off the area map
KEEP, CAMP = (166.5, 66.0), (166.5, 250.0)           # where the two sides start
PLACES = {CRYSTAL: (166.5, 60.0), ATTACKER_CRYSTAL: (166.5, 257.0), 59253: (166.5, 86.0), 59254: (113.0, 68.0), 59255: (224.0, 68.0), 59270: (166.5, 227.0)}
GATES = (59253, 59254, 59255)                        # south, west, east gate of the defender; 59270 is the attacker's north gate
ENTRANCES = [(166.5, 246.0), (76.5, 159.0), (257.0, 159.0)]             # A, B, C
ENERGY = {'Red': (59282, 59274, 59275, (73.0, 248.0)), 'Blue': (59283, 59276, 59277, (257.0, 222.0)), 'Yellow': (59284, 59278, 59279, (69.0, 63.0)),
          'Gold': (59285, 59280, 59281, (257.0, 61.0))}                 # neutral, attacker's, defender's row, place
ENERGY_HP, ENERGY_EVERY, MOST_VEHICLES = 30_000, 120.0, 8
VEHICLES = (59256, 59258, 59260, 59268)              # Magic Butcher, Tank Killer, Lord of Destruction, Magical Cannon
VEHICLE_BACK = 60.0
CRYSTAL_BY_VEHICLE = 10                              # one blow takes 1 off gates and crystals, a vehicle's 10 off a crystal
GEM, PARTICLE, EXTRACTOR, GEMS = 41091, 4667, 19915, 30
HONOR_COIN, ORACLE = 4988, 59326
FARMOTH, UPTH = 1928, 1927
F_VEHICLE = 0x208
DEFENCE, ATTACK = 'D', 'A'                          # sides of a battle
PRIZE_SHARE = .3                                     # of the declaration fees goes to the winning leader
REWARD = {True: (.05, 30, 200_000, 7_000, 20), False: (.02, 15, 80_000, 2_500, 8)}       # won: share of a level, contribution, fund, development, honor coins


class Row:
    def __init__(self, r):
        self.id, self.name, self.rank = int(r[0]), DATA.text(r[1]), int(r[2])
        self.next_to = [int(x) for x in r[3].split(',') if x]
        self.coins, self.index, self.realm, self.fund, self.dev = int(r[4]), int(r[5]), int(r[6]), int(r[8]), int(r[9])


@cache
def rows():
    return {r.id: r for r in map(Row, DATA.rows('Domain'))}


def phase_at(now=None):
    t = now or datetime.datetime.now()
    day, h = t.isoweekday(), t.hour
    if day == 5:
        return FORAGE if h < 12 else DECLARE if h < 22 else PREPARE
    if day == 6:
        return PREPARE if h < 20 else FIGHT if h < 22 else IDLE
    return IDLE if day == 7 and h < 12 else FORAGE


class Domains:
    def __init__(self, world):
        self.world, self.guilds = world, world.guilds
        d = world.db.load('domains', {})
        self.owner = {int(k): v for k, v in d.get('owner', {}).items()}
        self.base = {int(k): v for k, v in d.get('base', {}).items()}                  # guild -> territory
        self.attackers = {int(k): v for k, v in d.get('attackers', {}).items()}        # territory -> [guild]
        self.result = {int(k): v for k, v in d.get('result', {}).items()}              # territory -> 1 defended, 0 taken
        self.fees = {int(k): v for k, v in d.get('fees', {}).items()}
        self.phase, self.forced = d.get('phase', IDLE), False
        self.battles, self.next = {}, 0.0
        world.listen('tick', self.tick)
        world.listen('login', lambda p: p.send(self.all_packet()))
        world.listen('guild gone', self.gone)

    def store(self):
        self.world.db.store('domains', {'owner': self.owner, 'base': self.base, 'attackers': self.attackers, 'result': self.result, 'fees': self.fees, 'phase': self.phase})

    # -- packets
    def held(self, g):
        return [i for i, o in self.owner.items() if g and o == g['id']]

    def name(self, gid):
        return self.guilds.all[gid]['name'] if gid in self.guilds.all else ''

    def state(self, i):
        if self.phase in (DECLARE, PREPARE):
            return DECLARING if self.attackers.get(i) else HELD
        if self.phase == FIGHT and self.attackers.get(i):
            return DECIDED if i in self.result else FIGHTING
        return HELD

    def territory(self, w, i):
        o, foes = self.owner.get(i, 0), self.attackers.get(i, ())
        w.u32(i).u8(self.state(i)).u32(0).u32(o).string(self.name(o)).u16(len(foes))
        for g in foes:
            w.u32(g).string(self.name(g))
        return w.u8(1 if o and self.base.get(o) == i else 0).u8(self.result.get(i, 0)).raw(bytes(8))

    def ids(self, w):
        declared = [i for i, a in self.attackers.items() if a]
        w.u16(len(declared))
        for i in declared:
            w.u32(i)
        return w

    def all_packet(self):
        w = Writer(23602).u32(0).u8(self.phase).u16(len(rows()))
        for i in rows():
            self.territory(w.u32(i), i)
        return self.ids(w.u32(0).u32(0)).build()

    def one(self, i):
        return self.territory(Writer(23603).u32(i), i).build()

    def everyone(self, *pkts):
        for q in self.world.players.values():
            for pkt in pkts:
                q.send(pkt)

    def declared_by(self, g):
        return next((i for i, a in self.attackers.items() if g and g['id'] in a), 0)

    def own(self, p):
        """23605"""
        i = self.declared_by(p.guild)
        p.send(Writer(23605).u32(i).u32(self.fees.get(p.guild_id, 0) if i else 0).string(rows()[i].name if i else '').u32(0).build())

    # -- the week
    def tick(self, now):
        if now < self.next:
            return
        self.next = now + 2
        if not self.forced and phase_at() != self.phase:
            self.turn(phase_at())
        for b in list(self.battles.values()):
            b.tick(now)

    def turn(self, phase):
        old, self.phase = self.phase, phase
        if old == FIGHT:
            for i, foes in self.attackers.items():
                if foes and i not in self.result:                      # nobody took it in time
                    self.decide(i, self.owner.get(i, 0))
            for b in list(self.battles.values()):
                b.end()
            self.pay()
            self.attackers, self.fees = {}, {}
        if phase == DECLARE:
            self.attackers, self.result, self.fees = {}, {}, {}
        self.store()
        self.everyone(self.all_packet())
        words = {DECLARE: 'Guild leaders can now declare war on a territory at Farmoth in the Guild Manor.', FIGHT: 'The Territory War has begun! Enter through Farmoth.',
                 FORAGE: 'The Territory Foraging Grounds are open for the guilds that hold a territory.'}.get(phase)
        if words:
            from ..chat import announce
            announce(self.world, words)

    def gone(self, g):
        for i in self.held(g):
            del self.owner[i]
        for a in self.attackers.values():
            if g['id'] in a:
                a.remove(g['id'])
        self.base.pop(g['id'], None)
        self.store()
        self.everyone(self.all_packet())

    # -- declaring; the refusals are the ones the client words itself (0x77BE50)
    def refuse(self, p, i):
        g, r = p.guild, rows().get(i)
        if not self.guilds.can(p, LEADER):
            return 'You are not the Guild Leader, you can not declare Territory War.'
        if self.phase != DECLARE or not r:
            return 'War can be declared on Friday from 12:00 to 22:00.'
        if self.declared_by(g):
            return 'Can only declare war on one Territory per week'
        own = self.held(g)
        if i in own:
            return 'You can not declare war on your own territory.'
        if g['level'] < r.rank + 1:
            return "Your Guild's level is not high enough. Can not declare war."
        if r.rank == SENIOR and len(own) < 2:
            return 'Your Guild must acquire two territories before you can declare war on a Senior territory.'
        if r.rank == ADVANCED and (len(own) < 3 or not any(rows()[o].rank == SENIOR for o in own)):
            return 'Your Guild must acquire three territories and a Senior territory before you can declare war on a Advanced territory.'
        if own and not any(o in r.next_to for o in own):
            return 'This Territory is not adjacent to your Territory.'
        if len(self.attackers.get(i, ())) >= ATTACKERS:
            return 'Too many guilds have already declared war on this territory.'
        if g['money'] <= r.fund or g['exp'] <= r.dev:
            return 'Insufficient Guild Resources (Fund, Development), failed to declare the war'

    def declare(self, p, i, coins):
        err = self.refuse(p, i)
        if err:
            return text(p, err)
        r = rows()[i]
        if coins < r.coins or not self.world.events.add(p, A.COINS, -coins):
            return text(p, 'You do not have enough Coins. You cannot declare war.')
        self.guilds.gain(p.guild, -r.fund, -r.dev)
        self.attackers.setdefault(i, []).append(p.guild_id)
        self.fees[p.guild_id] = coins
        self.changed(p, i)
        self.guilds.say(p.guild, 'Our Guild has declared war on this Territory: %s' % r.name)

    def cancel(self, p, i):
        if self.phase == DECLARE and self.guilds.can(p, LEADER) and p.guild_id in self.attackers.get(i, ()):
            self.attackers[i].remove(p.guild_id)
            self.fees.pop(p.guild_id, None)
            self.changed(p, i)

    def changed(self, p, i):
        self.store()
        self.everyone(self.one(i), self.ids(Writer(23623)).build())
        self.own(p)

    # -- battles
    def moves(self, p):
        """Movement left this week."""
        m, week = self.guilds.member(p), time.strftime('%G-%V')
        if m.get('moves_of') != week:
            m['moves'], m['moves_of'] = MOVEMENT[building(p.guild, ARSENAL)], week
        return m['moves']

    def enter(self, p, i, gate):
        r, g = rows().get(i), p.guild
        if not r or not g:
            return
        if p.level < WAR_LEVEL:
            return text(p, "You haven't reached LV75 and cannot enter Territory War")
        if self.phase == FORAGE:
            return self.forage(p, i)
        foes = self.attackers.get(i, [])
        mine = g['id'] == self.owner.get(i)
        if self.phase != FIGHT:
            return text(p, 'This is not Territory War time.')
        if not mine and g['id'] not in foes:
            return text(p, "It's not the declared Territory, can not enter Territory War")
        if not foes:
            return text(p, 'There is no need to defend if you cannot attack.')
        if i in self.result:
            return text(p, 'The current Territory War over is over.')
        if not mine and not self.forced and datetime.datetime.now().hour < 21:
            return text(p, 'Attackers can enter from 21:00.')
        b = self.battles.get(i) or Battle(self, i)
        if p.eid not in b.paid and not self.forced:                     # a phase set by a GM costs nothing
            if self.moves(p) < MOVEMENT_COST:
                return text(p, 'You do not have enough Movement this week.')
            self.guilds.member(p)['moves'] -= MOVEMENT_COST
            self.guilds.dirty = True
            b.paid.add(p.eid)
        b.come(p, gate)

    def decide(self, i, winner):
        """The battle for a territory is over: who holds it now. winner 0 = nobody owned or took it."""
        old = self.owner.get(i, 0)
        self.result[i] = 1 if winner == old else 0
        if winner:
            self.owner[i] = winner
        for g in {old, *self.attackers.get(i, ())} & self.guilds.all.keys():
            self.guilds.say(self.guilds.all[g], '%s: %s' % (rows()[i].name, ('%s holds the territory.' % self.name(winner)) if winner else 'nobody took the territory.'))
        if i in self.battles:
            self.battles[i].over(winner)
        self.store()
        self.everyone(self.one(i))

    def pay(self):
        """'The winning guilds will get some of declaration fee that accumulated during the week given to the guild leader'"""
        pot = sum(self.fees.values()) * PRIZE_SHARE
        winners = [self.owner[i] for i in self.result if self.owner.get(i) in self.guilds.all]
        for gid in set(winners):
            g = self.guilds.all[gid]
            q = self.guilds.leader(g)
            share = int(pot * winners.count(gid) / len(winners))
            if q and share:
                self.world.events.add(q, A.COINS, share)
                text(q, 'Your share of the declaration fees: %d coins.' % share)
            else:
                self.guilds.gain(g, fund=share)

    # -- foraging
    def forage(self, p, i):
        if self.owner.get(i) != p.guild_id:
            return text(p, 'Your Guild does not own this territory. Can not enter the Foraging Grounds.')
        m = self.world.instance(i, 'forage:%d:%d' % (i, p.guild_id), monsters=False)
        way = dungeons.route(i)[0]
        if m.game is None:
            m.game = Forage(CAMP)
            door(m, CAMP)
            for n, (x, y) in enumerate(way[2:]):
                if n % max(1, len(way) // GEMS) == 0:
                    m.spawn_group(DATA.monsters[GEM], x, y, 1)
        if not self.world.bags.count(p, EXTRACTOR):
            self.world.bags.give_new(p, EXTRACTOR, 1, 6, expires=int(time.time()) + 3600)
        self.world.teleport(p, i, *CAMP, m)


def door(m, at):
    """A way out, the client's NPC \"Portal\"."""
    n = Npc(DATA.npcs[dungeons.PORTAL_NPC])
    n.x, n.y = m.grid.nearest_free(at[0] + 4, at[1] + 2)
    n.lines = [('Leave', None, None)]
    m.add(n)


class Forage:
    def __init__(self, at):
        self.at = at

    def hostile(self, a, b):
        return False if isinstance(a, Player) and isinstance(b, Player) else None

    def revive_at(self, p):
        return self.at


class Vehicle(Monster):
    """A war machine: anyone of its guild may drive it; the driver's walking and skills are the machine's."""

    def __init__(self, row, x, y, guild):
        super().__init__(row, x, y)
        self.guild_id, self.driver, self.flags, self.summoned, self.cooldowns = guild, None, F_VEHICLE, True, {}
        self.speed = self.base_speed = max(4.0, row.run_speed)
        self.trapped = self.shielded = self.boost_ends = 0.0
        r = next((r for r in DATA.rows('Vehicle') if r[0] == str(row.id)), None)
        self.skills = [int(s) for s in r[6].split(';') if s] if r else []

    label = property(lambda s: s.driver.name if s.driver else '')

    def seen_by(self, p):
        p.send(Writer(23527).u32(self.eid).u32(self.guild_id).build())


class Battle:
    """All guilds that declared war on a territory against its owner, on one copy of the map. Attackers also fight each other."""

    def __init__(self, domains, i):
        self.d, self.world, self.domain = domains, domains.world, i
        self.defender = domains.owner.get(i, 0)
        self.map = m = self.world.instance(i, 'war:%d' % i, monsters=False)
        m.game, m.linger = self, BATTLE_TIME + 600
        self.ends, self.done, self.paid, self.next, self.back = time.monotonic() + BATTLE_TIME, None, set(), 0.0, []
        self.gates = [self.put(g, PLACES[g], DEFENCE) for g in GATES]
        self.north = self.put(59270, PLACES[59270], ATTACK)
        self.crystal = self.put(CRYSTAL, PLACES[CRYSTAL], DEFENCE)
        self.spear = self.put(ATTACKER_CRYSTAL, PLACES[ATTACKER_CRYSTAL], ATTACK)
        self.energy = {c: self.put(row[0], row[3], None) for c, row in ENERGY.items()}
        self.grown = time.monotonic()
        door(m, KEEP)
        door(m, CAMP)
        for side, (x, y), step in ((ATTACK, CAMP, -1), (DEFENCE, KEEP, 1)):
            for k, v in enumerate(VEHICLES):
                self.park(v, (x - 21 + 14 * k, y + 10 * step), side)
        domains.battles[i] = self

    def owner_of(self, side):
        """The guild id the client is told: it lets people of that guild (or anyone, 0) get in."""
        foes = self.d.attackers.get(self.domain, ())
        return self.defender if side == DEFENCE else foes[0] if side == ATTACK and len(foes) == 1 else 0

    def put(self, monster_id, at, side):
        e = self.map.spawn_group(DATA.monsters[monster_id], *at, 1)[0]
        e.camp, e.guild_id, e.summoned, e.still = side, self.owner_of(side), True, True
        return e

    def park(self, monster_id, at, side):
        x, y = self.map.grid.nearest_free(at[0] + 2, at[1])
        v = Vehicle(DATA.monsters[monster_id], x, y, self.owner_of(side))
        v.camp, v.place = side, (monster_id, at, side)
        return self.map.add(v)

    # -- the `game` of the map
    def side(self, e):
        """DEFENCE, ATTACK (things of the attackers) or the id of an attacking guild"""
        e = getattr(e, 'owner', None) or e
        if isinstance(e, Vehicle) and e.driver:
            e = e.driver
        if isinstance(e, Player):
            return DEFENCE if e.guild_id == self.defender else e.guild_id
        return getattr(e, 'camp', None)

    def hostile(self, a, b):
        """'Guild members will not be able to attack each other, but will be able to attack other Guilds.' Who sits in a machine is safe."""
        if getattr(b, 'vehicle', None):
            return False
        x, y = self.side(a), self.side(b)
        if x is None or y is None:
            return None
        return x != y and (DEFENCE in (x, y) or ATTACK not in (x, y))

    def may_drive(self, p, v):
        return (self.side(p) == DEFENCE) == (v.camp == DEFENCE)

    def damage(self, a, t):
        """Gates only give way to vehicles; the crystal behind them is safe while they all stand."""
        by_machine = isinstance(a, Vehicle)
        if t in self.gates or t is self.north:
            return 1 if by_machine else 0
        if t is self.crystal or t is self.spear:
            if not any(g.dead for g in (self.gates if t is self.crystal else [self.north])):
                return 0
            return CRYSTAL_BY_VEHICLE if by_machine else 1

    def revive_at(self, p):
        return KEEP if self.side(p) == DEFENCE else ENTRANCES[0]

    def closed(self):
        self.d.battles.pop(self.domain, None)

    def come(self, p, gate):
        mine = self.side(p) == DEFENCE
        self.world.teleport(p, self.domain, *(KEEP if mine else ENTRANCES[min(gate, 2)]), self.map)
        text(p, 'Defend the Territory Crystal!' if mine else 'Break a gate with a vehicle and destroy the Territory Crystal!')

    def fallen(self, e):
        if e in self.gates or e is self.north:
            for p in self.map.players.values():
                text(p, '%s has fallen!' % e.name)
        elif self.done is None and e is self.crystal:                   # it falls to the guild that hit it hardest
            hits = {}
            for eid, n in e.hate.items():
                q = self.map.fighter(eid)
                gid = getattr(getattr(q, 'owner', None) or q, 'guild_id', 0)
                if gid in self.d.attackers.get(self.domain, ()):
                    hits[gid] = hits.get(gid, 0) + n
            self.d.decide(self.domain, max(hits, key=hits.get) if hits else self.defender)
        elif e in self.energy.values() and e.camp:                       # broken: neutral again
            c = next(c for c, x in self.energy.items() if x is e)
            self.energy[c] = self.put(ENERGY[c][0], ENERGY[c][3], None)
        elif self.done is None and e is self.spear:                     # the attack is beaten back
            self.d.decide(self.domain, self.defender)
        elif isinstance(e, Vehicle):
            leave(self.world, e.driver) if e.driver else None
            if not getattr(e, 'once', False):
                self.back.append((time.monotonic() + VEHICLE_BACK, e.place))

    def over(self, winner):
        """Reward everyone inside and show the result window; it asks to leave after ten seconds."""
        if self.done is not None:
            return
        self.done, self.ends = winner, time.monotonic() + 20
        for p in list(self.map.players.values()):
            if p.guild:
                exp, offer, fund, dev, coins = REWARD[p.guild_id == winner]
                self.world.events.gain_exp(p, int(stats.exp_to_next(p.level) * exp))
                self.world.guilds.offer(p, offer)
                self.world.guilds.gain(p.guild, fund, dev)
                self.world.bags.give_new(p, HONOR_COIN, coins, 3)
            p.send(Writer(21509).u8(0).u32(winner).build())

    def end(self):
        for p in list(self.map.players.values()):
            if p.vehicle:
                leave(self.world, p)
        self.world.close_instance(self.map)
        self.closed()

    def touched(self, p, mo):
        """A neutral energy crystal was gathered."""
        c = next((c for c, x in self.energy.items() if x is mo), None)
        if c:
            side = DEFENCE if self.side(p) == DEFENCE else ATTACK
            e = self.energy[c] = self.put(ENERGY[c][1 if side == ATTACK else 2], ENERGY[c][3], side)
            e.hp = e.max_hp = ENERGY_HP
            for q in self.map.players.values():
                text(q, 'The %s Energy Crystal belongs to the %s now.' % (c, 'attackers' if side == ATTACK else 'defenders'))

    def grow(self):
        """Every two minutes an energy crystal builds a machine for its side."""
        for e in self.energy.values():
            if e.camp and sum(isinstance(v, Vehicle) and not v.dead and v.camp == e.camp for v in self.map.monsters.values()) < MOST_VEHICLES:
                self.park(random.choice(VEHICLES[:3]), (e.x + random.uniform(-6, 6), e.y + random.uniform(4, 8)), e.camp).once = True

    def spots(self, w, es):
        w.u16(len(es))
        for e in es:
            w.u32(e.eid).string(e.name).u32(0).u32(getattr(e, 'guild_id', 0)).f32(e.x, e.y).u8(0)
        return w.build()

    def tick(self, now):
        if now >= self.ends:
            if self.done is None:
                self.d.decide(self.domain, self.defender)
            else:
                self.end()
            return
        for t, place in [b for b in self.back if b[0] <= now]:
            self.back.remove((t, place))
            self.park(*place)
        if now >= self.grown + ENERGY_EVERY:
            self.grown = now
            self.grow()
        if now >= self.next and self.map.players:
            self.next = now + 5
            marks = self.spots(Writer(21507), [e for e in (self.crystal, self.spear, *self.energy.values()) if not e.dead])
            cars = [e for e in self.map.monsters.values() if isinstance(e, Vehicle) and not e.dead]
            cars = self.spots(Writer(21511).u16(len(VEHICLES)), cars)
            for p in self.map.players.values():
                p.send(marks)
                p.send(cars)
                p.send(self.spots(Writer(21508), [q for q in self.map.players.values() if q.guild_id == p.guild_id]))


# -- driving
def label(v):
    return Writer(23526).u32(v.eid).string(v.label).build()


def leave(world, p):
    v, p.vehicle = p.vehicle, None
    if not v:
        return
    v.driver = None
    p.x, p.y = p.map.grid.nearest_free(v.x + 1.5, v.y)
    p.send(Writer(23523).u8(1).build())
    v.map and v.map.broadcast(v, label(v))
    for pkt in P.positions([P.place(p)]):
        p.send(pkt)


@on(23530)
def get_in(world, p, pkt):
    v = p.map.monsters.get(pkt.get('I', 0x0C))
    if not isinstance(v, Vehicle) or v.dead or p.dead or p.vehicle or p.distance(v) > 8:
        return
    if v.driver or not (p.map.game.may_drive(p, v) if isinstance(p.map.game, Battle) else v.guild_id in (0, p.guild_id)):
        return text(p, 'This vehicle is not yours to drive.')
    if p.riding:
        from ..mounts import dismount
        dismount(world, p)
    v.driver, p.vehicle, p.auto = p, v, None
    p.send(Writer(23522).u32(v.eid).u32(v.monster_id).u8(1).build())
    v.map.broadcast(v, label(v))
    for q in list(p.map.watchers(p)):                              # the driver sits inside
        q.visible.pop(p.eid, None)
        q.send(P.remove_entities([p.eid]))


@on(23531)
def get_out(world, p, pkt):
    leave(world, p)


@on(23532)
def change_seat(world, p, pkt):
    """Vehicle.slk gives every machine one seat, the driver's."""
    seat = pkt.get('B', 0x0C)
    if p.vehicle:
        p.send(Writer(23524).u8(seat).u8(1 if seat == 1 else 0).build())


def drive(world, p, x, y, stop):
    """The driver's movement reports move the machine; both share one place."""
    v = p.vehicle
    now = time.monotonic()
    if v.dead or now < v.trapped:
        return
    if v.boost_ends and now > v.boost_ends:
        v.speed, v.boost_ends = v.base_speed, 0.0
        v.map.broadcast(v, P.attributes(v.eid, {A.SPEED: v.speed * 100}))
    v.face(x, y)
    v.x, v.y, p.x, p.y = x, y, x, y
    v.map.moves[v.eid] = P.stop_player(v) if stop else P.move_player(v)


HUGE, HIGH, WEAK = (40, 150), (25, 100), (5, 15)      # per cent of the machine's attack against people, against vehicles; words of the texts
# skill -> (radius, 0 = one target; against people; against vehicles; breaks buildings)
ARMS = {3867: (6, HUGE, WEAK, True), 3868: (0, HIGH, WEAK, True), 3869: (6, WEAK, HIGH, False), 3870: (5, WEAK, HIGH, False), 3871: (0, None, None, False),
        3872: (6, HUGE, WEAK, True), 3873: (5, HIGH, HIGH, True), 3880: (6, HUGE, WEAK, True), 3887: (3, WEAK, WEAK, True), 3888: (5, HUGE, HIGH, True),
        3889: (5, HUGE, HIGH, True)}
TRAP, TRAPPED = 3871, 8.0
BOOSTS = {3866: (1.5, 10.0), 3890: (2.0, 5.0)}       # speed factor, seconds
SHIELDS = {3874: 120.0, 3875: 120.0}                 # damage halved for this long


class Shot:
    """What combat.hit needs to know of a blow."""
    ignore_def, magic, flat, curhp_pct, maxhp_pct, maxmp_pct, element = False, 0, 0, 0, 0, 0, ''

    def __init__(self, phys):
        self.phys = phys


def fire(world, p, target_id, skill_id, x, y):
    """A skill of the machine: no mana, its own cooldown. The table holds only texts for them, so the numbers are ours."""
    v, s = p.vehicle, BOOK.get(skill_id, 1)
    now = time.monotonic()
    if not s or skill_id not in v.skills or v.dead or now < v.cooldowns.get(skill_id, 0) or now < v.trapped:
        return
    m, t, hits = v.map, v.map.entities.get(target_id), []
    if skill_id in ARMS:
        radius, people, machines, siege = ARMS[skill_id]
        if t is not None and (t is v or not world.combat.hostile(v, t) or v.distance(t) > s.range + 6):
            t = None
        cx, cy = (t.x, t.y) if t else (x, y) if x and radius and skill_id not in (3887, 3889) else (v.x, v.y)
        if not t and (not radius or (cx - v.x) ** 2 + (cy - v.y) ** 2 > (s.range + 6) ** 2):
            return
        near = [t] if not radius else [e for e in (*m.players.values(), *m.pets.values(), *m.monsters.values()) if not e.dead and e.hp > 0
                                       and world.combat.hostile(v, e) and (e.x - cx) ** 2 + (e.y - cy) ** 2 <= radius ** 2][:16]
        v.face(cx, cy)
        for e in near:
            if skill_id == TRAP:
                if isinstance(e, Vehicle):
                    e.trapped = now + TRAPPED
                    hits.append((e, 0, 0))
                continue
            power = machines[1] if isinstance(e, Vehicle) else people[0]
            if not siege and getattr(e, 'still', False):
                continue
            dmg, kind = world.combat.hit(v, e, Shot(power))
            dmg = dmg // 2 if now < getattr(e, 'shielded', 0) else dmg
            e.hp = max(0, e.hp - dmg)
            hits.append((e, dmg, kind))
    elif skill_id in BOOSTS:
        k, seconds = BOOSTS[skill_id]
        v.speed, v.boost_ends = v.base_speed * k, now + seconds
        m.broadcast(v, P.attributes(v.eid, {A.SPEED: v.speed * 100}))
    elif skill_id in SHIELDS:
        for e in m.monsters.values() if skill_id == 3874 else [v]:
            if isinstance(e, Vehicle) and not world.combat.hostile(v, e) and v.distance(e) <= 12:
                e.shielded = now + SHIELDS[skill_id]
    v.cooldowns[skill_id] = now + s.cooldown / 1000 - .2
    m.broadcast(v, combat.skill_packet(v, s, combat.BOTH, hits, x, y))
    for e, dmg, _ in hits:
        if dmg:
            world.emit('blow', v, e, dmg)
            world.combat.provoke(p, e, dmg)
            if e.hp <= 0:
                world.combat.kill(v, e)


# -- requests of the windows
@on(23615)
def my_declaration(world, p, pkt):
    if p.guild:
        world.domains.own(p)


@on(23608)
def declare(world, p, pkt):
    world.domains.declare(p, *pkt.get('II', 0x0C))


@on(23609)
def cancel(world, p, pkt):
    world.domains.cancel(p, pkt.get('I', 0x0C))


@on(23610)
def details(world, p, pkt):
    i, d = pkt.get('I', 0x0C), world.domains
    if i in rows():
        p.send(Writer(23611).u32(i).u32(p.map_id if p.map_id in rows() else 0).u32(d.moves(p) if p.guild else 0).u16(MOVEMENT_COST).build())


@on(23607)
def enter(world, p, pkt):
    i, line = pkt.get('IB', 0x0C)
    if p.map_id != MANOR and p.map.key is None:
        return text(p, 'Speak to Farmoth in the Guild Manor.')
    world.domains.enter(p, i, line)


@on(23612)
def choose_base(world, p, pkt):
    i, d = pkt.get('I', 0x0C), world.domains
    if world.guilds.can(p, LEADER) and d.owner.get(i) == p.guild_id:
        old, d.base[p.guild_id] = d.base.get(p.guild_id), i
        d.store()
        d.everyone(*[d.one(k) for k in {old, i} if k in rows()])


@on(21506)
def leave_battle(world, p, pkt):
    if isinstance(p.map.game, (Battle, Forage)):
        if p.vehicle:
            leave(world, p)
        world.leave_instance(p)


def leadership(world, g):
    return sum(LEADERSHIP[rows()[i].rank] for i in world.domains.held(g))


def lines(world, p, npc):
    d, g = world.domains, p.guild
    game = p.map.game
    if npc.npc_id == UPTH and g and world.guilds.can(p, LEADER) and d.held(g):
        return [('Weekly reward for %d territories' % len(d.held(g)), lambda: weekly(world, p))]
    if npc.npc_id == FARMOTH and isinstance(game, (Battle, Forage)):
        return [('Leave', lambda: world.leave_instance(p))]
    return []


def weekly(world, p):
    """Upth: Oracle Crystals for the leader once a week, by number and rank of the territories. The amounts are ours."""
    g, week = p.guild, time.strftime('%G-%V')
    if g.get('oracle') == week:
        return text(p, 'You have already received the reward of this week.')
    n = sum({JUNIOR: 2, SENIOR: 5, ADVANCED: 12}[rows()[i].rank] for i in world.domains.held(g))
    if world.bags.give_new(p, ORACLE, n, 3):
        g['oracle'] = week
        world.guilds.dirty = True


@command_('war', 'war idle|declare|prepare|fight|forage|auto   (phase of the Territory War), war vehicle ID beside you, war give TERRITORY GUILD')
def _war(world, p, args, say):
    if not args:
        return say('Usage: .war idle|declare|prepare|fight|forage|auto | vehicle ID | give TERRITORY GUILD')
    d = world.domains
    if args[0] == 'vehicle':
        b = p.map.game
        if isinstance(b, Battle):
            b.park(int(args[1]), (p.x, p.y + 4), DEFENCE if b.side(p) == DEFENCE else ATTACK)
        return
    if args[0] == 'give':
        i, gid = int(args[1]), int(args[2])
        d.owner.pop(i, None)
        if gid in world.guilds.all and i in rows():
            d.owner[i] = gid
        d.store()
        return d.everyone(d.one(i))
    if args[0] == 'auto':
        d.forced = False
    else:
        d.forced = True
        d.turn({'idle': IDLE, 'declare': DECLARE, 'prepare': PREPARE, 'fight': FIGHT, 'forage': FORAGE}[args[0]])
    say('Territory War phase %d' % d.phase)


def gathered(world, p, mo):
    if isinstance(mo.map.game, Battle):
        mo.map.game.touched(p, mo)
    if mo.monster_id == GEM and world.bags.count(p, EXTRACTOR):
        world.bags.give_new(p, PARTICLE, random.randint(2, 4), 6)


def setup(world):
    world.domains = Domains(world)
    world.listen('kill', lambda p, mo: gathered(world, p, mo))
    world.listen('fallen', lambda mo: mo.map and isinstance(mo.map.game, Battle) and mo.map.game.fallen(mo))
    world.listen('leave', lambda p: p.vehicle and leave(world, p))
    world.listen('death', lambda p, k: p.vehicle and leave(world, p))


npcs.OPTIONS.append(lines)
npcs.EXTRA_FUNCTIONS.append(lambda npc: [83] if npc.npc_id == FARMOTH else [])
