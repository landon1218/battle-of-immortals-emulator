"""Escort, calling, esteem, the Endless Stairs window."""
import unittest

from fake_client import A, ServerTest, give_levels


class EscortTest(ServerTest):
    async def pair(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        await a.quiet(.7)
        for c in (a, b):
            give_levels(self.srv, c, 120)
        a.p.attrs[A.COINS] = 900_000
        a.send(13005, '15s', b'Dawn')
        await a.expect(13069)
        self.world.guilds.join(a.p.guild, b.p)
        await b.expect(13069)
        return a, b, a.p.guild

    async def test_escort(self):
        from boi.systems import guild_escort as E
        a, b, g = await self.pair()
        E.begin(self.world, a.p, 2)
        self.assertEqual(self.world.escorts, {})                       # guild level 2
        E.begin(self.world, a.p, 1)
        await a.expect(1020)
        await a.loaded()
        self.assertGreater((await b.expect(13157)).get('I', 12), 290_000)
        b.send(13059, 'B', 0)
        await b.expect(1020)
        await b.loaded()
        e = self.world.escorts[g['id']]
        self.assertIs(a.p.map, b.p.map)
        e.wave = 0
        e.tick(1)
        foes = [m for m in e.map.monsters.values() if m is not e.envoy]
        hostile = self.world.combat.hostile
        self.assertEqual(len(foes), 5)
        self.assertTrue(hostile(foes[0], e.envoy) and hostile(a.p, foes[0]) and not hostile(a.p, e.envoy) and not hostile(foes[0], foes[1]))
        hp = e.envoy.hp
        for m in foes:
            m.x, m.y = e.envoy.x + 1, e.envoy.y
        for _ in range(12):
            for m in foes:
                m.next_attack = 0
                self.world.combat.think(e.map, m, 1e6)
        self.assertLess(e.envoy.hp, hp)
        money = g['money']
        e.finish(True)
        await b.quiet()
        self.assertEqual((g['popularity'], self.world.bags.count(b.p, 4988)), (2, 2))
        self.assertGreater(g['money'], money)
        E.begin(self.world, a.p, 1)                                     # one a day, and this one still ends
        e.ends = 0
        e.tick(1)
        await a.expect(1020)
        self.assertEqual((self.world.escorts, a.p.map.key), ({}, None))

    async def test_call_and_esteem(self):
        from boi.systems import guild_escort as E
        a, b, g = await self.pair()
        await self.beside(a, 1500)
        E.call(self.world, a.p, True)
        p = await b.expect(13156)
        self.assertEqual((p.cstr(12, 15), p.get('BH', 0x1B)), ('Ann', (1, 173)))
        b.send(13060, 'B', 1)
        await b.expect(1020)
        self.assertEqual(b.p.map_id, 173)
        for _ in range(60):
            E.esteem(self.world, 0)
        self.assertEqual((await a.expect(13112, lambda q: q.get('I', 12) == b.eid)).get('I', 16), 1)
        self.assertEqual((g['popularity'], g['members'][b.eid]['esteem']), (2, 1))
        g['esteem_week'] = 'last'
        E.esteem(self.world, 0)
        await b.expect(13113)
        self.assertEqual((g['popularity'], g['members'][b.eid]['esteem']), (0, 0))
        self.assertEqual([m['coins'] for m in self.world.mail.box(a.eid)], [160_000])

    async def test_stairs(self):
        a = await self.player('Ann')
        await a.quiet(.7)
        give_levels(self.srv, a, 120)
        npc = await self.beside(a, 2466)
        a.send(21514, 'I', npc)
        self.assertEqual((await a.expect(21515)).get('HB', 12), (0, 0))
        a.p.vars['stairs'] = {'best': 12}
        a.send(21516, 'BI', 20, npc)
        await a.quiet()
        self.assertIsNone(a.p.map.key)
        a.send(21516, 'BI', 10, npc)
        await a.expect(1020)
        self.assertEqual(a.p.map_id, 1010)


if __name__ == '__main__':
    unittest.main()
