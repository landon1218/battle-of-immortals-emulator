"""Relics: getting, wearing, refining, skills, Artifacts."""
import unittest
from unittest import mock

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi.data import DATA
from boi.systems import relics


class Relics(ServerTest):
    async def test_wear_and_refine(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        p, bags = a.p, self.world.bags
        give_levels(self.srv, a, 60)
        bags.give_new(p, 63313, 1)
        await a.quiet()
        a.send(17002, 'BBI', 0, 0, 0)
        self.assertEqual((await a.expect(18008)).get('IBIB', 12), (11003, 1, 0, 0))
        hp = p.attrs[A.MAX_HP]
        a.send(18002, 'I', 11003)
        self.assertEqual((await b.expect(18010)).get('II', 12), (a.eid, 11003))
        await a.quiet()
        self.assertEqual(p.attrs[A.MAX_HP] - hp, 1000)
        a.send(18004, 'I', 11003)                          # no materials
        await a.quiet()
        self.assertEqual(relics.state(p)['refining'], 0)
        for i, n in relics.relics()[11003]['materials']:
            bags.give_new(p, i, n * 20)
        a.send(18004, 'I', 11003)
        self.assertEqual((await a.expect(18012)).get('I', 12), 11003)
        need = relics.needed(11003, 1)
        for _ in range(need):
            relics.minute(self.world, p)
        self.assertEqual((await a.expect(18009)).get('IBI', 12), (11003, 2, 0))
        await a.quiet()
        self.assertEqual(p.attrs[A.MAX_HP] - hp, 2000)
        a.send(18005, 'I', 11003)
        await a.expect(18013)
        a.send(13527, 'I', a.eid)
        await a.expect(13528)
        c = await self.player('Cid')                       # newcomers see it in the snapshot
        self.assertIn((11003).to_bytes(4, 'little'), next(q for q in c.log if q.op == 1047 and q.eid == a.eid).raw)
        a.send(18003)
        self.assertEqual((await b.expect(18011)).get('I', 12), a.eid)
        self.assertEqual(p.attrs[A.MAX_HP], hp)

    async def test_skills(self):
        a = await self.player('Ann')
        p = a.p
        give_levels(self.srv, a, 100)
        relics.give(self.world, p, 11002)
        relics.give(self.world, p, 11010)
        a.send(11002, 'IIH', a.eid, 0, 9303, raw=bytes(12))      # not worn
        await a.quiet()
        self.assertNotIn(11303, p.buffs)
        a.send(18002, 'I', 11002)
        await a.expect(18010)
        a.send(11002, 'IIH', a.eid, 0, 9303, raw=bytes(12))
        await a.quiet(.4)
        self.assertEqual(p.buffs[11303].charges, 1)
        p.relic_swap = 0
        a.send(18002, 'I', 11010)
        await a.quiet()
        mo = self.world.map(p.map_id).spawn_group(next(r for r in DATA.monsters.values() if r.fights and r.level > 90), p.x + 1, p.y, 1)[0]
        with mock.patch.object(relics.random, 'random', lambda: 0.0):
            self.world.emit('blow', p, mo, 5)
        self.assertEqual(mo.max_hp - mo.hp, min(9000, mo.max_hp))
        self.world.emit('death', p, None)
        self.assertEqual((relics.state(p)['worn'], 11323 in p.buffs), (0, False))

    async def test_artifact(self):
        a = await self.player('Ann')
        p = a.p
        give_levels(self.srv, a, 120)
        for i in relics.relics()[11024]['parts']:
            relics.give(self.world, p, i, 4)
        a.send(18016, 'I', 11024)
        self.assertEqual((await a.expect(18007)).get('B', 12), 5)
        a.send(18002, 'I', 11010)                          # inside the Artifact now
        a.send(18002, 'I', 11024)
        self.assertEqual((await a.expect(18010)).get('II', 12), (a.eid, 11024))
        a.send(18018, 'I', 11024)
        self.assertEqual((await a.expect(18014)).get('I', 12), 11024)
        self.assertEqual((await a.expect(18007)).get('B', 12), 4)

    async def test_tables(self):
        got = relics.granting()
        for item, relic in ((63313, 11003), (63314, 11005), (63305, 11007), (59783, 11010), (59805, 11011), (59823, 11022), (44441, 11026)):
            self.assertEqual(got.get(item), (relic, 1), DATA.item(item).name)
        self.assertEqual(got[63306], (11007, 20))
        self.assertNotIn(60714, got)                       # the pet skill book of the same name


if __name__ == '__main__':
    unittest.main()
