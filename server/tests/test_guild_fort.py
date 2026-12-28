"""Fort Glacier."""
import unittest

from fake_client import A, ServerTest, give_levels


class FortTest(ServerTest):
    async def test_contest(self):
        guilds = []
        for name, guild, prof in (('Ann', 'Dawn', 1), ('Ben', 'Dusk', 3), ('Cleo', 'Noon', 4)):
            c = await self.player(name, prof)
            await c.quiet(.7)
            give_levels(self.srv, c, 90)
            c.p.attrs[A.COINS] = 10_000_000
            c.send(13005, '15s', guild.encode())
            await c.expect(13069)
            c.forget()
            guilds.append((c, c.p.guild))
        (a, ga), (b, gb), (c, gc) = guilds
        f = self.world.fort
        f.done_day = __import__('time').strftime('%F')                 # no surprise start on a Thursday evening
        a.send(13025, 'I', 500_000)
        r = (await a.expect(13085)).reader()
        self.assertEqual((r.u32(), r.string(), r.u8(), r.u32()), (ga['id'], 'Dawn', 1, 500_000))
        b.send(13025, 'I', 900_000)
        await b.expect(13085)
        a.send(13025, 'I', 400_000)                                    # lower than before
        a.send(13025, 'I', 600_000)                                    # only the difference is paid
        await a.expect(13085)
        self.assertEqual(a.p.attrs[A.COINS], 10_000_000 - 300_000 - 600_000)
        c.send(13051)
        r = (await c.expect(13110)).reader()
        self.assertEqual((r.u16(), r.u32()), (2, gb['id']))
        f.start()
        war = f.war
        self.assertEqual((war.teams, f.bids, len(war.towers)), ([gb['id'], ga['id']], {}, 6))
        from boi.systems import guild_fort
        guild_fort.enter_war(self.world, c.p)
        self.assertNotEqual(c.p.map, war.map)                          # did not bid
        for x in (a, b):
            guild_fort.enter_war(self.world, x.p)
            await x.expect(1020)
            await x.loaded()
        a.send(13045)
        r = (await a.expect(13103)).reader()
        self.assertEqual((r.u16(), r.u32(), r.string(), r.u8(), r.u8()), (2, gb['id'], 'Dusk', 1, 1))
        self.assertGreater((await a.expect(13105)).get('I', 12), 7_100_000)
        hostile = self.world.combat.hostile
        self.assertTrue(hostile(a.p, b.p))
        a.send(13049, 'I', gb['id'])
        r = (await b.expect(13109)).reader()
        await a.quiet()
        self.assertTrue(hostile(a.p, b.p))                             # one-sided
        b.send(13049, 'I', ga['id'])
        await b.quiet()
        self.assertFalse(hostile(a.p, b.p))
        a.send(13050, 'I', gb['id'])
        await a.quiet()
        self.assertTrue(hostile(a.p, b.p))
        a.send(13046, 'I', gb['id'])
        self.world.combat.kill(a.p, b.p)
        self.assertEqual(war.score[ga['id']]['kills'], 1)
        p = (await a.expect(13107, lambda q: q.get('I', 12) == gb['id']))
        tower = next(t for t in war.towers.values() if t.guild_id == gb['id'] and t.kind_of == guild_fort.EXTERIOR)
        self.assertTrue(hostile(a.p, tower) and hostile(tower, a.p) and not hostile(b.p, tower))
        tower.hate = {a.eid: 5}
        self.world.combat.kill(a.p, tower)
        node = next(m for m in war.map.monsters.values() if m.monster_id == 24041)
        node.hate = {a.eid: 1}
        self.world.combat.kill(a.p, node)
        self.assertEqual((war.score[ga['id']]['points'], self.world.bags.count(a.p, 63454)), (215, 1))
        war.ends = 0
        f.tick(1e12)
        r = (await a.expect(13104)).reader()
        self.assertEqual((r.u16(), r.u32(), r.string()), (2, ga['id'], 'Dawn'))
        self.assertEqual((f.owner, f.war, a.p.map.key), (ga['id'], None, None))
        self.assertEqual((self.world.bags.count(a.p, 63467), self.world.bags.count(a.p, 63474), self.world.bags.count(b.p, 63468)), (1, 1, 1))
        self.assertTrue(ga['_fort'])
        await a.loaded()
        guild_fort.tax(self.world, a.p)
        self.assertEqual(self.world.bags.count(a.p, 63473), 1)
        guild_fort.fort_open(self.world, a.p)
        self.assertEqual(a.p.map_id, 25)
        c.send(13047)
        await c.expect(13104)
        self.assertEqual(self.srv.db.load('fort')['owner'], ga['id'])


if __name__ == '__main__':
    unittest.main()
