"""Guild core, buildings, skills, tavern, Trial Ground."""
import unittest

from fake_client import A, ServerTest, give_levels


class Build(ServerTest):
    async def leader(self, name='Ann', guild='Dawn', level=4, **buildings):
        c = await self.player(name)
        await c.quiet(.7)
        give_levels(self.srv, c, 100)
        c.p.attrs[A.COINS] = 50_000_000
        c.send(13005, '15s', guild.encode())
        await c.expect(13069)
        g = c.p.guild
        g.update(level=level, money=60_000_000, exp=4_000_000)
        g['buildings'] = {k[1:]: {'level': v, 'busy': 0, 'points': 0} for k, v in buildings.items()}
        c.forget()
        return c, g

    async def test_core(self):
        a, g = await self.leader(level=1)
        b = await self.player('Ben', 3)
        self.world.guilds.join(g, b.p)
        await b.expect(13069)
        a.send(13018, 'I15s', b.eid, b'Sunny')                        # nickname
        p = await b.expect(13078)
        self.assertEqual((p.get('I', 12), p.cstr(16, 15)), (b.eid, 'Sunny'))
        b.send(13015, '200s', b'mine')                                # only the leader writes the notice
        b.send(13053, 'B200s', 2, b'More quests please')
        await a.quiet()
        self.assertEqual((g['notice'], g['opinions'][0][1:]), ('', ['Ben', 2, 'More quests please']))
        a.send(13007)
        self.assertEqual((await b.expect(13067)).get('I', 12), 2)
        self.assertEqual((g['level'], g['money'], g['exp']), (2, 60_000_000 - 1_404_000, 4_000_000 - 68_400))
        self.world.guilds.offer(b.p, 10)
        p = await a.expect(13081, lambda q: q.get('I', 12) == b.eid)
        self.assertEqual(p.get('II', 16), (10, 10))
        pic = bytes(range(256)) * 16
        a.send(13030, raw=pic)
        p = await b.expect(13094)
        self.assertEqual((p.get('I', 12), p.raw[16:]), (g['id'], pic))
        b.forget()
        b.send(13029, 'I', g['id'])
        await b.expect(13094)
        self.world.bags.give_new(a.p, 3513, 1)
        a.send(13168, '15s', b'Aurora')
        await a.quiet()
        self.assertEqual((g['name'], b.p.guild_name, self.world.bags.count(a.p, 3513)), ('Aurora', 'Aurora', 0))
        self.assertEqual(self.srv.db.load('guilds')[str(g['id'])]['name'], 'Aurora')
        self.world.bags.give_new(a.p, 50515, 2)
        n = g['money']
        for _ in range(2):                                            # the second one has to wait 12 hours
            a.send(17002, 'BBI', *next(k for k, i in a.p.bags.items() if i['id'] == 50515), 0)
            await a.quiet()
        self.assertEqual((g['money'] - n, self.world.bags.count(a.p, 50515)), (225000, 1))

    async def test_territory(self):
        a, g = await self.leader(level=2)
        t = self.world.territory
        await self.beside(a, 2447)
        a.send(13058, 'I', 0)
        await a.quiet()
        self.assertEqual(a.p.map_id, 173)                             # nothing built yet
        a.send(13054)
        r = (await a.expect(13118)).reader()
        self.assertEqual((r.u32(), r.u8(), r.u8(), r.u8(), r.u32()), (1, 1, 0, 1, 0))
        await a.expect(13117)
        self.assertEqual((g['money'], g['exp']), (60_000_000 - 675_000, 4_000_000 - 22_500))
        g['buildings']['1']['points'] = 1000
        self.world.bags.give_new(a.p, 59786, 2)
        guid = next(i['guid'] for i in a.p.bags.values() if i['id'] == 59786)
        for _ in range(2):                                            # only one a day
            a.send(13056, 'Q', guid)
        await a.expect(13120)
        await a.quiet()
        self.assertEqual((g['buildings']['1'], self.world.bags.count(a.p, 59786)), ({'level': 1, 'busy': 0, 'points': 0}, 1))
        self.assertEqual(g['members'][a.eid]['offer'], 20)
        a.send(13058, 'I', 0)
        await a.expect(1020)
        await a.loaded()
        z = (await a.expect(13116)).reader()
        self.assertEqual((z.u32(), a.p.map_id, a.p.map.key), (g['id'], 409, 'guild:%d' % g['id']))
        self.assertIsNone(t.missing(g, 3))
        self.assertIn('Guild level', t.missing(dict(g, level=1), 1))
        self.assertIn('At least one', t.missing(g, 1))
        t.begin(g, 3)
        await self.beside_here(a, 2448)
        self.world.bags.give_new(a.p, 59787, 1)
        node = next(m for m in a.p.map.monsters.values() if m.monster_id == 34013)
        node.hate = {a.eid: 1}
        self.world.combat.kill(a.p, node)
        self.assertEqual(self.world.bags.count(a.p, 59789), 20)
        self.world.bags.give_new(a.p, 59789, 180)
        a.send(17002, 'BBI', *next(k for k, i in a.p.bags.items() if i['id'] == 59789), 0)
        await a.quiet()
        self.assertEqual((self.world.bags.count(a.p, 59789), self.world.bags.count(a.p, 59785)), (0, 1))
        a.p.vars['building']['times'] = 0                             # as if on the next day
        a.send(13056, 'Q', next(i['guid'] for i in a.p.bags.values() if i['id'] == 59785))
        await a.quiet()
        self.assertEqual(g['buildings']['3']['points'], 100)

    async def beside_here(self, c, npc_id):
        n = next(n for n in c.p.map.npcs.values() if n.npc_id == npc_id)
        c.p.x, c.p.y = n.x + 1, n.y
        c.p.map.refresh(c.p)
        await c.quiet(.05)

    async def test_skills_and_tavern(self):
        a, g = await self.leader(_1=2, _2=2, _3=2)
        self.world.combat.changed(a.p)
        base, m = a.p.max_hp, g['members'][a.eid]
        a.p.attrs[A.EXP] = 1_000_000
        a.send(11015, 'HH', 3853, 0)
        await a.quiet()
        self.assertNotIn(3853, a.p.skills)                            # no contribution
        m['offer'] = 100
        a.send(11015, 'HH', 3853, 0)
        p = await a.expect(11016)
        self.assertEqual(p.get('BBHH', 12), (1, 0, 3853, 1))
        self.assertEqual((a.p.max_hp - base, m['offer'], a.p.attrs[A.EXP]), (2000, 85, 1_000_000 - 140_000))
        a.send(11015, 'HH', 3850, 0)
        await a.quiet()
        lib = g['buildings'].pop('3')
        self.world.combat.changed(a.p)
        self.assertEqual(a.p.max_hp, base + 2000 - 1500)              # the library's own morale is gone
        g['buildings']['3'] = lib
        a.send(13057)
        b = await a.expect(13121)
        today, per_day, n = b.get('BBH', 12)
        ids = [b.get('HB', 16 + 3 * i) for i in range(n)]
        self.assertEqual((today, per_day, n), (0, 1, 3))
        self.assertTrue(all(ok for _, ok in ids))
        a.send(11506, 'H', ids[0][0])
        self.assertEqual((await a.expect(11507)).raw[-1], 0)
        a.send(11506, 'H', ids[1][0])
        self.assertEqual((await a.expect(11507)).raw[-1], 27)
        a.send(11506, 'H', 1976)
        self.assertEqual((await a.expect(11507)).raw[-1], 28)         # legendary needs tavern 5
        a.send(13044)
        self.assertEqual((await a.expect(13101)).get('H', 16), 5)

    async def test_trial(self):
        a, g = await self.leader(_1=2, _5=1)
        self.world.territory.enter(a.p)
        await a.expect(1020)
        await a.loaded()
        await self.beside_here(a, 2439)
        npc = next(n for n in a.p.map.npcs.values() if n.npc_id == 2439)
        from boi.systems import guild_build
        guild_build.trial(self.world, a.p, npc)
        await a.expect(1020)
        await a.loaded()
        game = a.p.map.game
        self.assertEqual((a.p.map_id, game.waves), (411, 20))
        for wave in range(1, 21):
            game.next = 1
            game.tick(2)
            self.assertEqual(game.wave, wave)
            for eid in list(game.left):
                mo = a.p.map.monsters[eid]
                mo.hate = {a.eid: 1}
                self.world.combat.kill(a.p, mo)
        self.assertEqual((game.next, g['members'][a.eid]['offer']), (0, 10))


if __name__ == '__main__':
    unittest.main()
