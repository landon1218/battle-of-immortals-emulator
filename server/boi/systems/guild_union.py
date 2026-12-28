"""Guild alliances and guild wars.

Alliances (Guild_Battle and GuildsList windows): 13032 found one (NPC function 43), 13033 {u32 guild} ask to join -> 13097 stream
{u32 id, str name, u8 level} to that leader, 13034 {u32 guild, u8 yes} his answer; 13035 {u32 guild} invite -> 13098, 13036 {u32 guild,
u8 yes}; 13037 dissolve, 13038 {u32 guild} expel, 13039 leave; 13096 = allies and enemies (0x657890). The record's +10F4 is the leading
guild: only its leader gets the dissolve and expel buttons (0x754C90). How many allies: guild skill 8902, "Can Ally with N other Guilds".

Wars: 13041 {u32 guild, u32 from, char name[15] @14, u8 force @23} both ways, 13042 {u8 yes, u32 guild} answer, 13043 {u32 guild} asks for
13100 (0x658030): u32 guild, u32 guild it attacks or 0, str its name, u32 start, attackers u16 n {u32 key, u32 guild, str name, u8 level},
their starts u16 n {u32 guild, u32 start}, u32 now. The window counts down 0x2A30 s (3 hours) from the start (0x774340).
OWN: the guild level needed, a day's rest between two wars, morale for the winner."""
import time

from .. import combat, npcs
from ..guild import LEADER, beliefs, find
from ..handlers import on
from ..social import NAME, fixed, text
from ..wire import Writer

WAR_TIME = 0x2A30                                   # the client's
WAR_COST = 1000                                     # "Waging war costs 1,000 Guild Funds." (tooltip of Declare War)
WAR_LEVEL = 2                                       # guild level needed on both sides
MORALE_WIN = 10
PROTECTED = 24 * 3600                               # no second war between the same guilds within a day


class Union:
    def __init__(self, world):
        self.world, self.guilds = world, world.guilds
        self.wars = [w for w in world.db.load('guild_wars', [])]       # {'a', 'b', 'start', 'score': [a, b]}, a = attacker
        self.next = 0.0
        for g in self.guilds.all.values():
            self.fill(g)
        world.listen('tick', self.tick)
        world.listen('death', self.killed)
        world.listen('guild', self.fill)
        world.listen('guild gone', self.gone)
        combat.FOES.append(lambda a, b: self.at_war(getattr(a, 'guild_id', 0), getattr(b, 'guild_id', 0)))

    def store(self):
        self.world.db.store('guild_wars', self.wars)

    # -- alliance
    def members(self, g):
        """All guilds of the alliance of g, g included."""
        return [o for o in self.guilds.all.values() if g['chief'] and o['chief'] == g['chief']] or [g]

    def fill(self, g):
        """The lists the guild record carries."""
        g['_allies'] = [brief(o) for o in self.members(g) if o is not g]
        g['_enemies'] = [brief(o) for o in self.enemies(g)]

    def tell(self, *guilds):
        for g in guilds:
            self.fill(g)
            self.guilds.changed(g)
            self.guilds.send(g, self.guilds._relations(Writer(13096), g).build())

    def found(self, g):
        g['chief'] = g['id']
        self.tell(g)
        self.guilds.save()

    def join(self, chief, g):
        """-> error text or None"""
        if not chief['chief']:
            chief['chief'] = chief['id']
        if g['chief'] or chief['chief'] != chief['id']:
            return 'One of the guilds already belongs to another alliance.'
        if len(self.members(chief)) > beliefs(chief).get(8902, 0):
            return 'The guild cannot have more allies. A higher Knowledge Library allows more.'
        if self.at_war(chief['id'], g['id']):
            return 'The guilds are at war.'
        g['chief'] = chief['id']
        both = self.members(chief)
        self.tell(*both)
        self.guilds.save()
        for o in both:
            self.guilds.say(o, '%s and %s are now allies.' % (chief['name'], g['name']))

    def leave(self, g):
        rest = [o for o in self.members(g) if o is not g]
        if g['chief'] == g['id']:
            for o in rest:
                o['chief'] = 0
        g['chief'] = 0
        self.tell(g, *rest)
        self.guilds.save()
        for o in rest:
            self.guilds.say(o, '%s left the alliance.' % g['name'])

    def gone(self, g):
        for w in [w for w in self.wars if g['id'] in (w['a'], w['b'])]:
            self.finish(w, loser=g['id'])
        if g['chief']:
            self.leave(g)

    # -- wars
    def war(self, a, b):
        return next((w for w in self.wars if {w['a'], w['b']} == {a, b}), None)

    def at_war(self, a, b):
        return bool(self.wars and a and b and a != b and self.war(a, b))

    def enemies(self, g):
        ids = [w['b'] if w['a'] == g['id'] else w['a'] for w in self.wars if g['id'] in (w['a'], w['b'])]
        return [self.guilds.all[i] for i in ids if i in self.guilds.all]

    def info(self, g):
        """13100"""
        mine = next((w for w in self.wars if w['a'] == g['id'] and w['b'] in self.guilds.all), None)
        against = [w for w in self.wars if w['b'] == g['id'] and w['a'] in self.guilds.all]
        w = Writer(13100).u32(g['id']).u32(mine['b'] if mine else 0).string(self.guilds.all[mine['b']]['name'] if mine else '').u32(mine['start'] if mine else 0)
        w.u16(len(against))
        for x in against:
            o = self.guilds.all[x['a']]
            w.u32(o['id']).u32(o['id']).string(o['name']).u8(o['level'])
        w.u16(len(against))
        for x in against:
            w.u32(x['a']).u32(x['start'])
        return w.u32(int(time.time())).build()

    def refuse(self, a, b):
        if a is b or a['chief'] and a['chief'] == b['chief']:
            return 'You cannot challenge your own side.'
        if min(a['level'], b['level']) < WAR_LEVEL:
            return 'Both guilds must be level %d for a guild war.' % WAR_LEVEL
        if any(w['a'] == a['id'] for w in self.wars) or self.at_war(a['id'], b['id']):
            return 'Your guild already wages a war.'
        if time.time() < a.get('wars', {}).get(str(b['id']), 0) + PROTECTED:
            return 'Your last war with %s is not long enough ago.' % b['name']
        if a['money'] < WAR_COST:
            return 'Waging war costs %d Guild Funds.' % WAR_COST

    def start(self, a, b):
        self.guilds.gain(a, -WAR_COST)
        self.wars.append({'a': a['id'], 'b': b['id'], 'start': int(time.time()), 'score': [0, 0]})
        a.setdefault('wars', {})[str(b['id'])] = int(time.time())
        self.store()
        self.tell(a, b)
        for g in (a, b):
            self.guilds.send(g, self.info(g))
            self.guilds.say(g, 'Guild war: %s against %s! It lasts three hours.' % (a['name'], b['name']))

    def finish(self, w, loser=None):
        """Time is up, a guild gave up or is gone: morale and the record go to the side with more kills."""
        self.wars.remove(w)
        self.store()
        a, b = self.guilds.all.get(w['a']), self.guilds.all.get(w['b'])
        sa, sb = w['score']
        won = (b if loser == w['a'] else a) if loser else a if sa > sb else b if sb > sa else None
        for g in filter(None, (a, b)):
            if won:
                g['record'][0 if g is won else 1] += 1
            self.guilds.say(g, 'The guild war is over. %s %d : %d %s.%s' % (a['name'] if a else '-', sa, sb, b['name'] if b else '-', ' %s won.' % won['name'] if won else ' A draw.'))
        if won:
            self.guilds.gain(won, morale=MORALE_WIN)
        self.tell(*filter(None, (a, b)))
        for g in filter(None, (a, b)):
            self.guilds.send(g, self.info(g))

    def killed(self, p, killer):
        k = getattr(killer, 'owner', None) or killer
        w = self.war(getattr(k, 'guild_id', 0), p.guild_id) if self.wars and p.guild_id else None
        if w:
            w['score'][0 if w['a'] == k.guild_id else 1] += 1
            line = '%s defeated %s. %d : %d' % (k.name, p.name, *w['score'])
            for i in (w['a'], w['b']):
                if i in self.guilds.all:
                    self.guilds.say(self.guilds.all[i], line)

    def tick(self, now):
        if self.wars and now >= self.next:
            self.next = now + 5
            for w in [w for w in self.wars if time.time() >= w['start'] + WAR_TIME]:
                self.finish(w)


def brief(g):
    return {'id': g['id'], 'name': g['name'], 'level': g['level']}


def leaders(world, p, pkt, off=0x0C):
    """(own guild, the named one, its leader's player) when p leads a guild; tells p what is missing."""
    g = p.guild
    if not world.guilds.can(p, LEADER):
        text(p, 'You are not the guild leader.')
        return None, None, None
    o = find(world, pkt.get('I', off))
    q = o and world.guilds.leader(o)
    if o and o is not g and not q:
        text(p, 'The leader of %s is not online.' % o['name'])
    return g, o if o is not g else None, q


def offer(op, g):
    return Writer(op).u32(g['id']).string(g['name']).u8(g['level']).build()


@on(13032)
def found(world, p, pkt):
    g = p.guild
    if not world.guilds.can(p, LEADER):
        return text(p, 'You are not the guild leader.')
    if g['chief']:
        return text(p, 'Your guild already belongs to an alliance.')
    if not beliefs(g).get(8902):
        return text(p, 'An alliance needs a Knowledge Library of level 1.')
    world.union.found(g)
    text(p, 'The alliance is founded. Invite other guilds from the guild list.')


@on(13033)
def ask_to_join(world, p, pkt):
    g, o, q = leaders(world, p, pkt)
    if o and q:
        q.invites['union'] = ('join', g['id'])
        q.send(offer(13097, g))


@on(13035)
def invite(world, p, pkt):
    g, o, q = leaders(world, p, pkt)
    if o and q:
        if not beliefs(g).get(8902):
            return text(p, 'An alliance needs a Knowledge Library of level 1.')
        q.invites['union'] = ('invite', g['id'])
        q.send(offer(13098, g))


@on(13034, 13036)
def answer(world, p, pkt):
    gid, yes = pkt.get('IB', 0x0C)
    kind = 'join' if pkt.op == 13034 else 'invite'
    o = find(world, gid)
    if not o or not world.guilds.can(p, LEADER) or p.invites.pop('union', None) != (kind, gid):
        return
    q = world.guilds.leader(o)
    if not yes:
        return q and text(q, '%s declined the alliance.' % p.guild['name'])
    err = world.union.join(p.guild, o) if kind == 'join' else world.union.join(o, p.guild)
    for x in (p, q):
        if err and x:
            text(x, err)


@on(13037)
def dissolve(world, p, pkt):
    if world.guilds.can(p, LEADER) and p.guild['chief'] == p.guild['id']:
        world.union.leave(p.guild)


@on(13038)
def expel(world, p, pkt):
    o = find(world, pkt.get('I', 0x0C))
    if o and world.guilds.can(p, LEADER) and p.guild['chief'] == p.guild['id'] == o['chief'] and o is not p.guild:
        world.union.leave(o)


@on(13039)
def quit_union(world, p, pkt):
    if world.guilds.can(p, LEADER) and p.guild['chief'] not in (0, p.guild['id']):
        world.union.leave(p.guild)


@on(13041)
def challenge(world, p, pkt):
    """Apply_Challenge (force 0) asks the other leader, Force_Challenge (1) starts the war at once."""
    force = pkt.get('B', 0x23)
    g = p.guild
    if not world.guilds.can(p, LEADER):
        return text(p, 'You are not the guild leader.')
    o = find(world, pkt.get('I', 0x0C))
    if not o:
        return
    err = world.union.refuse(g, o)
    if err:
        return text(p, err)
    if force:
        return world.union.start(g, o)
    q = world.guilds.leader(o)
    if not q:
        return text(p, 'The leader of %s is not online.' % o['name'])
    q.invites['war'] = g['id']
    q.send(Writer(13041).u32(o['id']).u32(g['id']).raw(fixed(g['name'], NAME)).u8(0).build())
    text(p, 'The challenge was sent to %s.' % o['name'])


@on(13042)
def challenge_answer(world, p, pkt):
    yes, gid = pkt.get('BI', 0x0C)
    o = find(world, gid)
    if not o or not world.guilds.can(p, LEADER) or p.invites.pop('war', None) != gid:
        return
    q = world.guilds.leader(o)
    err = '%s declined the challenge.' % p.guild['name'] if not yes else world.union.refuse(o, p.guild)
    if err:
        return q and text(q, err)
    world.union.start(o, p.guild)


@on(13043)
def war_info(world, p, pkt):
    g = find(world, pkt.get('I', 0x0C))
    if g:
        p.send(world.union.info(g))


@on(13052)
def battle_page(world, p, pkt):
    """{u8}: the Guild_Battle page is opened (1) or left."""
    if p.guild and pkt.get('B', 0x0C):
        world.union.fill(p.guild)
        p.send(world.guilds._relations(Writer(13096), p.guild).build())
        p.send(world.union.info(p.guild))


def give_up(world, p, npc):
    """Our own way out of a war, at the Guild Administrator."""
    g = p.guild
    if npc.row_title != 'Guild Administrator' or not world.guilds.can(p, LEADER):
        return []
    return [('Surrender the war with %s' % world.guilds.all[w['a'] if w['b'] == g['id'] else w['b']]['name'], lambda w=w: world.union.finish(w, loser=g['id']))
            for w in world.union.wars if g['id'] in (w['a'], w['b']) and w['a'] in world.guilds.all and w['b'] in world.guilds.all]


npcs.OPTIONS.append(give_up)


def setup(world):
    world.union = Union(world)
