"""Vending stalls between two players."""
import struct
import unittest

from fake_client import A, ServerTest, give_levels
from boi import pets, stall


def stall_packet(c, title, goods=(), wanted=(), offered=()):
    b = bytearray(597)
    struct.pack_into('<20sB', b, 0x0C, title.encode(), 0)
    struct.pack_into('<BH', b, 0x61, len(goods), len(wanted))
    b[0x203] = len(offered)
    for i, (guid, n, price) in enumerate(goods):
        struct.pack_into('<BQBI', b, 0x64 + 18 * i, 0, guid, n, price)
    for i, (item, n, price) in enumerate(wanted):
        struct.pack_into('<BHII', b, 0x1CC + 11 * i, 0, n, item, price)
    for i, (guid, price) in enumerate(offered):
        struct.pack_into('<Q15sI', b, 0x204 + 27 * i, guid, b'', price)
    c.send(16702, '%ds' % (597 - 12), bytes(b[12:]))


class Stalls(ServerTest):
    async def pair(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        for c in (a, b):
            give_levels(self.srv, c, 30)
            c.p.attrs[A.COINS] = 10000
            self.world.teleport(c.p, stall.CITY, 208, 193)
        for c in (a, b):
            await c.expect(1020)
            c.send(1021, 'IH', 0, 0)
        await a.quiet(.8)
        self.assertEqual({a.p.map_id, b.p.map_id}, {stall.CITY})
        return a, b

    async def test_sell_and_buy(self):
        a, b = await self.pair()
        w = self.world
        w.bags.give_new(a.p, 6001, 10)
        w.bags.give_new(b.p, 1, 5)
        d = pets.make(next(iter(pets.kinds().values())), 5, 2)
        w.pets.add(a.p, d)
        guid = next(it['guid'] for it in a.p.bags.values() if it['id'] == 6001)
        stall_packet(a, 'Cheap', [(guid, 8, 100)], [(1, 4, 50)], [(d['guid'], 700)])
        self.assertEqual((await a.expect(16706)).get('H', 12), stall.OK)
        up = await b.expect(16707)
        self.assertEqual((up.get('I', 12), up.cstr(16)), (a.eid, 'Cheap'))
        b.send(16704, 'I', a.eid)
        s = await b.expect(16710)
        self.assertEqual((len(s), s.get('HIB', 12), s.get('I', 0x13 + 2), s.raw[0x13 + 6], s.get('I', 0xC7F)), (3421, (0, a.eid, 1), 6001, 8, 100))
        self.assertEqual((s.raw[0xCCF], s.get('Q', 0xCD0), s.get('I', 0xCD0 + 23), s.raw[0xD21], s.get('BHII', 0xD22)), (1, d['guid'], 700, 1, (0, 4, 1, 50)))
        b.send(16705, 'IBBQII', a.eid, 0, 3, guid, 0, 99)            # not the price asked
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.PRICE)
        b.send(16705, 'IBBQII', a.eid, 0, 9, guid, 0, 100)           # more than offered
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.NO_ITEM)
        b.send(16705, 'IBBQII', a.eid, 0, 3, guid, 0, 100)
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.OK)
        self.assertEqual((await a.expect(16712)).get('BQB', 12), (0, guid, 3))
        b.send(16705, 'IBBQII', a.eid, 1, 1, d['guid'], 0, 700)
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.OK)
        b.send(16715, 'IBBII', a.eid, 0, 4, 1, 50)
        self.assertEqual((await b.expect(16716)).get('H', 12), stall.OK)
        self.assertEqual((w.bags.count(a.p, 6001), w.bags.count(b.p, 6001), w.bags.count(a.p, 1), w.bags.count(b.p, 1)), (7, 3, 4, 1))
        self.assertEqual((a.p.attrs[A.COINS], b.p.attrs[A.COINS]), (10800, 9200))
        self.assertEqual((a.p.pets, b.p.pets), ([], [d]))
        a.send(16713, 'I', a.eid)
        r = (await a.expect(16714)).reader()
        self.assertEqual((r.u32(), r.u16(), r.u32(), r.string()), (a.eid, 3, b.eid, 'Ben'))
        b.send(16718, '')
        r = (await b.expect(16719)).reader()
        self.assertEqual((r.u16(), r.string(), r.string(), r.u32()), (1, 'Ann', 'Cheap', a.eid))
        a.send(16703, '')
        self.assertEqual((await b.expect(16709)).get('I', 12), a.eid)
        b.send(16705, 'IBBQII', a.eid, 0, 1, guid, 0, 100)
        self.assertEqual((await b.expect(16711, lambda p: p.get('H', 12) == stall.CLOSED)).get('H', 12), stall.CLOSED)

    async def test_vending_list(self):
        a, b = await self.pair()
        self.world.bags.give_new(a.p, 6001, 10)
        guid = next(iter(a.p.bags.values()))['guid']
        stall_packet(a, 'Far', [(guid, 10, 200)], [(1, 4, 50)])
        await a.expect(16706)
        self.world.teleport(b.p, 128, 92, 210)
        await b.expect(1020)
        b.send(1021, raw=bytes(6))
        await b.quiet(.3)
        b.send(16705, 'IBBQII', a.eid, 0, 5, guid, 0, 200)
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.TOO_FAR)
        a.send(16724, 'B', 1)
        b.send(16720, 'I', 0)
        r = (await b.expect(16721)).reader()
        self.assertEqual((r.u8(), r.u16(), r.string(), r.u32(), r.u8(), r.u64(), r.u8(), r.u32(), r.u32()), (0, 1, 'Ann', a.eid, 0, guid, 10, 200, 6001))
        b.send(16722, 'IBQ', a.eid, 0, guid)
        self.assertEqual((await b.expect(16723)).get('Q', 0x14), guid)
        b.send(16705, 'IBBQII', a.eid, 0, 5, guid, 0, 200)
        self.assertEqual((await b.expect(16711)).get('H', 12), stall.OK)
        self.assertEqual((a.p.attrs[A.COINS], b.p.attrs[A.COINS]), (10990, 9000))       # 1 % fee

    async def test_refusals(self):
        a, b = await self.pair()
        self.world.bags.give_new(a.p, 6001, 2)
        guid = next(iter(a.p.bags.values()))['guid']
        stall_packet(a, 'x', [(guid, 5, 10)])
        self.assertEqual((await a.expect(16706)).get('H', 12), stall.NO_ITEM)
        stall_packet(a, 'x', wanted=[(1, 100, 5000)])
        self.assertEqual((await a.expect(16706)).get('H', 12), stall.NO_MONEY)
        self.world.teleport(a.p, 128, 92, 210)
        await a.quiet(.3)
        stall_packet(a, 'x', [(guid, 1, 10)])
        self.assertEqual((await a.expect(16706)).get('H', 12), stall.NO_MAP)


if __name__ == '__main__':
    unittest.main()
