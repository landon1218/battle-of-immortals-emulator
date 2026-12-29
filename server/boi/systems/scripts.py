"""Runs the scripts of the original server (server/data/real/scripts.z, language in boi/script.py): lines in the dialogue of NPCs, items,
what happens when a monster dies, rewards of quests, places on the map and whole dungeons. Without those tables nothing here is active.

Conventions of the scripts, as they use them: -1 stands for "the one who caused this"; the yes/no questions (IsTaskAccept, IsTaskDone,
IsExistStatus, HaveTitle, HasBattlePet) answer 0 for yes; actions return 0 when they worked; positions are tiles of 2.56 units, except
in functions with Float in their name and "mapposx"; a private copy of a map ("ectype") is named by a number of its own that can be used
wherever a map id is expected. A script that needs something this server does not have is not offered (see `able`)."""
import inspect
import logging
import math
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import bags, gear, npcs, pets
from .. import packets as P
from ..data import DATA, TILE, WalkGrid
from ..entities import Monster, Npc
from ..real import REAL
from ..script import Realm, Script, ScriptError
from ..skills import BOOK
from ..social import grant_title
from ..wire import Writer

log = logging.getLogger('scripts')
FIRST_COPY = 1_000_000                 # numbers of private copies start here
FAR = 9999
NOBODY = -1
OLD_CITY, CITY = (2, 111), (475, 59, 63)      # Atlantis of the scripts' days lies in ruins since; its people live in another one
SAVE = 30.0
PENANCE = 100                          # most of it; the World Tree Garden costs 60, its keeper refills it once a day
MASKS = 1329                           # S>C u16, u32 at 0x0E: bits of the closed gates (0x5EEE90)
MASK = 1328                            # S>C u8 gate, u8 0 closed / 1 open
WORDS = {}                             # name in small letters -> fn(call, *arguments)
# answered with 0, because what they do or ask for does not exist here or cannot be shown
SILENT = {'playsoundtomap', 'playsoundtoplayer', 'setglobalvarlog', 'sendactivityrecord', 'getcharge', 'getfanscardtype', 'getrookiecardid', 'isdiamondvip', 'setcredittimes',
          'adddart', 'changenpcmode', 'setectypetdstring', 'setectypetdnumber', 'callgacd', 'setmarryquestplayerid', 'playaction', 'exit'}


def word(fn):
    WORDS[fn.__name__.strip('_').lower()] = fn
    return fn


# ------------------------------------------------------------------ the texts
@cache
def script(path):
    source = REAL.scripts['files'].get(path)
    if source is None:
        return None
    s = Script(path, source)
    for line, what in s.errors:
        log.debug('%s:%s %s', path, line, what)
    return s


@cache
def used_words(path, name):
    """Every word outside the language itself that a function can reach."""
    s, todo, seen, out = script(path), [name], set(), set()
    while todo:
        n = todo.pop()
        if n in seen or n not in s.functions:
            continue
        seen.add(n)
        for const in s.functions[n].__code__.co_consts:
            if isinstance(const, str) and re.fullmatch(r'[A-Za-z]\w*', const):
                todo.append(const) if const in s.functions else out.add(const.lower())
    return out & all_words()


@cache
def all_words():
    """Names that are called like functions anywhere in the scripts."""
    out = set()
    for t in REAL.scripts['files'].values():
        out |= {w.lower() for w in re.findall(r'\b([A-Za-z]\w*)\s*\(', re.sub(r'"[^"\n]*"', '""', re.sub(r'//.*', '', t)))}
    return out - {'if', 'while', 'else', 'function', 'return', 'call'}


@cache
def able(path, name):
    """True when this server knows everything the function does."""
    s = script(path)
    if not s or not s.has(name):
        return False
    missing = used_words(path, name) - set(WORDS) - SILENT
    if missing:
        log.debug('%s %s needs %s', path, name, ', '.join(sorted(missing)))
    return not missing


# ------------------------------------------------------------------ a private copy of a map
class Gates(WalkGrid):
    """Walk data with gates: bits 1 to 7 of a cell name the gate that stands there."""

    def __init__(self, raw):
        super().__init__(raw)
        self.closed = 0
        for v in set(raw):
            self.closed |= v & ~1

    def cell_free(self, cx, cy):
        return 0 <= cx < 512 and 0 <= cy < 512 and not self.raw[cy * 512 + cx] & (1 | self.closed)


class Copy:
    """The `game` of the private map: its variables, timers and who may come in."""

    def __init__(self, host, map_id, p):
        self.host, self.world, self.id = host, host.world, host.next_copy
        host.next_copy += 1
        self.map = m = self.world.instance(map_id, 'script:%d' % self.id, monsters=map_id in REAL.spawns or map_id not in REAL.scripts['dungeon'])
        if type(m.grid) is WalkGrid and any(v > 1 for v in set(m.grid.raw)):
            m.grid = Gates(m.grid.raw)
        minutes, x, y, _ = REAL.copies.get(map_id, (60, 0, 0, 0))
        self.ends, m.linger, m.game = time.monotonic() + minutes * 60, minutes * 60.0, self
        self.vars, self.timers, self.running = {}, {}, {}
        self.team, self.members = p.team, {q.eid for q in (p.team.members if p.team else [p])}
        self.back = (x * TILE, y * TILE) if x or y else None
        self.path = REAL.scripts['dungeon'].get(map_id)
        host.copies[self.id] = self
        for name in ('OnCreate', 'InitTimer'):
            host.run(self.path, name, None, m)

    def belongs_to(self, p):
        return p.eid in self.members or p.team is not None and p.team is self.team

    def revive_at(self, p):
        return self.back

    def start(self, n):
        if n in self.timers:
            self.running[n] = time.monotonic() + self.timers[n][0]

    def tick(self, now):
        for n, at in sorted(self.running.items(), key=lambda t: t[1]):
            if now >= at and self.running.get(n) == at:
                del self.running[n]
                self.host.run(self.path, self.timers[n][1], None, self.map)
        if now >= self.ends:
            self.world.close_instance(self.map)

    def gate(self, n, closed):
        g = self.map.grid
        if isinstance(g, Gates):
            g.closed = g.closed | 1 << n if closed else g.closed & ~(1 << n)
        for p in self.map.players.values():
            p.send(Writer(MASK).u8(n).u8(0 if closed else 1).build())

    def closed(self):
        self.host.copies.pop(self.id, None)


# ------------------------------------------------------------------ one run of a script
class Call:
    def __init__(self, host, p, m, npc=None, mo=None):
        self.host, self.world, self.p, self.m, self.npc, self.mo = host, host.world, p, m, npc, mo
        self.hidden = set()

    def __call__(self, name, args):
        fn = WORDS.get(name.lower())
        if not fn:
            return 0
        code = fn.__code__
        if not code.co_flags & inspect.CO_VARARGS:     # some lines pass more than is needed
            args = args[:code.co_argcount - 1]
        try:
            return fn(self, *args)
        except TypeError as e:                         # the server also shrugs off wrong arguments
            log.debug('%s%s: %s', name, tuple(args), e)
            return NOBODY

    def player(self, i=NOBODY):
        i = whole(i)
        return self.p if i in (NOBODY, 0) else self.world.players.get(i)

    def map(self, i=NOBODY):
        """The map a number stands for."""
        i = whole(i)
        if i >= FIRST_COPY:
            c = self.host.copies.get(i)
            return c and c.map
        if i <= 0:
            return self.p.map if self.p else self.m
        here = self.p.map if self.p else self.m
        return here if here and here.id == i and here.key is not None else self.world.map(i) if i in DATA.maps else None

    def copy(self, i=NOBODY, map_id=None):
        """The private copy of a number, or that of a player for a map, or the one this runs in."""
        i = whole(i)
        if i >= FIRST_COPY:
            return self.host.copies.get(i)
        q = self.player(i) if i != NOBODY else self.p
        if map_id is not None:
            map_id = whole(map_id)
            if q and isinstance(g := q.map.game, Copy) and map_id == g.map.id:
                return g
            if not q:
                return self.m.game if self.m and isinstance(self.m.game, Copy) and self.m.id == map_id else None
            return next((c for c in self.host.copies.values() if c.map.id == map_id and c.belongs_to(q)), None)
        m = q.map if q else self.m
        return m.game if m and isinstance(m.game, Copy) else None


def whole(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return int(float(v)) if re.fullmatch(r'\s*-?\d+\.\d*\s*', str(v)) else 0


def number_of(m):
    return m.game.id if isinstance(m.game, Copy) else m.id


# ------------------------------------------------------------------ words: talking
@word
def bc(c, how, scope, to, *texts):
    line = ''.join(str(t) for t in texts).strip()
    if not line:
        return 0
    if scope == 'player':
        to = [c.player(to)]
    elif scope == 'team':
        q = c.player(to)
        to = q.team.members if q and q.team else [q]
    elif scope == 'map':
        m = c.map(to)
        to = list(m.players.values()) if m else ()
    elif scope == 'guild':
        q = c.player(to)
        g = q.guild['id'] if q and q.guild else whole(to)
        to = [x for x in c.world.players.values() if x.guild and x.guild['id'] == g]
    else:
        to = list(c.world.players.values())
    for q in to:
        if q:
            say(q, how, line)
    return 0


def say(p, how, line):
    """1080 opens a message box (0) or the dialogue window (1), 1098 writes across the screen."""
    if how in ('dialogbox', 'messagebox'):
        p.send(Writer(1080).u8(how == 'dialogbox').raw(P.encode_text(line, 1000) + b'\0').build())
    else:
        p.send(P.system_text(line, ms=6000 if how == 'scrollbar' else 3000))


@word
def disablenpcoption(c, n):
    c.hidden.add(whole(n))


@word
def cmd(c, i, command):
    if q := c.player(i):
        q.send(Writer(18703).raw(str(command).encode('gbk', 'replace') + b'\0').build())


# ------------------------------------------------------------------ words: numbers, time and variables
@word
def randomnumber(c, low, high):
    low, high = whole(low), whole(high)
    return random.randint(min(low, high), max(low, high))


@word
def getsystemtime(c, what='second'):
    t = time.localtime()
    return {'year': t.tm_year, 'month': t.tm_mon, 'mday': t.tm_mday, 'yday': t.tm_yday, 'week': (t.tm_wday + 1) % 7, 'hour': t.tm_hour, 'minute': t.tm_min,
            'second': t.tm_sec}.get(what, int(time.time()))


@word
def getplayervar(c, i, n):
    q = c.player(i)
    return q.vars.get('script', {}).get(str(whole(n)), 0) if q else 0


@word
def setplayervar(c, i, n, v=0):
    q = c.player(i)
    if not q:
        return NOBODY
    q.vars.setdefault('script', {})[str(whole(n))] = v if isinstance(v, str) else whole(v)
    return 0


@word
def insertplayervar(c, i, n, v=0):
    q = c.player(i)
    if q:
        q.vars.setdefault('script', {}).setdefault(str(whole(n)), whole(v))


@word
def getservervar(c, n):
    return c.host.server_vars.get(whole(n), 0)


@word
def setservervar(c, n, v=0):
    c.host.server_vars[whole(n)] = v


@word
def getglobalvar(c, n):
    return c.host.global_vars.get(str(whole(n)), 0)


@word
def setglobalvar(c, n, v=0):
    c.host.global_vars[str(whole(n))] = v
    c.host.changed = True


@word
def getserverlineid(c):
    return Realm()


# ------------------------------------------------------------------ words: players
@word
def getplayerid(c):
    return c.p.eid if c.p else NOBODY


CURRENCY = {'money': A.COINS, 'givepoint': A.SALARY, 'hp': A.HP, 'mp': A.MP}


@word
def getplayerinfo(c, i, what, n=0, *_):
    q = c.player(i)
    if not q:
        return NOBODY
    n, what, guild = whole(n), str(what).lower(), q.guild
    if what == 'item':
        return c.world.bags.count(q, n)
    if what == 'nullitem':
        return c.world.bags.free_count(q, n) if n in q.bag_sizes or isinstance(q.bag_sizes, (list, tuple)) and n < len(q.bag_sizes) else 0
    if what == 'prestige':
        return q.vars.get('prestige', {}).get(str(n), 0)
    if what == 'mapid':
        return number_of(q.map)
    if what in ('hp', 'mp'):
        return q.hp if what == 'hp' else q.mp
    if what in CURRENCY:
        return q.attrs.get(CURRENCY[what], 0)
    if what in ('name', 'level', 'profession', 'sex'):
        return getattr(q, what)
    return {'mapx': int(q.x / TILE), 'mapy': int(q.y / TILE), 'mapposx': round(q.x, 2), 'mapposy': round(q.y, 2), 'maxhp': q.max_hp, 'maxmp': q.max_mp,
            'guildid': guild['id'] if guild else NOBODY, 'guildname': guild['name'] if guild else '', 'guildlevel': guild['level'] if guild else 0}.get(what, 0)


@word
def addplayerinfo(c, i, what, n=0, count=1, *_):
    q = c.player(i)
    if not q:
        return NOBODY
    n, count, what, events = whole(n), whole(count), str(what).lower(), c.world.events
    if what == 'item':
        return 0 if n in DATA.item_infos and count > 0 and c.world.bags.give_new(q, n, count) else NOBODY
    if what == 'exp':
        events.gain_exp(q, n)
    elif what == 'prestige':
        events.add_reputation(q, n, count)
    elif what in ('hp', 'mp'):
        if not q.dead:
            q.hp, q.mp = (min(q.max_hp, q.hp + n), q.mp) if what == 'hp' else (q.hp, min(q.max_mp, q.mp + n))
            q.send(P.attributes(q.eid, {A.HP: q.hp, A.MP: q.mp}))
    elif what in CURRENCY:
        events.add(q, CURRENCY[what], n)
    elif what == 'godvalue':
        from .cosmos import gain_deity
        gain_deity(c.world, q, n)
    elif what == 'godpunish':
        q.vars['penance'] = min(PENANCE, q.vars.get('penance', 0) + n)
        if n < PENANCE:                                       # the badge and the scroll are good for our own garden too
            from .dungeons import used
            used(q, 'garden')[1] -= 1
    elif what in GUILD_GAINS and q.guild:
        c.world.guilds.gain(q.guild, **{GUILD_GAINS[what]: n})
    return 0


GUILD_GAINS = {'guildmoney': 'fund', 'guildprosperity': 'dev', 'guildpopularity': 'popularity'}


@word
def subplayerinfo(c, i, what, n=0, count=1, *_):
    q = c.player(i)
    if not q:
        return NOBODY
    n, count, what = whole(n), whole(count), str(what).lower()
    if what == 'item':
        if count < 1 or c.world.bags.count(q, n) < count:
            return NOBODY
        c.world.bags.take(q, n, count)
        return 0
    if what == 'prestige':
        return 0 if c.world.events.add_reputation(q, n, -count) else NOBODY
    if what in ('hp', 'mp'):
        q.hp, q.mp = (max(1, q.hp - n), q.mp) if what == 'hp' else (q.hp, max(0, q.mp - n))
        q.send(P.attributes(q.eid, {A.HP: q.hp, A.MP: q.mp}))
        return 0
    if what == 'godpunish':
        if q.vars.get('penance', 0) < n:
            return NOBODY
        q.vars['penance'] -= n
        return 0
    if what in CURRENCY:
        return 0 if n >= 0 and c.world.events.add(q, CURRENCY[what], -n) else NOBODY
    return NOBODY


@word
def addmapplayerinfo(c, i, *rest):
    m = c.map(i)
    for q in list(m.players.values()) if m else ():
        addplayerinfo(c, q.eid, *rest)


@word
def getplayerdistance(c, i, j):
    a, b = c.player(i), c.player(j)
    return int(a.distance(b) / TILE) if a and b and a.map is b.map else FAR


@word
def getpackmaxcount(c, i, tab=0):
    q = c.player(i)
    return q.bag_sizes[whole(tab)] if q else 0


@word
def setpackmaxcount(c, i, tab, n):
    q, tab, n = c.player(i), whole(tab), whole(n)
    if q and tab in (gear.COMMON, gear.MATERIAL) and q.bag_sizes[tab] < n <= bags.MAX_SIZE:
        q.bag_sizes[tab] = n
        q.send(Writer(1288).u16(0).u8(tab).u8(n).build())


@word
def havetitle(c, i, n):
    q = c.player(i)
    return 0 if q and whole(n) in q.titles else NOBODY


@word
def addtitle(c, i, n):
    q = c.player(i)
    if q and whole(n) not in q.titles:
        grant_title(c.world, q, whole(n))


@word
def getskilllevel(c, i, n):
    q = c.player(i)
    return q.skills.get(whole(n), 0) if q else 0


@word
def learnskill(c, i, n, level=1, *_):
    from ..training import set_skill
    q, n, level = c.player(i), whole(n), max(1, whole(level))
    s = BOOK.get(n, level)
    if not q or not s or s.profession not in (0, q.profession) or q.skills.get(n, 0) >= level:
        return NOBODY
    set_skill(c.world, q, n, level)
    return 0


@word
def getgodlevel(c, i):
    from .cosmos import state
    q = c.player(i)
    return state(q)['rank'] if q else 0


@word
def getgodvalue(c, i):
    from .cosmos import state
    q = c.player(i)
    return state(q)['deity'] if q else 0


@word
def getgodpunish(c, i):
    q = c.player(i)
    return q.vars.get('penance', 0) if q else 0


@word
def getgodvaluemax(c, i):
    from .cosmos import ranks, state
    q = c.player(i)
    return ranks()[state(q)['rank']]['most'] if q else 0


@word
def addrider(c, i, n):
    from ..mounts import mounts
    q, n = c.player(i), whole(n)
    if not q or n not in mounts() or n in q.mounts:
        return NOBODY
    q.mounts.append(n)
    q.send(Writer(16007).u16(n).build())
    return 0


@word
def addtrump(c, i, n, level=1):
    from .relics import give
    q = c.player(i)
    return 0 if q and give(c.world, q, whole(n), max(1, whole(level))) else NOBODY


# -- pets
@word
def addpet(c, i, kind, level=1, quality=None, *_):
    q, kind = c.player(i), pets.kinds().get(whole(kind))
    return 0 if q and kind and c.world.pets.add(q, pets.make(kind, max(1, whole(level)))) else NOBODY


@word
def getpetcount(c, i):
    return len(q.pets) if (q := c.player(i)) else 0


@word
def getpetmaxcount(c, i):
    return pets.max_pets(q) + q.vars.get('pet_room', 0) if (q := c.player(i)) else 0


@word
def hasbattlepet(c, i):
    return 0 if (q := c.player(i)) and q.pet else NOBODY


@word
def getpetlevel(c, i):
    return q.pet.data['level'] if (q := c.player(i)) and q.pet else 0


@word
def addpetexp(c, i, n):
    if q := c.player(i):
        c.world.pets.gain_exp(q, whole(n))


@word
def healallpet(c, i):
    q = c.player(i)
    for d in q.pets if q else ():
        s = pets.stats(d)
        d['hp'], d['mp'] = s[A.MAX_HP], s[A.MAX_MP]
        if q.pet and q.pet.data is d:
            q.map.broadcast(q.pet, P.attributes(q.pet.eid, {A.HP: d['hp'], A.MP: d['mp']}))
        c.world.pets.update(q, d)


# -- parties. Somebody alone counts as a party of one, so that nobody is locked out of a dungeon
def party(q):
    return q.team.members if q.team else [q]


@word
def getteammemberid(c, i, n=0):
    q, n = c.player(i), whole(n)
    return party(q)[n].eid if q and 0 <= n < len(party(q)) else NOBODY


@word
def getteamheaderid(c, i=NOBODY):
    q = c.player(i)
    return NOBODY if not q else q.team.leader.eid if q.team else q.eid


@word
def getteammembercount(c, i=NOBODY):
    q = c.player(i)
    return len(party(q)) if q else 0


@word
def isplayerinteam(c, i=NOBODY):
    q = c.player(i)
    return 0 if q and q.team else NOBODY


@word
def getteamareasize(c, i=NOBODY):
    q = c.player(i)
    return max((getplayerdistance(c, a.eid, b.eid) for a in party(q) for b in party(q)), default=0) if q else FAR


@word
def checkrelation(c, i, j):
    """2 good friends, 3 married"""
    a, b = c.player(i), c.player(j)
    if not a or not b or a is b:
        return 0
    marriages = getattr(c.world, 'marriages', None)
    if marriages and marriages.spouse(a.eid) == b.eid:
        return 3
    return 2 if c.world.friends.bits(a, b.eid) & 1 else 0


# ------------------------------------------------------------------ words: quests
def quest(c, i, n):
    return c.player(i), c.world.quests.all.get(whole(n))


@word
def istaskaccept(c, i, n):
    q, k = quest(c, i, n)
    return 0 if q and k and k.id in q.quests else NOBODY


@word
def istaskdone(c, i, n):
    q, k = quest(c, i, n)
    return 0 if q and k and k.id in q.quests_done else NOBODY


@word
def accepttask(c, i, n, *_):
    q, k = quest(c, i, n)
    return c.world.quests.accept(q, k) if q and k else NOBODY


@word
def canceltask(c, i, n):
    q, k = quest(c, i, n)
    if not q or not k or k.id not in q.quests:
        return NOBODY
    c.world.quests.cancel(q, k)
    return 0


@word
def settaskdone(c, i, n, *_):
    q, k = quest(c, i, n)
    if not q or not k or k.id not in q.quests:
        return NOBODY
    q.quests[k.id]['forced'] = 1
    c.world.quests.update(q, k)
    return 0


@word
def gettaskcount(c, i=NOBODY):
    return len(q.quests) if (q := c.player(i)) else 0


@word
def settaskloopcount(c, i, n, count=0):
    """How many of a row of quests are done; the client only shows it."""
    return 0


@word
def settasknotactive(c, i, n):
    """May be taken again."""
    q, k = quest(c, i, n)
    if q and k:
        q.quests_done.pop(k.id, None)


# ------------------------------------------------------------------ words: places
@word
def flytomap(c, i, to, x, y):
    if whole(to) in OLD_CITY and c.world.maps.get(whole(to)) is not (c.p and c.p.map):
        to, x, y = CITY
    q, m = c.player(i), c.map(to)
    if not q or not m:
        return NOBODY
    c.world.teleport(q, m.id, whole(x) * TILE, whole(y) * TILE, m)
    return 0


@word
def mapplayerflytomap(c, source, to, x, y):
    m, goal = c.map(source), c.map(to)
    for q in list(m.players.values()) if m and goal else ():
        c.world.teleport(q, goal.id, whole(x) * TILE, whole(y) * TILE, goal)


@word
def flytoectype(c, i, map_id, x, y):
    """Into the party's private copy of a map, which is made for the first one. -> its number"""
    q, map_id = c.player(i), whole(map_id)
    if not q or map_id not in DATA.maps:
        return NOBODY
    e = next((e for e in c.host.copies.values() if e.map.id == map_id and e.belongs_to(q)), None) or Copy(c.host, map_id, q)
    e.members.add(q.eid)
    x, y = whole(x) * TILE, whole(y) * TILE
    e.back = e.back or (x, y)
    c.world.teleport(q, map_id, x, y, e.map)
    return e.id


@word
def getectypeid(c, i, map_id=None):
    e = c.copy(i, map_id)
    return e.id if e else NOBODY


@word
def getectypeuniqueid(c, i, map_id=None):
    return getectypeid(c, i, map_id)


@word
def getectypevar(c, i, n):
    e = c.copy(i)
    return e.vars.get(whole(n), 0) if e else NOBODY


@word
def setectypevar(c, i, n, v=0):
    if e := c.copy(i):
        e.vars[whole(n)] = v


@word
def releaseectype(c, i, map_id=None):
    e = c.copy(i, map_id)
    if not e or e.map.players:
        return NOBODY
    c.world.close_instance(e.map)
    return 0


@word
def setectypetimer(c, n, seconds, name):
    if e := c.copy():
        e.timers[whole(n)] = (float(seconds), str(name))


@word
def startectypetimer(c, i, n, k=None):
    e = c.copy(i) if k is None else c.copy(i, n)
    if e:
        e.start(whole(n if k is None else k))


@word
def getmapplayercount(c, i):
    m = c.map(i)
    return len(m.players) if m else 0


def gate(c, n, i, closed):
    m = c.map(i)
    if m and isinstance(m.game, Copy):
        m.game.gate(whole(n), closed)


@word
def openmask(c, n, i=NOBODY):
    gate(c, n, i, False)


@word
def closemask(c, n, i=NOBODY):
    gate(c, n, i, True)


@word
def openmapmask(c, n):
    gate(c, n, NOBODY, False)


# -- monsters
def place(c, row, count, where, x, y, reach):
    """Around a point in world units. -> the last one's number"""
    m, last = c.map(where), NOBODY
    if not m or not row:
        return NOBODY
    for _ in range(min(100, max(1, whole(count)))):
        a, r = random.uniform(0, math.tau), reach * math.sqrt(random.random())
        px, py = m.grid.nearest_free(x + math.cos(a) * r, y + math.sin(a) * r)
        if reach and not m.grid.line_free(*m.grid.nearest_free(x, y), px, py):          # not behind a wall
            px, py = m.grid.nearest_free(x, y)
        mo = m.add(Monster(row, px, py))
        mo.summoned, last = True, mo.eid
    return last


@word
def addmonster(c, i, count, where, x, y, reach=0, *_):
    return place(c, DATA.monsters.get(whole(i)), count, where, whole(x) * TILE, whole(y) * TILE, max(0, whole(reach)) * TILE)


@word
def addmonsterbyfloat(c, i, count, where, x, y, reach=0, *_):
    return place(c, DATA.monsters.get(whole(i)), count, where, float(x), float(y), max(0, float(reach)))


@word
def addsinglemonster(c, i, where, x, y, reach=0, *_):
    return addmonster(c, i, 1, where, x, y, reach)


@cache
def grown(i, kind, level):
    """A monster made for a level: basic values of the level times those of the kind (monsteradd.slk, monsteraddr.slk)."""
    row, base, times = DATA.monsters.get(i), REAL.growth.get(max(1, min(200, level))), REAL.kinds.get(kind)
    if not row or not base or not times:
        return row
    r = object.__new__(type(row))
    for k in type(row).__slots__:
        setattr(r, k, getattr(row, k))
    v = [int(a * b) for a, b in zip(base, times)]
    r.level, r.hp, r.mp, r.atk_min, r.atk_max, r.magic_atk, r.defence, r.magic_def, r.hit, r.dodge, r.crit, r.exp = level, max(1, v[0]), *v[1:]
    return r


@word
def addlevelmonster(c, i, kind, level, count, where, x, y, reach=0, *_):
    return place(c, grown(whole(i), whole(kind), whole(level)), count, where, whole(x) * TILE, whole(y) * TILE, max(0, whole(reach)) * TILE)


@word
def addsinglelevelmonster(c, i, kind, level, where, x, y, reach=0, *_):
    return addlevelmonster(c, i, kind, level, 1, where, x, y, reach)


@word
def deletemonster(c, where, i):
    m, i = c.map(where), whole(i)
    for mo in [mo for mo in m.monsters.values() if mo.monster_id == i] if m else ():
        m.remove(mo)


@word
def removemonster(c, i):
    m = c.map()
    if m and (mo := m.monsters.get(whole(i))):
        m.remove(mo)


@word
def dropmonsteritems(c, i, table):
    """Loot from the list of another monster, for this player alone."""
    q = c.player(i)
    if q:
        at = c.mo if c.mo and c.mo.map is q.map else q
        level = c.mo.level if c.mo else q.level
        c.host.leave(at, q, c.world.events.table(whole(table), level, level))


# -- NPCs
@word
def addnpc(c, i, where=NOBODY, *_):
    row, m = DATA.npcs.get(whole(i)), c.map(where)
    if row and m and not any(n.npc_id == row.id for n in m.npcs.values()):
        m.add(Npc(row))


@word
def deletenpc(c, i, where=NOBODY, *_):
    row = DATA.npcs.get(whole(i))
    m = c.map(where) if whole(where) != NOBODY or c.p is None or not row or c.m and c.m.key is not None else c.world.map(row.map)
    for n in [n for n in m.npcs.values() if n.npc_id == whole(i)] if m else ():
        m.remove(n)


@word
def addnpcbypos(c, i, where, x, y, seconds=0, *_):
    row, m = DATA.npcs.get(whole(i)), c.map(where)
    if row and m:
        n = Npc(row)
        n.x, n.y = m.grid.nearest_free(float(x), float(y))
        m.add(n)
        if whole(seconds) > 0:
            c.host.later(whole(seconds), lambda: m.entities.get(n.eid) and m.remove(n))


@word
def getnpcslkid(c):
    return c.npc.npc_id if c.npc else NOBODY


@word
def npcaction(c, i, npc, action, times=1, *_):
    """1103: u32 entity, char[32] animation, char[32] sound or effect, u32 times"""
    m = c.map(i) if whole(i) >= FIRST_COPY else (c.player(i).map if c.player(i) else c.m)
    for n in m.npcs.values() if m else ():
        if n.npc_id == whole(npc):
            name = str(action).encode('gbk', 'replace')[:31].ljust(32, b'\0')
            m.broadcast(n, Writer(1103).u32(n.eid).raw(name).raw(bytes(32)).u32(max(1, whole(times))).build())


# -- shows, statuses, skills
@word
def playeffect(c, i, path, *_):
    q = c.player(i)
    if q and q.map:
        q.map.broadcast(q, Writer(1177).u32(q.eid).raw(re.sub(r'\\+', r'\\', str(path)).encode('gbk', 'replace')[:250] + b'\0').build())


@word
def isexiststatus(c, i, n):
    return 0 if (q := c.player(i)) and whole(n) in q.buffs else NOBODY


@word
def addstatus(c, i, n, level=1):
    q, st = c.player(i), BOOK.status(whole(n), max(1, whole(level)))
    if not q or not st:
        return NOBODY
    c.world.combat.add_status(q, q, st)
    return 0


@word
def addstatustomap(c, i, *rest):
    m = c.map(i)
    for q in list(m.players.values()) if m else ():
        addstatus(c, q.eid, *rest)


@word
def useskill(c, i, n, level=1):
    q, s = c.player(i), BOOK.get(whole(n), max(1, whole(level)))
    if not q or q.dead or not s:
        return NOBODY
    enemy = getattr(q, 'last_target', None)
    t = enemy if (s.damages or s.target == 2) and enemy and enemy.map is q.map and not enemy.dead else q
    c.world.combat.resolve(q, t, s, q.x, q.y, 2)
    return 0


@word
def addexpaddons(c, i, seconds, kind=0):
    """Time of double experience, as a stone gives it."""
    from ..doubling import account, show
    if q := c.player(i):
        account(q)['extra'] += max(0, whole(seconds))
        show(q)


# ------------------------------------------------------------------ the host
class Host:
    def __init__(self, world):
        self.world, self.copies, self.next_copy = world, {}, FIRST_COPY
        self.server_vars, self.global_vars, self.changed, self.saved = {}, dict(world.db.load('script_vars') or {}), False, 0.0
        self.waiting, self.looked = [], 0.0
        self.areas = {}
        for m, *corners, path, _ in REAL.scripts['area']:
            self.areas.setdefault(m, []).append(([tuple(float(v) for v in k.split('_')) for k in corners], path))

    def run(self, path, name, p, m=None, npc=None, mo=None):
        """-> the finished call, None when there is nothing to run or it broke off."""
        s = script(path) if path else None
        if not s or not s.has(name):
            return None
        c = Call(self, p, m or p and p.map, npc, mo)
        try:
            s.run(name, c)
        except (ScriptError, RecursionError) as e:                 # endless loops
            log.warning('%s %s: %s', path, name, e)
        except Exception:
            log.exception('%s %s', path, name)
            return None
        return c

    def later(self, seconds, fn):
        self.waiting.append((time.monotonic() + seconds, fn))

    def leave(self, at, p, found):
        """Loot for one player where a monster died or, from an item, at their feet."""
        self.world.events.scatter([p], p.map, at.x, at.y, [it for i, n in found if (it := self.world.new_item(i, n))])

    # -- NPCs
    def lines(self, p, npc):
        """[(text, number)] the script offers now."""
        path, *texts = REAL.scripts['npc'].get(npc.npc_id) or [None]
        lines = [(t, k) for k, t in enumerate(texts) if t and able(path, 'OnOption%d' % k)]
        if not lines:
            return []
        c = self.run(path, 'OnRequest', p, npc=npc)
        return [(t if '?' * 3 not in t else 'Continue' if len(lines) == 1 else 'Choice %d' % (k + 1), k) for t, k in lines if not c or k not in c.hidden]

    def options(self, p, npc):
        eid, until, lines = getattr(p, 'script_lines', (0, 0, ()))
        if eid != npc.eid or time.monotonic() > until:                  # the answer to a dialogue refers to what it showed
            lines = self.lines(p, npc)
        path = REAL.scripts['npc'].get(npc.npc_id, [None])[0]

        def choose(k):
            p.script_lines = (0, 0, ())
            self.run(path, 'OnOption%d' % k, p, npc=npc)
        return [(t, lambda k=k: choose(k)) for t, k in lines]

    def talk(self, p, npc):
        """A new dialogue asks the script again."""
        p.script_lines = (0, 0, ())
        p.script_lines = (npc.eid, time.monotonic() + 120, self.lines(p, npc))

    # -- items
    def use(self, p, it):
        path = REAL.scripts['item'].get(it['id'])
        if not path or not able(path, 'OnUseItem') or not useful(path):
            return False
        if it['id'] in REAL.used_up and not self.world.bags.take_slot(p, self.world.bags.by_guid(p, it['guid'])[0]):
            return True
        self.run(path, 'OnUseItem', p)
        return True

    # -- the rest
    def slain(self, p, mo):
        path = REAL.scripts['monster'].get(mo.monster_id)
        if path:
            self.run(path, 'OnDead', p, mo.map, mo=mo)

    def reward(self, p, q):
        """The script of a quest that was handed in. False: there is none."""
        path = str(q.d.get('Reward_Script') or '').replace('\\', '/').lower()
        return bool(path) and able(path, 'OnTaskDone') and self.run(path, 'OnTaskDone', p) is not None

    def entered(self, p):
        g = p.map.grid
        if isinstance(g, Gates):
            p.send(Writer(MASKS).u16(0).u32(g.closed).build())
        p.script_areas = set()

    def tick(self, now):
        for c in list(self.copies.values()):
            c.tick(now)
        for w in [w for w in self.waiting if now >= w[0]]:
            self.waiting.remove(w)
            w[1]()
        if now - self.looked >= .5:
            self.looked = now
            for p in list(self.world.players.values()):
                if p.ready and not p.dead and p.map.id in self.areas:
                    self.look(p)
        if self.changed and now - self.saved >= SAVE:
            self.changed, self.saved = False, now
            self.world.db.store('script_vars', self.global_vars)

    def look(self, p):
        """Runs what waits at the places a player steps into or leaves."""
        there = getattr(p, 'script_areas', set())
        for k, (corners, path) in enumerate(self.areas[p.map.id]):
            now = inside(corners, p.x, p.y)
            if now != (k in there):
                there.add(k) if now else there.discard(k)
                m = p.map
                self.run(path, 'EnterArea' if now else 'LeaveArea', p)
                if p.map is not m:
                    return


@cache
def useful(path):
    """Fireworks and gifts yes; a script that only says something is no reason to leave out what the server does with the item otherwise."""
    return bool(used_words(path, 'OnUseItem') - {'bc'})


def inside(corners, x, y):
    """A four-sided place; its corners come row by row."""
    a, b, d, e = corners
    signs = [(q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0]) for p, q in zip((a, b, e, d), (b, e, d, a))]
    return all(s >= 0 for s in signs) or all(s <= 0 for s in signs)


@cache
def leads_to(npc_id):
    """Private maps with a script of their own that an NPC's script opens."""
    path, *texts = REAL.scripts['npc'].get(npc_id) or [None]
    return {int(m) for m in re.findall(r'FlyToEctype\s*\([^,]*,\s*(\d+)', REAL.scripts['files'].get(path, ''), re.I)} & set(REAL.scripts['dungeon'])


@cache
def travels(npc_id):
    """True when one of the lines takes the player somewhere else."""
    path, *texts = REAL.scripts['npc'].get(npc_id) or [None]
    return any(t and able(path, 'OnOption%d' % k) and used_words(path, 'OnOption%d' % k) & {'flytomap', 'flytoectype'} for k, t in enumerate(texts))


def options(world, p, npc):
    return world.scripts.options(p, npc) if not hasattr(npc, 'lines') else []


def use(world, p, it, info, target):
    return world.scripts.use(p, it)


def setup(world):
    world.scripts = Host(world)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
        bags.USES.append(use)                                     # after whoever knows the item, before those who guess from its text
        bags.USES.sort(key=lambda fn: fn.__module__.endswith('.packs'))
    world.listen('slain', world.scripts.slain)
    world.listen('map', world.scripts.entered)
    world.listen('tick', world.scripts.tick)
