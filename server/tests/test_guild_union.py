"""Alliances and guild wars."""
import unittest

from fake_client import A, ServerTest, give_levels


class Union(ServerTest):
    async def guild(self, c, name, level=3, library=2):
        give_levels(self.srv, c, 60)
        c.p.attrs[A.COINS] = 10_000_000
        c.send(13005, '15s', name.encode())
        await c.expect(13069)
        g = c.p.guild
        g['level'], g['money'] = level, 5_000_000
        g['buildings'] = {'1': {'level': library, 'busy': 0, 'points': 0}, '3': {'level': library, 'busy': 0, 'points': 0}}
        c.forget()
        return g

    async def test_alliance(self):
        a, b, c = await self.player('Ann'), await self.player('Ben', 3), await self.player('Cleo', 4)
        await a.quiet(.7)
        ga, gb, gc = await self.guild(a, 'Dawn'), await self.guild(b, 'Dusk'), await self.guild(c, 'Noon', library=0)
        c.send(13032)
        await c.quiet()
        self.assertEqual(gc['chief'], 0)                             # no library, no allies
        a.send(13032)
        r = (await a.expect(13093)).reader()
        self.assertEqual((r.u32(), ga['chief']), (ga['id'], ga['id']))
        a.send(13035, 'I', gb['id'])
        o = (await b.expect(13098)).reader()
        self.assertEqual((o.u32(), o.string(), o.u8()), (ga['id'], 'Dawn', 3))
        b.send(13036, 'IB', ga['id'], 1)
        r = (await b.expect(13096)).reader()
        self.assertEqual((r.u16(), r.u32(), r.string()), (1, ga['id'], 'Dawn'))
        self.assertEqual(gb['chief'], ga['id'])
        c.send(13033, 'I', ga['id'])                                 # asks to join
        self.assertEqual((await a.expect(13097)).reader().u32(), gc['id'])
        a.send(13034, 'IB', gc['id'], 1)
        await c.expect(13096)
        self.assertEqual(len(self.world.union.members(ga)), 3)       # skill 8902 level 2: two others
        a.send(12002, raw=chat(13, 'hello allies'))
        self.assertIn(b'hello allies', (await c.expect(12002)).raw)
        a.send(13038, 'I', gc['id'])
        await c.expect(13096)
        self.assertEqual(gc['chief'], 0)
        b.send(13039)
        await a.quiet()
        self.assertEqual(gb['chief'], 0)
        a.send(13037)
        await a.quiet()
        self.assertEqual(ga['chief'], 0)

    async def test_war(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        await a.quiet(.7)
        ga, gb = await self.guild(a, 'Dawn'), await self.guild(b, 'Dusk')
        hostile = self.world.combat.hostile
        self.assertFalse(hostile(a.p, b.p))
        a.send(13041, '6I', gb['id'], 0, 0, 0, 0, 0)
        ask = await b.expect(13041)
        self.assertEqual((ask.get('I', 0x10), ask.cstr(0x14, 15)), (ga['id'], 'Dawn'))
        b.send(13042, 'BIB', 1, ga['id'], 0)
        r = (await a.expect(13100)).reader()
        self.assertEqual((r.u32(), r.u32(), r.string()), (ga['id'], gb['id'], 'Dusk'))
        r = (await b.expect(13100)).reader()
        self.assertEqual((r.u32(), r.u32(), r.string(), r.u32(), r.u16(), r.u32()), (gb['id'], 0, '', 0, 1, ga['id']))
        self.assertTrue(hostile(a.p, b.p) and hostile(b.p, a.p))
        self.world.combat.kill(a.p, b.p)
        await b.quiet()
        w = self.world.union.wars[0]
        self.assertEqual(w['score'], [1, 0])
        w['start'] -= 0x2A30
        self.world.union.tick(1e12)
        r = (await b.expect(13100)).reader()
        self.assertEqual((ga['record'], gb['record'], ga['morale']), ([1, 0], [0, 1], 10))
        self.assertFalse(hostile(a.p, b.p))
        a.send(13041, '6I', gb['id'], 0, 0, 0, 0, 1 << 24)           # forced, but too soon after the last one
        await a.quiet()
        self.assertEqual(self.world.union.wars, [])
        ga['wars'] = {}
        a.send(13041, '6I', gb['id'], 0, 0, 0, 0, 1 << 24)
        await b.expect(13100)
        self.assertEqual((len(self.world.union.wars), ga['money']), (1, 5_000_000 - 2000))
        a.send(13043, 'I', gb['id'])
        self.assertEqual((await a.expect(13100, lambda q: q.get('I', 12) == gb['id'])).get('I', 12), gb['id'])


def chat(kind, text):
    s = lambda t: len(t + '\0').to_bytes(2, 'little') + t.encode() + b'\0'
    return bytes([kind]) + bytes(8) + s('') + s('') + bytes(10) + s(text) + bytes(2) + bytes(6)


if __name__ == '__main__':
    unittest.main()
