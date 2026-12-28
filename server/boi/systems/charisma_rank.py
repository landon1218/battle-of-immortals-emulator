"""Who got the most flowers (Rank_Valentine.UI, "charming flower value"). The charisma itself is kept by systems/profile.py.

24506 C>S u32 1, u32 -> 24655 S>C u8 ok, 16 x row, u32 rows (the window shows ten) (0x5D23A0)
24507 C>S u32 player -> 24656 S>C u8 ok, row
row = u32 player, u32 charisma, u32 portrait, char name[16], u8 0, u32 rank from 1 (above ten the window shows none)"""
from ..handlers import on
from ..social import fixed
from ..wire import Writer

ROWS, SHOWN = 16, 10


def ranking(world):
    """[(charisma, player, name, portrait)]"""
    out = []
    for r in world.db.all_roles():
        q = world.players.get(r['id'])
        n = (q.vars if q else r['state'].get('vars', {})).get('charisma', 0)
        if n:
            out.append((n, r['id'], r['name'], (q.looks if q else r['state']['looks'])[2]))
    return sorted(out, key=lambda x: (-x[0], x[1]))


def row(w, rank, entry):
    n, rid, name, portrait = entry
    return w.u32(rid).u32(n).u32(portrait).raw(fixed(name, 16)).u8(0).u32(rank)


@on(24506)
def ranks(world, p, pkt):
    best = ranking(world)[:SHOWN]
    w = Writer(24655).u8(1)
    for i in range(ROWS):
        row(w, i + 1, best[i]) if i < len(best) else w.raw(bytes(0x21))
    p.send(w.u32(len(best)).build())


@on(24507)
def own_rank(world, p, pkt):
    rid = pkt.get('I', 0x0C)
    found = next(((i, e) for i, e in enumerate(ranking(world), 1) if e[1] == rid), None)
    w = Writer(24656).u8(1 if found else 0)
    p.send((row(w, *found) if found else w.raw(bytes(0x21))).build())
