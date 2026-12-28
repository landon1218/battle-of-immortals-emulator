"""Plays the scenario quests the way a player does: walks (with the real client's report rhythm), talks, fights, gathers, loots, uses
portals and teleporters. It looks at the server's objects to decide, but changes the world through packets only.

  python tests/story_bot.py [--class 1] [--from QUEST] [--level N] [--until QUEST] [--speed 15] [--minutes 1]

--speed runs the clock of server and bot faster. --from starts in the middle: earlier quests count as done, at level --level."""
import argparse
import asyncio
import heapq
import math
import sys
import time

_real = time.monotonic
SPEED, _t0, _m0, _w0 = 1.0, _real(), _real(), time.time()


def set_speed(k):
    global SPEED, _t0, _m0, _w0
    m, w = time.monotonic(), time.time()
    SPEED, _t0, _m0, _w0 = k, _real(), m, w


time.monotonic = lambda: _m0 + (_real() - _t0) * SPEED
time.time = lambda: _w0 + (_real() - _t0) * SPEED

from fake_client import A, FakeClient, start_server              # noqa: E402
from boi.data import CELL, DATA                                  # noqa: E402
from boi.quests import ACTIVE, CAN_FINISH, OK, catalogue         # noqa: E402
from boi.skills import BOOK, CLASS_ATTACK                        # noqa: E402


def fast_loop():
    loop = asyncio.get_running_loop()
    real = loop._selector.select

    def select(timeout=None):
        if timeout is not None:
            timeout = timeout / SPEED
            if timeout < .02:                                    # Windows would round this up to 16 ms
                timeout = 0
        return real(timeout)
    loop._selector.select = select


def route(grid, a, b):
    """Cells from a to b, the client's auto-route. None when there is no way."""
    s, e = [(int(x * CELL + .5), int(y * CELL + .5)) for x, y in (a, b)]
    if not grid.cell_free(*s):
        s = tuple(int(v * CELL + .5) for v in grid.nearest_open(*a))
    if not grid.cell_free(*e):
        e = tuple(int(v * CELL + .5) for v in grid.nearest_open(*b))
    heap, came, cost = [(0, s)], {s: None}, {s: 0}
    while heap:
        _, c = heapq.heappop(heap)
        if c == e:
            out = []
            while c:
                out.append((c[0] / CELL, c[1] / CELL))
                c = came[c]
            return out[::-1]
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                n = c[0] + i, c[1] + j
                if (i or j) and grid.cell_free(*n) and (not (i and j) or grid.cell_free(c[0] + i, c[1]) and grid.cell_free(c[0], c[1] + j)):
                    g = cost[c] + math.hypot(i, j)
                    if g < cost.get(n, 1e9):
                        cost[n], came[n] = g, c
                        heapq.heappush(heap, (g + math.hypot(n[0] - e[0], n[1] - e[1]), n))
    return None


class Stuck(Exception):
    pass


class Bot:
    def __init__(self, srv, prof):
        self.srv, self.world, self.c = srv, srv.world, FakeClient('bot%d' % prof)
        self.prof, self.may_report, self.seen_log = prof, True, 0
        self.pulled = self.deaths = self.kills = 0
        self.closed = set()                                      # ways that did not work

    async def start(self):
        await self.c.play(self.srv.port, 'Bot%d' % self.prof, self.prof)
        self.p = self.world.players[self.c.eid]
        self.c.pos = (self.p.x, self.p.y)

    def read(self):
        """What came in since the last look."""
        for k in self.c.log[self.seen_log:]:
            if k.op == 1304:
                self.may_report = True
            elif k.op == 1154 and k.get('B', 12) == 0:
                at, n = 14, k.get('B', 13)
                kinds = [k.get('IB', at + 5 * i) for i in range(n)]
                off = at + 5 * n
                for eid, kind in kinds:
                    if eid == self.c.eid and kind == 5:
                        self.c.pos = k.get('ff', off)
                        self.pulled += not self.p.dead and not self.excused       # excused: a revival puts the player somewhere else
                    off += {6: 24, 7: 15}.get(kind, 12)
            elif k.op == 12504:
                self.packs.append(k.get('Iff', 12))
        self.seen_log = len(self.c.log)
        if self.seen_log > 5000 and self.c.mark < self.seen_log:
            self.c.log.clear()
            self.seen_log = self.c.mark = 0
    packs, excused = [], False

    async def sleep(self, s):
        await asyncio.sleep(s)
        self.read()

    async def travel(self, map_id):
        """Change maps by portals, teleporters and airships only."""
        for _ in range(12):
            if self.p.map_id == map_id:
                return
            ways = {self.p.map_id: None}
            todo = [self.p.map_id]
            while todo and map_id not in ways:
                m = todo.pop(0)
                steps = [(q.to_map, ('portal', q)) for q in DATA.portals.get(m, ())]
                steps += [(d[0], ('npc', n, o)) for n, opts in DATA.carries.items() if n in DATA.npcs and DATA.npcs[n].map == m
                          for o, d in opts.items() if self.p.level >= d[3]]
                for to, how in steps:
                    if to not in ways and to in DATA.maps and str(how) not in self.closed:
                        ways[to] = (m, how)
                        todo.append(to)
            if map_id not in ways:
                raise Stuck('no way from map %d %s to map %d %s at level %d' % (self.p.map_id, DATA.maps.get(self.p.map_id), map_id, DATA.maps.get(map_id), self.p.level))
            m = map_id
            while ways[m][0] != self.p.map_id:
                m = ways[m][0]
            how, was = ways[m][1], self.p.map
            if how[0] == 'portal':
                q = how[1]
                await self.walk((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2, lambda: self.p.map is not was)
                for _ in range(20):
                    if self.p.map is not was:
                        break
                    await self.sleep(.2)
            else:
                n = DATA.npcs[how[1]]
                await self.walk(n.x + 1, n.y + 1)
                npc = next(e for e in self.p.map.npcs.values() if e.npc_id == n.id)
                self.c.send(11504, 'IB', npc.eid, 0)
                self.c.send(15504, 'IB', npc.eid, how[2])
                await self.sleep(1)
            if self.p.map is was:
                self.closed.add(str(how))
                print('   way does not work:', how[0], how[1] if how[0] == 'npc' else (how[1].x0, how[1].y0, 'to', how[1].to_map))
                continue
            await self.arrived()
        raise Stuck('travel to %d takes too long' % map_id)

    async def arrived(self):
        await self.sleep(.5)
        self.c.pos, self.may_report = (self.p.x, self.p.y), True
        if not self.p.ready:
            self.c.send(1021, raw=bytes(6))
            await self.sleep(.5)

    async def walk(self, x, y, until=lambda: False, near=0.0):
        way = route(self.p.map.grid, self.c.pos, (x, y))
        if way is None:
            raise Stuck('no path on map %d from %s to %.0f,%.0f' % (self.p.map_id, self.c.pos, x, y))
        way = way[1:]
        last, m = time.monotonic(), self.p.map
        while way and not until() and not self.p.dead and self.p.map is m:
            await self.sleep(.1)
            now = time.monotonic()
            left, last = min(now - last, .5) * self.p.speed, now
            px, py = self.c.pos
            while way and left > 0:
                d = math.hypot(way[0][0] - px, way[0][1] - py)
                if d <= left:
                    (px, py), left = way.pop(0), left - d
                else:
                    px, py, left = px + (way[0][0] - px) / d * left, py + (way[0][1] - py) / d * left, 0
            self.c.pos = (px, py)
            if self.may_report:
                self.may_report = False
                self.c.walk(px, py, False)
            if near and math.hypot(px - x, py - y) <= near:
                break
        if self.p.map is m:
            self.c.walk(*self.c.pos, True)
            await self.sleep(.1)

    async def revive(self):
        self.deaths += 1
        await self.sleep(3)
        self.excused = True
        self.c.send(18603, 'B', 2)
        await self.sleep(1)
        await self.arrived()
        self.excused = False

    def gear_up(self):
        """Wears what is better, spends points, as a player would do between fights."""
        from boi import gear
        for (bag, slot), it in list(self.p.bags.items()):
            info = DATA.item(it['id'])
            if bag == 0 and info and info.is_gear and info.need_level <= self.p.level and info.class_mask >> self.p.profession & 1 and info.sex in (self.p.sex, 255):
                at = gear.SLOTS[info.gear_slot] if hasattr(gear, 'SLOTS') else info.gear_slot
                at = at[0] if isinstance(at, (tuple, list)) else at
                old = self.p.equipment.get(at)
                if not old or DATA.item(old['id']).need_level < info.need_level:
                    self.c.send(13502, 'HHB', slot, at, 1)
        n = self.p.attrs.get(A.FREE_POINTS, 0)
        if n:
            self.c.send(11005, '5H', *((n, 0, 0, 0, 0) if self.prof <= 3 else (0, 0, 0, n, 0)))

    async def fight(self, e):
        """Walk up to it, order the attack like a click, use skills, until it is dead."""
        attack, start = BOOK.get(CLASS_ATTACK[self.prof], 1), time.monotonic()
        while not e.dead and not self.p.dead and e.map is self.p.map and time.monotonic() - start < 120:
            node = e.row.kind == 'collection'
            if self.p.distance(e) > (3 if node else attack.range):
                await self.walk(e.x, e.y, near=2.0 if node else attack.range - 1, until=lambda: e.dead)
            self.c.send(11011, 'IH', e.eid, 1)
            self.c.send(11011, 'IH', e.eid, 2)
            if node:
                await self.sleep(1)
                for _ in range(40):
                    if e.dead:
                        break
                    await self.sleep(.3)
                continue
            for sid in self.p.skills:
                s = BOOK.get(sid, self.p.skills[sid])
                if s.damages and not s.passive and not s.dash and self.p.mp >= s.mp and (not s.xp or self.p.sp >= self.p.max_sp) \
                        and time.monotonic() >= self.p.cooldowns.get(sid, 0) and self.p.distance(e) <= s.range:
                    self.c.send(11002, 'IIHff', self.c.eid, e.eid, sid, 0.0, 0.0, raw=bytes(0))
                    break
            await self.sleep(1)
        if e.dead:
            self.kills += 1
            await self.sleep(.3)
            for pid, x, y in self.packs[:]:
                if self.p.map and math.hypot(x - self.p.x, y - self.p.y) < 40:
                    await self.walk(x, y, near=3)
                    self.c.send(12505, 'I', pid)
                    self.c.send(12510, 'I', pid)
            self.packs = []
            self.gear_up()
        elif not self.p.dead:
            raise Stuck('cannot kill %s: %d of %d HP after 2 minutes, I hit from %.1f' % (e.name, e.hp, e.max_hp, self.p.distance(e)))

    async def hunt(self, names, done, maps=()):
        """Kill monsters of these names until done()."""
        spots = {}
        for m, pts in DATA.monster_points.items():
            for i, x, y in pts:
                if i in DATA.monsters and DATA.monsters[i].name.strip() in names:
                    spots.setdefault(m, []).append((x, y))
        here = {e.name.strip() for e in self.p.map.monsters.values()}
        if not here & names and spots:
            m = next((m for m in (*maps, self.p.map_id) if m in spots), min(spots))
            await self.travel(m)
            self.excused = False
            await self.walk(*spots[m][0], near=12)
        waited, home = 0, self.p.map_id
        while not done():
            if self.p.dead:
                await self.revive()
            if self.p.map_id != home:                            # the way led over a portal, or the graveyard was elsewhere
                await self.travel(home)
            near = [e for e in self.p.map.monsters.values() if e.name.strip() in names and not e.dead]
            if near:
                waited = 0
                await self.fight(min(near, key=self.p.distance))
            else:
                waited += 1
                await self.sleep(1)
                if waited > 90:
                    raise Stuck('none of %s appears on map %d' % (sorted(names), self.p.map_id))

    async def grind(self, level):
        """Too low for the next quest: monsters of the own level."""
        lvl = self.p.level
        best = min((abs(DATA.monsters[i].level - lvl) + (0 if m == self.p.map_id else 4), m, DATA.monsters[i].name.strip()) for m in (self.p.map_id, 128, 129, 119, 86, 0)
                   for i, _, _ in DATA.monster_points.get(m, ()) if i in DATA.monsters and DATA.monsters[i].kind == 'normal' and DATA.monsters[i].rank == 1)
        n = self.kills
        print('   grinding', best[2], 'at level', lvl, 'for', level)
        await self.hunt({best[2]}, lambda: self.p.level >= level or self.kills - n >= 15 and self.p.level > lvl, (best[1],))

    async def npc(self, npc_id):
        n = DATA.npcs[npc_id]
        await self.travel(n.map)
        await self.walk(n.x, n.y, near=4)
        if self.p.dead:
            await self.revive()
            return await self.npc(npc_id)
        e = next((e for e in self.p.map.npcs.values() if e.npc_id == npc_id), None)
        if not e:
            raise Stuck('NPC %d %s is not there' % (npc_id, n.name))
        self.c.forget()
        self.c.send(11504, 'IB', e.eid, 0)
        await self.c.expect(11505, timeout=30)
        return e

    async def quest(self, q):
        qs, p = self.world.quests, self.p
        t0, at, pulled = time.monotonic(), p.level, self.pulled
        while q.level > p.level:
            await self.grind(q.level)
        if q.id not in p.quests and q.id not in p.quests_done:
            code = qs.refusal(p, q)
            if code != OK:
                raise Stuck('refused with code %d' % code)
            giver = q.accept_npc or qs.starts.giver.get(q.id)
            if giver:
                await self.npc(giver)
            self.c.send(11506, 'H', q.id)
            await self.sleep(.5)
            if q.id not in p.quests:
                raise Stuck('not accepted')
        for _ in range(60):
            if q.id not in p.quests or p.quests[q.id]['state'] == CAN_FINISH:
                break
            s = p.quests[q.id]
            left = [DATA.monsters[t].name.strip() for k, (t, n) in enumerate(q.targets) if t and s['counts'][k] < n]
            short = [i for i, n in q.needs if self.world.bags.count(p, i) < n]
            if p.dead:
                await self.revive()
            elif left:
                await self.hunt(set(left[:1]), lambda: q.id not in p.quests or s['state'] != ACTIVE or not any(
                    DATA.monsters[t].name.strip() == left[0] and s['counts'][k] < n for k, (t, n) in enumerate(q.targets) if t), (q.map,))
            elif short:
                src = {name for name, d in qs.sources.drops.items() if short[0] in d.get(q.id, ())}
                shop = next((n for n, items in qs.sources.sold.items() if short[0] in items), None)
                if src:
                    if q.id in qs.sources.summons and q.places:
                        await self.travel(q.places[0][0])
                        await self.walk(*q.places[0][1:], near=6)
                    await self.hunt({n.strip() for n in src}, lambda: q.id not in p.quests or self.world.bags.count(p, short[0]) >= dict(q.needs)[short[0]], (q.map,))
                elif shop:
                    e = await self.npc(shop)
                    self.c.send(16602, 'I', e.eid)
                    self.c.send(16603, '3I', e.eid, short[0], dict(q.needs)[short[0]] - self.world.bags.count(p, short[0]))
                    await self.sleep(1)
                elif q.places:
                    m, x, y = q.places[0]
                    await self.travel(m)
                    await self.walk(x, y, near=5)
                    await self.sleep(6)
                else:
                    await self.grind(p.level + 1)
            elif q.area:
                m, x0, y0, x1, y1 = q.area
                await self.travel(m)
                await self.walk((x0 + x1 + 1) * 1.28, (y0 + y1 + 1) * 1.28)
                await self.sleep(2)
            elif q.escort:
                m, x0, y0, x1, y1 = q.escort_to
                await self.travel(m or q.map)
                await self.walk((x0 + x1 + 1) * 1.28, (y0 + y1 + 1) * 1.28)
                await self.sleep(8)
            else:
                await self.sleep(2)
        else:
            raise Stuck('goal not reached: %s' % (p.quests.get(q.id),))
        if q.id in p.quests:
            if q.finish_npc:
                await self.npc(q.finish_npc)
            was = p.map
            self.c.send(11508, 'H', q.id)
            await self.sleep(.6)
            if q.id in p.quests:
                raise Stuck('not handed in')
            if p.map is not was:
                if not any(q.goto):
                    raise Stuck('handing it in sent me to map %d' % p.map_id)
                await self.arrived()
        self.gear_up()
        print('%5d %-30s level %2d -> %2d  %5.0f s  %s %.0f,%.0f%s' % (q.id, q.name.strip()[:30], at, p.level, time.monotonic() - t0, DATA.maps.get(p.map_id), p.x, p.y,
              '  PULLED BACK %d' % (self.pulled - pulled) if self.pulled > pulled else ''), flush=True)


def story(prof):
    qs = catalogue()[0]
    follow = {q.next for q in qs.values()}
    line = [q for q in qs.values() if q.type == 0 and not q.closed and not q.repeat and q.profession in (0, prof) and not 651 <= q.id <= 662]
    return sorted(line, key=lambda q: (q.level, STEPS.index(q.id) if q.id in STEPS else 9999 + q.id)), follow


STEPS = [*range(501, 521), *range(640, 651), *range(812, 820), *range(1, 13), 117, *range(82, 88), *range(13, 26), *range(88, 93), *range(26, 40)]


async def main(a):
    fast_loop()
    srv = await start_server()
    bot, end = Bot(srv, a.prof), _real() + a.minutes * 60
    await bot.start()
    set_speed(a.speed)
    line, _ = story(a.prof)
    ids = [q.id for q in line]
    if a.start:
        before = ids[:ids.index(a.start)]
        bot.p.quests_done.update({i: [1, 0, 1] for i in before})
        for i in list(bot.p.quests):
            del bot.p.quests[i]
        bot.p.attrs[A.LEVEL] = a.level or line[len(before)].level
        srv.world.combat.changed(bot.p)
        bot.p.hp, bot.p.mp = bot.p.max_hp, bot.p.max_mp
        srv.world.emit('level', bot.p)
        first = line[len(before)]
        n = DATA.npcs.get(first.accept_npc or first.finish_npc)
        srv.world.teleport(bot.p, n.map, n.x + 2, n.y + 2)
        await bot.arrived()
        line = line[len(before):]
    code = 0
    for q in line:
        if q.id in bot.p.quests_done:
            continue
        if _real() > end:
            print('time is up before', q.id)
            break
        try:
            left = (end - _real()) * SPEED
            await asyncio.wait_for(bot.quest(q), left + 1)
        except asyncio.TimeoutError:
            print('time is up during', q.id, q.name, bot.p.quests.get(q.id), 'at', DATA.maps.get(bot.p.map_id), '%.0f,%.0f' % (bot.p.x, bot.p.y))
            break
        except Stuck as e:
            print('STUCK at quest %d %s: %s' % (q.id, q.name, e))
            code = 1
            break
        if q.id == a.until:
            break
    print('class %d: level %d, %d kills, %d deaths, pulled back %d times, %d coins' % (a.prof, bot.p.level, bot.kills, bot.deaths, bot.pulled, bot.p.attrs[A.COINS]))
    bot.c.close()
    await srv.stop()
    return code or bot.pulled > 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--class', dest='prof', type=int, default=1)
    ap.add_argument('--from', dest='start', type=int, default=0)
    ap.add_argument('--level', type=int, default=0)
    ap.add_argument('--until', type=int, default=0)
    ap.add_argument('--speed', type=float, default=15)
    ap.add_argument('--minutes', type=float, default=1)
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args)))
