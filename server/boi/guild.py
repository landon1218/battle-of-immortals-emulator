"""Guilds: members, ranks, notice, emblem, opinions, levels and the guild record every other guild system works on.

The rest lives in systems/guild_*.py (buildings and skills, alliances and wars, territories, Fort Glacier, escort). Layouts and
what the client confirms: docs/systems/guilds.md. Level costs, limits and item counts are Guild.slk's; the member limit follows the
Knowledge Library (skill 8901). Esteem as in Gonker's speech: 1 for an hour online, back to 0 on Monday, then a reward for ranks 0-3.
OWN values: upkeep, what a contribution point is worth to the guild, the size of the weekly reward."""
import re
import struct
import time
from functools import cache

from . import attrs as A
from . import packets as P
from .data import DATA
from .handlers import on
from .social import NAME, fixed, text
from .wire import Writer

LEADER, OFFICER, RECRUITER, MEMBER = 0, 3, 4, 5    # "Executors add members" (change-rank window); 0x640DE0 checks < 5; ranks 0-5 of GuildRank.slk; the client lets 0-3 manage members (0x67DF10, 0x6A3000)
CREATE_LEVEL, CREATE_COST = 30, 300_000            # Gonker's speech
PAGE = 12
EMBLEM = 0x1000                                    # 32 x 32 pixels of 4 bytes
FUND_PER_OFFER, DEV_PER_OFFER = 3000, 100          # what one point of contribution brings the guild; same ratio as the fund cheque and the medal
UPKEEP_EVERY = 24 * 3600
UPKEEP_FUND, UPKEEP_DEV = 10_000, 300              # per guild level and day
ESTEEM_MAX = 10                                    # the member list shows "n/10"


@cache
def level_rows():
    """Guild.slk: level -> (fund to reach it, most fund, development to reach it, most development, [(item, count)], can be reached)"""
    out = {}
    for r in DATA.rows('Guild'):
        items = [tuple(map(int, x)) for x in re.findall(r'(\d+),(\d+)', r[5])]
        out[int(r[0])] = (int(r[1]), int(r[2]), int(r[3]), int(r[4]), items, r[7] == '1')
    return out


MAX_LEVEL = 6                                      # rows 7+ are switched off in the table


@cache
def rank_names():
    return {int(r[0]): DATA.text(r[1]) for r in DATA.rows('GuildRank')}


@cache
def belief_rows():
    """GuildSkill.slk: [(skill, level, Knowledge Library level it needs)]"""
    return [(int(r[0]), int(r[1]), int(r[2])) for r in DATA.rows('GuildSkill') if int(r[2]) < 99]


def building(g, kind):
    """Level of one of the six buildings, 0 while there is none."""
    return g['buildings'].get(str(kind), {}).get('level', 0)


def beliefs(g):
    """Skills the whole guild has through its Knowledge Library: {8901 member limit, 8902 allies, 8906 morale: level}"""
    out, lib = {}, building(g, 3)
    for skill, level, need in belief_rows():
        if lib >= need:
            out[skill] = max(level, out.get(skill, 0))
    return out


def capacity(g):
    """'Raise the maximum number of guild members to 110 / 120 / ...' (skill 8901)"""
    return 100 + 10 * beliefs(g).get(8901, 1)


DEFAULTS = {'morale': 0, 'popularity': 0, 'buildings': {}, 'chief': 0, 'emblem': '', 'opinions': [], 'upkeep_at': 0, 'record': [0, 0]}
MEMBER_DEFAULTS = {'nick': '', 'mute': 0, 'esteem': 0, 'moves': 0}


class Guilds:
    """State lives in the world table as one JSON object: {guild id: {...}}; member keys are role ids."""

    def __init__(self, world):
        self.world = world
        raw = world.db.load('guilds', {})
        self.all = {int(k): {**g, 'members': {int(r): m for r, m in g['members'].items()}} for k, g in raw.items()}
        for g in self.all.values():
            self.complete(g)
        self.of = {rid: g for g in self.all.values() for rid in g['members']}      # role id -> guild
        self.dirty, self.next_check = False, 0.0
        world.listen('login', self.login)
        world.listen('leave', self.logout)
        world.listen('level', self.on_level)
        world.listen('tick', self.tick)

    @staticmethod
    def complete(g):
        """Fields that older databases do not have."""
        for k, v in DEFAULTS.items():
            g.setdefault(k, type(v)(v))
        for m in g['members'].values():
            for k, v in MEMBER_DEFAULTS.items():
                m.setdefault(k, v)
        g['upkeep_at'] = g['upkeep_at'] or int(time.time()) + UPKEEP_EVERY
        g['level'] = min(g['level'], MAX_LEVEL)

    def save(self):
        self.world.db.store('guilds', {i: {k: v for k, v in g.items() if k[0] != '_'} for i, g in self.all.items()})      # _x is worked out again
        self.dirty = False

    def tick(self, now):
        if self.dirty:
            self.save()
        if now >= self.next_check:
            self.next_check = now + 30
            t = int(time.time())
            for g in self.all.values():
                if t >= g['upkeep_at']:
                    g['upkeep_at'] = t + UPKEEP_EVERY
                    self.gain(g, -UPKEEP_FUND * g['level'], -UPKEEP_DEV * g['level'])

    def online(self, g):
        return [q for rid in g['members'] if (q := self.world.players.get(rid))]

    def send(self, g, pkt, skip=None):
        for q in self.online(g):
            if q is not skip:
                q.send(pkt)

    def on_level(self, p):
        g = p.guild
        if g and p.eid in g['members']:
            g['members'][p.eid]['level'] = p.level
            self.dirty = True
            self.send(g, Writer(13090).u32(p.eid).u8(min(255, p.level)).build())

    def member(self, p):
        return p.guild and p.guild['members'].get(p.eid)

    def can(self, p, rank=OFFICER):
        return bool(p.guild and p.guild['members'][p.eid]['rank'] <= rank)

    def leader(self, g):
        """The leader's player object when online."""
        return next((q for q in self.online(g) if g['members'][q.eid]['rank'] == LEADER), None)

    # -- packets
    @staticmethod
    def _member(w, rid, m, online):
        """0x5FCF70; +60 is the esteem of the list, +5C 1 = banned from the guild chat"""
        return w.u32(rid).string(m['name']).string(m.get('nick', '')).u8(m['level']).u32(m['offer']).u8(m['rank']).u8(m['prof']) \
            .u32(0 if online else m['last']).u16(0).u8(0).u8(1 if online else 0).u32(0).u32(m['week']).u8(m.get('mute', 0)).u8(0).u8(0).u32(m.get('esteem', 0))

    @staticmethod
    def _numbers(g):
        """The counters shared by the record and by 13093: (before the member count, from it on)"""
        n, up = len(g['members']), g['level']
        head = lambda w: w.u32(g['money']).u32(0).u8(0)
        # the English upkeep line puts the first number before "Coins", the client fills it with +1100 / 60000: see docs/systems/guilds.md
        tail = lambda w: w.u32(n).u32(capacity(g)).u32(UPKEEP_FUND * up * 60000 & 0xFFFFFFFF).u32(UPKEEP_EVERY // 60).u32(UPKEEP_DEV * up).u32(0).u32(0) \
            .u8(0).u32(0).u16(0).u32(g['popularity'])
        return head, tail

    @staticmethod
    def _ranks(w, g):
        """Ranks the change-rank window offers: u16 n, {u8 rank, u32}"""
        w.u16(6)
        for r in range(6):
            w.u8(r).u32(sum(m['rank'] == r for m in g['members'].values()))
        return w

    @classmethod
    def _data(cls, w, g):
        """Guild record 0x657F30."""
        head, tail = cls._numbers(g)
        w.u32(g['id']).string(g['name']).string(g['notice']).u8(g['level']).u32(g['exp']).u32(g['morale'])
        # the guild list shows the next three as Cohesion, Belief deg, Merit and two further on as Power, Unity (seen live)
        w.u32(sum(m['week'] for m in g['members'].values())).u32(building(g, 3)).u32(g['record'][0])
        head(w).u32(0)
        w.u16(1).u16(1).u16(1).u32(0).u32(sum(m['level'] for m in g['members'].values())).u32(g['popularity']).u32(0).u32(g['chief']).u32(0).u16(0)
        tail(w)
        cls._relations(w, g)
        cls._skills(w, g)
        w.u8(0 if g['emblem'] else emblem_index(g)).u8(1 if g['emblem'] else 0).raw(bytes.fromhex(g['emblem']) if g['emblem'] else bytes(EMBLEM))
        return cls._ranks(w, g)

    @staticmethod
    def _relations(w, g):
        """0x657890: allies, then guilds at war with this one; filled in by systems/guild_union."""
        for rows in (g.get('_allies', ()), g.get('_enemies', ())):
            w.u16(len(rows))
            for o in rows:
                w.u32(o['id']).string(o['name']).u8(o['level'])
        return w

    @staticmethod
    def _skills(w, g):
        s = beliefs(g)
        w.u16(len(s))
        for sid, lvl in s.items():
            w.u32(sid).u8(lvl)
        return w

    @staticmethod
    def _building(w, kind, b):
        """0x5FD070: +8 kind, +9 level, +A 1 = being built, +C construction points"""
        return w.u32(kind).u8(kind).u8(b['level']).u8(b['busy']).u32(b['points']).u16(0)

    def info(self, g):
        """13069 MSG_GUILD_TELL_INFO: the guild, its members, its buildings."""
        w = self._data(Writer(13069), g).u16(len(g['members']))
        for rid, m in g['members'].items():
            self._member(w, rid, m, rid in self.world.players)
        w.u16(len(g['buildings']))
        for kind, b in sorted(g['buildings'].items()):
            self._building(w, int(kind), b)
        return w.build()

    def values(self, g):
        """13093 MSG_GUILD_TELL_GUILDVALUE (0x649680): the counters alone."""
        head, tail = self._numbers(g)
        w = Writer(13093).u32(g['id']).u32(g['exp']).u32(g['morale'])
        head(w).u16(1).u16(1).u16(1).u32(0).u32(0).u32(0).u32(g['chief']).u32(0).u16(0)
        return self._ranks(tail(w), g).build()

    def changed(self, g):
        self.dirty = True
        self.send(g, self.values(g))

    def refresh(self, g):
        """Everything again, for changes that touch more than the counters."""
        self.dirty = True
        self.send(g, self.info(g))

    def gain(self, g, fund=0, dev=0, morale=0, popularity=0):
        """Add to (or take from) the guild's counters within the limits of Guild.slk."""
        _, most_fund, _, most_dev, _, _ = level_rows()[g['level']]
        g['money'] = max(0, min(most_fund, g['money'] + int(fund)))
        g['exp'] = max(0, min(most_dev, g['exp'] + int(dev)))
        g['morale'], g['popularity'] = max(0, g['morale'] + morale), max(0, g['popularity'] + popularity)
        self.changed(g)

    # -- membership
    def login(self, p):
        g = self.of.get(p.eid)
        p.guild = g
        p.guild_id, p.guild_name = (g['id'], g['name']) if g else (0, '')
        if g:
            m = g['members'][p.eid]
            m.update(name=p.name, level=p.level)
            self.world.emit('guild', g)
            p.send(self.info(g))
            self.send(g, Writer(13082).u32(p.eid).u8(1).u8(0).u32(0).u8(1).build(), p)
            self.world.respawn(p)

    def logout(self, p):
        g = p.guild
        if g and p.eid in g['members']:
            m = g['members'][p.eid]
            m.update(level=p.level, last=int(time.time()))
            self.dirty = True
            self.send(g, Writer(13082).u32(p.eid).u8(0).u8(0).u32(m['last']).u8(1).build(), p)

    def create(self, p, name):
        gid = max(self.all, default=100) + 1
        g = {'id': gid, 'name': name, 'notice': '', 'level': 1, 'exp': 0, 'money': 0, 'members': {}, 'created': int(time.time())}
        self.complete(g)
        self.all[gid] = g
        self.join(g, p, LEADER)
        return g

    def join(self, g, p, rank=MEMBER):
        m = {'name': p.name, 'prof': p.profession, 'rank': rank, 'offer': 0, 'week': 0, 'level': p.level, 'last': 0, **MEMBER_DEFAULTS}
        g['members'][p.eid] = m
        self.of[p.eid] = g
        p.guild, p.guild_id, p.guild_name = g, g['id'], g['name']
        self.send(g, self._member(Writer(13070), p.eid, m, True).build(), p)
        self.send(g, self.values(g), p)
        p.send(self.info(g))
        self.world.combat.changed(p)                   # the guild's beliefs raise life and mana
        self.world.respawn(p)
        self.save()

    def _out(self, q):
        q.guild, q.guild_id, q.guild_name = None, 0, ''
        self.world.combat.changed(q)
        self.world.respawn(q)

    def drop(self, g, rid, op=13074):
        self.send(g, Writer(op).u32(rid).build())
        g['members'].pop(rid, None)
        self.of.pop(rid, None)
        q = self.world.players.get(rid)
        if q:
            self._out(q)
            self.world.emit('guild left', g, q)
        self.save()

    def disband(self, g):
        self.world.emit('guild gone', g)
        self.send(g, Writer(13066).build())
        there = self.online(g)
        for rid in g['members']:
            self.of.pop(rid, None)
        self.all.pop(g['id'], None)
        for q in there:
            self._out(q)
            self.world.emit('guild left', g, q)
        self.save()

    def offer(self, p, amount):
        """Contribution from quests and donations."""
        if p.guild and amount > 0:
            m = self.member(p)
            week = time.strftime('%G-%V')
            if m.get('week_of') != week:
                m['week'], m['week_of'] = 0, week
            m['offer'] += amount
            m['week'] += amount
            self.show_offer(p)
            self.gain(p.guild, amount * FUND_PER_OFFER, amount * DEV_PER_OFFER)

    def show_offer(self, p):
        m = self.member(p)
        self.dirty = True
        self.send(p.guild, Writer(13081).u32(p.eid).u32(m['offer']).u32(m['week']).build())

    def esteem(self, p, amount):
        """13112: 'You get %d Point Esteem', the n/10 column of the member list; also counts for the guild's popularity."""
        m = self.member(p)
        if m and m['esteem'] < ESTEEM_MAX:
            m['esteem'] = min(ESTEEM_MAX, m['esteem'] + amount)
            self.send(p.guild, Writer(13112).u32(p.eid).u32(m['esteem']).build())
            self.gain(p.guild, popularity=amount)

    def say(self, g, line):
        for q in self.online(g):
            text(q, line)


def emblem_index(g):
    """Without a picture of its own a guild wears one of the client's six (images 0xD2-0xD7); we take the one of its level."""
    return max(1, min(6, g['level']))


def find(world, gid=0, name=''):
    return world.guilds.all.get(gid) or next((g for g in world.guilds.all.values() if name and g['name'].lower() == name.lower()), None)


def good_name(world, name):
    return 2 <= len(name) <= 14 and name.isprintable() and not find(world, name=name)


# -- lists
@on(13003)
def guild_list(world, p, pkt):
    page = pkt.get('I', 0x0C)
    rows = sorted(world.guilds.all.values(), key=lambda g: (-g['level'], g['id']))[page * PAGE:(page + 1) * PAGE] if page < 10000 else []
    w = Writer(13063).u32(page)
    for g in rows:
        w.u32(g['id']).raw(fixed(g['name'], NAME)).u8(g['level']).u8(0)
    p.send(w.raw(bytes(21 * (PAGE - len(rows)))).build())


@on(13004)
def guild_find(world, p, pkt):
    """By id, or by the text at 0x10: the list window sends the id as text, the search box a name. 13064 (0x6A8620) = record, members, count"""
    gid, name = pkt.get('I', 0x0C), pkt.cstr(0x10, 15)
    g = find(world, gid, name) or name.isdigit() and find(world, int(name))
    if g:
        w = Guilds._data(Writer(13064), g).u16(len(g['members']))
        for rid, m in g['members'].items():
            Guilds._member(w, rid, m, rid in world.players)
        p.send(w.u32(len(g['members'])).build())


# -- life of a guild
@on(13005)
def guild_create(world, p, pkt):
    name = pkt.cstr(0x0C, NAME).strip()
    if p.guild:
        return
    if p.level < CREATE_LEVEL:
        return text(p, 'You need to be level %d to create a guild.' % CREATE_LEVEL)
    if not good_name(world, name):
        return text(p, 'This guild name cannot be used.')
    if not world.events.add(p, A.COINS, -CREATE_COST):
        return text(p, 'Creating a guild costs %d coins.' % CREATE_COST)
    world.guilds.create(p, name)


@on(13006)
def guild_disband(world, p, pkt):
    if world.guilds.can(p, LEADER):
        world.guilds.disband(p.guild)


@on(13007)
def guild_level(world, p, pkt):
    """Upgrade (0x65B3C0): fund, development and items of the next level's row."""
    g = p.guild
    if not world.guilds.can(p, LEADER) or g['level'] >= MAX_LEVEL:
        return
    fund, _, dev, _, items, open_ = level_rows()[g['level'] + 1]
    if not open_ or g['money'] < fund:
        return text(p, 'The guild fund needs %d coins for the next level.' % fund)
    if g['exp'] < dev:
        return text(p, 'The guild needs %d development for the next level.' % dev)
    if any(world.bags.count(p, i) < n for i, n in items):
        return text(p, 'An item for the next level is missing.')
    for i, n in items:
        world.bags.take(p, i, n)
    g['level'] += 1
    world.guilds.gain(g, -fund, -dev)
    world.guilds.save()
    world.guilds.refresh(g)
    world.guilds.send(g, Writer(13067).u32(g['level']).build())
    world.guilds.say(g, 'The guild has reached level %d.' % g['level'])


@on(13168)
def guild_rename(world, p, pkt):
    """The Guild Rename Token (item 3513) asks for the new name: 'only by the Guild Leader, and only on Tuesdays'."""
    name, g = pkt.cstr(0x0C, NAME).strip(), p.guild
    if not world.guilds.can(p, LEADER) or not world.bags.count(p, RENAME_TOKEN):
        return
    if not good_name(world, name):
        return text(p, 'This guild name cannot be used.')
    world.bags.take(p, RENAME_TOKEN, 1)
    g['name'] = name
    for q in world.guilds.online(g):
        q.guild_name = name
        world.respawn(q)
    world.guilds.save()
    world.guilds.refresh(g)


RENAME_TOKEN = 3513


# -- members
@on(13008)
def guild_invite(world, p, pkt):
    q = world.find(pkt.cstr(0x0C, NAME))
    if world.guilds.can(p, RECRUITER) and q and not q.guild and p.name not in q.blocked_names():
        q.invites['guild'] = p.eid
        q.send(Writer(13071, p.eid).u32(p.guild['id']).raw(fixed(p.guild['name'], NAME)).raw(bytes(0x1E)).build())


@on(13011)
def guild_invite_answer(world, p, pkt):
    q = world.players.get(p.invites.pop('guild', 0))
    if q and q.guild and not p.guild:
        if not pkt.get('B', 0x0C):
            return text(q, '%s declined the guild invitation.' % p.name)
        if len(q.guild['members']) >= capacity(q.guild):
            return text(p, 'The guild is full.')
        world.guilds.join(q.guild, p)


@on(13009)
def guild_apply(world, p, pkt):
    """Applicant record at 0x0C of 13072: +0 id, +4 name, +0x22 level, +0x28 profession."""
    g = world.guilds.all.get(pkt.get('I', 0x0C))
    if not g or p.guild:
        return
    p.invites['apply'] = g['id']
    b = bytearray(0x30)
    struct.pack_into('<I15s', b, 0, p.eid, fixed(p.name, NAME))
    b[0x22], b[0x28] = min(255, p.level), p.profession
    asked = [q for q in world.guilds.online(g) if world.guilds.can(q, RECRUITER)]
    for q in asked:
        q.send(Writer(13072, p.eid).raw(b).build())
    text(p, 'Your application was sent to %s.' % g['name'] if asked else 'No officer of %s is online.' % g['name'])


@on(13012)
def guild_apply_answer(world, p, pkt):
    rid, yes = pkt.get('IB', 0x0C)
    q = world.players.get(rid)
    if world.guilds.can(p, RECRUITER) and q and not q.guild and q.invites.pop('apply', None) == p.guild['id']:
        if not yes:
            return text(q, '%s declined your application.' % p.guild['name'])
        if len(p.guild['members']) >= capacity(p.guild):
            return text(p, 'The guild is full.')
        world.guilds.join(p.guild, q)


@on(13010)
def guild_kick(world, p, pkt):
    rid = pkt.get('I', 0x0C)
    m = p.guild and p.guild['members'].get(rid)
    if m and world.guilds.can(p) and m['rank'] > p.guild['members'][p.eid]['rank']:
        world.guilds.drop(p.guild, rid, 13073)


@on(13013)
def guild_leave(world, p, pkt):
    if not p.guild:
        return
    if world.guilds.can(p, LEADER) and len(p.guild['members']) > 1:
        return text(p, 'As a guild leader, you cannot quit the guild!')
    if len(p.guild['members']) == 1:
        return world.guilds.disband(p.guild)
    world.guilds.drop(p.guild, p.eid)


@on(13014)
def guild_rank(world, p, pkt):
    rid, rank = pkt.get('IB', 0x0C)
    m = p.guild and p.guild['members'].get(rid)
    me = p.guild and p.guild['members'][p.eid]
    if not m or rid == p.eid or rank > MEMBER or not world.guilds.can(p) or m['rank'] <= me['rank'] or rank <= me['rank'] and me['rank'] != LEADER:
        return
    changes = [(rid, rank)]
    if rank == LEADER:
        changes.append((p.eid, 1))
    for r, n in changes:
        p.guild['members'][r]['rank'] = n
        world.guilds.send(p.guild, Writer(13075).u32(r).u8(n).build())
    world.guilds.save()


@on(13018)
def guild_nickname(world, p, pkt):
    """{u32 member, char[15]}: the client offers it to ranks 0-3 (0x67DF10). 13078 carries the same body."""
    rid, name = pkt.get('I', 0x0C), pkt.cstr(0x10, 15)
    m = p.guild and p.guild['members'].get(rid)
    if m and world.guilds.can(p) and name.isprintable():
        m['nick'] = name
        world.guilds.dirty = True
        world.guilds.send(p.guild, Writer(13078).u32(rid).raw(fixed(name, 15)).build())


@on(13015)
def guild_notice(world, p, pkt):
    if world.guilds.can(p, LEADER):                                  # the client refuses everyone else (0x641470)
        p.guild['notice'] = pkt.cstr(0x0C, 200)
        world.guilds.send(p.guild, Writer(13076).raw(fixed(p.guild['notice'], 200)).build())
        world.guilds.save()


@on(13053)
def guild_opinion(world, p, pkt):
    """{u8 1-4, char[200]} from the Guild_Opinion window. There is no answer packet; the leader gets it as a message."""
    kind, words = pkt.get('B', 0x0C), pkt.cstr(0x0D, 200)
    g = p.guild
    if not g or not 1 <= kind <= 4:
        return
    g['opinions'] = [*g['opinions'], [int(time.time()), p.name, kind, words]][-50:]
    world.guilds.dirty = True
    text(p, 'Thank you, your opinion was passed on.')
    chief = world.guilds.leader(g)
    if chief and chief is not p:
        text(chief, 'Opinion %d from %s: %s' % (kind, p.name, words))


# -- emblem
@on(13029)
def emblem(world, p, pkt):
    """Asked for once per guild whose members carry emblem index 0 (0x61C2E0)."""
    g = world.guilds.all.get(pkt.get('I', 0x0C))
    if g and g['emblem']:
        p.send(Writer(13094).u32(g['id']).raw(bytes.fromhex(g['emblem'])).build())


@on(13030)
def upload_emblem(world, p, pkt):
    """32 x 32 x 4 bytes from the Guild_Upload_Marker window."""
    pixels = pkt.raw[0x0C:0x0C + EMBLEM]
    if not world.guilds.can(p, LEADER) or len(pixels) != EMBLEM:
        return
    g = p.guild
    g['emblem'] = pixels.hex() if any(pixels) else ''
    world.guilds.save()
    for q in world.players.values():
        q.send(Writer(13094).u32(g['id']).raw(pixels).build())
    world.guilds.refresh(g)
    for q in world.guilds.online(g):
        world.respawn(q)


def setup(world):
    world.guilds = Guilds(world)
    world.listen('quest', lambda p, q: world.guilds.offer(p, q.guild_offer))


def marks(p):
    """Three bytes of the player snapshot after the guild name: emblem index, 1 = has its own picture (the client asks with 13029),
    1 = shown as owner of Fort Glacier (0x5617C1)."""
    g = getattr(p, 'guild', None)
    return (emblem_index(g), 1 if g['emblem'] else 0, 1 if g.get('_fort') else 0) if g else (0, 0, 0)
