"""Hero statues: who is honoured, looking at one, changing one's own."""
import unittest

from fake_client import ServerTest, give_levels  # noqa: I001  (sets the import path)
from boi import attrs as A
from boi.systems import hero_stage as H


class StageTest(ServerTest):
    async def test_statues(self):
        a, b = await self.player('Anna', 1), await self.player('Bert', 5)
        give_levels(self.srv, a, 60)
        give_levels(self.srv, b, 80)
        a.p.attrs[A.COINS], b.p.attrs[A.COINS] = 900000, 5
        self.world.map(H.MAP)
        self.world.stage.refresh()
        s = self.world.stage.statues
        self.assertEqual({k: s[k].hero['name'] for k in (30, 31, 38, 39)}, {30: 'Anna', 31: 'Bert', 38: 'Bert', 39: 'Anna'})
        self.assertNotIn(32, s)                                      # no Slayer
        x, y = s[30].x, s[30].y
        a.forget()
        await self.go(a, x + 2, y, H.MAP)
        await a.quiet(.7)
        snap = next(q for q in a.log if q.op == 1046 and q.eid == s[30].eid)
        r = snap.reader()
        self.assertEqual((r.u16(), r.string()), (0x182, 'Maniac'))
        a.send(23302, 'B', 30)
        q = await a.expect(23309)
        self.assertEqual((q.get('H', 12), q.cstr(0x0F, 15), q.get('B', 0x9E), q.get('B', 0xA3)), (60, 'Anna', 1, 30))
        motto = 'For glory'.encode().ljust(128, b'\0')
        a.send(23303, 'BB', 2, 1, raw=motto + b'\x1e')
        q = await a.expect(23310)
        self.assertEqual(a.p.attrs[A.COINS], 900000)                  # the first time is free
        q = await a.expect(23309)
        self.assertEqual(q.cstr(0x1E, 128), 'For glory')
        a.send(23303, 'BB', 3, 0, raw=motto + b'\x1e')
        await a.expect(23310)
        self.assertEqual(a.p.attrs[A.COINS], 900000 - H.PRICE)
        a.send(23303, 'BB', 3, 0, raw=motto + b'\x1f')               # someone else's statue
        await a.quiet()
        self.assertEqual(a.p.attrs[A.COINS], 900000 - H.PRICE)


if __name__ == '__main__':
    unittest.main()
