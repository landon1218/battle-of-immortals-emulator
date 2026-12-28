"""Friend groups and notes, marriage, tutorship, party extras, safety, personal info."""
import hashlib
import struct
import time
import unittest

from fake_client import A, ServerTest, give_levels
from boi.social import DISCIPLE, FRIEND, MASTER, SPOUSE


def name15(s):
    return s.encode().ljust(15, b'\0')


class Extras(ServerTest):
    async def pair(self, la=60, lb=60):
        a, b = await self.player('Ann'), await self.player('Ben', 3, 1)
        await a.quiet(.7)
        give_levels(self.srv, a, la), give_levels(self.srv, b, lb)
        a.forget(), b.forget()
        return a, b

    def befriend(self, a, b, amity=0):
        f = self.world.friends
        f.set(a.p, b.eid, FRIEND), f.set(b.p, a.eid, FRIEND)
        if amity:
            f.add_amity(a.eid, b.eid, amity)

    async def party(self, a, b):
        a.send(10008, 'I', b.eid)
        await b.expect(10008)
        b.send(10009, 'IBH', a.eid, 1, 0)
        await b.expect(10026)
        await a.expect(10010)

    async def npc(self, npc_id, *clients):
        for c in clients:
            eid = await self.beside(c, npc_id)
        await clients[0].quiet(.7)
        return eid

    async def test_friend_details(self):
        a, b = await self.pair()
        self.befriend(a, b, 120)
        a.forget()
        a.send(10511, 'IB', b.eid, 2)
        self.assertEqual((await a.expect(10508, lambda p: p.get('B', 0x20) == 2)).get('I', 0x1A), 120)
        a.send(11033, raw=name15('Ben') + name15('nice one'))
        self.assertEqual((await a.expect(10508)).cstr(0x47, 15), 'nice one')
        b.send(11032, raw=b'hunting today'.ljust(21, b'\0'))
        p = await a.expect(10508)
        self.assertEqual((p.cstr(0x32, 21), p.get('BB', 0x14)), ('hunting today', (3, 1)))
        a.send(10514, 'BiI', 0, -1, b.eid)
        p = await a.expect(10515)
        self.assertEqual((p.get('II', 0x0C), p.cstr(0x23, 21)), ((b.eid, b.p.map_id), 'hunting today'))
        a.send(11034, 'B', 1, raw=b'Ben'.ljust(14, b'\0') + b'\0')
        self.assertEqual((await b.expect(11035)).cstr(0x0D, 15), 'Ann')
        a.send(10509)
        self.assertEqual((await a.expect(10510)).get('BHI', 0x0C), (1, FRIEND, b.eid))

    async def test_enemy(self):
        a, b = await self.pair()
        self.world.events.player_killed(b.p, a.p)
        self.assertEqual((await a.expect(10508)).get('IH', 0x0C), (b.eid, 2))
        a.send(10533, 'I', b.eid)
        self.assertEqual((await a.expect(10534)).get('IB', 0x0C), (b.eid, 1))

    async def test_wedding_and_divorce(self):
        a, b = await self.pair()
        self.befriend(a, b, 10000)
        await self.party(a, b)
        eid = await self.npc(1975, a, b)
        a.send(10537, 'BI', 1, eid)
        await a.quiet()
        self.assertFalse(b.got(10543))                                 # no Seed of Love
        self.world.bags.give_new(a.p, 52100)
        a.send(10537, 'BI', 1, eid)
        token = (await b.expect(10543)).get('B', 0x0C)
        b.forget()
        b.send(10544, 'BB', 7, token)
        r = (await b.expect(10555)).reader()
        self.assertEqual(r.string(), 'Ann')
        self.assertLess(abs(r.u64() - time.time()), 5)
        self.assertEqual((r.u8(), r.u32(), r.u8(), r.u32(), r.u32()), (1, 0, 1, 0, 10000))
        self.assertFalse(self.world.bags.count(a.p, 52100))
        self.assertEqual(self.world.friends.bits(a.p, b.eid), FRIEND | SPOUSE)
        self.assertIn(8495, a.p.skills)
        self.assertIn(65, b.p.titles)
        a.forget()
        a.send(14004, 'HB', 65, 0)
        self.assertEqual((await b.expect(14005)).cstr(0x13, 40), "Ben's Husband")
        # couple skills by minutes together
        self.world.marriages.of[a.eid]['bliss'] = 200000
        self.world.marriages.skills(a.p)
        hp = a.p.max_hp
        self.assertLessEqual({8492, 8493, 8494}, set(a.p.skills))
        await self.go(b, 100, 100, 128)
        a.send(11002, 'IIH', a.eid, 0, 8493, raw=struct.pack('<2f', 0, 0) + bytes(4))
        await a.expect(1020, timeout=12)
        self.assertEqual(a.p.map_id, 128)
        await a.loaded()
        eid = await self.npc(1975, a, b)
        a.p.attrs[A.COINS] = 100000
        first = len(self.world.quests.offers(a.p, 1975)) + self.world.shops.functions(a.p.map.npcs[eid]).index(50) + 1
        a.send(10545, 'IBBI', eid, first, 1, 0)
        await b.expect(10546)
        b.send(10547, 'BBI', 9, 1, 0)
        await a.expect(10508, lambda p: p.get('H', 0x10) == FRIEND)
        self.assertEqual((a.p.attrs[A.COINS], a.p.title, 8494 in a.p.skills), (0, 0, False))
        self.assertLess(a.p.max_hp, hp)

    async def test_garden(self):
        a, b = await self.pair()
        c = await self.player('Cid')
        self.befriend(a, b, 10000)
        await self.party(a, b)
        eid = await self.npc(1972, a, b)
        self.world.bags.give_new(a.p, 52010)
        a.send(10535, 'BI', 1, eid)
        r = (await a.expect(10536)).reader()
        r.u64()
        self.assertEqual(r.u16(), 1)
        start = r.u64()
        a.send(10539, 'B', 1, raw=b'abc\0\0\0' + struct.pack('<QI', start, eid))
        self.assertEqual((await a.expect(10540)).get('B', 0x0C), 0)
        r = (await a.expect(10549)).reader()
        r.u64()
        self.assertEqual((r.u16(), r.u8(), r.u64()), (1, 2, start))
        self.assertFalse(self.world.bags.count(a.p, 52010))
        a.send(10552)
        self.assertEqual((await a.expect(10553)).get('BBQ', 0x0C), (1, 2, start))
        a.send(10550, 'IBQ', eid, 1, start, raw=b'xyz\0\0\0')
        self.assertEqual((await a.expect(10551)).get('B', 0x0C), 13)
        self.world.marriages.bookings[0]['start'] = int(time.time()) - 5
        eid = await self.npc(1972, c)
        c.send(10541, raw=bytes(6) + struct.pack('<BI', 2, eid))
        self.assertEqual((await c.expect(10542)).get('B', 0x0C), 6)
        c.send(10541, raw=b'xyz\0\0\0' + struct.pack('<BI', 2, eid))
        await c.expect(1020)
        self.assertEqual(c.p.map_id, 208)
        await c.loaded()
        self.world.bags.give_new(c.p, 52001)
        key = next(k for k, i in c.p.bags.items() if i['id'] == 52001)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.8)
        self.assertEqual(sum(m.monster_id == 52040 for m in c.p.map.monsters.values()), 6)
        mo = next(m for m in c.p.map.monsters.values() if m.monster_id == 52040)
        self.world.events.monster_killed(c.p, mo, {c.p: 1})
        self.assertTrue(self.world.bags.count(c.p, 6801))

    async def test_tutorship(self):
        a, b = await self.pair(80, 20)
        await self.party(a, b)
        await self.npc(188, a, b)
        a.send(10518)
        await a.quiet()
        self.assertFalse(b.got(10527))                                 # no master title
        a.p.titles.add(7)
        a.send(10518)
        self.assertEqual((await b.expect(10527)).get('II', 0x0C), (a.eid, b.eid))
        await a.expect(10527)
        a.send(10519, 'IB', a.eid, 1)
        b.send(10519, 'IB', a.eid, 1)
        await b.expect(14003)
        self.assertEqual((self.world.friends.bits(a.p, b.eid), self.world.friends.bits(b.p, a.eid)), (DISCIPLE, MASTER))
        b.send(14004, 'HB', 28, 0)
        self.assertEqual((await a.expect(14005)).cstr(0x13, 40), 'Ann')
        b.p.attrs[A.LEVEL] = 30
        self.world.emit('level', b.p)
        self.assertTrue(self.world.bags.count(a.p, 63227) and self.world.bags.count(b.p, 63233) and self.world.bags.count(a.p, 60095))
        b.send(10530)
        await b.quiet()
        self.assertTrue(self.world.bags.count(b.p, 60010))
        b.p.attrs[A.LEVEL] = 75
        b.forget()
        a.send(10520)
        self.assertEqual((await b.expect(10528)).get('I', 0x0C), a.eid)
        b.send(10521, 'IB', a.eid, 0)
        await b.quiet()
        self.assertTrue(self.world.bags.count(a.p, 63236) and self.world.bags.count(b.p, 63239))
        self.assertFalse(self.world.tutorships.of)
        a.p.vars['honour'] = 40000
        a.send(10526)
        await a.quiet()
        self.assertIn(8, a.p.titles)

    async def test_tutorship_ends(self):
        a, b = await self.pair(80, 20)
        t = self.world.tutorships
        self.befriend(a, b, 500)
        await self.npc(188, a, b)
        for end in ('expel', 'betray', 'release'):
            t.bind(a.p, b.p)
            a.p.attrs[A.COINS] = b.p.attrs[A.COINS] = 20000
            if end == 'expel':
                a.send(10522, 'I', b.eid)
            elif end == 'betray':
                b.send(10523, 'I', 0)
            else:
                await self.party(a, b)
                a.send(10524)
                await b.expect(10529)
                b.send(10525, 'B', 1)
            await a.quiet()
            self.assertFalse(t.of, end)
            self.assertEqual((a.p.attrs[A.COINS], b.p.attrs[A.COINS]), {'expel': (15000, 20000), 'betray': (20000, 5000), 'release': (20000, 20000)}[end])
        self.assertEqual(self.world.friends.amity(a.eid, b.eid), 0)

    async def test_register(self):
        a, b = await self.pair(80, 20)
        a.send(15002)
        await a.quiet()
        b.send(15003)
        await b.expect(15004)
        b.send(15014)
        r = (await b.expect(15015)).reader()
        self.assertEqual((r.u16(), r.string(), r.u8(), r.u8(), r.u16()), (1, 'Ann', 1, 0, 80))
        b.send(15005, 'B', 1)
        self.assertEqual((await a.expect(15006)).cstr(0x0C, 15), 'Ben')
        a.send(15007, 'B', 1, raw=name15('Ben'))
        await b.expect(10508)
        self.assertEqual(b.p.friends, {a.eid: FRIEND})
        a.send(15012)
        a.send(15014)
        self.assertEqual((await a.expect(15015)).get('H', 0x0C), 0)

    async def test_follow(self):
        a, b = await self.pair()
        await self.party(a, b)
        await self.go(a, 100, 210, 128)
        await self.go(b, 102, 210, 128)
        await a.quiet(.8)
        a.send(10019)
        await b.expect(10019)
        b.send(10020)
        self.assertEqual((await a.expect(10033)).get('IIB', 0x0C), (a.eid, b.eid, 1))
        x, y = a.p.x, a.p.y
        for i in range(1, 6):
            a.p.x, a.p.y = x + i, y
            await a.quiet(.25)
        self.assertLess(b.p.distance(a.p), 2.5)
        b.walk(50, 50)
        await b.quiet()
        self.assertLess(b.p.distance(a.p), 2.5)                        # the row decides where he is
        self.world.teleport(a.p, 475, 220, 130)
        await a.loaded()
        await b.expect(1020)
        self.assertEqual(b.p.map_id, 475)
        await b.loaded()
        b.send(10022, 'I', b.eid)
        await a.expect(10022)
        self.assertEqual(b.p.led_by, 0)

    async def test_platform_and_rally(self):
        a, b = await self.pair()
        c = await self.player('Cid')
        ad = lambda c, leader: c.send(10066, 'IB4H', c.eid, 1, 100, 0, 101, 0, raw=b'come along'.ljust(40, b'\0') + bytes([leader]))
        ad(c, 0)
        self.assertEqual((await c.expect(23004)).get('BB4H', 0x0C), (1, 0, 100, 0, 101, 0))
        a.send(10067, 'BBHBB', 0, 0, 101, 1, 255)
        r = (await a.expect(23003)).reader()
        self.assertEqual((r.u8(), r.string(), r.string(), r.u8(), r.u16(), r.u8(), r.u32()), (1, 'Cid', 'come along', 1, c.p.level, 1, c.eid))
        await self.party(a, b)
        ad(a, 1)
        await a.expect(23004)
        c.send(10067, 'BBHBB', 1, 0, 101, 1, 255)
        r = (await c.expect(23002)).reader()
        self.assertEqual((r.u8(), r.string(), r.string(), r.u16(), r.u8(), r.u32(), r.string()), (1, "Ann's Party", 'come along', 60, 2, a.eid, 'Ann'))
        a.send(23005, 'IB', a.eid, 1)
        c.send(10067, 'BBHBB', 1, 0, 101, 1, 255)
        self.assertEqual((await c.expect(23002)).get('B', 0x0C), 0)
        a.send(10063, 'BI', 2, a.eid)
        self.assertEqual((await b.expect(10062)).get('B', 0x0C), 2)
        a.send(10029, 'B', 1)
        self.assertEqual((await b.expect(10036)).cstr(0x11, 50), "Ann's Party")
        self.world.bags.give_new(a.p, 63670)
        key, it = next((k, i) for k, i in a.p.bags.items() if i['id'] == 63670)
        await self.go(b, 220, 130, 475)
        a.send(17002, 'BBI', *key, a.eid)
        self.assertEqual((await a.expect(10069)).get('Q', 0x0C), it['guid'])
        a.send(10070, 'Q', it['guid'])
        self.assertEqual((await b.expect(10071)).cstr(0x0C, 15), 'Ann')
        b.send(10072)
        await b.expect(1020)
        self.assertEqual((b.p.map_id, self.world.bags.count(a.p, 63670)), (a.p.map_id, 0))

    async def test_safety(self):
        a, b = await self.pair()
        pw = lambda s: hashlib.md5(s.encode()).hexdigest().encode().ljust(33, b'\0')
        a.send(20409, raw=pw('one'))
        await a.expect(20418)
        eid = await self.npc(188, a)
        self.world.bags.give_new(a.p, 6001, 5)
        guid = next(i['guid'] for i in a.p.bags.values() if i['id'] == 6001)
        sell = lambda: a.send(16604, 'IBQI', eid, 0, guid, 1)
        sell()
        self.assertEqual((await a.expect(20420)).get('H', 0x0C), 1)
        a.send(20410, raw=pw('two') + struct.pack('<H', 1))
        await a.quiet()
        self.assertFalse(a.got(20421))
        a.send(20410, raw=pw('one') + struct.pack('<H', 1))
        self.assertEqual((await a.expect(20421)).get('H', 0x0C), 1)
        sell()
        await a.expect(16607)
        a.send(20403, raw=pw('one'))
        self.assertEqual((await a.expect(20416)).get('H', 0x0C), 0x3F)
        a.send(20404, 'H', 0x40)
        a.send(20406, raw=pw('one') + pw('two'))
        await a.quiet()
        self.assertEqual((a.p.vars['safety']['areas'], a.p.vars['safety']['password'].encode()), (0x40, pw('two')[:32]))
        # Safe Time stops trades from both sides
        a.send(20402, 'I', 600)
        self.assertEqual((await a.expect(20415)).get('I', 0x0C), 600)
        b.send(16502, 'I', a.eid)
        await b.quiet()
        self.assertFalse(a.got(16507))
        a.send(20402, 'I', 0)
        # item lock
        it = self.world.new_item(18103)
        self.world.bags.give(a.p, it)
        await a.quiet()
        a.forget()
        a.send(20411, 'Q', it['guid'])
        p = await a.expect(17004)
        self.assertEqual(p.get('B', 0x10 + 0x13) & 0x60, 0x20)
        a.send(16604, 'IBQI', eid, 0, it['guid'], 1)
        await a.quiet()
        self.assertFalse(a.got(16607))
        a.send(20412, 'Q', it['guid'])
        p = await a.expect(17004)
        self.assertEqual(p.get('B', 0x10 + 0x13) & 0x60, 0x40)
        self.assertLess(abs(p.get('I', 0x10 + 0x0F) - time.time() - 48 * 3600), 5)

    async def test_profile(self):
        a, b = await self.pair()
        self.befriend(a, b)
        body = bytearray(0x9B - 12)
        def put(off, fmt, *v): struct.pack_into('<' + fmt, body, off - 12, *v)
        put(0x0D, 'BBB', 1, 0, 2), put(0x10, 'BBB', 2, 25, 6), put(0x14, 'Q', 12345), put(0x30, 'I', 704), put(0x54, '4s', b'Rome'), put(0x6A, '5s', b'hello')
        a.send(11030, raw=bytes(body))
        p = await a.expect(11031)
        self.assertEqual((p.get('B', 0x0F), p.cstr(0x54, 11), p.get('I', 0x30), len(p)), (1, 'Rome', 704, 0x9B))
        ask = bytearray(0x9B - 12)
        struct.pack_into('<II', ask, 0x20 - 12, b.eid, a.eid)
        b.send(11030, raw=bytes(ask))
        p = await b.expect(11031)
        self.assertEqual((p.get('B', 0x0F), p.cstr(0x34, 15), p.cstr(0x6A, 33), p.get('I', 0x24)), (0, 'Ann', 'hello', a.eid))
        b.send(11028, 'II', 66, a.eid)
        self.assertEqual((await b.expect(11029)).get('iII', 0x0C), (66, 0, 1))
        self.world.bags.give_new(b.p, 17)
        b.send(11028, 'II', 66, a.eid)
        self.assertEqual((await b.expect(11029)).get('iII', 0x0C), (-66, 66, 0))
        self.assertEqual((await a.expect(11029)).get('iII', 0x0C), (66, 66, 0))
        self.assertEqual(self.world.friends.amity(a.eid, b.eid), 3300)
        a.send(11026, 'B20I', 0, b.eid, 99999, a.eid, *[0xFFFFFFFF] * 17)
        self.assertEqual((await a.expect(11027)).get('BI', 0x0C), (0, 5))
        from boi.systems.profile import grant_prefix
        grant_prefix(self.world, a.p, 19917)
        await a.expect(23404)
        a.send(23402, 'I', 19917)
        self.assertEqual((await a.expect(23406)).get('I', 0x0C), 19917)
        self.assertEqual((await b.expect(23406)).get('II', 0x0C), (19917, 19917))
        a.send(23403, 'B', 0)
        self.assertEqual((await b.expect(23407)).get('B', 0x0C), 0)
        regen = a.p.attrs[A.HP_REGEN]
        a.send(1224, 'B', 1)
        await a.expect(11008)
        self.assertGreater(a.p.attrs[A.HP_REGEN], regen)
        await b.expect(1047)
        a.send(11009)
        await a.quiet()
        self.assertEqual(a.p.attrs[A.HP_REGEN], regen)

    async def test_recall(self):
        a = await self.player('Ann')
        rid = self.srv.db.add_role(99, 'Old', 1, 0, dict(self.world.new_role_state(1, 0, [1, 2, 3, 4], 0), vars={'seen': int(time.time()) - 30 * 86400}))['id']
        a.p.friends[rid] = FRIEND
        a.send(23902)
        r = (await a.expect(23905)).reader()
        self.assertEqual((r.u16(), r.u32(), r.u32(), r.string(), r.u8(), r.u8()), (1, rid, rid, 'Old', 1, 0))
        a.send(23903, 'IB', rid, 3)
        r = (await a.expect(23905)).reader()
        r.raw_bytes(10), r.string()
        self.assertEqual((r.u8(), r.u8(), len(self.world.mail.box(rid))), (0, 1, 1))


if __name__ == '__main__':
    unittest.main()
