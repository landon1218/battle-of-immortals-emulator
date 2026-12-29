"""The original server's own tables (tools/data/build_real.py), where they are present."""
import collections
import time
import unittest

from fake_client import ServerTest
from boi import attrs as A
from boi.data import DATA
from boi.npcs import SHOP
from boi.real import REAL


@unittest.skipUnless(REAL.spawns, 'no data of the original server')
class Spawns(ServerTest):
    async def test_every_monster_stands_where_the_server_put_it(self):
        m = self.world.map(128)
        want = collections.Counter(r[0] for r in REAL.spawns[128])
        have = collections.Counter(e.monster_id for e in m.monsters.values())
        self.assertEqual({i: have[i] for i in want}, dict(want))
        at = {(e.monster_id, round(e.x, 2), round(e.y, 2)) for e in m.monsters.values()}
        free = [r for r in REAL.spawns[128] if m.grid.free(r[1], r[2])]
        self.assertGreater(len(free), 300)
        self.assertTrue(all((r[0], r[1], r[2]) in at for r in free))

    async def test_nobody_stands_in_a_wall(self):
        for i in (128, 13, 14, 86, 209):
            m = self.world.map(i)
            self.assertFalse([e for e in m.monsters.values() if not m.grid.free(e.x, e.y)], i)

    async def test_respawn_time_of_the_place(self):
        m = self.world.map(128)
        mo = next(e for e in m.monsters.values() if e.monster_id == 10001)
        self.assertEqual(mo.respawn_ms, 15000)
        t = time.monotonic()
        self.world.combat.kill(None, mo)
        self.assertAlmostEqual(mo.respawn_at - t, 15, delta=1)
        home = mo.home
        m.tick(mo.respawn_at + .1, .1)
        self.assertTrue(any(e.home == home and e.respawn_ms == 15000 for e in m.monsters.values()))

    async def test_newer_monsters_keep_their_place(self):
        """The Water Pot came after the server's files were made."""
        self.assertTrue(any(e.name.strip() == 'Water Pot' for e in self.world.map(128).monsters.values()))


@unittest.skipUnless(REAL.drops['monsters'], 'no server tables')
class Drops(ServerTest):
    async def test_chances(self):
        ev = self.world.events
        n = 4000
        found = [i for _ in range(n) for i, _ in ev.table(10001, 3, 3)]
        self.assertAlmostEqual(len(found) / n, .0965 + .0579, delta=.03)
        self.assertEqual(sum(bool(ev.table(10001, 3, 40)) for _ in range(500)), 0)        # far too strong for it
        many = sum(len(ev.table(10001, 3, 3, 5)) for _ in range(n))
        self.assertAlmostEqual(many / n, .1544 * .36, delta=.02)

    async def test_pack(self):
        ev = self.world.events
        for pid, rows in REAL.drops['packs'].items():
            good = {r[0] for r in rows if r[1] > 0} | {REAL.drops['limits'][r[0]][1] for r in rows if r[0] in REAL.drops['limits']}
            got = ev.from_pack(pid)
            self.assertLessEqual(set(got), good)
            self.assertLessEqual(len(got), max(1, rows[0][3]))
            if not rows[0][4]:
                self.assertLessEqual(len(got), len(rows))

    async def test_limited(self):
        ev = self.world.events
        item, (count, instead) = next(iter(REAL.drops['limits'].items()))
        got = [ev.scarce(item) for _ in range(count + 3)]
        self.assertEqual(got, [item] * count + [instead] * 3)

    async def test_own_pack_each(self):
        c = await self.player('Loota', 1)
        p = self.world.players[c.eid]
        mo = next(m for m in p.map.monsters.values() if m.row.kind == 'normal')
        for _ in range(200):
            self.world.events.drop(p, mo, [p])
        packs = [d for _, d in self.world.events.packs.values()]
        self.assertTrue(packs)
        self.assertTrue(all(d.owners == {p.eid} and d.items for d in packs))

    async def test_quest_items(self):
        monster, (quest, item, chance) = next((m, r[0]) for m, r in REAL.drops['quests'].items() if 2000 <= r[0][2] <= 7000 and len(r) == 1
                                              and dict(self.world.quests.all[r[0][0]].needs).get(r[0][1]))
        c = await self.player('Quester', 1)
        c.p.quests[quest] = {'state': 1}
        mo = type('Mo', (), {'monster_id': monster, 'row': DATA.monsters[monster], 'name': '-', 'level': 1, 'map': c.p.map})()
        self.world.quests.sources.anywhere.pop(quest, None)
        n = sum(any(i['id'] == item for i in self.world.quests.drops(c.p, mo)) for _ in range(3000))
        self.assertAlmostEqual(n / 3000, chance / 10000, delta=.05)


@unittest.skipUnless(REAL.shops, 'no server tables')
class RealShops(ServerTest):
    async def shop(self, npc_id):
        c = await self.player('Buyer', 1)
        eid = await self.beside(c, npc_id)
        return c.p, c.p.map.npcs[eid]

    async def test_coins(self):
        p, npc = await self.shop(1526)
        self.assertIn(SHOP, self.world.shops.functions(npc))
        self.assertEqual(self.world.shops.stock(npc)[:50], [r[0] for r in REAL.shops[1526]])
        p.attrs[A.COINS] = 10 ** 6
        item = next(i for i in self.world.shops.stock(npc) if DATA.item(i).price > 1 and not DATA.item(i).trade)
        self.assertEqual(self.world.shops.buy(p, npc, item, 2), 0)
        self.assertEqual(p.attrs[A.COINS], 10 ** 6 - 2 * DATA.item(item).price)

    async def test_items_for_items(self):
        p, npc = await self.shop(212)
        item = next(i for i in self.world.shops.stock(npc) if DATA.item(i).trade)
        want, n = DATA.item(item).trade
        self.assertEqual(self.world.shops.buy(p, npc, item, 1), 8)
        self.world.bags.give_new(p, want, n + 1)
        self.assertEqual(self.world.shops.buy(p, npc, item, 1), 0)
        self.assertEqual((self.world.bags.count(p, want), self.world.bags.count(p, item)), (1, 1))

    async def test_reputation(self):
        p, npc = await self.shop(1550)
        self.assertEqual(self.world.shops.buy(p, npc, 4661, 2), 9)
        p.vars['prestige'] = {'44': 20}
        self.assertEqual(self.world.shops.buy(p, npc, 4661, 2), 0)
        self.assertEqual(p.vars['prestige']['44'], 4)


if __name__ == '__main__':
    unittest.main()
