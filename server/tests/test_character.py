"""Renaming, the airship menu, the older reviving answer, requests without an effect."""
import unittest

from fake_client import ServerTest  # noqa: I001  (sets the import path)
from boi.data import DATA


class CharacterTest(ServerTest):
    async def test_rename(self):
        a, b = await self.player('Anna'), await self.player('Bert')
        await a.quiet(.7)
        w = self.world
        a.send(1358, raw=b'Annabel'.ljust(15, b'\0'))
        await a.quiet()
        self.assertEqual(a.p.name, 'Anna')                         # no elixir
        w.bags.give_new(a.p, 3502, 1)
        key = next(k for k, it in a.p.bags.items() if it['id'] == 3502)
        a.send(17002, 'BBI', *key, a.eid)
        self.assertEqual((await a.expect(18703)).cstr(12), 'changenamedlg')
        self.assertEqual(w.bags.count(a.p, 3502), 1)
        for bad in (b'Bert', b'x', b'a b/c'):
            a.send(1358, raw=bad.ljust(15, b'\0'))
        await a.quiet()
        self.assertEqual((a.p.name, w.bags.count(a.p, 3502)), ('Anna', 1))
        a.send(1358, raw=b'Annabel'.ljust(15, b'\0'))
        r = (await b.expect(1359)).reader()
        self.assertEqual((r.string(), r.u32(), r.string()), ('Annabel', a.eid, 'Anna'))
        self.assertEqual((w.bags.count(a.p, 3502), w.find('annabel'), w.find('Anna')), (0, a.p, None))
        self.assertEqual(self.srv.db.role(a.eid)['name'], 'Annabel')

    async def test_airship_and_ignored(self):
        a = await self.player('Anna')
        npc_id, rows = next((i, r) for i, r in DATA.carries.items() if i in DATA.npcs and any(v[3] <= 1 and not v[4].count('Coin') and v[0] in DATA.maps for v in r.values()))
        option, dest = next((o, v) for o, v in rows.items() if v[3] <= 1 and not v[4].count('Coin') and v[0] in DATA.maps)
        eid = await self.beside(a, npc_id)
        a.forget()
        a.send(18702, 'IB', eid, option)
        self.assertEqual((await a.expect(1020)).get('I', 12), dest[0])
        await a.loaded()
        for op, n in ((10036, 20), (11014, 20), (1194, 24), (1146, 24), (1148, 24), (1207, 32), (1163, 24), (1360, 13), (1139, 12), (1140, 12), (1144, 13), (1199, 12)):
            a.send(op, raw=bytes(n - 12))
        await a.quiet()
        self.assertFalse(self.srv.unknown)

    async def test_revive_answer(self):
        a, b = await self.player('Anna'), await self.player('Bert')
        self.world.combat.kill(a.p, a.p)
        a.send(1181, raw=bytes(12))
        await a.quiet()
        self.assertTrue(a.p.dead)
        self.world.offer_revive(a.p, b.p)
        a.send(1181, raw=bytes(12))
        await a.expect(12511)
        self.assertFalse(a.p.dead)


if __name__ == '__main__':
    unittest.main()
