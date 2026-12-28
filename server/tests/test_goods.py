"""Fortifying, gems, merging, mail, stash coins, bag size."""
import struct
import unittest

from fake_client import A, ServerTest, give_levels
from boi import forge
from boi.data import DATA
from boi.wire import Writer


class Goods(ServerTest):
    async def test_fortify(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 20)
        sword = next(i for i in self.world.item_pool.by_level[15] if i.type == 1 and i.class_mask >> 1 & 1)
        bags.give_new(p, sword.id)
        bags.give_new(p, 1, 9)
        await a.quiet()
        guid = p.bags[0, 0]['guid']
        self.assertEqual((forge.fortify_rate(0, (2, 0, 0)), forge.fortify_fee(0, 0), forge.fortify_rate(10, (0, 0, 6))), (100, 100, 64))
        a.send(13506, 'Q3H3B', guid, 1, 0, 0, 0, 1, 1)
        self.assertEqual((await a.expect(13507)).get('BB', 12), (1, 0))
        self.assertEqual((p.bags[0, 0]['fortify'], bags.count(p, 1)), (1, 8))
        a.send(13502, 'HHB', 0, 0xFFFF, 1)
        await a.expect(1039)
        a.send(13506, 'Q3H3B', guid, 6, 0, 0, 0, 2, 1)                 # sqrt(60) of 6 = 100 %
        worn = (await a.expect(1039)).raw[0x0D:]
        await a.expect(13507)
        self.assertEqual((worn[0x66], struct.unpack_from('<Q', worn, 7)[0]), (2, guid))

    async def test_gems(self):
        a = await self.player('Ann')
        p, bags = a.p, self.world.bags
        self.assertEqual(forge.gem_effect(5141), [(A.ICE_ATK, 0, 12)])
        self.assertTrue(sum(bool(forge.gem_effect(i.id)) for i in DATA.item_infos.values() if i.type == 11) > 500)
        give_levels(self.srv, a, 20)
        sword = next(i for i in self.world.item_pool.by_level[15] if i.type == 1 and i.class_mask >> 1 & 1)
        bags.give(p, self.world.new_item(sword.id, 1, gems=[None]))
        bags.give_new(p, 5141, 6)
        a.send(13519, 'HHI', 1, 0, 0)
        await a.quiet()
        self.assertEqual((p.bags[0, 0]['gems'], bags.count(p, 5141)), ([5141], 5))
        a.send(13502, 'HHB', 0, 0xFFFF, 1)
        await a.expect(1039)
        await a.quiet()
        self.assertEqual(p.attrs[A.ICE_ATK], 14 if 0 in p.equipment[0].get('perfect', ()) else 12)
        gems = lambda: [it['guid'] for it in p.bags.values() if it['id'] == 5141][:5]
        a.send(13526, '6Q', *gems(), 0)                                # no talisman
        await a.quiet()
        self.assertEqual((bags.count(p, 5141), bags.count(p, 5142)), (5, 0))
        bags.give_new(p, 2126, 3)
        charm = next(it['guid'] for it in p.bags.values() if it['id'] == 2126)
        a.send(13526, '6Q', *gems(), charm)
        await a.quiet()
        self.assertEqual((bags.count(p, 5141), bags.count(p, 5142), bags.count(p, 2126)), (0, 1, 2))
        bags.give_new(p, 5141, 5)
        a.send(13526, '6Q', *[it['guid'] for it in p.bags.values() if it['id'] == 5141], charm)
        await a.quiet()
        self.assertEqual((bags.count(p, 5141), bags.count(p, 5142), bags.count(p, 2126)), (0, 2, 1))
        bags.give_new(p, 5142, 1)
        a.send(13526, '6Q', *[it['guid'] for it in p.bags.values() if it['id'] == 5142], 0, 0, charm)                # a level 1 talisman is too weak for level 2 gems
        await a.quiet()
        self.assertEqual((bags.count(p, 5142), bags.count(p, 2126)), (3, 1))

    async def test_mail(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        self.world.bags.give_new(a.p, 6001, 7)
        await a.quiet()
        w = Writer(20302, a.eid).string('Ben').raw(bytes(16)).u16(0x66).string('').string('Hi').string('For you').u8(0).u32(300).u32(0).u32(0).u64(a.bags[0, 0][2])
        a.writer.write(a.tx.encode(w.u16(0x2F52).raw(bytes(0x9F)).u8(0).build()))
        self.assertEqual((await a.expect(20312)).get('B', 12), 1)
        r = (await b.expect(20308)).reader()
        mid = r.u32()
        r.raw_bytes(14)
        self.assertEqual((r.string(), r.string(), r.string()), ('Ann', 'Hi', 'For you'))
        self.assertEqual((self.world.bags.count(a.p, 6001), a.p.attrs[A.COINS]), (0, 650))
        b.send(20305, 'IB', mid, 5)
        await b.expect(20310)
        self.assertEqual((self.world.bags.count(b.p, 6001), b.p.attrs[A.COINS]), (7, 1300))
        b.send(20305, 'IB', mid, 5)
        b.send(20303, 'I', mid)
        await b.expect(20309)
        self.assertEqual(b.p.attrs[A.COINS], 1300)

    async def test_stash_coins_and_bag_size(self):
        a = await self.player('Ann')
        a.send(1265, 'I', 400)
        self.assertEqual((await a.expect(1266)).get('HII', 12), (0, 600, 400))
        a.send(1267, 'I', 500)
        self.assertEqual((await a.expect(1268)).get('H', 12), 1)
        a.send(1267, 'I', 400)
        self.assertEqual((await a.expect(1268)).get('HII', 12), (0, 1000, 0))
        self.world.bags.give_new(a.p, 69)
        a.send(1287, 'B', 0)
        self.assertEqual((await a.expect(1288)).get('HBB', 12), (0, 0, 25))


if __name__ == '__main__':
    unittest.main()
