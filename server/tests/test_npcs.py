"""Quests, dialogue, teleports and shops."""
import unittest

from fake_client import A, ServerTest, give_levels, place
from boi.data import DATA
from boi.quests import CAN_FINISH, SCRIPT_COINS


class Npcs(ServerTest):
    @staticmethod
    def entries(p):
        n = p.get('B', 0x15)
        out = []
        for i in range(n):
            o = 0x16 + 0x42 * i
            k = p.raw[o]
            out.append((k, *p.get('HB', o + 1)) if k == 0 else (k, p.raw[o + 1]))
        assert len(p) == 0x16 + 0x42 * n
        return out

    async def test_first_quest(self):
        a = await self.player('Ann')
        p, q = self.world.players[a.eid], self.world.quests.all[501]
        orion = await self.beside(a, 1)
        self.assertTrue([m for m in a.log if m.op == 11514 and m.get('IB', 12) == (1, 4)])
        a.send(11504, 'IB', orion, 0)
        self.assertIn((0, 501, 0), self.entries(await a.expect(11505)))
        a.send(11506, 'H', 501)
        r = await a.expect(11507)
        self.assertEqual(r.get('HIB', 12), (501, orion, 0))
        self.assertEqual(len(r), 19)
        await a.expect(11513)
        for t, n in q.targets:
            for _ in range(n if t else 0):
                self.world.quests.killed(p, type('M', (), {'monster_id': t, 'name': ''}))
        for i, n in q.needs:
            self.world.bags.give_new(p, i, n)
        self.assertEqual(p.quests[501]['state'], CAN_FINISH)
        coins, exp = p.attrs[A.COINS], p.attrs[A.EXP]
        await self.beside(a, q.finish_npc)
        a.send(11508, 'H', 501)
        self.assertEqual((await a.expect(11509)).get('B', 0x14), 0)
        self.assertNotIn(501, p.quests)
        self.assertEqual(p.attrs[A.COINS], coins + q.money + (SCRIPT_COINS if q.untold_coins else 0))
        self.assertTrue(p.attrs[A.EXP] > exp or p.level > 1 or not q.exp)

    async def test_kill_quest_counts_and_cancel(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 60)
        world = self.world
        q = next(q for q in world.quests.all.values() if q.accept_npc in DATA.npcs and q.targets[0][1] > 1 and not q.before and world.quests.refusal(p, q) == 0)
        npc = await self.beside(a, q.accept_npc)
        a.send(11506, 'H', q.id)
        self.assertEqual((await a.expect(11507)).get('HIB', 12), (q.id, npc, 0))
        await a.quiet()
        a.forget()
        world.quests.killed(p, type('M', (), {'monster_id': q.targets[0][0], 'name': ''}))
        u = await a.expect(11513)
        self.assertEqual(u.get('HB', 0x0E), (q.id, 2))
        self.assertEqual(u.raw[0x0E + 7], 1)
        a.send(11510, 'H', q.id)
        self.assertEqual((await a.expect(11511)).get('BH', 12), (0, q.id))
        self.assertNotIn(q.id, p.quests)

    async def test_teleporter(self):
        a = await self.player('Ann')
        npc_id, routes = next((n, r) for n, r in DATA.carries.items() if n in DATA.npcs and any(v[3] <= 1 for v in r.values()))
        npc = await self.beside(a, npc_id)
        a.send(11504, 'IB', npc, 0)
        self.assertIn((2, 3), self.entries(await a.expect(11505)))
        option = next(k for k, v in routes.items() if v[3] <= 1)
        a.forget()
        a.send(15504, 'IB', npc, option)
        self.assertEqual((await a.expect(1020)).get('I', 12), routes[option][0])
        await a.loaded()

    async def test_shop(self):
        a = await self.player('Ann')
        p = self.world.players[a.eid]
        npc = await self.beside(a, 1526)                       # Kardanny, General Merchant
        a.send(16602, 'I', npc)
        r = (await a.expect(16605)).reader()
        self.assertEqual((r.u16(), r.u32()), (0, npc))
        stock = []
        for _ in range(r.u16()):
            stock.append(r.u16())
            r.raw_bytes(17)
        food, dear = (6019, 6028) if 6019 in stock else (6001, 6005)     # the original stock, or the emulator's own
        self.assertIn(food, stock)
        coins = p.attrs[A.COINS]
        a.send(16603, 'III', npc, food, 10)
        self.assertEqual((await a.expect(16606)).get('H', 12), 0)
        self.assertEqual(p.attrs[A.COINS], coins - 10 * DATA.item(food).price)
        a.send(16603, 'III', npc, dear, 99)
        self.assertEqual((await a.expect(16606)).get('H', 12), 2)
        await a.quiet()
        guid = a.bags[0, 0][2]
        a.send(16604, 'IBQI', npc, 0, guid, 10)
        self.assertEqual((await a.expect(16607)).get('H', 12), 0)
        await a.quiet()
        self.assertEqual(a.bags, {})
        sold = [m for m in a.log if m.op == 16610][-1]
        self.assertEqual(len(sold), 0x11 + 0xAD)
        a.send(16608, 'IQ', npc, p.buyback[0]['guid'])
        self.assertEqual((await a.expect(16609)).get('H', 0x18), 0)
        self.assertEqual(self.world.bags.count(p, food), 10)

    async def test_gathering(self):
        a = await self.player('Ann')
        p = self.world.players[a.eid]
        m, mid, x, y = next((m, i, x, y) for m, v in DATA.monster_points.items() for i, x, y in v if i in DATA.monsters and DATA.monsters[i].kind == 'collection')
        place(self.srv, a, x, y, m)
        if m != 128:
            await a.expect(1020)
            await a.loaded()
        node = min((e for e in p.map.monsters.values() if e.monster_id == mid), key=p.distance)
        place(self.srv, a, node.x, node.y)
        a.send(11002, 'IIHff', a.eid, node.eid, node.row.gather_skill, 0, 0)
        await a.expect(1145, lambda q: q.eid == node.eid, timeout=9)


if __name__ == '__main__':
    unittest.main()
