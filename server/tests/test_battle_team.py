"""Clans: founding, inviting, expelling, leaving, records."""
import struct
import unittest

from fake_client import ServerTest, give_levels  # noqa: I001  (sets the import path)
from boi import attrs as A
from boi.systems import battle_team as T


def name(s, n=15):
    return s.encode().ljust(n, b'\0')


class ClanTest(ServerTest):
    async def leader(self):
        a = await self.player('Lena')
        give_levels(self.srv, a, 70)
        a.p.attrs[A.COINS] = 500000
        a.forget()
        a.send(22302, raw=name('Wolves') + bytes(5) + b'\2')
        self.assertEqual((await a.expect(22304)).get('H', 12), T.OK)
        r = (await a.expect(22325)).reader()
        tid = r.u32()
        self.assertEqual((r.u32(), r.u8(), r.string(), r.u32()), (tid, 2, 'Wolves', a.eid))
        return a, tid

    async def test_found_names_and_cost(self):
        a, tid = await self.leader()
        self.assertEqual(a.p.attrs[A.COINS], 500000 - T.COST)
        b = await self.player('Ben')
        for n, code in (('ab', T.SHORT), ('a/b!', T.BAD), ('WOLVES', T.TAKEN), ('Bears', T.ERROR)):
            b.send(22302, raw=name(n) + bytes(5) + b'\2')
            self.assertEqual((await b.expect(22304)).get('H', 12), code, n)

    async def test_members(self):
        a, tid = await self.leader()
        b = await self.player('Ben')
        a.send(22307, raw=name('Ben') + struct.pack('<I', tid))
        q = await b.expect(22308)
        self.assertEqual((q.cstr(12, 15), q.cstr(0x1B, 15), q.get('I', 0x2A)), ('Wolves', 'Lena', tid))
        b.send(22309, 'BI', 1, tid)
        self.assertEqual((await a.expect(22322)).get('II', 12), (b.eid, tid))
        b.send(22310, 'II', a.eid, tid)                             # only the leader expels
        await b.quiet()
        self.assertEqual(len(self.world.clans.all[tid]['members']), 2)
        a.send(22311, 'II', b.eid, tid)
        self.assertEqual((await b.expect(22327)).get('II', 12), (b.eid, tid))
        self.world.emit('arena', a.p, True)
        t = self.world.clans.all[tid]
        self.assertEqual((t['wins'], t['members'][str(a.eid)]['score']), (1, T.WIN_POINTS))
        b.send(22310, 'II', a.eid, tid)
        self.assertEqual((await a.expect(22323)).get('II', 12), (a.eid, tid))
        self.assertIsNone(self.world.clans.of(a.eid))
        b.send(22313, 'I', tid)
        self.assertEqual((await b.expect(22326)).get('I', 12), tid)
        self.assertFalse(self.world.clans.all)

    async def test_records_of_others(self):
        a, tid = await self.leader()
        b = await self.player('Ben')
        a.p.attrs.update({108: 77, 110: 3, 111: 2, 112: 1040})
        b.send(22216, 'I', a.eid)
        self.assertEqual((await b.expect(22217)).get('5I', 12), (77, 3, 2, 1040, 0))
        b.send(22336, 'BIBI', 1, a.eid, 2, 0)
        r = (await b.expect(22337)).reader()
        self.assertEqual((r.u32(), r.u8(), r.string()), (tid, 2, 'Wolves'))
        b.send(22218)
        self.assertEqual(len(await b.expect(22219)), 16)
        b.send(22206, raw=bytes(12))
        a.send(22312, 'I', tid)                                      # the last member leaves
        await a.expect(22323)
        self.assertFalse(self.world.clans.all)


if __name__ == '__main__':
    unittest.main()
