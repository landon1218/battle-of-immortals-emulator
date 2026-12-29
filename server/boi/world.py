"""Maps, visibility, movement broadcast, monster AI and spawning."""
import asyncio
import logging
import math
import random
import time

from . import packets as P
from . import stats
from .data import DATA
from .entities import Monster, Npc, Player
from .gear import COMPASS, new_random, sockets
from .items import new_guid
from .real import REAL

log = logging.getLogger('world')
VIEW = 45.0            # world units; entities further away are not sent to a client
VIEW_DROP = 52.0       # and are removed only past this, so the edge does not flicker
TICK = 0.2
SAVE = 30.0            # seconds between saves of everyone online
HOME = (128, 92.0, 210.0)          # Expedition Camp, next to Orion who gives the first quest
INSTANCE_LINGER = 60.0  # seconds an empty private copy of a map is kept
GROUP_SIZE, GROUP_RADIUS = 6, 14.0     # monsters placed around each monsterpos point
# Worn by a new character: the Trial weapon and shield of the class and the level 1 pieces of its "Beginner" set. Nothing in the client hands
# these out, while quests give exactly the missing pieces: boots at level 2, helm at 6, belt at 10. The Summoner's set has no level 1 pieces.
STARTER_GEAR = {1: (19501, 39211, 39212, 39213, 39215), 2: (18300, 39001, 39221, 39222, 39223, 39225), 3: (18600, 39231, 39232, 39233, 39235),
                4: (18900, 39241, 39242, 39243, 39245), 5: (19200, 39002, 39251, 39252, 39253, 39255), 6: (19401,)}
SPACING = 3.0          # and how far apart they stand


def spawn_pet(e):
    from .pets import spawn
    return spawn(e)


def stall_packet(e):
    from .stall import opened
    return opened(e)


class MapInstance:
    """One copy of a map. key is None for the open world. A private copy (World.instance) may carry `game`, the object of the
    system that runs it, with any of these methods:
      hostile(a, b) -> True / False / None (None: the usual rules)     revive_at(player) -> (x, y) or None
      may_gather(player, node) -> bool      gathered(player, node) -> True when the node was not used up      side_of(player) -> side for the battle chat
      alias(entity) -> name shown to someone it killed
      camp_only = True: the dead can only choose revive_at      may_revive(player) -> False: they have to wait
      closed()      called once when the copy is thrown away"""
    def __init__(self, world, map_id, key=None):
        self.world, self.id = world, map_id
        self.key, self.game, self.empty_since, self.linger = key, None, time.monotonic(), INSTANCE_LINGER
        self.grid = DATA.walk(map_id)
        self.npcs, self.monsters, self.players, self.pets, self.entities = {}, {}, {}, {}, {}
        self.moves = {}                # entity id -> pending 1154 entry
        self.wards = {}                # entity id -> someone monsters attack like a player (escorted people)
        self.dead = []                 # monsters waiting to respawn
        self.portals = DATA.portals.get(map_id, [])
        for row in DATA.npcs.values():
            if row.map == map_id:
                self.add(Npc(row))
        rng = random.Random(map_id)
        real, taken = REAL.spawns.get(map_id, ()), set()
        for mid, x, y, back, strolls, ai in real:                        # the original server's own list: every single monster
            row = DATA.monsters[mid]
            if not self.grid.free(x, y):                                 # one in a hundred lies inside a rock
                x, y = u, v = self.grid.nearest_open(x, y) or (x, y)
                for _ in range(30):
                    if (x, y) not in taken:
                        break
                    x, y = self.grid.nearest_free(u + rng.uniform(-5, 5), v + rng.uniform(-5, 5))
                taken.add((x, y))
            m = self.add(Monster(row, x, y))
            m.respawn_ms, m.strolls = back or row.respawn_ms, bool(strolls)
        kinds = {r[0] for r in real}
        for mid, x, y in DATA.monster_points.get(map_id, []):            # newer content, or no such list: one place per kind
            row = DATA.monsters.get(mid)
            if row and mid not in kinds:
                self.spawn_group(row, x, y, 1 if row.kind == 'boss' or row.rank in (2, 6) else GROUP_SIZE, rng)

    def spawn_group(self, row, x, y, count, rng=random):
        """The first one on the spot, the others around it: in sight of it and not on top of each other."""
        x, y = self.grid.nearest_roomy(*(self.grid.nearest_open(x, y) or (x, y)))      # some points of the table lie inside rocks
        taken, out = [(x, y)], []
        for i in range(count):
            px, py = x, y
            if i:
                gap = SPACING
                for n in range(60):
                    a, r = rng.uniform(0, math.tau), rng.uniform(2, GROUP_RADIUS)
                    px, py = x + math.cos(a) * r, y + math.sin(a) * r
                    if self.grid.roomy(px, py, 1) and self.grid.line_free(x, y, px, py) and all((px - u) ** 2 + (py - v) ** 2 >= gap * gap for u, v in taken):
                        break
                    gap *= .97                                     # a narrow place: move closer together
                else:
                    px, py = x, y
                taken.append((px, py))
            out.append(self.add(Monster(row, px, py)))
        return out

    def add(self, e):
        e.map = self
        self.entities[e.eid] = e
        (self.npcs if isinstance(e, Npc) else self.monsters if isinstance(e, Monster) else self.players if isinstance(e, Player) else self.pets)[e.eid] = e
        return e

    def remove(self, e):
        self.entities.pop(e.eid, None)
        for d in (self.npcs, self.monsters, self.players, self.pets):
            d.pop(e.eid, None)
        self.moves.pop(e.eid, None)
        for p in self.players.values():
            if p.visible.pop(e.eid, None):
                p.send(P.remove_entities([e.eid]))

    def fighter(self, eid):
        return self.players.get(eid) or self.pets.get(eid) or self.wards.get(eid)

    # -- visibility
    def refresh(self, p):
        """Send snapshots for what came into view and removals for what left."""
        if not p.ready:
            return
        gone = [i for i, e in p.visible.items() if e.map is not self or e.dead and e.eid not in self.entities or p.distance(e) > VIEW_DROP]
        for i in gone:
            del p.visible[i]
        if gone:
            p.send(P.remove_entities(gone))
        for e in self.entities.values():
            if e is p or e.eid in p.visible or abs(e.x - p.x) > VIEW or abs(e.y - p.y) > VIEW or p.distance(e) > VIEW:
                continue
            if isinstance(e, Player) and (not e.ready or e.vehicle):
                continue
            p.visible[e.eid] = e
            p.send(P.spawn_player(e) if isinstance(e, Player) else P.spawn_monster(e) if isinstance(e, Monster) else P.spawn_npc(e) if isinstance(e, Npc) else spawn_pet(e))
            if isinstance(e, Player) and e.stall:
                p.send(stall_packet(e))
            if hasattr(e, 'seen_by'):
                e.seen_by(p)
            for extra in self.world.spawn_extras:       # fn(entity) -> packet or None, sent after the snapshot
                if pkt := extra(e):
                    p.send(pkt)
            if isinstance(e, Npc):
                p.npc_marks.pop(e.eid, None)
                self.world.quests.mark(p, e)

    def watchers(self, e, include_self=False):
        for p in self.players.values():
            if e.eid in p.visible or (include_self and p is e):
                yield p

    def broadcast(self, e, pkt, include_self=True):
        for p in self.watchers(e, include_self):
            p.send(pkt)

    def flush_moves(self):
        if not self.moves:
            return
        moves, self.moves = self.moves, {}
        for p in list(self.players.values()):
            mine = [m for i, m in moves.items() if i in p.visible]
            for pkt in P.positions(mine):
                p.send(pkt)

    # -- monsters
    def walk(self, m, x, y, speed):
        if m.speed != speed:
            m.speed = speed
            self.broadcast(m, P.attributes(m.eid, {17: speed * 100}))
        m.face(x, y)
        m.path_to = (x, y)
        self.moves[m.eid] = P.walk_to(m, x, y)

    def halt(self, m):
        if m.path_to:
            m.path_to = None
            self.moves[m.eid] = P.stop_facing(m)

    def tick(self, now, dt):
        for m in [*self.monsters.values(), *self.pets.values()]:
            if m.path_to:
                tx, ty = m.path_to
                d, step = math.hypot(tx - m.x, ty - m.y), m.speed * dt
                if d <= step:
                    m.x, m.y, m.path_to = tx, ty, None
                else:
                    m.x += (tx - m.x) / d * step
                    m.y += (ty - m.y) / d * step
            (self.world.combat if isinstance(m, Monster) else self.world.pets).think(self, m, now)
        for p in list(self.players.values()):
            if p.reported and p.ready:
                p.reported = False
                p.send(P.report_moves())
        for m in [m for m in self.dead if now >= m.respawn_at]:
            self.dead.remove(m)
            if not m.summoned:
                new = self.add(Monster(m.row, *m.home))
                new.respawn_ms, new.strolls = m.respawn_ms, m.strolls
        self.flush_moves()


class World:
    def __init__(self, db, config):
        from .bags import Bags, item_pool
        from .combat import Combat
        from .events import Events
        from .npcs import Shops
        from .quests import Quests
        from . import chat, doubling, forge, guild, mail, mall, mounts, pets, ranking, social, stall, systems, technology, training, wear  # noqa: F401  (chat registers its handlers)
        self.db, self.config = db, config
        self.maps, self.players, self.by_name = {}, {}, {}
        self.listeners = {}            # event name -> functions
        self.spawn_extras = []
        self.combat, self.events, self.bags, self.item_pool = Combat(self), Events(self), Bags(self), item_pool()
        self.quests = Quests(self)
        self.shops = Shops(self)
        for system in (social, guild, pets, mounts, mail, training, wear, doubling, ranking, technology, stall, *systems.load()):
            if hasattr(system, 'setup'):
                system.setup(self)
        self.started = time.time()

    # -- events between systems: login(p) leave(p) map(p) level(p) kill(p, monster) death(p, killer) item(p, id) equip(p, slot) blow(a, b, damage) tick(now)
    def listen(self, name, fn):
        self.listeners.setdefault(name, []).append(fn)

    def emit(self, name, *args):
        for fn in self.listeners.get(name, ()):
            fn(*args)

    def new_item(self, item_id, count=1, **extra):
        info = DATA.item(item_id)
        if not info:
            log.warning('unknown item %s', item_id)
            return None
        it = {'id': item_id, 'count': count, 'guid': new_guid(), **extra}
        if info.is_gear:
            it['durability'] = info.durability
            it.setdefault('gems', sockets(info))
            it = {**new_random(info), **it}
            from .systems.adornments import created
            created(it, info)
        elif info.type in COMPASS:
            it = {'points': [None] * 9, 'energy': COMPASS[info.type], **it}
        elif info.type == 26:                              # what a pet wears
            from .systems.pet_gear import state
            state(it)
        return it

    def starter_gear(self, profession):
        """slot -> item a new character wears."""
        return {DATA.item(i).equip_slot: self.new_item(i, bound=1) for i in STARTER_GEAR[profession]}

    def new_role_state(self, profession, sex, looks, birthday):
        a = stats.fresh_attrs(profession)
        return {'map': HOME[0], 'x': HOME[1], 'y': HOME[2], 'looks': looks, 'birthday': birthday, 'attrs': a,
                'skills': {s: 1 for s in stats.known_skills(profession)}, 'bags': {}, 'equipment': self.starter_gear(profession),
                'vars': {'starter': 1}}

    def map(self, map_id):
        m = self.maps.get(map_id)
        if not m:
            m = self.maps[map_id] = MapInstance(self, map_id)
            log.info('map %d "%s": %d npcs, %d monsters, %d portals', map_id, DATA.maps.get(map_id, '?'), len(m.npcs), len(m.monsters), len(m.portals))
        return m

    def instance(self, map_id, key, monsters=True):
        """A private copy of a map, the same one for the same key. It disappears `linger` seconds after the last player left.
        monsters=False leaves out the NPCs' and monsters' usual places, for systems that place their own."""
        m = self.maps.get((map_id, key))
        if not m:
            m = self.maps[map_id, key] = MapInstance(self, map_id, key)
            if not monsters:
                for e in list(m.monsters.values()):
                    m.remove(e)
            log.info('map %d copy %s: %d npcs, %d monsters', map_id, key, len(m.npcs), len(m.monsters))
        return m

    def close_instance(self, m):
        """Throw a private copy away; whoever is still inside goes back to where they came from."""
        if self.maps.get((m.id, m.key)) is not m:
            return
        for p in list(m.players.values()):
            self.leave_instance(p)
        del self.maps[m.id, m.key]
        if m.game is not None and hasattr(m.game, 'closed'):
            m.game.closed()

    def leave_instance(self, p):
        """Back to the place in the open world where the player entered the private map."""
        map_id, x, y = p.vars.get('outside') or HOME
        self.teleport(p, map_id, x, y, self.map(map_id))

    def enter(self, p):
        self.players[p.eid] = p
        self.by_name[p.name.lower()] = p
        if p.vars.get('outside'):                      # logged out inside a private map
            p.map_id, p.x, p.y = p.vars.pop('outside')
        m = self.map(p.map_id)
        x, y = m.grid.nearest_free(p.x, p.y)
        if p.map_id not in DATA.maps or not m.grid.free(x, y):         # saved inside solid rock: nobody can play there
            log.warning('%s was stuck at map %s %.1f,%.1f and starts at the Expedition Camp', p.name, p.map_id, p.x, p.y)
            p.map_id, x, y = HOME
            m = self.map(p.map_id)
        p.x, p.y = x, y
        if not p.vars.get('starter'):                   # made before characters started with gear
            p.vars['starter'] = 1
            if p.level < 10:
                for slot, it in self.starter_gear(p.profession).items():
                    p.equipment.setdefault(slot, it)
        m.add(p)

    def leave(self, p):
        if self.players.get(p.eid) is p:
            del self.players[p.eid]
            self.by_name.pop(p.name.lower(), None)
        self.emit('leave', p)
        if p.map:
            p.map.remove(p)
        self.db.save_roles(p.to_role())

    def teleport(self, p, map_id, x, y, instance=None):
        """Move a player; the client reloads the map and answers with 1021. Pass `instance` to enter a private copy; moving within
        the map id of the copy the player is in stays in that copy."""
        m = instance or (p.map if p.map and p.map.key is not None and p.map.id == map_id else self.map(map_id))
        if m.key is None:
            p.vars.pop('outside', None)
        elif p.map.key is None:
            p.vars['outside'] = [p.map_id, p.x, p.y]
        x, y = m.grid.nearest_open(x, y) or (x, y)
        p.map.remove(p)
        p.visible.clear()
        p.npc_marks.clear()
        p.ready = p.moving = False
        p.map_id, p.x, p.y = map_id, x, y
        m.add(p)
        p.send(P.change_map(map_id, x, y))

    def respawn(self, p):
        """Show a player again to everyone near, after something of the 1047 snapshot changed."""
        for q in list(p.map.watchers(p)):
            q.send(P.remove_entities([p.eid]))
            q.send(P.spawn_player(p))
            for extra in self.spawn_extras:
                if pkt := extra(p):
                    q.send(pkt)

    def find(self, name):
        return self.by_name.get(name.lower())

    async def run(self):
        last = save = view = time.monotonic()
        while True:
            await asyncio.sleep(TICK)
            now = time.monotonic()
            dt, last = min(now - last, 1.0), now
            try:
                for m in list(self.maps.values()):
                    if m.players:
                        m.tick(now, dt)
                        m.empty_since = now
                    elif m.key is not None and now - m.empty_since > m.linger:
                        self.close_instance(m)
                self.combat.tick(now)
                self.events.tick(now)
                self.emit('tick', now)
                if now - view >= 0.5:
                    view = now
                    for p in list(self.players.values()):
                        self.check_portals(p)
                        p.map.refresh(p)
                if now - save >= SAVE:
                    save = now
                    self.db.save_roles(*[p.to_role() for p in self.players.values()])
            except Exception:
                log.exception('world tick')

    def check_portals(self, p):
        if p.ready and not p.dead:
            for q in p.map.portals:
                if q.contains(p.x, p.y):
                    if not p.in_portal:
                        self.teleport(p, q.to_map, q.to_x, q.to_y)
                        p.in_portal = True
                    return
        if p.ready:
            p.in_portal = False
