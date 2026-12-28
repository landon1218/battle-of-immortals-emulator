"""Durability and repair, double EXP time, and other small systems."""
import unittest

from fake_client import A, ServerTest, give_levels
from boi import mall, technology, wear
from boi.data import DATA


class Extras(ServerTest):
    async def test_wear_and_repair(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 20)
        sword = next(i for i in self.world.item_pool.by_level[15] if i.type == 1 and i.class_mask >> 1 & 1)
        bags.give_new(p, sword.id)
        a.send(13502, 'HHB', 0, 0xFFFF, 1)
        await a.expect(1039)
        await a.quiet()
        it, atk = p.equipment[0], p.attrs[A.ATK_MAX]
        full = it['durability']
        a.forget()
        for _ in range(30):
            self.world.emit('blow', p, p, 0)
        await a.expect(1039)
        self.assertEqual(it['durability'], full - 30 * wear.WEAR)
        it['durability'] = 100
        cost = (full // 100 - 1) * sword._u('I', 0xBC) // (full // 100)
        self.assertEqual(wear.price(it), cost)
        wear.wear(self.world, p, 0, 100)
        self.assertLess(p.attrs[A.ATK_MAX], atk)                       # broken
        p.attrs[A.COINS] = 0
        a.send(13511, 'BH', 1, 0xFFFF)
        await a.quiet()
        self.assertEqual(it['durability'], 0)
        p.attrs[A.COINS] = cost + sword._u('I', 0xBC) + 5
        a.send(13511, 'BH', 1, 0xFFFF)
        await a.quiet()
        self.assertEqual((it['durability'], p.attrs[A.ATK_MAX]), (full, atk))
        self.assertEqual(p.attrs[A.COINS], cost + 5)

    async def test_double_exp(self):
        a = await self.player('Ann')
        await a.quiet()
        a.forget()
        a.send(11019, 'BB', 1, 0)
        self.assertEqual((await a.expect(11020)).get('HIII', 12), (0, 1, 0, 18000))
        self.world.bags.give_new(a.p, 64401)
        a.send(17002, 'BBI', 0, 0, 0)
        self.assertEqual((await a.expect(11020)).get('HIII', 12), (0, 1, 3600, 18000))
        a.send(11019, 'BB', 0, 1)
        self.assertEqual((await a.expect(11020)).get('HI', 12), (0, 0))
        a.p.vars['double'].update(free=0, extra=.1)
        self.assertEqual((await a.expect(11020)).get('HIII', 12), (0, 3, 0, 0))
        self.assertFalse(a.p.vars['double']['on'])

    async def test_rankings(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        give_levels(self.srv, b, 12)
        a.send(20502, 'H', 1)
        r = (await a.expect(20503)).reader()
        self.assertEqual((r.u16(), r.u16()), (1, 2))
        self.assertEqual((r.u32(), r.u16(), r.string(), r.u16(), r.u32()), (b.eid, 0, 'Ben', 0, 12))
        self.assertEqual((r.u32(), r.u16(), r.string(), r.u16(), r.u32()), (a.eid, 1, 'Ann', 0, 1))
        a.send(20502, 'H', 0x12)                                       # Slayers only
        r = (await a.expect(20503)).reader()
        self.assertEqual((r.u16(), r.u16(), r.u32()), (0x12, 1, b.eid))
        a.send(20502, 'H', 200)
        self.assertEqual((await a.expect(17564)).get('H', 12), 0)

    async def test_mall(self):
        a = await self.player('Ann')
        a.send(16802, '')
        r = (await a.expect(16804)).reader()
        self.assertEqual(r.u32(), len(mall.offers()))
        o = next(o for o in mall.offers().values() if o.item.name == 'Major Fortify Crystal')
        a.p.attrs[A.ZEN] = o.cost * 2 + 1
        a.send(16803, 'IHI', o.slot, 3, o.cost)                       # too expensive
        a.send(16803, 'IHI', o.slot, 2, o.cost)
        self.assertEqual((await a.expect(23503)).get('II', 12), (0, 1))
        self.assertEqual(self.world.bags.count(a.p, o.item.id), 2)

    async def test_technology_and_crafting(self):
        a = await self.player('Ann')
        p = a.p
        a.send(18502, '')
        self.assertEqual((await a.expect(18503)).get('II', 12), (0, technology.BASE_POINTS))
        t = technology.state(p)
        t['points'] = 1000
        a.send(18508, 'H', 9929)                                      # character level 1 is too low
        self.assertEqual((await a.expect(18509)).get('B', 14), 0)
        give_levels(self.srv, a, 40)
        p.attrs[A.COINS] = 100000
        a.send(18508, 'H', 9905)
        self.assertEqual((await a.expect(18509)).get('B', 14), 1)
        t['up'][0][1] = 0                                             # time is over
        self.assertEqual((await a.expect(18507)).get('B', 12), 0)
        self.assertEqual(technology.level(t, 9905), 2)
        a.send(18508, 'H', 9929)
        await a.expect(18509)
        a.send(18518, 'H', 9929)                                      # cancelled: all comes back
        await a.expect(18507)
        self.assertEqual(int(t['points']), 1000 - technology.skills()[9905].levels[1][2])
        a.send(18513, 'B', 2)
        self.assertEqual((await a.expect(18514)).get('BB', 12), (2, 1))
        a.send(18513, 'B', 3)                                         # only one craft
        self.assertEqual((await a.expect(18514)).get('BB', 12), (3, 0))
        r = technology.recipes()[17000]                               # 10 Copper Ore -> 2 Copper Chunk
        a.send(17008, 'HHB', 17000, 2, 0)
        self.assertEqual((await a.expect(17009)).get('HHB', 12), (technology.FAILED, 17000, 1))
        self.world.bags.give_new(p, r.materials[0][0], 25)
        a.send(17008, 'HHB', 17000, 2, 0)
        self.assertEqual((await a.expect(17009, timeout=3)).get('HHB', 12), (0, 17000, 0))
        self.assertEqual((await a.expect(17009, timeout=3)).get('HHB', 12), (0, 17000, 1))
        self.assertEqual((self.world.bags.count(p, 4041), self.world.bags.count(p, r.materials[0][0])), (4, 5))

    async def test_ping(self):
        a = await self.player('Ann')
        a.send(1295, '')
        await a.expect(1296)


if __name__ == '__main__':
    unittest.main()
