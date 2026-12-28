"""Chat, parties, friends, trading, duels."""
import struct
import unittest

from fake_client import A, ServerTest, give_levels
from boi.social import MEMBER_SIZE


def say(c, kind, text, target=''):
    from boi.wire import Writer
    w = Writer(12002, c.eid).u8(kind).u32(0).u32(0).string(target).string('').raw(bytes(10)).string(text).raw(bytes(2)).u16(0).u16(0).u8(0).u8(0)
    c.writer.write(c.tx.encode(w.build()))


def heard(p):
    r = p.reader()
    kind, _, eid, target, sender = r.u8(), r.u32(), r.u32(), r.string(), r.string()
    r.raw_bytes(10)
    shown = r.string()
    return kind, sender, shown.split('[/url]:', 1)[1] if sender else shown


class Social(ServerTest):
    async def pair(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        await a.quiet(.7)
        a.forget(), b.forget()
        return a, b

    async def test_chat(self):
        a, b = await self.pair()
        say(a, 0, 'hello')
        self.assertEqual(heard(await b.expect(12002)), (0, 'Ann', 'hello'))
        say(b, 4, 'psst', 'Ann')
        await a.expect(12002)                                          # her own nearby line
        self.assertEqual(heard(await a.expect(12002)), (4, 'Ben', 'psst'))
        say(a, 6, 'world')
        self.assertEqual(heard(await b.expect(12002, lambda p: heard(p)[0] == 6)), (6, 'Ann', 'world'))

    async def test_gm_commands_need_gm(self):
        a, b = await self.pair()
        say(a, 0, '.coins 500')
        self.assertEqual(heard(await b.expect(12002))[2], '.coins 500')
        a.p.gm = 1
        say(a, 0, '.coins 500')
        say(a, 0, '.level 40')
        say(a, 0, '.item 6001 3')
        say(a, 0, '.skills')
        say(a, 0, '.nonsense')
        await a.quiet(.3)
        self.assertEqual((a.p.attrs[A.COINS], a.p.level, self.world.bags.count(a.p, 6001)), (1500, 40, 3))
        self.assertGreater(len(a.p.skills), 8)
        self.assertEqual(b.got(12002), [])

    async def test_whisper_and_inspect(self):
        a, b = await self.pair()
        say(a, 4, 'Ben hello there', '/p')
        self.assertEqual(heard(await b.expect(12002))[2], 'hello there')
        a.send(13527, 'I', b.eid)
        seen = await a.expect(13528)
        self.assertEqual(seen.get('IBH', 0x0C), (b.eid, b.p.sex, b.p.profession))

    async def test_party(self):
        a, b = await self.pair()
        a.send(10008, 'I', b.eid)
        inv = await b.expect(10008)
        self.assertEqual((len(inv), inv.get('I', 12), inv.cstr(0x10, 15)), (0x435, a.eid, 'Ann'))
        b.send(10009, 'IBH', a.eid, 1, 0)
        info = await b.expect(10026)
        self.assertEqual((info.get('I', 12), info.raw[0x42]), (a.eid, 2))
        self.assertEqual(len(info), 0x43 + 2 * MEMBER_SIZE)
        joined = await a.expect(10010)
        self.assertEqual(joined.cstr(0x13, 15), 'Ben')
        say(b, 3, 'team talk')
        self.assertEqual(heard(await a.expect(12002))[2], 'team talk')
        a.send(10015, 'I', b.eid)
        self.assertEqual((await b.expect(10016)).get('I', 12), b.eid)
        b.send(10013, 'I', a.eid)
        self.assertEqual((await a.expect(10014)).get('I', 12), a.eid)
        self.assertIsNone(a.p.team)
        b.send(10011, 'I', b.eid)
        await b.expect(10005)

    async def test_party_shares_experience(self):
        a, b = await self.pair()
        a.send(10008, 'I', b.eid)
        await b.expect(10008)
        b.send(10009, 'IBH', a.eid, 1, 0)
        await b.expect(10026)
        mo = next(m for m in a.p.map.monsters.values() if m.row.fights)
        a.p.x, a.p.y = b.p.x, b.p.y = mo.x, mo.y
        mo.hate = {a.eid: 10}
        self.world.combat.kill(a.p, mo)
        await b.expect(11023)

    async def test_friends(self):
        a, b = await self.pair()
        a.send(10502, 'HIHBBI15s', 1, 0, 1, 0, 1, 0, b'Ben')
        q = await b.expect(10502)
        self.assertEqual((q.eid, q.cstr(0x1A, 15)), (a.eid, 'Ann'))
        b.send(10503, 'IHIHBBIII15s', 1, 0, a.eid, 0, 0, 0, 0, 0, 0, b'Ann')
        self.assertEqual((await a.expect(10508)).cstr(0x23, 15), 'Ben')
        await b.expect(10508)
        b.close()
        off = await a.expect(10508)
        self.assertEqual(off.get('H', 0x1E), 0)
        a.send(10504, 'IH', b.eid, 1)
        await a.expect(10505)
        self.assertEqual(a.p.friends, {})

    async def trade(self, a, b, a_items=(), a_coins=0, b_coins=0):
        a.send(16502, 'I', b.eid)
        await b.expect(16507)
        b.send(16503, 'HI', 1, a.eid)
        self.assertEqual((await a.expect(16508)).get('H', 12), 1)
        for c, its, coins in ((a, a_items, a_coins), (b, (), b_coins)):
            body = bytes([len(its)]) + b''.join(struct.pack('<BQB', 0, g, n) for g, n in its).ljust(60, b'\0') + bytes(25) + struct.pack('<I', coins)
            self.assertEqual(len(body), 0x5A)
            c.send(16504, raw=body)
            await c.expect(16509)
        a.send(16506)
        b.send(16506)

    async def test_trade(self):
        a, b = await self.pair()
        self.world.bags.give_new(a.p, 6001, 10)
        await a.quiet()
        await self.trade(a, b, [(a.bags[0, 0][2], 4)], 100, 250)
        self.assertEqual((await a.expect(16513)).get('H', 12), 0)
        self.assertEqual((a.p.attrs[A.COINS], b.p.attrs[A.COINS]), (1150, 850))
        self.assertEqual((self.world.bags.count(a.p, 6001), self.world.bags.count(b.p, 6001)), (6, 4))
        offer = [p for p in b.log if p.op == 16510][-1]
        self.assertEqual((len(offer), offer.get('I', 0x0F), offer.raw[0x13]), (0x411, 6001, 4))

    async def test_duel(self):
        a, b = await self.pair()
        a.send(17606, 'I', b.eid)
        await b.expect(17606)
        b.send(17607, 'IB', a.eid, 0)
        await a.expect(17608)
        self.assertTrue(self.world.combat.hostile(a.p, b.p))
        b.p.hp = 2
        b.p.x, b.p.y = a.p.x, a.p.y
        a.send(11011, 'IH', b.eid, 2)
        self.assertEqual((await a.expect(17609, timeout=8)).get('II', 12), (a.eid, b.eid))
        self.assertEqual(b.got(1145), [])
        self.assertFalse(b.p.dead)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))


if __name__ == '__main__':
    unittest.main()
