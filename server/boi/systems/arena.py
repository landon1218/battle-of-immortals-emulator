"""Warsoul Arena, three against three (map 567, pk3v3.slk): sign-up, rounds, team life, weekly ranking.

C>S 24620 (12) state of the window -> 24621 {u8 signed up, u8 fighting, u16 points @0E, u32 rank @10} (0x65F1FE)
C>S 24603 (12) sign up -> 24611 {u8 ok};  24612 (12) cancel -> 24613 {u8 ok};  24618 (12) give up the fight, leave the result window
S>C 24623 the fight is about to start: outside the arena a question with the preparation time (yes = 24614), inside a message, the clock of the
          fight window and an automatic 24614
S>C 24615 {u8 1} shows, 24619 {u8 1} hides the arena windows, 24625 hides them too, 24626 clock 0, "waiting"
S>C 24622 (242) 2 x {u32 most life, u32 life, u8 wins, 3 x member, u8 members}; member (0x23): u32 id, u32, name[15] @8, u8 class @17, u16 level @18,
          u8 exalted level @1A, u32 head picture @1B, u32 (0x65F831)
S>C 24631 (37) 6 x u32 id, u8 n: who is still standing, the others are written in grey;  24627 {u8 side, u32 life}
S>C 24624 the fight starts (clock from the table);  24628 {u8 winner, u8 wins} result window: "prepare for the next one" / "leave in 10 seconds"
The window asks for the time with 24502 (services.py).

pk3v3.slk by its reader: name, name, preparation 15 s, fight 240 s, 10 s until the losers leave, map. The winners stay for the next team.
Own values: how long a team waits, camps, points, rewards, what the coins buy, the weekly packs."""
import datetime
import itertools
import logging
import struct
import time

from .. import attrs as A
from .. import npcs, stats
from ..bags import uses
from ..chat import command_
from ..data import DATA
from ..handlers import on
from ..social import fixed, text
from ..wire import Writer
from .battlefield import record, send_item

log = logging.getLogger('warsoul')
MIN_LEVEL, SIDE = 90, 3                      # level of Kaley's quests 1889-1892; the original only opened on Sundays, ours every day
WAIT, STAY = 60.0, 60.0                      # seconds until a team starts with fewer than three; the winners wait for the next team
CAMPS = ((193.0, 129.0), (129.0, 191.0))     # the two rooms beside the ring
START, WIN_POINTS, LOSS_POINTS = 1000, 20, -15        # weekly points; giving up counts as a defeat
COIN, BADGE, DUEL_BADGE, DUEL_FIRST, DUEL_MEDAL = 44677, 44678, 12881, 12882, 12883
BADGE_EXP, BADGE_EXALT = .04, .03            # shares of a level for a Warsoul Badge
STARS = ((1, 44690), (2, 44691), (3, 44692), (6, 44693), (10, 44694), (20, 44695), (30, 44696), (40, 44697), (70, 44698), (150, 44699), (300, 44868))
STAR_REST = 44700                            # "Participation Reward"
STAR_COINS = {44690: 30, 44691: 25, 44692: 20, 44693: 15, 44694: 12, 44695: 10, 44696: 8, 44697: 7, 44698: 6, 44699: 5, 44868: 4, 44700: 3}
TITLES = {1: 100, 2: 101, 3: 102}            # designation.slk: "Acquired by fighting in the Warsoul Arena"
KALEY = 938
SHOP = ((5, 5702, 1), (10, 5702, 3), (15, 2, 1), (40, 3, 1))          # coins -> Asteroid Fragments, Major and Super Fortify Crystal
KEY = 'warsoul'
_ids = itertools.count(1)


class Row:
    def __init__(self, r):
        self.prepare, self.fight, self.leave, self.map = map(int, r[3:7])


def week():
    y, w, _ = datetime.date.today().isocalendar()
    return '%d-%02d' % (y, w)


class Team:
    def __init__(self, players):
        self.players, self.since, self.wins, self.gone = players, time.monotonic(), 0, set()

    @property
    def here(self):
        return [p for p in self.players if p.eid not in self.gone]


class Ring:
    """map.game of one arena: a row of fights, the winners stay."""
    camp_only = True

    def __init__(self, hall, teams):
        self.hall, self.world, self.row, self.id = hall, hall.world, hall.row, next(_ids)
        self.teams, self.ready = list(teams), set()
        self.map = self.world.instance(self.row.map, 'warsoul-%d' % self.id, monsters=False)
        self.map.game, self.map.linger = self, 120.0             # empty while the first teams answer and load
        self.next_life, self.life = 0.0, [None, None]
        self.ask(self.everyone())

    def everyone(self):
        return [p for t in self.teams for p in t.here]

    def side_of(self, p):
        return next((i for i, t in enumerate(self.teams) if p in t.players and p.eid not in t.gone), None)

    # -- hooks of the map
    def hostile(self, a, b):
        x, y = self.side_of(a), self.side_of(b)
        return None if x is None or y is None else x != y and self.state == 'fight'

    def revive_at(self, p):
        side = self.side_of(p)
        return CAMPS[side] if side is not None else None

    def may_revive(self, p):
        return False                                             # the next round brings the dead back

    def closed(self):
        self.hall.rings.pop(self.id, None)

    # -- one round
    def ask(self, who):
        self.state, self.until = 'ask', time.monotonic() + self.row.prepare
        for p in who:
            if p.map is not self.map:
                p.send(Writer(24623).build())

    def enter(self, p):
        """24614"""
        if self.state == 'ask' and p.map is not self.map and self.side_of(p) is not None:
            if p.dead or p.map.key is not None:
                return text(p, 'You cannot enter the arena now.')
            self.ready.add(p.eid)
            if self.ready >= {q.eid for q in self.everyone() if q.map is not self.map}:
                self.gather()

    def gather(self):
        for p in self.everyone():
            if p.map is not self.map and p.eid not in self.ready:
                self.drop(p)
        self.ready.clear()
        self.teams = [t for t in self.teams if t.here]
        if len(self.teams) < 2:
            for t in self.teams:
                if t.wins or any(p.map is self.map for p in t.here):
                    self.rest()
                else:
                    for p in t.here:
                        text(p, 'The other team did not come. You stay in the queue.')
                    t.since = time.monotonic()
                    self.hall.queue.insert(0, t)
                    self.teams = []
            if not self.teams:
                self.world.close_instance(self.map)
            return
        self.state, self.until = 'prepare', time.monotonic() + self.row.prepare
        for side, t in enumerate(self.teams):
            for p in t.here:
                if p.map is self.map:
                    if p.dead:
                        self.wake(p, side)
                    self.world.teleport(p, self.row.map, *CAMPS[side], self.map)
                else:
                    p.auto = None
                    self.world.teleport(p, self.row.map, *CAMPS[side], self.map)

    def wake(self, p, side):
        p.send(Writer(18604, p.eid).u32(p.eid).build())
        self.world.combat.revive(p, *CAMPS[side])

    def arrived(self, p):
        if self.side_of(p) is None:
            return
        p.hp, p.mp = p.max_hp, p.max_mp
        p.send(Writer(24615).u8(1).build())
        for q in self.present():
            self.show_teams(q)
        p.send(Writer(24623).build())

    def present(self):
        return [p for p in self.everyone() if p.map is self.map and p.ready]

    def show_teams(self, p):
        w = Writer(24622)
        for t in (self.teams + [Team([])])[:2]:
            hp, top = self.team_life(t)
            w.u32(top).u32(hp).u8(t.wins)
            for q in t.here[:SIDE]:
                w.u32(q.eid).u32(0).raw(fixed(q.name, 15)).u8(q.profession).u16(q.level).u8(q.field_level).u32(q.looks[2]).u32(0)
            w.raw(bytes(0x23 * (SIDE - len(t.here[:SIDE])))).u8(len(t.here[:SIDE]))
        p.send(w.build())
        self.show_standing(p)

    @staticmethod
    def team_life(t):
        return sum(max(0, p.hp) for p in t.here if not p.dead), sum(p.max_hp for p in t.here) or 1

    def show_standing(self, *only):
        up = [p.eid for p in self.everyone() if not p.dead][:6]
        pkt = Writer(24631).raw(struct.pack('<6I', *up, *[0] * (6 - len(up)))).u8(len(up)).build()
        for p in only or self.present():
            p.send(pkt)

    def tick(self, now):
        if self.state == 'ask' and now >= self.until:
            return self.gather()
        if self.state == 'prepare' and now >= self.until:
            self.state, self.until, self.life = 'fight', now + self.row.fight, [None, None]
            for p in self.present():
                p.send(Writer(24624).build())
        if self.state == 'fight':
            lives = [self.team_life(t) for t in self.teams[:2]]
            for side, (hp, _) in enumerate(lives):
                if hp != self.life[side] and now >= self.next_life:
                    self.life[side] = hp
                    for p in self.present():
                        p.send(Writer(24627).u8(side).u32(hp).build())
            if now >= self.next_life:
                self.next_life = now + .5
            shares = [hp / top for hp, top in lives]
            if len(shares) < 2 or min(shares) <= 0 or now >= self.until:
                self.finish(0 if len(shares) < 2 or shares[0] >= shares[1] else 1)
        elif self.state == 'result' and now >= self.until:
            loser = self.teams[1 - self.winner] if len(self.teams) > 1 else None
            for p in loser.here if loser else ():
                self.drop(p)
            self.teams = [t for t in self.teams if t is not loser and t.here]
            self.rest() if self.teams else self.world.close_instance(self.map)
        elif self.state == 'rest':
            nxt = self.hall.next_team(now, self)
            if nxt:
                self.teams.append(nxt)
                self.ask(nxt.here)
            elif now >= self.until:
                for p in self.everyone():
                    text(p, 'No other team is waiting. %d victories in a row.' % self.teams[0].wins)
                    self.drop(p)
                self.world.close_instance(self.map)

    def finish(self, winner):
        self.winner, self.state, self.until = winner, 'result', time.monotonic() + self.row.leave
        self.teams[winner].wins += 1
        for side, t in enumerate(self.teams[:2]):
            for p in t.here:
                p.auto = None
                p.send(Writer(24628).u8(winner).u8(self.teams[winner].wins).build())
                self.hall.result(p, side == winner)
        log.info('warsoul %d: %s beat %s', self.id, *[','.join(p.name for p in t.players) for t in (self.teams[winner], self.teams[winner - 1])])

    def rest(self):
        """The winners wait for the next team."""
        self.state, self.until = 'rest', time.monotonic() + STAY
        for p in self.everyone():
            if p.dead:
                self.wake(p, 0)
            p.hp, p.mp = p.max_hp, p.max_mp
            p.send(Writer(24626).build())

    def drop(self, p):
        """Out of the arena: beaten, given up or not come."""
        side = self.side_of(p)
        if side is None:
            return
        self.teams[side].gone.add(p.eid)
        if p.map is self.map and self.world.players.get(p.eid) is p:
            p.send(Writer(24619).u8(1).build())
            if p.dead:
                p.send(Writer(18604, p.eid).u32(p.eid).build())
                self.world.combat.revive(p, p.x, p.y)
            self.world.leave_instance(p)
        for q in self.present():
            self.show_teams(q)

    def give_up(self, p):
        if self.state in ('prepare', 'fight') and self.side_of(p) is not None:
            self.hall.result(p, False)
        self.drop(p)

    def died(self, p):
        p.send(Writer(18604, p.eid).u32(p.eid).build())          # the client offers "Camp Revive" here, but the dead sit out the round
        self.show_standing()


class Hall:
    def __init__(self, world):
        self.world, self.row = world, Row(next(r for r in DATA.rows('pk3v3') if r[0] == '101'))
        self.queue, self.rings, self.early = [], {}, False
        self.data = world.db.load(KEY, {'week': week(), 'points': {}})
        self.next_check = 0.0

    # -- weekly points
    def points(self, rid):
        return self.data['points'].get(str(rid), [START, 0])[0]

    def ranking(self):
        """[(role id, points)] of everyone who fought this week, best first"""
        return sorted(((int(r), v[0]) for r, v in self.data['points'].items()), key=lambda t: (-t[1], t[0]))

    def rank(self, rid):
        return next((n + 1 for n, (r, _) in enumerate(self.ranking()) if r == rid), 0)

    def result(self, p, won):
        d = self.data['points'].setdefault(str(p.eid), [START, 0])
        d[0], d[1] = max(0, d[0] + (WIN_POINTS if won else LOSS_POINTS)), d[1] + 1
        self.world.db.store(KEY, self.data)
        record(p, won, not won, 10 if won else 2)
        day = p.vars.setdefault('warsoul', {})
        first, today = day.get('won') != datetime.date.today().isoformat(), datetime.date.today().isoformat()
        send_item(self.world, p, COIN, 2 if won else 1)
        send_item(self.world, p, BADGE, 1)
        for item in [DUEL_BADGE] + ([DUEL_MEDAL] if won else []) + ([DUEL_FIRST] if won and first else []):
            self.world.bags.give_new(p, item, 1)
        if won:
            day['won'] = today
        self.world.emit('arena', p, won)

    def new_week(self):
        """Packs by mail for last week's places."""
        for n, (rid, _) in enumerate(self.ranking(), 1):
            star = next((i for top, i in STARS if n <= top), STAR_REST)
            self.world.mail.deliver(rid, 'Kaley', 0, 'Warsoul Arena', 'You reached place %d last week.' % n, 0, self.world.new_item(star))
            q = self.world.players.get(rid)
            if n in TITLES and q:
                self.world.emit('title', q, TITLES[n])
        self.data = {'week': week(), 'points': {}}
        self.world.db.store(KEY, self.data)

    # -- signing up
    def team(self, p):
        return next((t for t in self.queue if p in t.players), None)

    def ring(self, p):
        return next((r for r in self.rings.values() if r.side_of(p) is not None), None)

    def sign_up(self, p):
        players = list(p.team.members) if p.team else [p]
        if p.team and p.team.leader is not p:
            return self.no(p, 'Only the leader can sign the party up.')
        if len(players) > SIDE:
            return self.no(p, 'A team has at most %d members.' % SIDE)
        for q in players:
            if q.level < MIN_LEVEL:
                return self.no(p, 'Everyone needs to be level %d.' % MIN_LEVEL)
            if self.team(q) or self.ring(q) or self.world.arena.entry(q) or q.map.key is not None or q.dead or q.stall:
                return self.no(p, '%s cannot sign up now.' % q.name)
        self.queue.append(Team(players))
        for q in players:
            q.send(Writer(24611).u8(1).build())

    @staticmethod
    def no(p, why):
        text(p, why)
        p.send(Writer(24611).u8(0).build())

    def cancel(self, p, gone=False):
        t = self.team(p)
        if t:
            self.queue.remove(t)
        for q in t.players if t else [p]:
            if q is not p or not gone:
                q.send(Writer(24613).u8(1 if t else 0).build())

    def show(self, p):
        w = Writer(24621).u8(1 if self.team(p) else 0).u8(1 if self.ring(p) else 0).u16(self.points(p.eid)).u32(self.rank(p.eid))
        p.send(w.build())

    # -- teams for a ring
    def next_team(self, now, ring=None, taken=()):
        """A full team, single players put together, or after WAIT whoever is there."""
        free = [t for t in self.queue if t not in taken]
        full = next((t for t in free if len(t.players) == SIDE), None)
        if full:
            self.queue.remove(full)
            return full
        team, parts = [], []
        for t in sorted(free, key=lambda t: -len(t.players)):
            if len(team) + len(t.players) <= SIDE:
                team += t.players
                parts.append(t)
        if parts and (len(team) == SIDE or self.early or now - min(t.since for t in parts) >= WAIT):
            for t in parts:
                self.queue.remove(t)
            return Team(team)
        return None

    def pair(self, now):
        """Two teams for a new ring. A few single players are split between the sides."""
        n = sum(len(t.players) for t in self.queue)
        old = self.early or now - min(t.since for t in self.queue) >= WAIT
        if n < 2 * SIDE and not old:
            return
        sides, taken = ([], []), []
        for t in sorted(self.queue, key=lambda t: (-len(t.players), t.since)):
            s = min(sides, key=len)
            if len(s) + len(t.players) <= SIDE:
                s += t.players
                taken.append(t)
        if all(sides) and (old or all(len(s) == SIDE for s in sides)):
            self.early = False
            self.queue = [t for t in self.queue if t not in taken]
            r = Ring(self, [Team(s) for s in sides])
            self.rings[r.id] = r

    def tick(self, now):
        if now >= self.next_check:
            self.next_check = now + 60
            if self.data['week'] != week():
                self.new_week()
        for r in list(self.rings.values()):
            r.tick(now)
        if len(self.queue) > 1:
            self.pair(now)

    def left(self, p):
        self.cancel(p, True)
        r = self.ring(p)
        if r:
            r.give_up(p)

    def arrived(self, p):
        if isinstance(p.map.game, Ring):
            p.map.game.arrived(p)
        elif (r := self.ring(p)) and r.state != 'ask':
            r.drop(p)

    def died(self, p, killer):
        if isinstance(p.map.game, Ring):
            p.map.game.died(p)


def setup(world):
    world.warsoul = h = Hall(world)
    world.listen('tick', h.tick)
    world.listen('leave', h.left)
    world.listen('map', h.arrived)
    world.listen('death', h.died)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)


@on(24620)
def state(world, p, pkt):
    world.warsoul.show(p)


@on(24603)
def sign_up(world, p, pkt):
    world.warsoul.sign_up(p)


@on(24612)
def cancel(world, p, pkt):
    world.warsoul.cancel(p)


@on(24614)
def ready(world, p, pkt):
    r = world.warsoul.ring(p)
    if r:
        r.enter(p)


@on(24618)
def give_up(world, p, pkt):
    r = world.warsoul.ring(p)
    if r:
        r.give_up(p)


def options(world, p, npc):
    if npc.npc_id != KALEY:
        return []
    h = world.warsoul
    out = [('Cancel the registration', lambda: h.cancel(p)) if h.team(p) else ('Register for the Warsoul Arena (LV%d+)' % MIN_LEVEL, lambda: h.sign_up(p))]
    return out + [('%d Warsoul Coins: %s x%d' % (cost, DATA.item(i).name.strip(), n), lambda cost=cost, i=i, n=n: swap(world, p, cost, i, n))
                  for cost, i, n in SHOP if DATA.item(i)]


def swap(world, p, cost, item, n):
    if world.bags.count(p, COIN) < cost:
        return text(p, 'You need %d Warsoul Coins.' % cost)
    if not world.bags.fits(p, [(item, n)]):
        return text(p, 'Your bag is full.')
    world.bags.take(p, COIN, cost)
    world.bags.give_new(p, item, n)


@uses
def badge(world, p, it, info, target):
    """Warsoul Badge: experience and exaltation; Warsoul Star: the weekly pack."""
    coins = STAR_COINS.get(info.id)
    if info.id != BADGE and not coins:
        return False
    if coins and not world.bags.fits(p, [(COIN, coins)]):
        text(p, 'Your bag is full.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    if coins:
        world.bags.give_new(p, COIN, coins)
    world.events.gain_exp(p, int(stats.exp_to_next(p.level) * BADGE_EXP))
    if p.field_level:
        from .field_level import need
        world.field.gain(p, need(p.field_level) * BADGE_EXALT)
    return True


@command_('warsoul', 'warsoul now | go')
def _warsoul(world, p, args, say):
    """now: start with whoever is signed up; go: end the current phase"""
    if not args:
        return say('Usage: .warsoul now | go')
    if args[0] == 'now':
        world.warsoul.early = True
        say('%d teams are waiting.' % len(world.warsoul.queue))
    elif args[0] == 'go' and isinstance(p.map.game, Ring):
        p.map.game.until = 0.0
