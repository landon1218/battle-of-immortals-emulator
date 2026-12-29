"""Login, characters, movement, fighting, loot, death. Run: python -m unittest discover -s tests"""
import unittest

from fake_client import A, FakeClient, ServerTest, give_levels, place


class Core(ServerTest):
    async def test_character_selection(self):
        c = FakeClient('Alice')
        self.clients.append(c)
        await c.login(self.srv.port)
        code, rid = await c.create('Hero', 4, 1)
        self.assertEqual((code, rid), (0, 10001))
        self.assertEqual((await c.create('hero'))[0], 1000)
        self.assertEqual((await c.create('no spaces!'))[0], 1001)
        await c.enter(rid)
        self.assertEqual(c.map, 128)
        self.assertEqual(c.record[0x26:0x2A], b'Hero')
        self.assertIn('Orion', {e['name'] for e in c.seen.values()})

    async def test_password_accounts(self):
        from boi import gnet
        self.srv.db.add_account('bob', gnet.account_key('bob', 'secret'))
        good, bad = FakeClient('bob', 'secret'), FakeClient('bob', 'wrong')
        self.clients += [good, bad]
        with self.assertRaises(PermissionError):
            await bad.login(self.srv.port)
        await good.login(self.srv.port)

    async def test_account_name_with_capitals(self):
        from boi import gnet
        self.srv.db.add_account('MrSmith', gnet.account_key('MrSmith', 'Secret123'))
        c = FakeClient('MrSmith', 'Secret123')
        self.clients.append(c)
        await c.login(self.srv.port)

    async def test_login_error_codes(self):
        """The client shows 2 as "Incorrect account" and 3 as "Incorrect password"."""
        from boi import gnet
        self.srv.config['open_login'] = False
        self.srv.db.add_account('bob', gnet.account_key('bob', 'secret'))
        for name, password, code in (('nobody', 'secret', 2), ('bob', 'wrong', 3)):
            c = FakeClient(name, password)
            self.clients.append(c)
            with self.assertRaises(PermissionError) as refused:
                await c.login(self.srv.port)
            self.assertEqual(refused.exception.args[0], code)

    async def test_two_players_see_each_other(self):
        a, b = await self.player('Ann'), await self.player('Ben', 3)
        await a.quiet(.7)
        self.assertEqual(a.seen[b.eid]['name'], 'Ben')
        self.assertEqual(b.seen[a.eid]['name'], 'Ann')
        x, y = b.pos
        a.forget()
        b.walk(x + 2, y)
        await a.expect(1154, lambda p: p.get('I', 14) == b.eid)
        b.close()
        await a.expect(1019)
        self.assertNotIn(b.eid, a.seen)

    async def test_speed_hack_is_pulled_back(self):
        a = await self.player('Ann')
        a.forget()
        a.walk(a.pos[0] + 60, a.pos[1])
        p = await a.expect(1154, lambda p: p.get('I', 14) == a.eid)
        self.assertEqual(p.get('B', 18), 5)

    async def test_fight_loot_and_level(self):
        a = await self.player('Ann')
        p = self.world.players[a.eid]
        mo = min((m for m in p.map.monsters.values() if m.row.fights and m.level < 8), key=lambda m: m.level)
        place(self.srv, a, mo.x + 1, mo.y)
        mo.hp = mo.max_hp
        await a.quiet(.1)
        self.assertIn(mo.eid, a.seen)
        self.world.events.roll = self.world.events.table = lambda *a: [(6001, 2), (1, 1)]
        for _ in range(200):
            p.cooldowns.clear()
            p.hp = p.max_hp
            a.send(11002, 'IIHff', a.eid, mo.eid, 9501, 0, 0)
            await a.quiet(.01)
            if mo.dead:
                break
        self.assertTrue(mo.dead)
        await a.expect(1145, lambda q: q.eid == mo.eid)
        self.assertGreater(a.attrs[A.COINS], 1000)
        pack = (await a.expect(12504)).get('I', 12)
        a.send(12505, 'I', pack)
        q = await a.expect(12506)
        self.assertEqual(q.get('H', 16), 2)
        a.send(12510, 'I', pack)
        await a.expect(17014)
        await a.quiet()
        self.assertEqual(sorted((i, n) for i, n, _ in a.bags.values()), [(1, 1), (6001, 2)])
        self.world.events.gain_exp(p, 500)
        await a.quiet()
        self.assertGreater(a.attrs[A.LEVEL], 1)

    async def test_death_and_graveyard(self):
        a = await self.player('Ann')
        p = self.world.players[a.eid]
        mo = next(m for m in p.map.monsters.values() if m.row.fights)
        self.world.combat.kill(mo, p)
        await a.expect(18602)
        a.send(18603, 'B', 2)
        await a.expect(18604)
        await a.expect(12511)
        self.assertFalse(p.dead)
        self.assertGreater(p.hp, 0)

    async def test_items(self):
        a = await self.player('Ann')
        p, bags = self.world.players[a.eid], self.world.bags
        p.equipment.clear()                              # what a new character wears
        give_levels(self.srv, a, 20)
        sword = next(i for i in self.world.item_pool.by_level[15] if i.type == 1 and i.class_mask >> 1 & 1)
        self.assertTrue(bags.give_new(p, sword.id))
        self.assertTrue(bags.give_new(p, 6001, 120))
        await a.quiet()
        self.assertEqual([a.bags[0, s][1] for s in range(3)], [1, 99, 21])
        attack = p.attrs[A.ATK_MAX]
        a.send(13502, 'HHB', 0, 0xFFFF, 1)
        await a.expect(1039)
        await a.quiet()
        self.assertGreater(a.attrs[A.ATK_MAX], attack)
        self.assertNotIn((0, 0), a.bags)
        p.hp = 5
        a.send(17002, 'BBI', 0, 1, 0xFFFFFFFF)
        await a.expect(17004)
        self.assertEqual((p.hp, bags.count(p, 6001)), (205, 119))
        a.send(17003, 'IBBHBHH', 0, 1, 0, 1, 0, 5, 40)            # split 40 off to slot 5
        await a.expect(17004)
        self.assertEqual((a.bags[0, 1][1], a.bags[0, 5][1]), (58, 40))
        a.send(17003, 'IBBHBHH', 0, 1, 0, 5, 2, 0xFFFF, 40)       # to the stash
        await a.expect(17004)
        self.assertEqual(a.bags[2, 0][1], 40)
        a.send(17011, 'B', 0)
        await a.expect(17004)
        a.send(13504, 'HHB', 0, 0xFFFF, 0)
        await a.expect(1039)
        self.assertEqual(p.attrs[A.ATK_MAX], attack)

    async def test_state_survives_relog(self):
        a = await self.player('Ann')
        p = self.world.players[a.eid]
        self.world.bags.give_new(p, 6001, 5)
        p.points[A.STR] = 3
        x, y = a.pos
        a.send(1018, 'I', 0)
        await a.quiet()
        b = FakeClient('ann')
        self.clients.append(b)
        await b.login(self.srv.port)
        await b.enter(10001)
        q = self.world.players[b.eid]
        self.assertIsNot(p, q)
        self.assertEqual((q.points[A.STR], self.world.bags.count(q, 6001)), (3, 5))

    async def test_auto_attack(self):
        """11011 type 2 keeps hitting through the approach walk, and stops when walking away."""
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 15)
        mo = min((m for m in p.map.monsters.values() if m.row.fights), key=lambda m: m.level)
        mo.hp = mo.max_hp = 10 ** 6
        x, y = p.map.grid.nearest_free(mo.x + 5, mo.y)
        await self.go(a, x, y, p.map_id)
        mine = lambda q: q.get('I', 12) == a.eid
        a.send(11011, 'IH', mo.eid, 1)
        a.send(11011, 'IH', mo.eid, 2)
        a.walk(mo.x + 2, mo.y)
        for _ in range(3):
            await a.expect(11003, mine, timeout=4)
        await a.quiet(.1)
        self.assertIs(p.auto, mo)
        p.auto_gap = 0.0
        a.send(1184, 'IfffHH', 0, p.x + 1, p.y, 0.0, 459, 0)
        await a.quiet(.2)
        self.assertIsNone(p.auto)


class Leaving(ServerTest):
    async def test_change_character_and_realm(self):
        a = await self.player('Ann')
        rid = a.eid
        a.send(1308)
        await a.expect(1309)
        await a.expect(1285)
        self.assertNotIn(rid, self.world.players)
        await a.enter(rid)
        self.assertIn(rid, self.world.players)
        a.send(20014)
        await a.expect(20006)
        a.send(1306, 'B', 1)
        await a.expect(1307)
        await a.expect(1285)
        await a.enter(rid)
        self.assertIn(rid, self.world.players)


if __name__ == '__main__':
    unittest.main()
