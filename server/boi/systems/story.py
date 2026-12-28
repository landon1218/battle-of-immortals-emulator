"""The scenario book (MainStory.UI): which chapters and parts of the scenario a character has reached.

  14016 C>S book opened / 14017 S>C 32 x u8, 1 = this chapter can be chosen
  14014 C>S u8 chapter / 14015 S>C u16 percent of the chapter, u16, u8 parts of the chapter, 6 x u16 MainStory.slk row of each part, 0 = still a secret
(0x7F4070, 0x7DBDB0, 0x7F42A0). MainStory.slk: 0 id, 2 chapter, 3 part, 7 quests. A part opens with its first quest; that rule is ours."""
from functools import cache

from ..data import DATA
from ..handlers import on
from ..wire import Writer

CHAPTERS, PARTS = 32, 6


@cache
def chapters():
    """chapter -> [(row id, {quest ids})] in order"""
    out = {}
    for r in DATA.rows('MainStory'):
        out.setdefault(int(r[2]), []).append((int(r[3]), int(r[0]), {int(q) for q in r[7].split(',') if q.strip()}))
    return {c: [(i, q) for _, i, q in sorted(parts, key=lambda p: p[0])][:PARTS] for c, parts in out.items() if c < CHAPTERS}


def reached(p, quests):
    return not quests.isdisjoint(p.quests) or not quests.isdisjoint(p.quests_done)


@on(14016)
def book(world, p, pkt):
    w = Writer(14017)
    for c in range(CHAPTERS):
        w.u8(any(reached(p, q) for _, q in chapters().get(c, ())))
    p.send(w.build())


@on(14014)
def chapter(world, p, pkt):
    parts = chapters().get(pkt.get('B', 0x0C), [])
    every = set().union(*(q for _, q in parts)) if parts else set()
    done = len(every & p.quests_done.keys())
    w = Writer(14015).u16(done * 100 // max(1, len(every))).u16(0).u8(len(parts))
    for i in range(PARTS):
        w.u16(parts[i][0] if i < len(parts) and reached(p, parts[i][1]) else 0)
    p.send(w.build())
