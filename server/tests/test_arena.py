"""Warsoul Arena (3v3): sign-up, two rounds with the winners staying, giving up, weekly packs."""
import unittest

from fake_client import ServerTest, give_levels  # noqa: I001  (sets the import path)
from boi.systems import arena as W


class WarsoulTest(ServerTest):
    async def fighters(self, *names):
        out = []
        for n in names:
            c = await self.player(n)
            give_levels(self.srv, c, 95)
            c.forget()
            out.append(c)
        return out

    async def into(self, *cs):
        for c in cs:
            await c.expect(24623)
            c.send(24614)
        for c in cs:
            await c.expect(1020)
            await c.loaded()
            await c.expect(24615)

    async def test_window_and_queue(self):
        a = await self.player('Anna')
        a.send(24620)
        self.assertEqual((await a.expect(24621)).get('BBHI', 12), (0, 0, W.START, 0))
        a.send(24603)                                               # too low
        self.assertEqual((await a.expect(24611)).get('B', 12), 0)
        give_levels(self.srv, a, 95)
        a.send(24603)
        self.assertEqual((await a.expect(24611)).get('B', 12), 1)
        a.send(24620)
        self.assertEqual((await a.expect(24621)).get('B', 12), 1)
        a.send(24612)
        self.assertEqual((await a.expect(24613)).get('B', 12), 1)
        self.assertFalse(self.world.warsoul.queue)
        a.send(24502)
        self.assertRegex((await a.expect(24503)).cstr(12, 20), r'^\d{4}-\d\d-\d\d')

    async def test_two_rounds(self):
        a, b, c = await self.fighters('Anna', 'Bert', 'Cora')
        h = self.world.warsoul
        for x in (a, b):
            x.send(24603)
            await x.expect(24611)
        h.early = True
        await self.into(a, b)
        r = a.p.map.game
        self.assertEqual({r.side_of(a.p), r.side_of(b.p)}, {0, 1})
        q = await a.expect(24622)
        self.assertEqual((len(q), q.get('B', 12 + 0x72), q.get('B', 12 + 0x73 + 0x72)), (12 + 2 * 0x73, 1, 1))
        self.assertEqual((await a.expect(24631)).get('B', 0x24), 2)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))
        r.until = 0
        await a.expect(24624)
        self.assertTrue(self.world.combat.hostile(a.p, b.p))
        b.p.hp -= 50
        life = await a.expect(24627, lambda q: q.get('B', 12) == r.side_of(b.p) and q.get('I', 13) == b.p.hp)
        self.assertEqual(len(life), 17)
        side = r.side_of(a.p)
        self.world.combat.kill(a.p, b.p)
        for x in (a, b):
            self.assertEqual((await x.expect(24628)).get('BB', 12), (side, 1))
        b.send(18603, 'B', 1)                                        # the dead wait
        await b.quiet()
        self.assertTrue(b.p.dead)
        self.assertEqual(self.world.bags.count(a.p, W.COIN), 2)
        self.assertEqual([self.world.bags.count(a.p, i) for i in (W.DUEL_BADGE, W.DUEL_FIRST, W.DUEL_MEDAL)], [1, 1, 1])
        self.assertEqual((h.points(a.eid), h.points(b.eid), h.rank(a.eid)), (W.START + W.WIN_POINTS, W.START + W.LOSS_POINTS, 1))
        # the loser leaves, the winner gets the next team
        r.until = 0
        await b.expect(24619)
        await b.expect(1020)
        self.assertEqual((b.p.map_id, b.p.dead), (128, False))
        await a.expect(24626)
        c.send(24603)
        await c.expect(24611)
        h.early = True
        await self.into(c)
        self.assertEqual(len(r.teams), 2)
        await a.expect(1020)
        await a.loaded()
        r.until = 0
        await c.expect(24624)
        c.send(24618)                                                # gives up
        await c.expect(1020)
        won = await a.expect(24628)
        self.assertEqual(won.get('B', 13), 2)

    async def test_week_and_shop(self):
        a, b = await self.fighters('Anna', 'Bert')
        h = self.world.warsoul
        h.result(a.p, True)
        h.result(b.p, False)
        h.new_week()
        box = self.world.mail.box(a.eid)
        self.assertEqual(box[-1]['item']['id'], 44690)
        self.assertEqual(self.world.mail.box(b.eid)[-1]['item']['id'], 44691)
        self.assertEqual(h.ranking(), [])
        self.assertIn(100, a.p.titles)
        self.world.bags.give_new(a.p, 44690, 1)
        key = next(k for k, it in a.p.bags.items() if it['id'] == 44690)
        a.send(17002, 'BBI', *key, a.eid)
        await a.quiet()
        self.assertEqual(self.world.bags.count(a.p, W.COIN), 2 + W.STAR_COINS[44690])
        eid = await self.beside(a, W.KALEY)
        a.send(11504, 'IB', eid, 0)
        await a.quiet()
        cost, item, n = W.SHOP[0]
        W.swap(self.world, a.p, cost, item, n)
        self.assertEqual(self.world.bags.count(a.p, item), n)


if __name__ == '__main__':
    unittest.main()
