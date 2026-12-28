"""Guild life cycle."""
import unittest

from fake_client import A, ServerTest, give_levels


class Guild(ServerTest):
    async def test_life_cycle(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        c = await self.player('Cleo', 4)
        await a.quiet(.7)
        give_levels(self.srv, a, 35)
        a.send(13005, '15s', b'Dawn')
        await a.quiet()
        self.assertIsNone(a.p.guild)                               # too poor
        a.p.attrs[A.COINS] = 400000
        a.send(13005, '15s', b'Dawn')
        r = (await a.expect(13069)).reader()
        gid = r.u32()
        self.assertEqual(r.string(), 'Dawn')
        self.assertEqual(a.p.attrs[A.COINS], 100000)
        a.send(13008, '15sI', b'Ben', 0)
        inv = await b.expect(13071)
        self.assertEqual((inv.get('I', 12), inv.cstr(0x10, 15)), (gid, 'Dawn'))
        b.send(13011, 'B', 1, raw=bytes(48))
        self.assertEqual((await a.expect(13070)).reader().u32(), b.eid)
        c.send(13003, 'I', 0)
        lst = await c.expect(13063)
        self.assertEqual((len(lst), lst.get('I', 16), lst.cstr(20, 15)), (268, gid, 'Dawn'))
        c.send(13009, 'I', gid, raw=bytes(48))
        ap = await a.expect(13072)
        self.assertEqual((ap.get('I', 12), ap.cstr(0x10, 15), ap.raw[0x0C + 0x28]), (c.eid, 'Cleo', 4))
        a.send(13012, 'IB', c.eid, 1)
        await b.expect(13070)
        a.send(13015, '200s', b'Welcome')
        self.assertEqual((await c.expect(13076)).cstr(12), 'Welcome')
        a.send(13014, 'IB', b.eid, 0)
        self.assertEqual((await c.expect(13075)).get('IB', 12), (b.eid, 0))
        self.assertEqual(a.p.guild['members'][a.eid]['rank'], 1)
        b.send(13010, 'I', c.eid)
        await c.expect(13073)
        self.assertIsNone(c.p.guild)
        self.assertEqual(self.srv.db.load('guilds')[str(gid)]['members'].keys(), {str(a.eid), str(b.eid)})
        b.send(13006)
        await a.expect(13066)
        self.assertEqual(self.world.guilds.all, {})


if __name__ == '__main__':
    unittest.main()
