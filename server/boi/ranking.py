"""Ranking lists. 20502 {u16 list} -> 20503 {u16 list, u16 n, n x {u32 id, u16 rank from 0, str name, i16 change, u32 value}};
the pet list comes as 17564 (reader 0x884940, columns 0x85FC60).

List numbers are those of the check boxes of Rank_List. What the original counted for "Strength" is not in the client;
power() is our own measure."""
import time

from . import attrs as A
from .data import DATA
from .handlers import on
from .wire import Writer

LEVEL, POWER, PK, MONEY, ONLINE_CASH, EXPLORE, PETS = 1, 2, 3, 4, 5, 14, 200
CLASSES = {0x10: 1, 0x11: 2, 0x12: 3, 0x13: 4, 0x14: 5, 0x1A: 6}      # Zhanshi, Qishi, Cike, Fashi, Mushi, Zhaohuanshi
GUILD_LEVEL, GUILD_FLOURISH, GUILD_MONEY, GUILD_COHESION = 0x65, 0x66, 0x67, 0x69
ROWS, KEEP = 100, 60.0


OTHER = {}             # list -> fn(world, player): lists that other systems answer


def power(a):
    g = lambda k: a.get(k, 0)
    return int(g(A.MAX_HP) / 10 + g(A.MAX_MP) / 20 + (g(A.ATK_MIN) + g(A.ATK_MAX)) / 2 + g(A.MAGIC_ATK) + (g(A.DEF) + g(A.MAGIC_DEF)) / 5 + g(A.HIT) + g(A.DODGE) + g(A.CRIT))


class Rankings:
    def __init__(self, world):
        self.world, self.cache = world, {}

    def everyone(self):
        """(id, name, profession, attributes, pets, state) of every role, online ones as they are now."""
        w, seen = self.world, set()
        for p in w.players.values():
            seen.add(p.eid)
            yield p.eid, p.name, p.profession, p.attrs, p.pets, p.vars
        for r in w.db.all_roles():
            if r['id'] not in seen and not r['delete_at']:
                s = r['state']
                yield r['id'], r['name'], r['profession'], {int(k): v for k, v in s['attrs'].items()}, s.get('pets', []), s.get('vars', {})

    def rows(self, kind):
        """[(id, name, value)] best first"""
        if kind in (GUILD_LEVEL, GUILD_FLOURISH, GUILD_MONEY, GUILD_COHESION):
            pick = {GUILD_LEVEL: lambda g: g['level'], GUILD_MONEY: lambda g: g['money'], GUILD_COHESION: lambda g: len(g['members']),
                    GUILD_FLOURISH: lambda g: sum(m['offer'] for m in g['members'].values())}[kind]
            out = [(g['id'], g['name'], pick(g)) for g in self.world.guilds.all.values()]
        else:
            pick = {LEVEL: lambda a, v: a.get(A.LEVEL, 1) | a.get(A.FIELD_LEVEL, 0) << 16, POWER: lambda a, v: power(a), PK: lambda a, v: v.get('pk_kills', 0),
                    MONEY: lambda a, v: a.get(A.COINS, 0) + v.get('stash_coins', 0)}.get(kind, (lambda a, v: power(a)) if kind in CLASSES else None)
            if not pick:
                return []
            out = [(i, n, pick(a, v)) for i, n, prof, a, _, v in self.everyone() if CLASSES.get(kind, prof) == prof]
        return sorted((r for r in out if r[2] > 0), key=lambda r: (-r[2], r[0]))[:ROWS]

    def packet(self, kind):
        now = time.monotonic()
        made, pkt = self.cache.get(kind, (0, None))
        if pkt and now - made < KEEP:
            return pkt
        pkt = self.pets() if kind == PETS else self.table(kind)
        self.cache[kind] = now, pkt
        return pkt

    def table(self, kind):
        rows = self.rows(kind)
        w = Writer(20503).u16(kind).u16(len(rows))
        for n, (rid, name, value) in enumerate(rows):
            w.u32(rid).u16(n).string(name).u16(0).u32(min(value, 0x7FFFFFFF))
        return w.build()

    def pets(self):
        from .pets import grade
        rows = sorted(((grade(d), d, i, n) for i, n, _, _, pets, _ in self.everyone() for d in pets), key=lambda r: -r[0])[:ROWS]
        w = Writer(17564).u16(len(rows))
        for n, (g, d, owner, name) in enumerate(rows):
            w.u16(n + 1).u8(min(255, d['level'])).u16(0).u32(g).u32(d['type']).u32(owner).u64(d['guid']).string(name)
        return w.build()


def setup(world):
    world.rankings = Rankings(world)


@on(20502)
def ranking(world, p, pkt):
    kind = pkt.get('H', 0x0C)
    OTHER[kind](world, p) if kind in OTHER else p.send(world.rankings.packet(kind))
