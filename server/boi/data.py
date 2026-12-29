"""Static game data exported from the client (see tools/data). Everything loads lazily."""
import heapq
import json
import os
import pickle
import struct
import zlib
from functools import cached_property, lru_cache

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RE = os.path.join(ROOT, 're')
TILE = 2.56          # world units per tile
CELL = 1.5625        # walk cells per world unit


def _f32(bits):
    return struct.unpack('<f', struct.pack('<I', int(bits) & 0xffffffff))[0]


def _int(s, default=0):
    try:
        return int(s)
    except ValueError:
        return default


class WalkGrid:
    """512x512 bytes; bit 0 set = blocked. cell = world * 1.5625 + 0.5 (client 0x5EF0B0)."""
    SIZE = 512

    def __init__(self, raw):
        self.raw = raw

    def cell_free(self, cx, cy):
        return 0 <= cx < 512 and 0 <= cy < 512 and not self.raw[cy * 512 + cx] & 1

    def free(self, x, y):
        return self.cell_free(int(x * CELL + .5), int(y * CELL + .5))

    def line_free(self, x0, y0, x1, y1):
        n = int(max(abs(x1 - x0), abs(y1 - y0)) * CELL) + 1
        return all(self.free(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(n + 1))

    def roomy(self, x, y, r=2):
        """Nothing in the way within r cells: whoever stands there can be reached and hit from every side."""
        cx, cy = int(x * CELL + .5), int(y * CELL + .5)
        return all(self.cell_free(cx + i, cy + j) for i in range(-r, r + 1) for j in range(-r, r + 1))

    def nearest_roomy(self, x, y, reach=12):
        """Closest roomy point in sight of a walkable one, which itself is the answer when there is none."""
        if self.roomy(x, y):
            return x, y
        cx, cy = int(x * CELL + .5), int(y * CELL + .5)
        spots = sorted((i * i + j * j, (cx + i) / CELL, (cy + j) / CELL) for i in range(-reach, reach + 1) for j in range(-reach, reach + 1))
        return next(((u, v) for _, u, v in spots if self.roomy(u, v) and self.line_free(x, y, u, v)), (x, y))

    def step_towards(self, x0, y0, x1, y1, most=900):
        """Where to walk first to get from one point to another around obstacles: the goal itself when it is in sight, else the last
        cell of the way that can be seen. None when `most` cells were searched without finding a way."""
        if self.line_free(x0, y0, x1, y1):
            return x1, y1
        a, b = [(int(x * CELL + .5), int(y * CELL + .5)) for x, y in (self.nearest_free(x0, y0), self.nearest_free(x1, y1))]
        far = lambda c: max(abs(c[0] - b[0]), abs(c[1] - b[1])) + .4 * min(abs(c[0] - b[0]), abs(c[1] - b[1]))
        heap, came, cost = [(far(a), a)], {a: None}, {a: 0.0}
        while heap and most:
            _, c = heapq.heappop(heap)
            if c == b:
                break
            most -= 1
            for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                n = c[0] + i, c[1] + j
                if not self.cell_free(*n) or i and j and not (self.cell_free(c[0] + i, c[1]) and self.cell_free(c[0], c[1] + j)):
                    continue
                g = cost[c] + (1.4 if i and j else 1)
                if g < cost.get(n, 1e9):
                    cost[n], came[n] = g, c
                    heapq.heappush(heap, (g + far(n), n))
        if b not in came:
            return None
        way = []
        while b:
            way.append(b)
            b = came[b]
        way.reverse()                                          # from the start on
        seen = None
        for cx, cy in way[1:]:
            if not self.line_free(x0, y0, cx / CELL, cy / CELL) and seen:
                break
            seen = cx / CELL, cy / CELL
        return seen

    def nearest_open(self, x, y):
        """Closest walkable point of the whole map, None when there is not one."""
        n = self.SIZE
        x, y = min(max(x, 0.0), (n - 1) / CELL), min(max(y, 0.0), (n - 1) / CELL)
        px, py = self.nearest_free(x, y, n)
        return (px, py) if self.free(px, py) else None

    def nearest_free(self, x, y, reach=24):
        """Closest walkable point, searching rings of cells; the input when nothing is near."""
        cx, cy = int(x * CELL + .5), int(y * CELL + .5)
        if self.cell_free(cx, cy):
            return x, y
        for r in range(1, reach):
            best = None
            for dx in range(-r, r + 1):
                for dy in ((-r, r) if abs(dx) != r else range(-r, r + 1)):
                    if self.cell_free(cx + dx, cy + dy):
                        d = dx * dx + dy * dy
                        if best is None or d < best[0]:
                            best = (d, cx + dx, cy + dy)
            if best:
                return best[1] / CELL, best[2] / CELL
        return x, y


class OpenGrid(WalkGrid):
    """Used for the 30 maps whose .map file has no walk chunk."""

    def __init__(self):
        super().__init__(b'')

    def cell_free(self, cx, cy):
        return 0 <= cx < 512 and 0 <= cy < 512


class Monster:
    """Row of monster.slk. The columns have the names of the original server's table, which goes over a few of the values."""
    __slots__ = ('id', 'name', 'title', 'kind', 'rank', 'level', 'exp', 'hp', 'mp', 'defence', 'magic_def', 'atk_min', 'atk_max',
                 'magic_atk', 'hit', 'dodge', 'crit', 'element_atk', 'element_def', 'resist', 'aggressive', 'sight', 'skill', 'respawn_ms', 'run_speed', 'walk_speed', 'gather_skill', 'gather_level', 'attacks', 'specials')

    def __init__(self, r, text):
        i = lambda k: _int(r[k])
        self.id, self.name, self.title = i(0), text(r[2]), text(r[3])
        self.gather_skill, self.gather_level = i(6), i(7)
        self.kind, self.rank, self.level, self.exp = r[18].replace('monstertype_', ''), i(19), max(1, i(23)), i(24)
        self.hp, self.mp = max(1, i(30)), i(31)
        self.hit, self.dodge, self.crit = i(34) // 6, i(35), i(43)            # the client holds six times the accuracy
        self.atk_min, self.atk_max, self.magic_atk = i(37), i(38), i(39)
        if 0 < self.atk_max < 12 + self.level and self.level < 30:            # the client's table understates the weak ones
            self.atk_min, self.atk_max = 16 + self.level * 4 // 5, 20 + self.level
        self.defence, self.magic_def, self.sight = i(46), i(47), i(48) * TILE
        self.element_atk, self.element_def, self.resist = [i(k) for k in range(50, 54)], [i(k) for k in range(54, 58)], [i(k) for k in range(91, 95)]
        self.aggressive, self.skill = bool(i(72)), i(60)
        self.respawn_ms = i(75) or 20000   # 0 in rows that only scripts summon
        self.run_speed, self.walk_speed = _f32(r[80] or 0), _f32(r[81] or 0)
        self.attacks = [(i(k), i(k + 6) or 1) for k in (60, 61) if i(k)]          # normal attacks and how often each is chosen
        self.specials = [i(62)] if i(62) else []
        from .real import REAL                                                # imports this module itself
        own = REAL.monsters.get(self.id)
        if own:
            self.hp, self.magic_atk, self.hit = max(1, own.get('MaxHP', 0)), own.get('MagicAtk', 0), own.get('Hit', 0)
            self.atk_min, self.atk_max = own.get('MinPhyAtk', 0), own.get('MaxPhyAtk', 0)
            self.aggressive = bool(own.get('IfInitiative'))

    @property
    def fights(self):
        return self.kind in ('normal', 'boss', 'task', 'onedamage', 'Woodcarving')


class Npc:
    __slots__ = ('id', 'map', 'x', 'y', 'name', 'title')

    def __init__(self, r, text):
        self.id, self.map, self.x, self.y = int(r[0]), int(r[1]), float(r[2]), float(r[3])
        self.name, self.title = text(r[5]), text(r[6])


class Portal:
    """scenecarry.slk: a quad of tiles on one map leading to a tile on another."""
    __slots__ = ('map', 'x0', 'y0', 'x1', 'y1', 'to_map', 'to_x', 'to_y')

    def __init__(self, r):
        pts = [tuple(map(int, r[k].split('_'))) for k in (1, 2, 3, 4) if '_' in r[k]]
        self.map, self.to_map = int(r[0]), int(r[5])
        self.x0, self.x1 = min(p[0] for p in pts) * TILE, (max(p[0] for p in pts) + 1) * TILE
        self.y0, self.y1 = min(p[1] for p in pts) * TILE, (max(p[1] for p in pts) + 1) * TILE
        tx, ty = map(int, r[6].split('_'))
        self.to_x, self.to_y = (tx + .5) * TILE, (ty + .5) * TILE

    def contains(self, x, y):
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1


def cached(name, sources, build):
    """build(), kept in server/cache as long as the source files stay the same. Reading the tables takes seconds, the copy a blink."""
    folder = os.path.join(ROOT, 'server', 'cache')
    key = [(os.path.basename(f), os.path.getmtime(f), os.path.getsize(f)) for f in sources]
    path = os.path.join(folder, name + '.pickle')
    try:
        with open(path, 'rb') as f:
            if pickle.load(f) == key:
                return pickle.load(f)
    except (OSError, EOFError, pickle.PickleError, AttributeError, ImportError, IndexError):
        pass
    value = build()
    os.makedirs(folder, exist_ok=True)
    temp = '%s.%d' % (path, os.getpid())
    try:
        with open(temp, 'wb') as f:
            pickle.dump(key, f)
            pickle.dump(value, f)
        os.replace(temp, path)
    except OSError:                                    # another process holds it; the next start tries again
        if os.path.exists(temp):
            os.remove(temp)
    return value


class GameData:
    def sources(self, *tables):
        """The files a cached value depends on: tables, texts and the code that reads them."""
        here = os.path.dirname(os.path.abspath(__file__))
        return [os.path.join(RE, 'tables', t + '.tsv') for t in tables] + [os.path.join(RE, 'strings', 'idx00005.json')] \
            + [os.path.join(here, f) for f in ('data.py', 'skills.py', 'attrs.py')]

    @lru_cache(maxsize=None)
    def rows(self, table):
        with open(os.path.join(RE, 'tables', table + '.tsv'), encoding='utf-8') as f:
            return [line.rstrip('\n').split('\t') for line in f]

    @cached_property
    def strings(self):
        with open(os.path.join(RE, 'strings', 'idx00005.json'), encoding='utf-8') as f:
            return json.load(f)

    def text(self, cell):
        return self.strings.get(cell[1:], '') if cell.startswith('#') else cell

    @cached_property
    def npcs(self):
        from .dungeon_data import EVENT_NPCS
        out = {n.id: n for n in (Npc(r, self.text) for r in self.rows('Npc'))}
        for i, (m, x, y) in EVENT_NPCS.items():
            out[i].map, (out[i].x, out[i].y) = m, self.walk(m).nearest_free(x, y)
        return out

    @cached_property
    def monsters(self):
        return {m.id: m for m in (Monster(r, self.text) for r in self.rows('monster'))}

    @cached_property
    def monster_points(self):
        """map -> [(monster id, x, y)], one place per kind. 198 rows say map 0 at 0, 0: monsters whose place the table does not know.
        Kinds only the original server's own spawn lists have (boi/real.py) are added with their first place."""
        from .real import REAL
        out = {}
        for r in self.rows('monsterpos'):
            if float(r[3]) == 0 and float(r[4]) == 0:
                continue
            out.setdefault(int(r[2]), []).append((int(r[0]), float(r[3]), float(r[4])))
        for m, rows in REAL.spawns.items():
            there = out.setdefault(m, [])
            for i, x, y, *_ in {r[0]: r for r in reversed(rows)}.values():
                if all(i != t[0] for t in there):
                    there.append((i, x, y))
        return out

    @cached_property
    def portals(self):
        out = {}
        for r in self.rows('scenecarry'):
            p = Portal(r)
            out.setdefault(p.map, []).append(p)
        return out

    @cached_property
    def maps(self):
        """id -> display name"""
        return {int(r[0]): self.text(r[1]) for r in self.rows('WorldMapCfg')}

    @cached_property
    def items(self):
        with open(os.path.join(RE, 'items.json'), encoding='utf-8') as f:
            d = json.load(f)
        return {int(i['id']): i for i in (d.values() if isinstance(d, dict) else d)}

    @cached_property
    def item_infos(self):
        from .gear import Item
        return {k: Item(d) for k, d in self.items.items()}

    def item(self, item_id):
        return self.item_infos.get(item_id)

    @cached_property
    def quests(self):
        with open(os.path.join(RE, 'quests.json'), encoding='utf-8') as f:
            return {int(k): v for k, v in json.load(f).items()}

    @cached_property
    def carries(self):
        """NpcCarry.slk: npc id -> {option: (map, x, y, needed level, name)}"""
        out = {}
        for r in self.rows('NpcCarry'):
            out.setdefault(int(r[0]), {})[int(r[1])] = (int(r[2]), (int(r[3]) + .5) * TILE, (int(r[4]) + .5) * TILE, _int(r[5]), self.text(r[6]))
        return out

    @cached_property
    def role_template(self):
        with open(os.path.join(ROOT, 'server', 'data', 'role_template.bin'), 'rb') as f:
            return f.read()

    def walk(self, map_id):
        path = os.path.join(ROOT, 'server', 'data', 'walk', '%d.z' % map_id)
        try:
            with open(path, 'rb') as f:
                return WalkGrid(zlib.decompress(f.read()))
        except FileNotFoundError:
            return OpenGrid()


DATA = GameData()
