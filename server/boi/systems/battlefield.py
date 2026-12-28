"""Champion's Arena (map 259, BattleField.slk): sign-up, invitation, crystals, score, result.

Rules from the client (string 8687): "4-vs-4 PvP arena ... Once 8 people have registered, you'll be randomly assigned to one of two teams.
Work together to capture the crystals, and be the first to earn 20,000 points to win. You can participate up to 10 times each day. Closed
daily between 23:00 and 2:00." Row of BattleField.slk by the reader 0x5FF980: +28 length ms, +2C preparation ms, +30 20000, +34 sides,
+3C players a side, +7C / +98 tiles of the two camps, +B4 +B8 +BC honour factors, +C0 map and tile to return to, +D0 / +EC names of the
sides, +124 / +128 levels, +130 opens, +230 closes, +250 times a day.

C>S 17633 (12)  ask for the sign-up window -> 17634 (41): char time[20] @0C "2026-12-24_13:05:00", u8 taken part today @20, u32 grade @21,
                u8 signed up @25, u8 minute, u8 hour of the sign-up @26, u8 1 = with the party @28 (0x5AD740)
C>S 17635 / 17637 (16) sign up alone / with the party: u16 battle, u16 0;  17636 (14) cancel: u16 battle
S>C 17620 stream u16 battle, str question, u32 seconds -> C>S 17621 stream u8 yes, u16 battle (0x705E10)
S>C 17615 stream u32, u8, u8 0 = this arena, 1 = ancient ruins: shows the score windows;  17617 / 17625 hide them
S>C 17632 stream u16 n, n x {u32 player, u32 side}: colours (0x6599F0)
S>C 17618 stream u16 n, n x {u8 side, u16, u32, u32, u32 score, u32 needed} (0x728C70)
S>C 17613 stream u16 n, n x member (0x705650): u32 id, str name, str guild, u8 side, u32 streak, u32 deaths, u32 kills, u32 best streak, u32,
          u16 class, u16 level, u32, str, u8, u32 points
S>C 17619 stream u16 n, n x {str name, u32 id, u32, u8, u8 hidden, u32 hp, u32 max hp, u32, u32}: life of the own side (0x705790, 0x6BD4A0)
S>C 17622 stream u8 winner (0 draw);  17624 (16) u32 seconds "Register time remaining", 0 hides it
C>S 17623 (12)  leave;  17627 (13) u8 0-2: honour x 1, 1.5, 3 (window Battle_Group_GetHonor, which this client version never opens)
S>C 17630 stream u16 x 3 (0x7061F0) belongs to another battlefield and is not used.

The crystals are gathered (skill 9906). A taken crystal gives points after CONTEST (+30) unless the other side takes it first; the monster
table has a row for each state. Own values: everything in capitals below."""
import datetime
import itertools
import logging
import random
import struct
import time

from .. import attrs as A
from .. import packets as P
from ..bags import uses
from ..chat import command_
from ..data import DATA
from ..entities import Monster
from ..handlers import on
from ..social import text
from ..wire import Writer

log = logging.getLogger('battlefield')
MANI, SOL = 1, 2
NAMES = {MANI: 'Mani', SOL: 'Sol'}
GOAL = 20000                                 # from the client's text
WAIT, ASK, SHOW = 90.0, 30, 25.0             # seconds until a smaller group may start, to answer the invitation, the result stays
MIN_SIDE = 1                                 # players a side when a battle starts early
OWNED, CROWD = 10, 50                        # points of a side per second and crystal, per kill
CAPTURE_POINTS, KILL_POINTS = 200, 100       # personal points
# Glory (reputation 10) and arena score by the client's own page "Arena Rewards Rules" (battle_main.ui): 30 for each kill of the own side, at most 600,
# 225 for a crystal, 30 % less after losing one, 500 less score for the beaten side. That page speaks of destroying crystals; counting the ones
# held at the end is our reading for a battle about holding them.
GLORY, KILL_GLORY, MOST_KILL_GLORY, CRYSTAL_GLORY, LOST_CRYSTAL, LOSS_SCORE = 10, 30, 600, 225, .7, 500
MEDALS = {1: (63545, 63546, 63547), 2: (63548, 63549, 63550)}       # Glory Medals for the higher factors
SOUL, FRAGMENT = 59956, 5702
FIRST_WIN, WIN, LOSS, TEN_WINS = 59941, 59970, 59942, 59955          # "Arena ... Pack"; contents from their texts
PACKS = {FIRST_WIN: ([(SOUL, 3), (FRAGMENT, 1)], True), WIN: ([(SOUL, 2)], False), LOSS: ([(SOUL, 1)], False),
         TEN_WINS: ([(SOUL, 5), (FRAGMENT, 1)], True)}
PACK_EXP, PACK_EXALT, PACK_COINS = .03, .02, 100000        # shares of a level; coins
CRYSTALS = {59286: 'Void', 59291: 'Order', 59296: 'Chaos'}           # row + 1, 2: held by Mani, Sol; + 3, 4: just taken
SCORE, WINS, LOSSES, ABILITY = 108, 110, 111, 112          # character attributes of the Battle window (0x73B21B)
_ids = itertools.count(1)


class Row:
    def __init__(self, r):
        v = lambda i: int(r[i])
        spot = lambda s: tuple((int(t) + .5) * 2.56 for t in s.split(';'))
        self.id = v(0)
        self.name = DATA.maps.get(self.id, r[1])
        self.length, self.prepare, self.contest = v(2) / 1000, v(3) / 1000, v(4) / 1000
        self.side_size = v(7)
        self.camps = {MANI: spot(r[11]), SOL: spot(r[12])}
        self.factors = [struct.unpack('<f', struct.pack('<I', v(i)))[0] for i in (13, 14, 15)]
        self.levels = (v(29), v(30))
        self.opens, self.closes = r[32][-8:-3], r[42][-8:-3]
        self.per_day = v(44)


def today(p):
    """{'day', 'played', 'won', 'streak'} of this character for today."""
    d, day = p.vars.setdefault('arena', {}), datetime.date.today().isoformat()
    if d.get('day') != day:
        d.update(day=day, played=0, won=0, streak=0)
    return d


class Fighter:
    def __init__(self, p, side):
        self.p, self.side = p, side
        self.kills = self.deaths = self.streak = self.best = self.points = 0
        self.inside = self.left = self.shown = False


class Match:
    """map.game of one arena: decides who is hostile, counts points."""
    camp_only = True

    def __init__(self, arena, sides):
        self.arena, self.world, self.row, self.id = arena, arena.world, arena.row, next(_ids)
        self.fighters = {p.eid: Fighter(p, s) for s, ps in sides.items() for p in ps}
        self.score, self.winner = {MANI: 0, SOL: 0}, None
        self.state, self.until = 'ask', time.monotonic() + ASK
        self.map = self.world.instance(self.row.id, 'arena-%d' % self.id, monsters=False)
        self.map.game, self.map.linger = self, ASK + 60.0          # the map waits empty while the players answer and load
        self.crystals = {}                           # entity id -> {'base', 'owner', 'ready'}
        self.lost = set()                            # sides that lost a crystal
        self.next_pulse = self.next_list = 0.0
        for base, x, y in DATA.monster_points.get(self.row.id, []):
            if base in CRYSTALS:
                self.place(base, x, y, 0, 0.0)
        for f in self.fighters.values():
            f.p.send(Writer(17620).u16(self.row.id).string('%s is ready. Enter now?' % self.row.name).u32(ASK).build())

    # -- hooks of the map
    def hostile(self, a, b):
        x, y = self.fighters.get(a.eid), self.fighters.get(b.eid)
        if not x or not y:
            return None
        return x.side != y.side and self.state == 'fight'

    def revive_at(self, p):
        f = self.fighters.get(p.eid)
        return self.row.camps[f.side] if f else None

    def side_of(self, p):
        f = self.fighters.get(p.eid)
        return f.side if f else 0

    def alias(self, e):
        """The client writes "Mani Warrior" instead of every name; the death dialog should not give it away."""
        f = self.fighters.get((getattr(e, 'owner', None) or e).eid)
        return NAMES[f.side] + ' Warrior' if f else e.name

    def may_gather(self, p, t):
        c = self.crystals.get(t.eid)
        return bool(c and self.state == 'fight' and c['owner'] != self.side_of(p))

    def gathered(self, p, t):
        c = self.crystals.get(t.eid)
        if c and self.may_gather(p, t):
            f = self.fighters[p.eid]
            self.swap(t, f.side, time.monotonic() + self.row.contest)
            f.points += CAPTURE_POINTS
            self.tell('%s took the Crystal of %s.' % (NAMES[f.side], CRYSTALS[c['base']]))
            self.show_list()
        return True

    def closed(self):
        self.arena.matches.pop(self.id, None)

    # -- crystals and points
    def place(self, base, x, y, side, ready):
        kind = base + (side + 2 if ready else side)
        e = self.map.add(Monster(DATA.monsters[kind], x, y))
        e.summoned = True
        self.crystals[e.eid] = {'base': base, 'owner': side, 'ready': ready}

    def swap(self, t, side, ready):
        c = self.crystals.pop(t.eid)
        if c['owner'] not in (0, side):
            self.lost.add(c['owner'])
        t.dead = True
        self.map.remove(t)
        self.place(c['base'], t.x, t.y, side, ready)

    def died(self, p, killer):
        f, k = self.fighters.get(p.eid), self.fighters.get((getattr(killer, 'owner', None) or killer).eid)
        if not f:
            return
        f.deaths, f.streak = f.deaths + 1, 0
        if k and k.side != f.side and self.state == 'fight':
            k.kills, k.streak = k.kills + 1, k.streak + 1
            k.best = max(k.best, k.streak)
            k.points += KILL_POINTS
            self.add(k.side, CROWD)
        self.show_list()

    def add(self, side, n):
        self.score[side] = min(GOAL, self.score[side] + n)
        if self.score[side] >= GOAL and self.state == 'fight':
            self.finish(side)

    def tick(self, now):
        if self.state == 'ask':
            if now >= self.until:
                self.begin()
            return
        if self.state == 'end':
            if now >= self.until:
                for f in list(self.fighters.values()):
                    self.leave(f.p)
                self.world.close_instance(self.map)
            return
        if self.state == 'prepare' and now >= self.until:
            self.state, self.until, self.next_pulse = 'fight', now + self.row.length, now
            self.tell('The battle begins. Capture the crystals!')
        a, b = self.score[MANI], self.score[SOL]
        if now >= self.until:
            return self.finish(MANI if a > b else SOL if b > a else 0)
        if self.state == 'fight':
            empty = [s for s in (MANI, SOL) if not any(f.side == s and not f.left for f in self.fighters.values())]
            if empty:
                return self.finish(0 if len(empty) == 2 else 3 - empty[0])
            if now >= self.next_pulse:
                self.next_pulse = now + 1
                self.pulse(now)
        if now >= self.next_list:
            self.next_list = now + 3
            self.show_list()

    def pulse(self, now):
        for eid, c in list(self.crystals.items()):
            if c['ready'] and now >= c['ready'] and eid in self.map.monsters:
                self.swap(self.map.monsters[eid], c['owner'], 0)
                self.tell('%s controls the Crystal of %s.' % (NAMES[c['owner']], CRYSTALS[c['base']]))
        for side in (MANI, SOL):
            n = sum(c['owner'] == side and not c['ready'] for c in self.crystals.values())
            if n and self.state == 'fight':
                self.add(side, n * OWNED)
        if self.state == 'fight':
            self.show_score()

    # -- what the players see
    def present(self):
        return [f for f in self.fighters.values() if f.inside and not f.left and f.p.map is self.map]

    def tell(self, line):
        for f in self.present():
            f.p.send(P.system_text(line))

    def show_score(self, *only):
        w = Writer(17618).u16(2)
        for s in (MANI, SOL):
            w.u8(s).u16(0).u32(0).u32(0).u32(self.score[s]).u32(GOAL)
        for p in only or [f.p for f in self.present()]:
            p.send(w.build())

    def show_list(self):
        fs = self.present()
        full = Writer(17613).u16(len(fs))
        for f in fs:
            member_out(full, f)
        for f in fs:
            f.p.send(full.build())
            f.p.send(life_list([g.p for g in fs if g.side == f.side]))

    def show_sides(self):
        fs = self.present()
        w = Writer(17632).u16(len(fs))
        for f in fs:
            w.u32(f.p.eid).u32(f.side)
        for f in fs:
            f.p.send(w.build())

    # -- coming and going
    def answer(self, p, yes):
        f = self.fighters.get(p.eid)
        if not f or self.state != 'ask':
            return
        if yes:
            f.inside = True
        else:
            del self.fighters[p.eid]
            p.send(Writer(17624).u32(0).build())
            text(p, 'You left the queue of the %s.' % self.row.name)
        if all(x.inside for x in self.fighters.values()):
            self.begin()

    def begin(self):
        """Everyone has answered or the time is up."""
        ok = lambda f: f.inside and not f.p.dead and f.p.map and f.p.map.key is None and self.world.players.get(f.p.eid) is f.p
        for eid in [i for i, f in self.fighters.items() if not ok(f)]:
            del self.fighters[eid]
        if any(sum(f.side == s for f in self.fighters.values()) < MIN_SIDE for s in (MANI, SOL)):
            for f in self.fighters.values():
                text(f.p, 'Not enough players accepted. You stay in the queue.')
                self.arena.queue.insert(0, Entry([f.p], time.monotonic()))
            self.fighters, self.state, self.until = {}, 'end', 0.0
            return
        self.state, self.until = 'prepare', time.monotonic() + self.row.prepare
        for f in self.fighters.values():
            p = f.p
            today(p)['played'] += 1
            p.send(Writer(17624).u32(0).build())
            if p.duel:
                from ..social import duel_end
                duel_end(self.world, p)
            self.world.teleport(p, self.row.id, *self.row.camps[f.side], self.map)
        log.info('arena %d: %s', self.id, ', '.join('%s %s' % (f.p.name, NAMES[f.side]) for f in self.fighters.values()))

    def arrived(self, p):
        f = self.fighters.get(p.eid)
        if not f:
            return
        left = max(0, self.until - time.monotonic())
        if not f.shown:                                          # once: it opens the score window
            f.shown = True
            p.send(Writer(17615).u32(int(left * 1000)).u8(f.side).u8(0).build())
        self.show_sides()
        self.show_score(p)
        self.show_list()
        text(p, 'You fight for %s.' % NAMES[f.side] + (' The battle starts in %d seconds.' % left if self.state == 'prepare' else ''))

    def leave(self, p):
        f = self.fighters.get(p.eid)
        if not f or f.left:
            return
        f.left = True
        if p.map is not self.map:
            return
        p.send(Writer(17617).build())
        p.send(Writer(17632).u16(0).build())
        if p.dead:
            self.world.combat.revive(p, p.x, p.y)
        self.world.leave_instance(p)
        self.show_sides()

    def finish(self, winner):
        self.state, self.until, self.winner = 'end', time.monotonic() + SHOW, winner
        self.show_score()
        self.show_list()
        for f in self.present():
            f.p.auto = None
            f.p.send(Writer(17622).u8(winner).build())
            self.reward(f, winner)
        log.info('arena %d ended %d:%d, winner %s', self.id, self.score[MANI], self.score[SOL], winner)

    def glory(self, side):
        kills = sum(f.kills for f in self.fighters.values() if f.side == side)
        n = min(MOST_KILL_GLORY, KILL_GLORY * kills) + CRYSTAL_GLORY * sum(c['owner'] == side for c in self.crystals.values())
        return int(n * (LOST_CRYSTAL if side in self.lost else 1))

    def reward(self, f, winner):
        p, d = f.p, today(f.p)
        won, lost = f.side == winner, winner not in (0, f.side)
        d['won'], d['streak'] = d['won'] + won, d['streak'] + 1 if won else 0
        packs = [LOSS] if not won else [FIRST_WIN if d['won'] == 1 else WIN] + [TEN_WINS] * (d['streak'] == 10)
        gain = self.glory(f.side)
        record(p, won, lost, gain - (LOSS_SCORE if lost else 0))
        for item in packs:
            send_item(self.world, p, item)
        p.vars['arena_honour'] = gain
        give_reputation(p, GLORY, gain)
        text(p, 'You earned %d Glory.' % gain)
        self.world.emit('arena', p, won)


def member_out(w, f):
    p = f.p
    w.u32(p.eid).string(p.name).string(p.guild_name or '').u8(f.side).u32(f.streak).u32(f.deaths).u32(f.kills).u32(f.best).u32(0)
    w.u16(p.profession).u16(p.level).u32(f.points).string('').u8(p.sex).u32(f.points)


def life_list(players):
    w = Writer(17619).u16(len(players))
    for q in players:
        w.string(q.name).u32(q.eid).u32(0).u8(q.profession).u8(0).u32(max(0, q.hp)).u32(q.max_hp).u32(int(q.x)).u32(int(q.y))
    return w.build()


def record(p, won, lost, points):
    """Personal record shown in the Battle window."""
    a = p.attrs
    a[SCORE] = max(0, a.get(SCORE, 0) + points)
    a[WINS], a[LOSSES] = a.get(WINS, 0) + bool(won), a.get(LOSSES, 0) + bool(lost)
    a[ABILITY] = max(0, a.get(ABILITY, 1000) + (15 if won else -10 if lost else 0))
    p.send(P.attributes(p.eid, {k: a[k] for k in (SCORE, WINS, LOSSES, ABILITY)}))


def give_reputation(p, rid, n):
    rep = p.vars.setdefault('prestige', {})
    rep[str(rid)] = max(0, rep.get(str(rid), 0) + n)
    p.send(Writer(14008).u16(rid).u32(rep[str(rid)]).build())


def send_item(world, p, item_id, count=1):
    """Into the bag, or by mail when it is full."""
    if not world.bags.give_new(p, item_id, count):
        world.mail.deliver(p.eid, 'Arena', 0, 'Your reward', 'Your bag was full.', 0, world.new_item(item_id, count))


class Entry:
    def __init__(self, players, since, team=False):
        self.players, self.since, self.team, self.clock = players, since, team, datetime.datetime.now()


class Arena:
    def __init__(self, world):
        self.world, self.row = world, Row(DATA.rows('BattleField')[0])
        self.queue, self.matches, self.early = [], {}, False

    def entry(self, p):
        return next((e for e in self.queue if p in e.players), None)

    def match(self, p):
        return next((m for m in self.matches.values() if p.eid in m.fighters and not m.fighters[p.eid].left), None)

    def refuse(self, p):
        """Why this player cannot sign up, or None"""
        r = self.row
        if not r.levels[0] <= p.level <= r.levels[1]:
            return 'The %s is for levels %d to %d.' % (r.name, *r.levels)
        if not r.opens <= clock() < r.closes:
            return 'The %s is open from %s to %s.' % (r.name, r.opens, r.closes)
        if today(p)['played'] >= r.per_day:
            return 'You can take part %d times a day.' % r.per_day
        if p.map.key is not None or p.stall or p.dead:
            return 'You cannot sign up here.'
        return 'You are already signed up.' if self.entry(p) or self.match(p) else None

    def sign_up(self, p, team=False):
        players = [p]
        if team:
            if not p.team or p.team.leader is not p:
                return text(p, 'Only the leader of a party can sign it up.')
            players = list(p.team.members)
            if len(players) > self.row.side_size:
                return text(p, 'A party of at most %d can fight on one side.' % self.row.side_size)
        for q in players:
            why = self.refuse(q)
            if why:
                return text(p, why if q is p else '%s: %s' % (q.name, why))
        self.queue.append(Entry(players, time.monotonic(), team))
        for q in players:
            text(q, 'Registered for the %s.' % self.row.name)
            q.send(Writer(17624).u32(int(WAIT)).build())
            self.show(q)

    def cancel(self, p, gone=False):
        e = self.entry(p)
        if e:
            self.queue.remove(e)
            for q in e.players:
                if q is not p or not gone:
                    q.send(Writer(17624).u32(0).build())
                    text(q, 'Registration cancelled.')
                    self.show(q)

    def show(self, p):
        e, now = self.entry(p), datetime.datetime.now()
        at = e.clock if e else now
        w = Writer(17634).raw(now.strftime('%Y-%m-%d_%H:%M:%S').encode().ljust(20, b'\0')).u8(today(p)['played']).u32(p.attrs.get(SCORE, 0))
        p.send(w.u8(1 if e else 0).u8(at.minute).u8(at.hour).u8(1 if e and e.team else 0).build())

    def pair(self, now):
        """Two sides from the queue: parties stay together, everyone else by chance."""
        size, sides, taken = self.row.side_size, {MANI: [], SOL: []}, []
        for e in sorted(self.queue, key=lambda e: (-len(e.players), random.random())):
            s = min(sides, key=lambda k: (len(sides[k]), random.random()))
            if len(sides[s]) + len(e.players) <= size:
                sides[s] += e.players
                taken.append(e)
        full = all(len(v) == size for v in sides.values())
        waited = now - min(e.since for e in self.queue) >= WAIT
        if full or (waited or self.early) and all(len(v) >= MIN_SIDE for v in sides.values()):
            self.early = False
            self.queue = [e for e in self.queue if e not in taken]
            m = Match(self, sides)
            self.matches[m.id] = m

    def tick(self, now):
        if len(self.queue) > 1:
            self.pair(now)
        for m in list(self.matches.values()):
            m.tick(now)

    def gone(self, p):
        """Logged out."""
        self.cancel(p, True)
        m = self.match(p)
        if m:
            m.fighters[p.eid].left = True

    def died(self, p, killer):
        if isinstance(p.map.game, Match):
            p.map.game.died(p, killer)

    def arrived(self, p):
        if isinstance(p.map.game, Match):
            p.map.game.arrived(p)
        elif (m := self.match(p)) and m.state != 'ask':        # left the map some other way
            m.fighters[p.eid].left = True


def clock():
    return datetime.datetime.now().strftime('%H:%M')


def setup(world):
    world.arena = a = Arena(world)
    world.listen('tick', a.tick)
    world.listen('leave', a.gone)
    world.listen('death', a.died)
    world.listen('map', a.arrived)


@on(17633)
def ask(world, p, pkt):
    world.arena.show(p)


@on(17635)
def sign_up(world, p, pkt):
    world.arena.sign_up(p)


@on(17637)
def sign_up_team(world, p, pkt):
    world.arena.sign_up(p, True)


@on(17636)
def cancel(world, p, pkt):
    world.arena.cancel(p)


@on(17621)
def answer(world, p, pkt):
    yes, m = pkt.reader().u8(), world.arena.match(p)
    if m:
        m.answer(p, yes)


@on(17623)
def leave(world, p, pkt):
    if isinstance(p.map.game, Match):
        p.map.game.leave(p)


@on(17627)
def honour(world, p, pkt):
    """Honour once more with a better factor; 1.5 and 3 use up a Glory Medal."""
    k, base = pkt.get('B', 0x0C), p.vars.get('arena_honour', 0)
    if not base or k not in MEDALS:
        return
    medal = next((i for i in MEDALS[k] if world.bags.count(p, i)), None)
    if not medal or not world.bags.take(p, medal, 1):
        return text(p, 'You need a %s Glory Medal for this.' % ('Medium' if k == 1 else 'Advanced'))
    del p.vars['arena_honour']
    more = int(base * (world.arena.row.factors[k] - 1))
    give_reputation(p, GLORY, more)
    text(p, 'You earned %d more Glory.' % more)


@uses
def open_pack(world, p, it, info, target):
    goods, coins = PACKS.get(info.id, (None, False))
    if not goods:
        return False
    if not world.bags.fits(p, goods):
        text(p, 'Your bag is full.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    from .. import stats
    for item, n in goods:
        world.bags.give_new(p, item, n)
    world.events.gain_exp(p, int(stats.exp_to_next(p.level) * PACK_EXP))
    if p.field_level:
        from .field_level import need
        world.field.gain(p, need(p.field_level) * PACK_EXALT)
    if coins:
        world.events.add(p, A.COINS, PACK_COINS)
    return True


@command_('arena', 'arena now | go | score MANI SOL | end')
def _arena(world, p, args, say):
    """now: start with whoever is signed up; go: end the preparation; score, end: for the arena you are in"""
    if not args:
        return say('Usage: .arena now | go | score MANI SOL | end')
    if args[0] == 'now':
        world.arena.early = True
        return say('Starts as soon as both sides have a player (%d signed up).' % sum(len(e.players) for e in world.arena.queue))
    m = p.map.game
    if not isinstance(m, Match):
        return say('You are not in the arena.')
    if args[0] == 'score':
        m.score = {MANI: 0, SOL: 0}
        m.add(MANI, int(args[1]))
        m.add(SOL, int(args[2]))
        m.show_score()
    elif args[0] in ('go', 'end'):
        m.until = 0.0
