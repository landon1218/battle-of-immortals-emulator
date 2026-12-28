"""Champion's Arena: signing up, invitation, crystals, kills, result, rewards."""
import time
import unittest
from unittest import mock

from fake_client import ServerTest, give_levels  # noqa: I001  (sets the import path)
from boi import attrs as A
from boi.entities import Monster
from boi.systems import battlefield as B


class ArenaTest(ServerTest):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        m = mock.patch.object(B, 'clock', lambda: '12:00')
        m.start()
        self.addCleanup(m.stop)

    async def two(self):
        a, b = await self.player('Anna'), await self.player('Bert')
        for c in (a, b):
            give_levels(self.srv, c, 110)
            c.forget()
        return a, b

    async def enter(self, a, b):
        for c in (a, b):
            c.send(17635, 'HH', 259, 0)
            await c.expect(17634, lambda q: q.get('B', 0x25) == 1)
        self.world.arena.early = True
        await a.expect(17620)
        m = next(iter(self.world.arena.matches.values()))
        m.map.empty_since -= B.ASK                                  # answering slowly must not cost the map
        await a.quiet(.4)
        a.mark = 0
        for c in (a, b):
            r = (await c.expect(17620)).reader()
            self.assertEqual((r.u16(), 'Arena' in r.string(), r.u32()), (259, True, B.ASK))
        for c in (a, b):
            c.send(17621, 'BH', 1, 259)
        for c in (a, b):
            await c.expect(1020)
            await c.loaded()
            await c.expect(17615)
        m = a.p.map.game
        self.assertIs(m, b.p.map.game)
        return m

    async def test_window_and_refusals(self):
        a = await self.player('Anna')
        a.send(17633)
        q = await a.expect(17634)
        self.assertEqual((len(q), q.get('B', 0x20), q.get('B', 0x25)), (41, 0, 0))
        self.assertRegex(q.cstr(12, 20), r'^\d{4}-\d\d-\d\d_\d\d:\d\d:\d\d$')
        a.send(17635, 'HH', 259, 0)                       # level 1
        await a.quiet()
        self.assertFalse(self.world.arena.queue)
        give_levels(self.srv, a, 110)
        a.forget()
        a.send(17635, 'HH', 259, 0)
        await a.expect(17634, lambda q: q.get('B', 0x25) == 1)
        a.send(17636, 'H', 259)
        await a.expect(17634, lambda q: q.get('B', 0x25) == 0)
        self.assertFalse(self.world.arena.queue)

    async def test_battle_to_the_end(self):
        a, b = await self.two()
        home = a.p.x
        m = await self.enter(a, b)
        fa, fb = m.fighters[a.eid], m.fighters[b.eid]
        self.assertNotEqual(fa.side, fb.side)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))       # still preparing
        m.until = 0
        await a.quiet(.3)
        self.assertEqual(m.state, 'fight')
        self.assertTrue(self.world.combat.hostile(a.p, b.p))
        # a takes a crystal
        eid, c = next(iter(m.crystals.items()))
        t = m.map.monsters[eid]
        self.assertIsInstance(t, Monster)
        a.p.x, a.p.y = t.x + 1, t.y
        with mock.patch.object(m.row, 'contest', .1):
            a.send(11011, 'IH', eid, 2)                              # what the client sends for a click on the crystal
            await a.quiet(1.2)
            for i, (when, fn) in enumerate(self.world.combat.pending):
                self.world.combat.pending[i] = (0, fn)
            await a.quiet(.6)
        owner = next(c2 for c2 in m.crystals.values() if c2['owner'])
        self.assertEqual((owner['base'], owner['owner']), (c['base'], fa.side))
        await a.quiet(1.8)
        self.assertEqual(owner := next(c2['ready'] for c2 in m.crystals.values() if c2['owner']), 0, owner)
        self.assertGreater(m.score[fa.side], 0)
        self.assertEqual(len(m.crystals), 3)
        # b dies and comes back in the camp
        self.world.combat.kill(a.p, b.p)
        await b.expect(18602)
        self.assertEqual((fa.kills, fb.deaths), (1, 1))
        b.send(18603, 'B', 1)
        await b.expect(12511)
        self.assertLess(abs(b.p.x - m.row.camps[fb.side][0]), 8)
        # score and result
        a.forget(), b.forget()
        m.score[fa.side] = B.GOAL - 1
        m.add(fa.side, 5)
        for q in (a, b):
            self.assertEqual((await q.expect(17622)).get('B', 12), fa.side)
        await a.quiet()
        self.assertEqual(self.world.bags.count(a.p, B.FIRST_WIN), 1)
        self.assertEqual(self.world.bags.count(b.p, B.LOSS), 1)
        self.assertEqual((a.p.attrs[B.WINS], b.p.attrs[B.LOSSES]), (1, 1))
        glory = a.p.vars['prestige']['10']
        self.assertEqual(glory, B.KILL_GLORY + B.CRYSTAL_GLORY)        # one kill, one crystal
        self.assertEqual((a.p.attrs[B.SCORE], b.p.attrs[B.SCORE]), (glory, 0))
        # a better factor for a medal
        a.send(17627, 'B', 1)
        await a.quiet()
        self.assertEqual(a.p.vars['prestige']['10'], glory)
        self.world.bags.give_new(a.p, B.MEDALS[1][0], 1)
        a.send(17627, 'B', 1)
        await a.quiet()
        self.assertEqual(a.p.vars['prestige']['10'], glory + int(glory * .5))
        # home again
        a.send(17623)
        await a.expect(17617)
        await a.expect(1020)
        self.assertEqual(a.p.map_id, 128)
        self.assertAlmostEqual(a.p.x, home, delta=2)
        m.until = 0
        await b.expect(1020)
        self.assertEqual(b.p.map_id, 128)
        self.assertFalse(self.world.arena.matches)

    async def test_pack_and_declining(self):
        a, b = await self.two()
        self.world.bags.give_new(a.p, B.FIRST_WIN, 1)
        key = next(k for k, it in a.p.bags.items() if it['id'] == B.FIRST_WIN)
        coins = a.p.attrs[A.COINS]
        a.send(17002, 'BBI', *key, a.eid)
        await a.quiet()
        self.assertEqual(self.world.bags.count(a.p, B.SOUL), 3)
        self.assertEqual(self.world.bags.count(a.p, B.FIRST_WIN), 0)
        self.assertEqual(a.p.attrs[A.COINS], coins + B.PACK_COINS)
        for c in (a, b):
            c.send(17635, 'HH', 259, 0)
        await a.quiet()
        self.world.arena.early = True
        await a.expect(17620)
        a.send(17621, 'BH', 1, 259)
        b.send(17621, 'BH', 0, 259)
        await a.quiet(.4)
        self.assertEqual([[q.name for q in e.players] for e in self.world.arena.queue], [['Anna']])
        self.assertEqual(a.p.map_id, 128)

    async def test_party_on_one_side_and_leaving(self):
        a, b = await self.two()
        c = await self.player('Cora')
        give_levels(self.srv, c, 115)
        self.world.teams.add(self.world.teams.create(a.p), b.p)
        a.forget(), b.forget()
        b.send(17637, 'HH', 259, 0)                       # not the leader
        await b.quiet()
        self.assertFalse(self.world.arena.queue)
        a.send(17637, 'HH', 259, 0)
        await b.expect(17634, lambda q: (q.get('B', 0x25), q.get('B', 0x28)) == (1, 1))
        c.send(17635, 'HH', 259, 0)
        await c.quiet()
        self.world.arena.early = True
        for x in (a, b, c):
            await x.expect(17620)
            x.send(17621, 'BH', 1, 259)
        for x in (a, b, c):
            await x.expect(1020)
            await x.loaded()
        m = a.p.map.game
        self.assertEqual(m.fighters[a.eid].side, m.fighters[b.eid].side)
        m.until = 0
        await a.quiet(.3)
        c.send(17623)                                     # the other side gives up
        q = await a.expect(17622)
        self.assertEqual(q.get('B', 12), m.fighters[a.eid].side)


if __name__ == '__main__':
    unittest.main()
