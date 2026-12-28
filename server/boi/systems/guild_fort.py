"""Fort Glacier, the guild area contest: bidding, six guilds on the Frozen Plain, towers, one-sided and mutual alliances, prizes, the owner's city.

Tables: FrozenFortRegular (Thursday 20:00, level 65, map 219, two hours), FrozenFortConfig (for each colour the places of the fountain, the
exterior and the interior turret), FrozenFortAward (per rank: prize item, fund, development, honour, medal, key).
C>S 13025 {u32 coins} bid, 13026 my bid / the result, 13051 the bidding guilds, 13047 last results, 13045 / 13048 open / close the scoreboard,
13046 {u32 guild} ballot, 13049 / 13050 {u32 guild} tick / untick an ally.
S>C 13085 (0x60A710) one bid: u32 guild, str name, u8 level, u32 coins, u32 time, u8 rank, u32; 13086 the winners, 13110 all bidders: u16 n of
them; 13103 u16 n scores, 13107 one score (0x60A770): u32 guild, str name, u8 level, u8 colour 1-6, 9 x u32; 13104 u16 n results (0x60A810): u32
guild, str, u8 level, 6 x u32, u8 rank; 13105 u32 ms left; 13108 (0x69E3C0) u16 n {u32 guild, u16 n {u32 id, u32 id, str name, u32 class, 5 x
u32}} fighters; 13109 (0x67D070) u16 n {u32 guild, u16 n u32 guilds it calls allies}; 13111 {u32 guild, str name, u8 level} owner of the city;
13114 {u8 0} asks for a guild opinion (the Guild_Opinion window).

A guild is an ally when both sides ticked each other ("The two Guilds can become Allies"). OWN: how strong the towers are, points, what the
ballot does (a vote shown to the guild), contents of the prizes, prices at Tills and Titiuth."""
import datetime
import random
import struct
import time
from functools import cache

from .. import attrs as A
from .. import npcs, stats
from ..bags import uses
from ..chat import announce, command_
from ..data import DATA
from ..entities import Monster, Player
from ..guild import LEADER
from ..handlers import on
from ..social import text
from ..wire import Writer
from .guild_build import MANOR

CITY, FORT = 218, 25
TILLS, FAULL, TULOUS, TITIUTH, MERISSA = 2021, 2026, 2027, 1929, 2024
FOUNTAIN, EXTERIOR, INTERIOR = 24001, 24011, 24021          # + colour 0-5
NODES = {24041: 63454, 24042: 63455, 24043: None, 24044: 63482}      # Icemoss, Ferrostone, Frozen Crystal (points only), Ice Token
MEDAL, KEY, CHEST, PRIZES = 63475, 63474, 63473, range(63467, 63473)
MIN_BID = 100_000
TOWER_HP = .05                                      # the table's millions are meant for hundreds of players
POINTS = {'kill': 10, EXTERIOR: 200, INTERIOR: 300, FOUNTAIN: 500, 'node': 5}
NODES_AT_ONCE, TAX = 30, 500_000
MEDAL_SHOP = [(4938, 5), (4939, 10), (4937, 20)]    # Tills: item, medals
RESOURCE, RESOURCE_EXP = 15, .01                    # "Gather at least 15 of a resource to exchange for EXP and a reward"


@cache
def config():
    """colour 0-5 -> [(x, y)] of fountain, exterior and interior turret"""
    f = lambda v: struct.unpack('<f', struct.pack('<I', int(v)))[0]
    return [[(f(r[k]), f(r[k + 1])) for k in (1, 3, 5)] for r in DATA.rows('FrozenFortConfig')]


@cache
def rules():
    r = DATA.rows('FrozenFortRegular')[0]
    return {'day': int(r[0]), 'level': int(r[1]), 'map': int(r[2]), 'seconds': int(r[3]), 'hour': int(r[5])}


@cache
def awards():
    """rank -> (prize, fund, development, honour, medal, key)"""
    return {int(r[0]): tuple(int(r[k]) for k in (1, 2, 3, 5, 6, 7)) for r in DATA.rows('FrozenFortAward')}


class Fort:
    def __init__(self, world):
        self.world, self.guilds = world, world.guilds
        d = world.db.load('fort', {})
        self.bids = {int(k): v for k, v in d.get('bids', {}).items()}           # guild -> [coins, time]
        self.owner, self.results, self.open_until = d.get('owner', 0), d.get('results', []), d.get('open_until', 0)
        self.war, self.next, self.done_day = None, 0.0, d.get('done_day', '')
        world.listen('tick', self.tick)
        world.listen('login', self.login)
        world.listen('guild', self.mark)
        world.listen('guild gone', self.gone)
        for g in self.guilds.all.values():
            self.mark(g)

    def store(self):
        self.world.db.store('fort', {'bids': self.bids, 'owner': self.owner, 'results': self.results, 'open_until': self.open_until, 'done_day': self.done_day})

    def mark(self, g):
        g['_fort'] = g['id'] == self.owner

    def gone(self, g):
        self.bids.pop(g['id'], None)
        self.owner = 0 if self.owner == g['id'] else self.owner
        self.store()

    def login(self, p):
        p.send(self.city())

    def city(self):
        g = self.guilds.all.get(self.owner)
        return Writer(13111).u32(self.owner if g else 0).string(g['name'] if g else '').u8(g['level'] if g else 0).build()

    # -- bidding
    def ranked(self):
        return sorted((i for i in self.bids if i in self.guilds.all), key=lambda i: (-self.bids[i][0], self.bids[i][1]))

    def bid_row(self, w, gid, rank=0):
        g, (coins, when) = self.guilds.all[gid], self.bids.get(gid, (0, 0))
        return w.u32(gid).string(g['name']).u8(g['level']).u32(coins).u32(when).u8(rank).u32(0)

    def bid(self, p, coins):
        g, r = p.guild, rules()
        if not self.guilds.can(p, LEADER):
            return text(p, 'You are not the guild leader.')
        if self.war:
            return text(p, 'The battle has already begun.')
        old = self.bids.get(g['id'], [0, 0])[0]
        if coins <= old or coins < MIN_BID:
            return text(p, 'The bid must be higher than %d coins.' % max(old, MIN_BID - 1))
        if not self.world.events.add(p, A.COINS, old - coins):
            return text(p, 'You do not have enough coins.')
        self.bids[g['id']] = [coins, int(time.time())]
        self.store()
        rank = self.ranked().index(g['id']) + 1
        p.send(self.bid_row(Writer(13085), g['id'], rank).build())
        self.guilds.say(g, 'Our guild bids %d coins for Fort Glacier, rank %d. The six highest fight on Thursday at %d:00.' % (coins, rank, r['hour']))

    # -- the week
    def tick(self, now):
        if now < self.next:
            return
        self.next = now + 1
        t, r = datetime.datetime.now(), rules()
        today = t.strftime('%F')
        if not self.war and t.isoweekday() == r['day'] and t.hour == r['hour'] and self.done_day != today:
            self.done_day = today
            self.start()
        if self.war:
            self.war.tick(now)

    def start(self):
        teams = self.ranked()[:6]
        for gid in self.ranked()[6:]:                                       # the others get their coins back
            self.guilds.gain(self.guilds.all[gid], fund=self.bids[gid][0])
        if len(teams) < 1:
            return self.store()
        self.war = War(self, teams)
        self.bids = {}
        self.store()
        announce(self.world, 'The battle for Fort Glacier has begun: ' + ', '.join(self.guilds.all[g]['name'] for g in teams) + '. Tills in the Guild Manor opens the way.')

    def finish(self):
        war, self.war = self.war, None
        order = sorted(war.score, key=lambda i: -war.score[i]['points'])
        self.results = []
        for rank, gid in enumerate(order, 1):
            s, g = war.score[gid], self.guilds.all.get(gid)
            self.results.append([gid, g['name'] if g else '-', g['level'] if g else 0, s['points'], s['kills'], s['deaths'], s['towers'], s['nodes'], rank])
            if not g:
                continue
            prize, fund, dev, honour, medal, key = awards()[rank]
            self.guilds.gain(g, fund, dev, morale=max(0, 7 - rank))
            for p in self.guilds.online(g):
                if p.eid in war.seen:
                    self.world.bags.give_new(p, prize, 1, 3)
                    self.world.bags.give_new(p, medal, 7 - rank, 3)
                    self.world.guilds.offer(p, 40 - 5 * rank)
                    if key and g['members'][p.eid]['rank'] == LEADER:
                        self.world.bags.give_new(p, key, 1, 3, expires=int(time.time()) + 8 * 86400)
        if order and war.score[order[0]]['points']:
            old, self.owner = self.owner, order[0]
            for i in {old, self.owner} & self.guilds.all.keys():
                self.mark(self.guilds.all[i])
                for q in self.guilds.online(self.guilds.all[i]):
                    self.world.respawn(q)
            announce(self.world, 'Fort Glacier belongs to %s!' % self.guilds.all[self.owner]['name'])
        self.store()
        for q in self.world.players.values():
            q.send(self.city())
        for q in list(war.map.players.values()):
            q.send(self.result_packet())
        war.close()

    def result_packet(self):
        w = Writer(13104).u16(len(self.results))
        for gid, name, level, points, kills, deaths, towers, nodes, rank in self.results:
            w.u32(gid).string(name).u8(level).u32(0).u32(towers).u32(deaths).u32(kills).u32(nodes).u32(points).u8(rank)
        return w.build()


class War:
    """Two hours on the Frozen Plain, on a copy of its own."""

    def __init__(self, fort, teams):
        self.fort, self.world, self.teams = fort, fort.world, teams
        self.map = m = self.world.instance(rules()['map'], 'fort', monsters=False)
        m.game, m.linger = self, rules()['seconds'] + 600
        self.ends, self.next = time.monotonic() + rules()['seconds'], 0.0
        self.score = {g: dict.fromkeys(('points', 'kills', 'deaths', 'towers', 'nodes'), 0) for g in teams}
        self.union = {g: set() for g in teams}                             # whom each guild ticked
        self.votes, self.seen, self.watching = {}, set(), set()
        self.towers = {}
        for colour, gid in enumerate(teams):
            for kind, at in zip((FOUNTAIN, EXTERIOR, INTERIOR), config()[colour]):
                e = m.spawn_group(DATA.monsters[kind + colour], *at, 1)[0]
                e.guild_id, e.summoned, e.kind_of = gid, True, kind
                e.hp = e.max_hp = int(e.max_hp * TOWER_HP)
                e.still = kind == FOUNTAIN
                self.towers[e.eid] = e
        self.grow()

    def camp(self, gid):
        return config()[self.teams.index(gid)][0]

    def grow(self):
        """Resources all over the plain."""
        there = sum(e.monster_id in NODES for e in self.map.monsters.values())
        for _ in range(400):
            if there >= NODES_AT_ONCE:
                break
            x, y = random.uniform(60, 245), random.uniform(75, 240)
            if self.map.grid.free(x, y):
                self.map.spawn_group(DATA.monsters[random.choice(list(NODES))], x, y, 1)[0].summoned = True
                there += 1

    # -- the `game` of the map
    @staticmethod
    def side(e):
        return getattr(getattr(e, 'owner', None) or e, 'guild_id', None)

    def allied(self, a, b):
        return a == b or b in self.union.get(a, ()) and a in self.union.get(b, ())

    def hostile(self, a, b):
        x, y = self.side(a), self.side(b)
        if x is None or y is None:
            return None
        return not self.allied(x, y)

    def revive_at(self, p):
        return self.camp(p.guild_id) if p.guild_id in self.score else None

    def closed(self):
        if self.fort.war is self:
            self.fort.war = None

    # -- score
    def add(self, gid, points, **more):
        s = self.score.get(gid)
        if s:
            s['points'] += points
            for k, n in more.items():
                s[k] += n
            for q in self.map.players.values():
                if q.eid in self.watching:
                    q.send(self.row(Writer(13107), gid).build())

    def row(self, w, gid):
        g, s = self.world.guilds.all.get(gid, {'name': '-', 'level': 1}), self.score[gid]
        alive = sum(not t.dead for t in self.towers.values() if t.guild_id == gid)
        there = sum(q.guild_id == gid for q in self.map.players.values())
        w.u32(gid).string(g['name']).u8(g['level']).u8(self.teams.index(gid) + 1)
        for n in (there, s['deaths'], s['kills'], s['towers'], s['nodes'], s['points'], alive, 0, 0):
            w.u32(n)
        return w

    def board(self):
        w = Writer(13103).u16(len(self.teams))
        for g in self.teams:
            self.row(w, g)
        return w.build()

    def unions(self):
        w = Writer(13109).u16(len(self.teams))
        for g in self.teams:
            w.u32(g).u16(len(self.union[g]))
            for o in self.union[g]:
                w.u32(o)
        return w.build()

    def fighters(self, gid):
        """13108: the own guild's people on the plain with their life."""
        who = [q for q in self.map.players.values() if q.guild_id == gid][:30]
        w = Writer(13108).u16(1).u32(gid).u16(len(who))
        for q in who:
            w.u32(q.eid).u32(q.eid).string(q.name).u32(q.profession).u32(q.level).u32(q.sex).u32(0).u32(q.hp).u32(q.max_hp)
        return w.build()

    def left(self):
        return Writer(13105).u32(max(0, int((self.ends - time.monotonic()) * 1000))).build()

    def show(self, p):
        for pkt in (self.board(), self.unions(), self.left(), self.fighters(p.guild_id)):
            p.send(pkt)

    def died(self, p, killer):
        gid = self.side(killer)
        if gid is not None and gid != p.guild_id:
            self.add(gid, POINTS['kill'], kills=1)
        self.add(p.guild_id, 0, deaths=1)

    def fallen(self, e):
        if e.eid not in self.towers:
            return
        hate = {self.side(q): d for i, d in e.hate.items() if (q := self.map.fighter(i))}
        by = max(hate, key=hate.get, default=None)
        if by in self.score:
            self.add(by, POINTS[e.kind_of], towers=1)
        for q in self.map.players.values():
            text(q, '%s of %s has fallen!' % (e.name, self.world.guilds.all.get(e.guild_id, {}).get('name', '-')))

    def killed(self, p, mo):
        if mo.monster_id in NODES and p.guild_id in self.score:
            self.add(p.guild_id, POINTS['node'], nodes=1)
            if NODES[mo.monster_id]:
                self.world.bags.give_new(p, NODES[mo.monster_id], 1, 6)

    def tick(self, now):
        if now >= self.ends:
            return self.fort.finish()
        if now >= self.next:
            self.next = now + 10
            self.grow()
            for q in self.map.players.values():
                q.send(self.fighters(q.guild_id))

    def close(self):
        self.world.close_instance(self.map)


# -- requests
@on(13025)
def bid(world, p, pkt):
    if p.guild:
        world.fort.bid(p, pkt.get('I', 0x0C))


@on(13026)
def bid_result(world, p, pkt):
    f = world.fort
    ids = f.war.teams if f.war else f.ranked()[:6]
    w = Writer(13086).u16(len(ids))
    for rank, i in enumerate(ids, 1):
        f.bid_row(w, i, rank)
    p.send(w.build())
    if p.guild_id in f.bids:
        p.send(f.bid_row(Writer(13085), p.guild_id, f.ranked().index(p.guild_id) + 1).build())


@on(13051)
def bidders(world, p, pkt):
    f = world.fort
    ids = f.war.teams if f.war else f.ranked()
    w = Writer(13110).u16(len(ids))
    for rank, i in enumerate(ids, 1):
        f.bid_row(w, i, rank)
    p.send(w.build())


@on(13047)
def last_results(world, p, pkt):
    if not world.fort.results:
        return text(p, 'There has been no battle for Fort Glacier yet.')
    p.send(world.fort.result_packet())


@on(13045)
def open_board(world, p, pkt):
    war = world.fort.war
    if war:
        war.watching.add(p.eid)
        war.show(p)
    else:
        p.send(Writer(13103).u16(0).build())
        text(p, 'The battle for Fort Glacier is on Thursday at %d:00.' % rules()['hour'])


@on(13048)
def close_board(world, p, pkt):
    if world.fort.war:
        world.fort.war.watching.discard(p.eid)


@on(13046)
def ballot(world, p, pkt):
    """One vote per member for the guild to fight or to ally with; the guild sees the count."""
    war, o = world.fort.war, pkt.get('I', 0x0C)
    if war and p.guild_id in war.score and o in war.score:
        war.votes[p.eid] = (p.guild_id, o)
        n = sum(v == (p.guild_id, o) for v in war.votes.values())
        world.guilds.say(p.guild, '%s votes for %s (%d votes).' % (p.name, world.guilds.all[o]['name'], n))


@on(13049, 13050)
def ally(world, p, pkt):
    war, o = world.fort.war, pkt.get('I', 0x0C)
    if not war or p.guild_id not in war.score or o not in war.score or o == p.guild_id or not world.guilds.can(p, LEADER):
        return
    if pkt.op == 13049:
        war.union[p.guild_id].add(o)
    else:
        war.union[p.guild_id].discard(o)
    for q in war.map.players.values():
        q.send(war.unions())
    p.send(war.unions())


# -- people
def enter_war(world, p):
    war = world.fort.war
    if not war or p.guild_id not in war.score:
        return text(p, 'Your guild does not take part in a battle now.')
    if p.level < rules()['level']:
        return text(p, 'Level %d is needed.' % rules()['level'])
    war.seen.add(p.eid)
    world.teleport(p, war.map.id, *war.camp(p.guild_id), war.map)
    p.send(war.left())


def fort_open(world, p):
    """'Use at Faull in Glacier City to allow your guild access to Fort Glacier for 8 hours.'"""
    f = world.fort
    if p.guild_id != f.owner or not f.owner:
        return text(p, 'Only the guild that holds Fort Glacier may enter.')
    if time.time() > f.open_until:
        if not world.bags.count(p, KEY):
            return text(p, 'Your guild leader has to bring the Fort Glacier Key first.')
        world.bags.take(p, KEY, 1)
        f.open_until = int(time.time()) + 8 * 3600
        f.store()
        world.guilds.say(p.guild, 'Fort Glacier is open for our guild for 8 hours.')
    npc = next(n for n in DATA.npcs.values() if n.map == FORT)
    world.teleport(p, FORT, npc.x, npc.y + 2)


def tax(world, p):
    f, g = world.fort, p.guild
    if p.guild_id != f.owner or not world.guilds.can(p, LEADER):
        return text(p, 'Only the leader of the winning guild can collect taxes.')
    if g.get('tax') == time.strftime('%F'):
        return text(p, 'You have already been here today.')
    if world.bags.give_new(p, CHEST, 1, 3):
        g['tax'] = time.strftime('%F')
        world.guilds.gain(g, fund=TAX)


def trade(world, p, give, n, get, count=1):
    if world.bags.count(p, give) < n:
        return text(p, 'You need %d %s.' % (n, DATA.item(give).name.strip()))
    if world.bags.fits(p, [(get, count)]):
        world.bags.take(p, give, n)
        world.bags.give_new(p, get, count, 3)


def resources(world, p, item):
    if world.bags.count(p, item) < RESOURCE:
        return text(p, 'Gather at least %d of a resource.' % RESOURCE)
    world.bags.take(p, item, RESOURCE)
    world.events.gain_exp(p, int(stats.exp_to_next(p.level) * RESOURCE_EXP))
    world.guilds.offer(p, 3)


def lines(world, p, npc):
    i = npc.npc_id
    name = lambda x: DATA.item(x).name.strip()
    if i == TILLS:
        return [('Go to Glacier City', lambda: world.teleport(p, CITY, 143, 160)), ('Enter the Frozen Battlefield', lambda: enter_war(world, p))] + \
            [('%s for %d Glacier Medals' % (name(x), n), lambda x=x, n=n: trade(world, p, MEDAL, n, x)) for x, n in MEDAL_SHOP]
    if i == MERISSA:
        return [('Enter the Frozen Battlefield', lambda: enter_war(world, p))]
    if i == FAULL:
        return [('Enter Fort Glacier', lambda: fort_open(world, p))]
    if i == TULOUS:
        return [('Collect taxes and the Glacier Chest', lambda: tax(world, p))]
    if i == TITIUTH:
        return [('Hand in %d %s' % (RESOURCE, name(x)), lambda x=x: resources(world, p, x)) for x in (63454, 63455)]
    return []


@uses
def prizes(world, p, it, info, target):
    """The boxes only say 'generous' and 'mysterious rewards': coins and experience by rank, the chest one of a few useful things."""
    if info.id in PRIZES:
        rank = info.id - PRIZES[0] + 1
        world.bags.take(p, info.id, 1)
        world.events.add(p, A.COINS, 1_400_000 - 200_000 * rank)
        world.events.gain_exp(p, int(stats.exp_to_next(p.level) * (.14 - .02 * rank)))
        return True
    if info.id == CHEST:
        world.bags.take(p, info.id, 1)
        return world.bags.give_new(p, random.choice((4937, 4938, 4939, 59328)), 1, 3)
    return False


@command_('fort', 'fort start|end   (the battle for Fort Glacier now)')
def _fort(world, p, args, say):
    if not args:
        return say('Usage: .fort start|end')
    f = world.fort
    if args[0] == 'start' and not f.war:
        f.start()
    elif args[0] == 'end' and f.war:
        f.finish()
    say('Battle running.' if f.war else 'No battle.')


def on_map(p):
    war = p.map.game
    return war if isinstance(war, War) else None


def setup(world):
    world.fort = Fort(world)
    world.listen('death', lambda p, k: (w := on_map(p)) and w.died(p, k))
    world.listen('fallen', lambda mo: isinstance(mo.map.game, War) and mo.map.game.fallen(mo))
    world.listen('kill', lambda p, mo: isinstance(mo.map.game, War) and mo.map.game.killed(p, mo))


npcs.OPTIONS.append(lines)
npcs.EXTRA_FUNCTIONS.append(lambda npc: [53, 54, 62, 55] if npc.npc_id in (TILLS, FAULL) else [])
