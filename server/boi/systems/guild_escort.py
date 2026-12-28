"""Guild escort, calling the guild together, and the weekly esteem.

Escort: Namm's speech names four kinds of supplies ("Escorting Basic / Medium / Advanced / Luxury Supplies"), Athnoah, the Guild Escort Envoy on
map 13, says "The enemy is too powerful, I am hurt badly". S>C 13157 {u32 ms left} shows the clock and asks whether to come along, 13158 (12) says
that the cargo is attacked; both are answered with 13059 {u8 0 / 1}, sent only for yes.
Calling: 13079 {u32 member} "wants to summon you to its side" -> 13020 {u8 1} yes; 13156 {char name[15] @0C, u8 realm @1B, u16 map @1C} the
leader's call -> 13060 {u8 1 yes, 0 no}. No request that starts a call was found in the client, so both start at Gonker.
Esteem (Gonker): an hour online gives 1, an escort 2 to the guild, Monday 00:00 sets it to 0 (13113) and pays the ranks 0-3.
OWN: waves, times, rewards, prices, the weekly pay."""
import time

from .. import npcs, stats
from ..data import DATA
from ..entities import Monster, Player
from ..guild import OFFICER
from ..handlers import on
from ..social import NAME, fixed, text
from ..wire import Writer
from . import dungeons

GONKER, NAMM, ENVOY, MAP = 1500, 136, 851, 13
KINDS = {1: ('Basic', 1), 2: ('Medium', 2), 3: ('Advanced', 3), 4: ('Luxury', 5)}        # kind -> name, guild level
WAY_TIME, WAVE_EVERY, WAVE = 300.0, 30.0, 4
ENVOY_HP = 60                                        # lives of a normal monster of that level
HONOR_COIN, LEVEL = 4988, 30
CALL_EVERY = 1800
HOUR, PAY = 3600, 20_000                             # coins per esteem point of the guild and step in rank


class Escort:
    def __init__(self, world, g, kind, level):
        self.world, self.g, self.kind = world, g, kind
        self.map = m = world.instance(MAP, 'escort:%d' % g['id'], monsters=False)
        m.game, m.linger = self, WAY_TIME + 60
        npc = next(n for n in m.npcs.values() if n.npc_id == ENVOY)
        self.at, self.level = (npc.x, npc.y), level
        m.remove(npc)
        row = dungeons.scaled(dungeons.typical(level), level, False, 1)
        self.envoy = e = Monster(row, npc.x, npc.y)
        e.name, e.summoned, e.still, e.guild_id = 'Athnoah', True, True, g['id']
        e.hp = e.max_hp = row.hp * ENVOY_HP
        m.add(e)
        m.wards[e.eid] = e
        now = time.monotonic()
        self.ends, self.wave, self.alarm, self.over, self.inside = now + WAY_TIME, now + 15, 0.0, False, set()

    def hostile(self, a, b):
        mine = lambda e: isinstance(getattr(e, 'owner', None) or e, Player) or e is self.envoy
        return mine(a) != mine(b)

    def revive_at(self, p):
        return self.at

    def closed(self):
        self.world.escorts.pop(self.g['id'], None)

    def clock(self):
        return Writer(13157).u32(max(0, int((self.ends - time.monotonic()) * 1000))).build()

    def come(self, p):
        if self.over or p.guild is not self.g or p.map is self.map or p.dead:
            return
        self.inside.add(p.eid)
        self.world.teleport(p, MAP, self.at[0] + 2, self.at[1], self.map)

    def tick(self, now):
        if self.over:
            if now > self.ends:
                self.world.close_instance(self.map)
            return
        if now >= self.ends:
            return self.finish(True)
        if now >= self.wave and self.map.players:
            self.wave = now + WAVE_EVERY
            row = dungeons.scaled(dungeons.typical(self.level), self.level, False, 1)
            for mo in self.map.spawn_group(row, self.at[0] + 8, self.at[1] + 8, WAVE + self.kind):
                mo.summoned = True
                mo.hate = {self.envoy.eid: 1}
        if self.envoy.hp < self.envoy.max_hp and now >= self.alarm:
            self.alarm = now + 90
            for q in self.world.guilds.online(self.g):
                if q.map is not self.map:
                    q.send(Writer(13158).build())

    def fallen(self, mo):
        if mo is self.envoy and not self.over:
            self.finish(False)

    def finish(self, won):
        self.over, self.ends = True, time.monotonic() + 20
        g, k = self.world.guilds, self.kind
        g.say(self.g, 'The supplies have arrived safely.' if won else 'Athnoah has fallen, the supplies are lost.')
        for q in list(self.map.players.values()):
            q.send(Writer(13157).u32(0).build())
            if won:
                self.world.events.gain_exp(q, int(stats.exp_to_next(q.level) * .02 * k))
                g.offer(q, 8 * k)
                self.world.bags.give_new(q, HONOR_COIN, 2 * k, 3)
        if won:
            g.gain(self.g, fund=100_000 * k, dev=3_000 * k, popularity=2)


def begin(world, p, kind):
    g, (name, need) = p.guild, KINDS[kind]
    if not world.guilds.can(p, OFFICER):
        return text(p, 'Only the leader, guardian, warden or elder can start an escort.')
    if g['level'] < need:
        return text(p, 'This escort needs guild level %d.' % need)
    if g['id'] in world.escorts:
        return text(p, 'Your guild already escorts a cargo.')
    if g.get('escort') == time.strftime('%F'):
        return text(p, 'One escort a day.')
    g['escort'] = time.strftime('%F')
    world.guilds.dirty = True
    people = [q for q in world.guilds.online(g) if q.map.key is None]
    e = world.escorts[g['id']] = Escort(world, g, kind, max(LEVEL, sum(q.level for q in people) // max(1, len(people))))
    e.come(p)
    for q in world.guilds.online(g):
        q.send(e.clock())
    world.guilds.say(g, 'Escort of %s Supplies: protect Athnoah for five minutes.' % name)


@on(13059)
def help_cargo(world, p, pkt):
    e = world.escorts.get(p.guild_id)
    if e and p.level >= LEVEL:
        if p.map.key is not None and p.map is not e.map:
            return text(p, 'You cannot leave from here.')
        e.come(p)
        p.send(e.clock())


# -- calling
def call(world, p, everyone):
    g = p.guild
    m = world.guilds.member(p)
    if time.time() < m.get('called', 0) + CALL_EVERY:
        return text(p, 'You can call the guild once in half an hour.')
    if p.map.key is not None:
        return
    m['called'] = int(time.time())
    for q in world.guilds.online(g):
        if q is p or q.map.key is not None or q.dead:
            continue
        q.invites['call'] = p.eid
        q.send(Writer(13156).raw(fixed(p.name, NAME)).u8(1).u16(p.map_id).build() if everyone else Writer(13079).u32(p.eid).build())
    text(p, 'The guild was called.')


@on(13020, 13060)
def call_answer(world, p, pkt):
    q = world.players.get(p.invites.pop('call', 0))
    if q and pkt.get('B', 0x0C) and q.guild is p.guild and p.guild and q.map.key is None and p.map.key is None and not p.dead:
        world.teleport(p, q.map_id, q.x + 1, q.y)
        text(q, '%s follows your call.' % p.name)


# -- esteem
def monday():
    return time.strftime('%G-%V')


def esteem(world, now):
    """Every minute: a point for each full hour online; the new week pays and clears."""
    for p in list(world.players.values()):
        if p.guild:
            p.vars['esteem_minutes'] = p.vars.get('esteem_minutes', 0) + 1
            if p.vars['esteem_minutes'] * 60 >= HOUR:
                p.vars['esteem_minutes'] = 0
                world.guilds.esteem(p, 1)
    week = monday()
    for g in world.guilds.all.values():
        if g.get('esteem_week') in (None, week):
            g['esteem_week'] = week
            continue
        pay(world, g)
        g['esteem_week'] = week


def pay(world, g):
    total = g['popularity']
    for rid, m in g['members'].items():
        if m['rank'] <= OFFICER and total:
            coins = total * PAY * (4 - m['rank'])
            world.mail.deliver(rid, g['name'], 0, 'Guild Esteem', 'Your guild earned %d esteem last week.' % total, coins=coins)
        m['esteem'] = 0
    g['popularity'] = 0
    world.guilds.send(g, Writer(13113).build())
    world.guilds.changed(g)


def lines(world, p, npc):
    if npc.npc_id == NAMM and p.guild:
        return [('Escort %s Supplies (guild LV%d)' % KINDS[k], lambda k=k: begin(world, p, k)) for k in KINDS]
    if npc.npc_id == GONKER and p.guild and world.guilds.can(p, 2):
        leader = world.guilds.can(p, 0)
        return [('Call all guild members to me', lambda: call(world, p, leader))]
    return []


npcs.OPTIONS.append(lines)


def setup(world):
    world.escorts, world.next_esteem = {}, 0.0

    def tick(now):
        for e in list(world.escorts.values()):
            e.tick(now)
        if now >= world.next_esteem:
            if world.next_esteem:
                esteem(world, now)
            world.next_esteem = now + 60
    world.listen('tick', tick)
    world.listen('fallen', lambda mo: isinstance(mo.map.game, Escort) and mo.map.game.fallen(mo))
