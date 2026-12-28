"""Which quests can be played from start to end on our server, and what is missing for the others.

  quest_audit.py [-v]      -v lists every quest with a problem"""
import collections
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'server'))
from boi import dungeon_data                                           # noqa: E402
from boi.data import DATA                                              # noqa: E402
from boi.quests import catalogue                                       # noqa: E402

quests, src, starts = catalogue()
npc_maps = {i: n.map for i, n in DATA.npcs.items()}
spawn_maps = collections.defaultdict(set)
for m, v in DATA.monster_points.items():
    for mid, _, _ in v:
        if mid in DATA.monsters:
            spawn_maps[DATA.monsters[mid].name].add(m)
# maps that can be reached on foot or through teleporters from the first map
edges = collections.defaultdict(set)
for m, ps in DATA.portals.items():
    edges[m] |= {p.to_map for p in ps}
for npc, routes in DATA.carries.items():
    if npc in npc_maps:
        edges[npc_maps[npc]] |= {r[0] for r in routes.values()}
for npc, ways in dungeon_data.DOORS.items():
    edges[npc_maps[npc]] |= {m for _, m, _ in ways}
for d in dungeon_data.ALL:
    for npc in d.entrances:
        edges[npc_maps[npc]] |= set(d.maps)
seen, todo = {128}, [128]
while todo:
    for n in edges[todo.pop()] - seen:
        seen.add(n)
        todo.append(n)


cast = {DATA.monsters[i].name for d in dungeon_data.ALL for _, g, b, _ in d.modes.values() for i in [*g, *b, *d.nodes]}


def problems(q):
    out = []
    if q.accept_npc:
        if q.accept_npc not in npc_maps:
            out.append('giver %d does not exist' % q.accept_npc)
        elif npc_maps[q.accept_npc] not in seen:
            out.append('giver on unreachable map %d' % npc_maps[q.accept_npc])
    elif q.type != 10:
        starters = [p.id for p in quests.values() if p.next == q.id or p.failure['next'] == q.id] or q in starts.auto or q.id in starts.giver or q in starts.scrolls.values()
        if not starters:
            out.append('no giver')
    if q.finish_npc:
        if q.finish_npc not in npc_maps:
            out.append('finisher %d does not exist' % q.finish_npc)
        elif npc_maps[q.finish_npc] not in seen:
            out.append('finisher on unreachable map %d' % npc_maps[q.finish_npc])
    for t, _ in q.targets:
        if t:
            row = DATA.monsters.get(t)
            if not row and t > 0:
                out.append('target %d not in the monster table' % t)
            elif row and spawn_maps[row.name] and not spawn_maps[row.name] & seen:
                out.append('target only on unreachable maps %s' % sorted(spawn_maps[row.name]))
            elif row and not spawn_maps[row.name] and row.name not in cast and q.map not in seen and q.map != 2 and not (q.places and q.places[0][0] in seen):
                out.append('summoned target, quest map %d unreachable' % q.map)
    for i, _ in q.needs:
        if not DATA.item(i):
            out.append('item %d missing' % i)
            continue
        names = [n for n, d in src.drops.items() if i in d.get(q.id, ())]
        if names and not any(spawn_maps[n] & seen or n in cast for n in names) and not src.summons.get(q.id):
            out.append('item dropped by monsters that never appear')
        if i in src.found.get(q.id, ()) and not any(m in seen for m, _, _ in q.places):
            out.append('found on unreachable map')
    if q.area and q.area[0] not in seen:
        out.append('area on unreachable map %d' % q.area[0])
    if not q.has_goal and not q.accept_npc and not q.finish_npc:
        out.append('no goal, server script')
    return out


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    count, good, bad = collections.Counter(), 0, []
    for q in quests.values():
        if q.closed:
            continue
        p = problems(q)
        good += not p
        for x in p:
            count[' '.join(w for w in x.split() if not w.strip('[],').isdigit())] += 1
        if p:
            bad.append((q, p))
    print('%d maps reachable, %d open quests, %d without a known problem' % (len(seen), good + len(bad), good))
    for k, n in count.most_common():
        print('%5d  %s' % (n, k))
    if '-v' in sys.argv:
        for q, p in bad:
            print(q.id, q.name, 'lv', q.level, 'type', q.d.get('Base_Type'), '|', '; '.join(p), '|', q.d.get('Reward_Script'))
