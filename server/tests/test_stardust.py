"""Stardust slots, imbuing, starwords, merging."""
import unittest
from unittest import mock

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi.data import DATA
from boi.systems import stardust


def soul_helm(p):
    return next(i for i in DATA.item_infos.values() if stardust.is_soul(i) and i.gear_slot == 2 and i.level >= 60 and i.class_mask >> p.profession & 1 and i.sex in (0, 2, 255))


class Stardust(ServerTest):
    async def test_slots_and_starword(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 100)
        p.attrs[A.COINS] = 10_000_000
        helm = soul_helm(p)
        bags.give(p, self.world.new_item(helm.id))
        guid = lambda i: next(it['guid'] for it in p.bags.values() if it['id'] == i)
        g = guid(helm.id)
        bags.give_new(p, 2441, 5)                          # square wands
        bags.give_new(p, 2442, 1)
        for i in (53000, 53003, 53006, 53301, 2456, 2449):
            bags.give_new(p, i, 2)
        a.send(13533, 'BQQQ', 3, g, 0, guid(2441), raw=bytes(8))
        self.assertEqual((await a.expect(13533)).get('BIH', 12), (3, stardust.OPEN_COST, stardust.OPEN_CHANCE * 100))
        a.send(13536, 'QQB', g, guid(2442), 0)            # a triangle wand does not work on a helm
        await a.quiet()
        self.assertEqual(bags.count(p, 2442), 1)
        it = lambda: next(i for i in p.bags.values() if i['id'] == helm.id)
        with mock.patch.object(stardust.random, 'random', lambda: 0.0):
            for slot in range(3):
                a.send(13536, 'QQB', g, guid(2441), slot)
            await a.quiet()
        self.assertEqual([s[0] for s in it()['stars']], [2, 2, 2, 0])
        a.send(13537, '3QB', g, guid(53000), guid(2456), 0)   # with a Stardust Charm: the highest value
        a.send(13537, '3QB', g, guid(53003), 0, 1)
        a.send(13539, 'QQ', g, guid(53301))
        await a.quiet()
        self.assertEqual((it()['stars'][0], it()['word'], it()['word_on']), ([2, 53000, 250], 53301, 0))
        self.assertTrue(75 <= it()['stars'][1][2] <= 250)
        a.send(13537, '3QB', g, guid(53006), 0, 2)
        await a.quiet()
        self.assertEqual(it()['word_on'], 1)
        raw = [q for q in a.log if q.op == 17004][-1].raw
        self.assertIn(b'\x02' + (53000).to_bytes(4, 'little') + (250).to_bytes(2, 'little') + b'\x02' + (53003).to_bytes(4, 'little'), raw)
        self.assertIn(b'\x01' + (53301).to_bytes(4, 'little') + (50000).to_bytes(2, 'little'), raw)
        hp, magic = p.attrs[A.MAX_HP], p.attrs[A.MAGIC_ATK]
        key = next(k for k, i in p.bags.items() if i['id'] == helm.id)
        a.send(13502, 'HHB', key[1], 0xFFFF, 1)
        await a.expect(1039)
        self.assertGreaterEqual(p.attrs[A.MAX_HP] - hp, 250)
        full = p.attrs[A.ATK_MAX]
        a.send(13559, 'B', 1)                              # charge bonus off: 15 instead of 30
        self.assertEqual((await a.expect(13559)).get('B', 12), 1)
        await a.quiet()
        self.assertAlmostEqual(full - p.attrs[A.ATK_MAX], 15, delta=2)
        p.equipment[2]['charge'] = 10000
        a.send(13540, 'QQ', g, guid(2449))
        await a.quiet()
        self.assertEqual(p.equipment[2]['charge'], 35000)
        a.send(13549, 'QB', g, 0)
        await a.quiet()
        self.assertEqual((p.equipment[2]['stars'][0], p.equipment[2]['word_on']), ([2, 0, 0], 0))

    async def test_merge(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        p.attrs[A.COINS] = 1_000_000
        bags.give_new(p, 53000, 8)
        bags.give_new(p, 2446, 1)
        a.send(13541, 'IIQQQ', 53000, 0, 5, 0, 0)          # no merge stone
        await a.quiet()
        self.assertEqual(bags.count(p, 53000), 8)
        bags.give_new(p, 2445, 2)
        cat = next(it['guid'] for it in p.bags.values() if it['id'] == 2446)
        a.send(13533, 'BIBQ', 4, 53000, 5, cat, raw=bytes(19))
        self.assertEqual((await a.expect(13533)).get('BIH', 12), (4, 5000, 10000))
        a.send(13541, 'IIQQQ', 53000, 0, 5, 0, cat)        # 75 % + 25 %
        await a.quiet()
        self.assertEqual([bags.count(p, i) for i in (53000, 53001, 2445, 2446)], [3, 1, 1, 0])

    async def test_every_record(self):
        for i in DATA.item_infos.values():
            if i.type == 20:
                shape, kind, _, _, low, high = stardust.dust(i.id)
                self.assertTrue(shape in stardust.SHAPES and 0 < low <= high, i.name)
        words = [stardust.word(i.id) for i in DATA.item_infos.values() if i.type == 21]
        self.assertGreater(sum(bool(w['slots'] and w['mods'] and w['needs'] and all(map(stardust.dust, w['needs']))) for w in words), 70)


if __name__ == '__main__':
    unittest.main()
