"""Ethereal Adornments: fortify, combine, evolve, alter, decompose, Radiance, Seals."""
import unittest
from unittest import mock

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi.data import DATA
from boi.systems import adornments as ad


class Adornments(ServerTest):
    async def ready(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 120)
        a.p.attrs[A.COINS] = 50_000_000
        return a, a.p, self.world.bags

    @staticmethod
    def guids(p, i):
        return [it['guid'] for it in p.bags.values() if it['id'] == i for _ in range(it['count'])]

    async def test_fortify(self):
        a, p, bags = await self.ready()
        bags.give_new(p, 43000, 1)
        g = self.guids(p, 43000)[0]
        it = lambda: bags.by_guid(p, g)[1]
        a.send(13564, 'QIB', g, 0, 0)                       # no stones
        await a.quiet()
        self.assertEqual(it().get('fortify', 0), 0)
        bags.give_new(p, 4942, 20)
        bags.give_new(p, 4950, 3)
        a.send(13564, 'QIB', g, 0, 0)                       # 100 %
        self.assertEqual((await a.expect(13565)).get('B', 12), ad.FORTIFIED)
        self.assertEqual((it()['fortify'], bags.count(p, 4942), p.attrs[A.COINS]), (1, 19, 50_000_000 - 10000))
        it()['fortify'] = 4
        with mock.patch.object(ad.random, 'random', lambda: .999):
            a.send(13564, 'QIB', g, 4, 1)
            await a.expect(13565)
            self.assertEqual((it()['fortify'], bags.count(p, 4950), bags.count(p, 4942)), (4, 2, 17))
            a.send(13564, 'QIB', g, 4, 0)
            await a.expect(13565)
            self.assertEqual(it()['fortify'], 3)
        key = bags.by_guid(p, g)[0]
        atk = p.attrs[A.ATK_MAX]
        a.send(13502, 'HHB', key[1], 0xFFFF, 1)
        self.assertEqual((await a.expect(1039)).get('B', 12), 22)
        self.assertAlmostEqual(p.attrs[A.ATK_MAX] - atk, 58 * 1.11, delta=30)      # +13 strength as well

    async def test_combine_evolve_decompose(self):
        a, p, bags = await self.ready()
        bags.give_new(p, 43000, 5)
        bags.by_guid(p, self.guids(p, 43000)[2])[1]['fortify'] = 7
        a.send(13560, '5QB', *self.guids(p, 43000), 0)
        self.assertEqual((await a.expect(13565)).get('B', 12), ad.COMBINED)
        it = next(i for i in p.bags.values() if i['id'] == 43004)
        self.assertEqual((it['fortify'], p.attrs[A.COINS]), (7, 50_000_000 - 80000))
        bags.give_new(p, 4942, 10)                           # stones combine as well, five from one stack
        a.send(13560, '5QB', *self.guids(p, 4942)[:5], 0)
        await a.expect(13565)
        self.assertEqual((bags.count(p, 4942), bags.count(p, 4944)), (5, 1))
        for i in range(5):                                   # Flawless ones keep their Radiance with the Glow of Athena
            bags.give_new(p, 43012, 1)
        g = self.guids(p, 43012)
        want = bags.by_guid(p, g[0])[1]['spirit']
        self.assertIn(want[0], (1, 2, 3, 4))
        bags.give_new(p, 2468, 1)
        a.send(13560, '5QB', *g, 1)
        await a.expect(13565)
        it = next(i for i in p.bags.values() if i['id'] == 43016)
        self.assertEqual((it['spirit'], bags.count(p, 2468)), (want, 0))
        for _ in range(9):
            bags.give_new(p, 43000, 1)
        g = self.guids(p, 43000)
        a.send(13562, 'QQ', g[0], g[1])                      # 100 of 750
        self.assertEqual((await a.expect(13565)).get('B', 12), ad.EVOLVED)
        self.assertEqual(bags.by_guid(p, g[0])[1]['growth'], 1333)
        for other in g[2:9]:
            a.send(13562, 'QQ', g[0], other)
        await a.quiet(.3)
        self.assertEqual(bags.by_guid(p, g[0])[1]['id'], 43024)
        a.send(13563, 'Q', g[0])
        await a.quiet()
        self.assertEqual((bags.by_guid(p, g[0])[1], bags.count(p, 4962)), (None, 4))

    async def test_radiance(self):
        a, p, bags = await self.ready()
        pieces = {18: 43012, 21: 43015}                      # weapon and pendant
        for slot, i in pieces.items():
            self.assertEqual(DATA.item(i).gear_slot, slot)
            bags.give_new(p, i, 1)
            next(x for x in p.bags.values() if x['id'] == i)['spirit'] = [3, ad.KINDS[slot][3], 100]
        g = self.guids(p, 43012)[0]
        bags.give_new(p, 4954, 3)
        a.send(13561, 'QB', g, 3, raw=bytes(8))
        self.assertEqual((await a.expect(13565)).get('B', 12), ad.ALTERED)
        it = bags.by_guid(p, g)[1]
        self.assertTrue(it['spirit'][:2] == [3, 1] and 130 <= it['spirit'][2] <= 235)
        self.assertEqual(bags.count(p, 4954), 2)
        self.assertIn(bytes([3, 1]) + it['spirit'][2].to_bytes(2, 'little'), [q for q in a.log if q.op == 17004][-1].raw)
        for slot, i in pieces.items():
            bags.equip(p, bags.by_guid(p, self.guids(p, i)[0])[0])
        self.assertEqual(ad.bonuses(p), [(A.HIT, 0, it['spirit'][2])])

    async def test_seal(self):
        a, p, bags = await self.ready()
        info = next(DATA.item(i) for i in ad.pieces() if DATA.item(i)._u('I', 0x1B8) and DATA.item(i).gear_slot == 18)
        bags.give(p, self.world.new_item(info.id))
        bags.give_new(p, 2517, 1)
        a.send(13519, 'HHI', 0, 1, 0)
        await a.quiet()
        self.assertEqual((p.bags[0, 0]['gems'], bags.count(p, 2517)), ([2517], 0))


if __name__ == '__main__':
    unittest.main()
