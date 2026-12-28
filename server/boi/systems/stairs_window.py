"""The Endless Stairs list (NPC function 102, window TT_List). 21514 {u32 npc} when it opens -> 21515 {u16 best level, u8} (0x5AF080); the list
holds the client's checkpoints and offers those it reached. 21516 {u8 level, u32 npc} enter there, 21517 {u32 npc} go
on from the best level. The floors themselves: systems/dungeons.py."""
from .. import dungeon_data as D
from .. import npcs
from ..handlers import on
from ..npcs import npc_at
from ..social import text
from ..wire import Writer
from . import dungeons


def best(p):
    return p.vars.get('stairs', {}).get('best', 0)


def there(p, pkt, at):
    n = npc_at(p, pkt.get('I', at))
    return n if n and n.npc_id == D.STAIRS_NPC else None


@on(21514)
def opened(world, p, pkt):
    if there(p, pkt, 0x0C):
        p.send(Writer(21515).u16(best(p)).u8(0).build())


@on(21516)
def enter(world, p, pkt):
    floor = max(1, pkt.get('B', 0x0C))
    if not there(p, pkt, 0x0D):
        return
    if floor > max(1, best(p) + 1) or floor > D.STAIRS_FLOORS:
        return text(p, 'You have not reached this level yet.')
    dungeons.climb(world, p, floor)


@on(21517)
def go_on(world, p, pkt):
    if there(p, pkt, 0x0C):
        dungeons.climb(world, p, min(D.STAIRS_FLOORS, best(p) + 1))


npcs.EXTRA_FUNCTIONS.append(lambda npc: [102] if npc.npc_id == D.STAIRS_NPC else [])
