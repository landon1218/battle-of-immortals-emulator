"""Deity ranks, the star panel, Asteroids."""
import unittest

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi.data import DATA
from boi.systems import cosmos


class Cosmos(ServerTest):
    async def test_deity(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 100)
        for i, n in ((12260, 1), (44139, 1), (59130, 1), (12724, 1)):
            bags.give_new(p, i, n)
        await a.quiet()
        slot = lambda i: next(k[1] for k, it in p.bags.items() if it['id'] == i)
        a.send(17002, 'BBI', 0, slot(44139), 0)              # not a Demigod yet
        await a.quiet()
        self.assertEqual(bags.count(p, 44139), 1)
        a.send(17002, 'BBI', 0, slot(12260), 0)
        await a.quiet()
        self.assertIn(21, p.titles)
        self.assertEqual((await a.expect(23804)).get('BBB', 12), (1, 1, 1))
        a.send(11036)                                       # no Deity
        self.assertEqual((await a.expect(11037)).get('B', 12), 0)
        a.send(17002, 'BBI', 0, slot(44139), 0)
        await a.quiet()
        self.assertEqual((a.attrs[96], a.attrs[98], a.attrs[101]), (50000, 67196, 33598))
        a.send(11036)
        self.assertEqual((await a.expect(11037)).get('BBH', 12), (1, 0, 69))
        await a.quiet()
        self.assertEqual((a.attrs[95], a.attrs[96], bags.count(p, 12724), 69 in p.titles), (1, 50000 - 33598, 0, True))

    async def test_panel(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 120)
        cosmos.become_demigod(self.world, p)
        p.attrs[A.EXP], p.attrs[A.COINS] = 50_000_000, 5_000_000
        a.send(23802)
        self.assertEqual((await a.expect(23803)).get('B', 12), 2)
        self.assertEqual((await a.expect(23813)).get('B', 12), 2)
        self.assertEqual(p.attrs[A.EXP], 50_000_000 - 1125000)
        cosmos.state(p)['panel'] = 12
        a.send(23805, 'BHB', 1, 3, 0)                       # needs panel level 25 and skill 2
        self.assertEqual((await a.expect(23806)).get('B', 12), 0)
        for skill in (1, 2):
            a.send(23805, 'BHB', 1, skill, 0)
            self.assertEqual((await a.expect(23806)).get('BBHB', 12), (1, 1, skill, 1))
        self.assertEqual((await a.expect(23813)).get('B', 12), 10)
        before = p.attrs[A.MAGIC_DEF]
        bags.give_new(p, 5628, 1)
        a.send(23807, 'HBI', 5628, 1, 2)
        self.assertEqual((await a.expect(23808)).get('HBBIB', 12), (5628, 1, 1, 2, 3))
        await a.quiet()
        self.assertGreater(p.attrs[A.MAGIC_DEF], before + 80)
        self.assertEqual(p.attrs[A.CRIT_ODDS_SUB], 12)
        a.send(23809, 'BI', 1, 2)
        self.assertEqual((await a.expect(23810)).get('BIB', 12), (1, 2, 1))
        await a.quiet()
        self.assertEqual((bags.count(p, 5628), p.attrs[A.MAGIC_DEF]), (1, before))

    async def test_asteroids(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        p.attrs[A.COINS] = 100000
        guid = lambda i: [it['guid'] for it in p.bags.values() if it['id'] == i]
        bags.give_new(p, 5004, 1)
        a.send(13553, 'QB', guid(5004)[0], 0)
        self.assertEqual((await a.expect(13554)).get('B', 12), 0)
        bags.give_new(p, 2486, 1)
        a.send(13553, 'QB', guid(5004)[0], 0)
        self.assertEqual((await a.expect(13554)).get('B', 12), 1)
        self.assertEqual([bags.count(p, i) for i in (5004, 2486, 5627)], [0, 0, 1])
        bags.give_new(p, 5627, 4)
        bags.give_new(p, 2489, 1)
        a.send(13555, '6Q', *guid(5627), guid(2489)[0])
        self.assertEqual((await a.expect(13556)).get('II', 12), (5628, 1))
        self.assertEqual([bags.count(p, i) for i in (5627, 2489, 5628)], [0, 0, 1])

    async def test_tables(self):
        rows = cosmos.star_skills()
        for prof in range(1, 7):
            for ids in cosmos.branches(prof).values():
                self.assertTrue(all((i, l) in rows for i in ids for l in range(1, 6)))
        self.assertTrue(all(DATA.item(g) for r in rows.values() for g in r['gems']))


if __name__ == '__main__':
    unittest.main()
