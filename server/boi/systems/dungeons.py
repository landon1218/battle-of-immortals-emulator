"""Doors and dungeons.

NPCs offer the ways named in dungeon_data as text lines of their dialogue (11505 kind 1, answered with 11504 and the line's number).
A dungeon is a private copy of its maps for one party and one mode. Its cast is the client's own (monster.slk); the places are ours:
the walkable ground is searched from the entrance outwards, guards stand along the way and the last boss at the far end. Parts of
a map that are not connected are linked by portals. Entries per day, the reward for clearing and the scaling are our own values."""
import datetime
import logging
import random
import re
import time
from collections import deque
from functools import cache

from .. import dungeon_data as D
from .. import npcs, stats
from ..data import DATA, OpenGrid
from ..entities import Monster, Npc
from ..chat import command_
from ..social import text
from . import scripts

log = logging.getLogger('dungeons')
PER_DAY = 3                    # entries per dungeon and day
SPACING, MAX_GROUPS = 15.0, 26          # world units between groups, groups per dungeon
GROUP = 3                      # guards standing together
REWARD_EXP = .06               # share of the next level for clearing a dungeon
GUARD_HP, BOSS_HP = 2.5, 40    # life of a scaled guard and boss against a normal monster of that level
LINGER = 180.0                 # an empty dungeon waits this long for its party
STEP = 2                       # grid cells per search step
CELL = 1.5625                  # cells per world unit
EXIT = re.compile(r'exit|leave|to atlantis|return|teleporter|greeter|agent|jail keeper', re.I)
ANYTIME = {222, 223, 226, 232}    # original dungeons anybody can enter any day, even alone; of others ours stay as well
PORTAL_NPC = 1986              # an NPC of the client named "Portal"
STAIRS_CHECKPOINT = 5


# -- layout
@cache
def ground(map_id):
    """Connected walkable areas, biggest first: [{(cx, cy)}] in steps of STEP cells."""
    grid = DATA.walk(map_id)
    n = 512 // STEP
    if isinstance(grid, OpenGrid):                     # no walk data: a disc around the NPCs, or the middle of the map
        pts = [(r.x, r.y) for r in DATA.npcs.values() if r.map == map_id] or [(160.0, 160.0)]
        out = set()                                    # the ground is only sure where somebody stands; paths join those places
        for k, (x, y) in enumerate(pts):
            r = 24 if len(pts) == 1 else 4
            (cx, cy), (tx, ty) = cell(x, y), cell(*min(pts[:k], key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2, default=(x, y)))
            out |= {(i, j) for i in range(cx - r, cx + r + 1) for j in range(cy - r, cy + r + 1) if (i - cx) ** 2 + (j - cy) ** 2 <= r * r}
            m = max(abs(tx - cx), abs(ty - cy), 1)
            out |= {(cx + (tx - cx) * s // m + a, cy + (ty - cy) * s // m + b) for s in range(m + 1) for a in (0, 1) for b in (0, 1)}
        return [{(i, j) for i, j in out if 0 <= i < n and 0 <= j < n}]
    free = {(x, y) for x in range(1, n - 1) for y in range(1, n - 1) if grid.cell_free(x * STEP, y * STEP) and grid.cell_free(x * STEP + 1, y * STEP + 1)}
    out = []
    while free:
        a = free.pop()
        part, todo = {a}, [a]
        while todo:
            x, y = todo.pop()
            for c in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if c in free:
                    free.discard(c)
                    part.add(c)
                    todo.append(c)
        if len(part) >= 60:
            out.append(part)
    out.sort(key=len, reverse=True)
    top = len(out[0]) if out else 0
    return [p for p in out if len(p) >= max(150, top * .04)][:8]


def cell(x, y):
    return int(x * CELL / STEP), int(y * CELL / STEP)


def spot(c):
    return c[0] * STEP / CELL, c[1] * STEP / CELL


def outwards(part, start):
    """Cells of an area by walking distance from the start."""
    seen, todo = {start}, deque([start])
    while todo:
        x, y = c = todo.popleft()
        yield c
        for d in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if d in part and d not in seen:
                seen.add(d)
                todo.append(d)


def nearest(part, x, y):
    cx, cy = cell(x, y)
    return min(part, key=lambda c: (c[0] - cx) ** 2 + (c[1] - cy) ** 2)


@cache
def route(map_id):
    """[[(x, y)]]: for every area the places from its entrance to its far end, areas in the order they are walked through."""
    parts = list(ground(map_id))
    if not parts:
        return [[(160.0, 160.0)]]
    rows = [r for r in DATA.npcs.values() if r.map == map_id]
    door = next((r for r in rows if EXIT.search(r.name + ' ' + r.title)), None) or min(rows, key=lambda r: r.id, default=None)
    if door:
        first = min(parts, key=lambda p: (lambda c, d: (c[0] - d[0]) ** 2 + (c[1] - d[1]) ** 2)(nearest(p, door.x, door.y), cell(door.x, door.y)))
        start = nearest(first, door.x, door.y)
    else:
        first = parts[0]
        *_, start = outwards(first, next(iter(first)))         # one end of the area
    out, here = [], first
    while True:
        parts.remove(here)
        places, end = [], start
        for c in outwards(here, start):
            x, y = spot(c)
            end = c
            if all((x - a) ** 2 + (y - b) ** 2 >= SPACING ** 2 for a, b in places):
                places.append((x, y))
        if (x := spot(end)) != places[-1] and len(places) > 1:
            places.append(x)
        out.append(places)
        if not parts:
            return out
        ex, ey = spot(end)
        here = min(parts, key=lambda p: (lambda c: (c[0] - end[0]) ** 2 + (c[1] - end[1]) ** 2)(nearest(p, ex, ey)))
        start = nearest(here, ex, ey)


@cache
def typical(level):
    """A normal monster of about this level, the measure for scaled ones."""
    rows = [m for m in DATA.monsters.values() if m.kind == 'normal' and m.rank == 1 and m.atk_max and m.exp]
    near = min(abs(m.level - level) for m in rows)
    rows = sorted((m for m in rows if abs(m.level - level) == near), key=lambda m: m.hp)
    return rows[len(rows) // 2]


def scaled(row, level, boss, strength):
    """The table row, or a copy fit for this level when the table has none ("players of all levels", level 1 or 999)."""
    fits = abs(row.level - level) <= 20 and row.hp > 1
    if fits and strength == 1:
        return row
    r = object.__new__(type(row))
    for k in type(row).__slots__:
        setattr(r, k, getattr(row, k))
    if fits:
        r.hp = int(r.hp * strength)
        return r
    t = typical(level)
    k = (BOSS_HP if boss else GUARD_HP) * strength
    r.level, r.hp, r.mp, r.exp = level, int(t.hp * k), t.mp, int(t.exp * (20 if boss else 2))
    r.defence, r.magic_def, r.hit, r.dodge = t.defence, t.magic_def, t.hit, t.dodge
    f = 1.8 if boss else 1.2
    r.atk_min, r.atk_max, r.magic_atk = int(t.atk_min * f), int(t.atk_max * f), int(t.magic_atk * f)
    r.kind = 'boss' if boss else 'normal'
    r.run_speed, r.walk_speed = r.run_speed or t.run_speed, r.walk_speed or t.walk_speed
    return r


# -- one running dungeon
class Run:
    """The `game` of a private map."""

    def __init__(self, world, dungeon, mode, key, level):
        self.world, self.d, self.mode, self.key, self.level = world, dungeon, mode, key, level
        self.maps, self.left, self.done = [], set(), False
        _, guards, bosses, strength = dungeon.modes[mode]
        own = any(DATA.monster_points.get(m) for m in dungeon.maps)
        spots = []                                     # (map index, x, y)
        for i, map_id in enumerate(dungeon.maps):
            m = world.instance(map_id, key, monsters=own)
            m.game, m.linger = self, LINGER
            self.maps.append(m)
            r = route(map_id)
            for a, places in enumerate(r):
                spots += [(i, x, y) for x, y in places[1:] or places]
                if a + 1 < len(r):
                    self.portal(m, places[-1], [('Go on', m, r[a + 1][0])])
                    self.portal(m, r[a + 1][0], [('Go back', m, places[-1])])
            self.portal(m, r[0][0], [('Leave ' + dungeon.name, None, None)])
        for i, m in enumerate(self.maps[:-1]):
            after = self.maps[i + 1]
            self.portal(m, route(m.id)[-1][-1], [('To the next part', after, route(after.id)[0][0])])
        for m in self.maps:
            for mo in list(m.monsters.values()):
                mo.summoned = True
                if mo.row.fights:
                    self.left.add(mo.eid) if mo.row.kind == 'boss' or mo.monster_id in bosses else None
        there = {mo.monster_id for m in self.maps for mo in m.monsters.values()}
        bosses = [b for b in bosses if b not in there]
        if guards and len(spots) > MAX_GROUPS:
            spots = [spots[k * (len(spots) - 1) // (MAX_GROUPS - 1)] for k in range(MAX_GROUPS)]
        at = {round((k + 1) * (len(spots) - 1) / len(bosses)): b for k, b in enumerate(bosses)} if bosses else {}
        for k, (i, x, y) in enumerate(spots):
            if k in at:
                self.left.add(self.put(self.maps[i], at[k], x, y, True, strength)[0].eid)
            elif guards:
                for _ in range(GROUP):
                    self.put(self.maps[i], random.choice(guards), x, y, False, strength)
        for k in range(6 if dungeon.nodes else 0):
            i, x, y = random.choice(spots)
            self.maps[i].spawn_group(DATA.monsters[random.choice(dungeon.nodes)], x + 2, y + 2, 1)[0].summoned = True
        for b in [b for k, b in at.items() if k >= len(spots)]:
            i, x, y = spots[-1]
            self.left.add(self.put(self.maps[i], b, x, y, True, strength)[0].eid)

    def put(self, m, monster_id, x, y, boss, strength):
        row = scaled(DATA.monsters[monster_id], self.level, boss, strength)
        if not boss:
            a = random.uniform(-3, 3), random.uniform(-3, 3)
            x, y = m.grid.nearest_free(x + a[0], y + a[1])
        out = m.spawn_group(row, x, y, 1)
        for e in out:
            e.summoned = True
            e.aggressive = True
        return out

    def portal(self, m, at, lines):
        n = Npc(DATA.npcs[PORTAL_NPC])
        n.x, n.y = m.grid.nearest_free(at[0] + 1.5, at[1] + 1.5)
        n.lines = [(t, to and to, xy) for t, to, xy in lines]
        m.add(n)

    def enter(self, p):
        m = self.maps[0]
        self.world.teleport(p, m.id, *route(m.id)[0][0], m)
        text(p, '%s (%s): %d %s to defeat.' % (self.d.name, self.mode, len(self.left), 'enemy leader' if len(self.left) == 1 else 'enemy leaders'))

    def revive_at(self, p):
        r = route(p.map.id)
        return min((a[0] for a in r), key=lambda s: (s[0] - p.x) ** 2 + (s[1] - p.y) ** 2)

    def fallen(self, mo):
        """A leader died."""
        self.left.discard(mo.eid)
        players = [p for m in self.maps for p in m.players.values()]
        if self.left:
            for p in players:
                text(p, '%s has fallen. %d left.' % (mo.name.strip(), len(self.left)))
        elif not self.done:
            self.done = True
            for p in players:
                text(p, '%s is cleared!' % self.d.name)
                self.world.events.gain_exp(p, int(stats.exp_to_next(p.level) * REWARD_EXP * self.d.modes[self.mode][3]))
                self.world.emit('dungeon', p, self.d.key, self.mode)
            self.portal(mo.map, (mo.x, mo.y), [('Leave ' + self.d.name, None, None)])

    def closed(self):
        self.world.dungeon_runs.pop(self.key, None)
        for m in self.maps:
            m.game = None


def used(p, key):
    """Entries of today: [date, count]"""
    today = datetime.date.today().isoformat()
    e = p.vars.setdefault('dungeons', {}).get(key)
    if not e or e[0] != today:
        e = p.vars['dungeons'][key] = [today, 0]
    return e


def start(world, p, npc, d, mode):
    """The choice at the entrance: the party around the NPC goes in together, latecomers join the same copy."""
    need, *_ = d.modes[mode]
    party = p.team.members if p.team else [p]
    key = '%s:%s:%d' % (d.key, mode, p.team.leader.eid if p.team else p.eid)
    run = world.dungeon_runs.get(key)
    if run and run.maps[0].players or run and time.monotonic() - run.maps[0].empty_since < LINGER and not run.done:
        going = [p]
    else:
        if run:
            world.close_instance(run.maps[0])
            run = None
        if p.team and p.team.leader is not p:
            return text(p, 'Your party leader has to open the dungeon.')
        going = [q for q in party if q is p or q.map is p.map and q.distance(npc) < 40 and not q.dead]
    low = [q for q in going if q.level < d.level]
    if low:
        return text(p, '%s: level %d is needed.' % (', '.join(q.name for q in low), d.level))
    if not run and len(going) < need:
        return text(p, 'This mode needs a party of %d near the entrance.' % need)
    spent = [q for q in going if q.eid not in (run.inside if run else ()) and used(q, d.key)[1] >= PER_DAY]
    if spent:
        return text(p, '%s: no entries left today (%d a day).' % (', '.join(q.name for q in spent), PER_DAY))
    if not run:
        level = max(d.level, sum(q.level for q in going) // len(going))
        run = world.dungeon_runs[key] = Run(world, d, mode, key, level)
        run.inside = set()
    for q in going:
        if q.eid not in run.inside:
            used(q, d.key)[1] += 1
            run.inside.add(q.eid)
        run.enter(q)


# -- Endless Stairs: one fight per floor, alone
class Floor:
    def __init__(self, world, p, floor):
        self.world, self.p, self.floor, self.next_at = world, p, floor, 0.0
        map_id = D.STAIRS_MAP + floor
        self.map = m = world.instance(map_id, 'stairs:%d' % p.eid, monsters=False)
        m.game, m.linger = self, 5.0
        rng, places = random.Random(floor), route(map_id)[0]
        level = min(150, D.STAIRS_LEVEL + floor // 3)
        self.start = places[0]
        k = len(places) - 1
        boss = floor % 10 == 0
        ids = [D.STAIRS_BOSSES[(floor // 10 - 1) % len(D.STAIRS_BOSSES)]] if boss else [rng.choice(D.STAIRS_GUARDS) for _ in range(3 + floor % 10 // 3)]
        self.left = set()
        for i in ids:
            x, y = places[min(k, 2)]
            row = scaled(DATA.monsters[i], level, boss, 1 + floor / 60)
            for mo in m.spawn_group(row, *m.grid.nearest_free(x + rng.uniform(-6, 6), y + rng.uniform(-6, 6)), 1):
                mo.summoned = mo.aggressive = True
                self.left.add(mo.eid)
        n = Npc(DATA.npcs[PORTAL_NPC])
        n.x, n.y = m.grid.nearest_free(self.start[0] + 2, self.start[1] + 2)
        n.lines = [('Leave the Endless Stairs', None, None)]
        m.add(n)
        world.teleport(p, map_id, *self.start, m)
        text(p, 'Endless Stairs, level %d.' % floor)

    def revive_at(self, p):
        return self.start

    def fallen(self, mo):
        self.left.discard(mo.eid)
        if self.left or self.next_at:
            return
        s = self.p.vars.setdefault('stairs', {'best': 0})
        s['best'] = max(s['best'], self.floor)
        self.world.events.gain_exp(self.p, int(stats.exp_to_next(self.p.level) * .004 * (5 if self.floor % 10 == 0 else 1)))
        if self.floor >= D.STAIRS_FLOORS:
            text(self.p, 'You reached the top of the Endless Stairs!')
        else:
            text(self.p, 'Level %d is cleared. The next one opens in 5 seconds.' % self.floor)
            self.next_at = time.monotonic() + 5


def climb(world, p, floor):
    if p.level < D.STAIRS_LEVEL:
        return text(p, 'Level %d is needed.' % D.STAIRS_LEVEL)
    Floor(world, p, floor)


# -- hooks
def options(world, p, npc):
    out, own, real = [], hasattr(npc, 'lines'), scripts.leads_to(npc.npc_id)
    for t, to, xy in getattr(npc, 'lines', ()):
        out.append((t, (lambda: world.leave_instance(p)) if to is None else (lambda to=to, xy=xy: world.teleport(p, to.id, *xy, to))))
    for t, to, level in D.DOORS.get(npc.npc_id, ()) if not own and not scripts.travels(npc.npc_id) else ():
        out.append((t + (' (LV%d+)' % level if level > 1 else ''), lambda to=to, level=level: door(world, p, to, level)))
    for other in D.LINKS.get(npc.npc_id, ()) if not scripts.travels(npc.npc_id) else ():
        r = DATA.npcs[other]
        out.append(('To the array at %d, %d' % (r.x / 2.56, r.y / 2.56), lambda r=r: world.teleport(p, r.map, r.x + 2, r.y + 2)))
    for d in BY_NPC.get(npc.npc_id, ()):
        if real & ANYTIME & set(d.maps):                          # the original dungeon runs by its own scripts
            continue
        for mode, (need, *_) in d.modes.items():
            label = '%s%s (LV%d+%s)' % (d.name, ', ' + mode if len(d.modes) > 1 else '', d.level, ', %d players' % need if need > 1 else '')
            out.append((label, lambda d=d, mode=mode: start(world, p, npc, d, mode)))
    if npc.npc_id == D.STAIRS_NPC:
        best = p.vars.get('stairs', {}).get('best', 0) // STAIRS_CHECKPOINT * STAIRS_CHECKPOINT
        out.append(('Climb the Endless Stairs (LV%d+)' % D.STAIRS_LEVEL, lambda: climb(world, p, 1)))
        if best:
            out.append(('Continue at level %d' % min(best + 1, D.STAIRS_FLOORS), lambda: climb(world, p, min(best + 1, D.STAIRS_FLOORS))))
    return out


def door(world, p, map_id, level):
    if p.level < level:
        return text(p, 'Level %d is needed.' % level)
    back = [r for r in DATA.npcs.values() if r.map == map_id and EXIT.search(r.name + ' ' + r.title)]
    row = min(back, key=lambda r: r.id, default=None)
    if map_id in OPEN_ARRIVAL:
        x, y = OPEN_ARRIVAL[map_id]
    elif row:
        x, y = row.x + 2, row.y + 2
    else:
        x, y = route(map_id)[0][0]
    world.teleport(p, map_id, x, y)


def closed_maps():
    """Maps only a door leads to: they need a way out even when no NPC of theirs offers one."""
    into = {to for v in D.DOORS.values() for _, to, _ in v}
    open_ways = {p.to_map for ps in DATA.portals.values() for p in ps} | {r[0] for v in DATA.carries.values() for r in v.values()} | {128, 475}
    leads = {r.map for i in D.DOORS if (r := DATA.npcs.get(i))}
    return into - open_ways, leads


OPEN_ARRIVAL = {475: (152.32, 162.56)}          # NpcCarry.slk, "To Atlantis Trade Quarter"
BY_NPC = {}


def furnish(world, m):
    """Called for each new open map: adds the missing way out."""
    if m.key is None and m.id in NEED_EXIT and not any(getattr(n, 'lines', None) for n in m.npcs.values()):
        n = Npc(DATA.npcs[PORTAL_NPC])
        n.x, n.y = m.grid.nearest_free(*(c + 3 for c in route(m.id)[0][0]))
        n.lines = [('Return to Atlantis', world.map(475), OPEN_ARRIVAL[475])]
        m.add(n)


NEED_EXIT = set()


@command_('dungeon', 'dungeon KEY [MODE]   (keys: dungeon_data.py; stairs N)')
def open_dungeon(world, p, args, say):
    if not args:
        return say('Usage: .dungeon KEY [MODE] (or .dungeon stairs N). Keys: ' + ', '.join(d.key for d in D.ALL[:12]))
    if args[0] == 'stairs':
        return Floor(world, p, int(args[1]) if len(args) > 1 else 1)
    d = next((d for d in D.ALL if d.key == args[0]), None)
    if not d:
        return say('Unknown dungeon %r.' % args[0])
    mode = args[1] if len(args) > 1 else next(iter(d.modes))
    key = 'gm:%s:%s:%d' % (d.key, mode, p.eid)
    if key in world.dungeon_runs:
        world.close_instance(world.dungeon_runs[key].maps[0])
    run = world.dungeon_runs[key] = Run(world, d, mode, key, max(d.level, p.level))
    run.inside = {p.eid}
    run.enter(p)


@command_('boss', 'boss   (next to the next leader of the dungeon you are in)')
def to_boss(world, p, args, say):
    g = p.map.game
    if not isinstance(g, (Run, Floor)) or not g.left:
        return say('No leader left here.')
    for m in getattr(g, 'maps', None) or [g.map]:
        for mo in m.monsters.values():
            if mo.eid in g.left:
                return world.teleport(p, m.id, mo.x + 4, mo.y, m)


def killed(p, mo):
    game = mo.map.game if mo.map else None
    if isinstance(game, (Run, Floor)) and mo.eid in game.left:
        game.fallen(mo)


def setup(world):
    world.dungeon_runs = {}
    BY_NPC.clear()
    for d in D.ALL:
        for n in d.entrances:
            BY_NPC.setdefault(n, []).append(d)
    into, leads = closed_maps()
    NEED_EXIT.clear()
    NEED_EXIT.update(into - leads)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
    world.listen('kill', killed)
    world.listen('map', lambda p: furnish(world, p.map))

    def tick(now):
        for run in list(world.dungeon_runs.values()):              # its maps live and end together
            if any(m.players for m in run.maps):
                for m in run.maps:
                    m.empty_since = now
        for p in list(world.players.values()):
            g = p.map.game if p.map else None
            if isinstance(g, Floor) and g.next_at and now >= g.next_at:
                g.next_at = 0.0
                climb(world, p, g.floor + 1)
    world.listen('tick', tick)
