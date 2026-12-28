"""Territory War, vehicles, foraging."""
import unittest

from fake_client import A, ServerTest, give_levels


def entries(p, at=0x0E):
    r = p.reader()
    r.raw_bytes(at - 0x0C)
    return [(r.u32(), r.string(), r.u32(), r.u32(), round(r.f32()), round(r.f32()), r.u8()) for _ in range(p.get('H', at - 2))]


class Domain(ServerTest):
    async def leader(self, name, guild, prof=1, level=3):
        c = await self.player(name, prof)
        await c.quiet(.7)
        give_levels(self.srv, c, 100)
        c.p.attrs[A.COINS] = 900_000_000
        c.send(13005, '15s', guild.encode())
        await c.expect(13069)
        c.p.guild.update(level=level, money=60_000_000, exp=4_000_000)
        c.forget()
        return c, c.p.guild

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.d = self.world.domains
        self.d.forced = True

    async def test_declaring(self):
        a, g = await self.leader('Ann', 'Dawn')
        i = 480
        a.send(23608, 'IIB', i, 7_000_000, 1)
        await a.quiet()
        self.assertEqual(self.d.attackers, {})                         # not the time for it
        self.d.turn(2)
        r = (await a.expect(23602, lambda p: p.raw[16] == 2)).reader()
        self.assertEqual((r.u32(), r.u8(), r.u16(), r.u32(), r.u32(), r.u8()), (0, 2, 33, 480, 480, 4))
        a.send(23608, 'IIB', 481, 300_000_000, 1)                      # advanced: three territories first
        await a.quiet()
        self.assertEqual(self.d.attackers, {})
        a.send(23608, 'IIB', i, 7_000_000, 1)
        r = (await a.expect(23603)).reader()
        self.assertEqual((r.u32(), r.u32(), r.u8(), r.u32(), r.u32(), r.string(), r.u16(), r.u32(), r.string()), (i, i, 1, 0, 0, '', 1, g['id'], 'Dawn'))
        r = (await a.expect(23605)).reader()
        self.assertEqual((r.u32(), r.u32()), (i, 7_000_000))
        self.assertEqual((a.p.attrs[A.COINS], g['money'], g['exp']), (900_000_000 - 7_000_000 - 300_000, 60_000_000 - 131_250, 4_000_000 - 4375))
        a.send(23610, 'I', i)
        self.assertEqual((await a.expect(23611)).get('IIIH', 12), (i, 0, 4, 2))
        a.send(23609, 'I', i)
        await a.expect(23605, lambda p: p.get('I', 12) == 0)
        self.d.owner = {481: g['id'], 482: g['id']}
        self.assertIn('adjacent', self.d.refuse(a.p, 512))
        self.assertIsNone(self.d.refuse(a.p, 485))
        a.send(23612, 'I', 481)
        r = (await a.expect(23603)).reader()
        self.assertEqual(self.d.base, {g['id']: 481})
        self.assertEqual(self.srv.db.load('domains')['base'], {str(g['id']): 481})

    async def test_battle(self):
        a, ga = await self.leader('Ann', 'Dawn')
        b, gb = await self.leader('Ben', 'Dusk', 3)
        i = 480
        self.d.owner[i] = gb['id']
        self.d.turn(2)
        self.d.declare(a.p, i, 7_000_000)
        self.d.turn(4)
        await self.beside(a, 1928)
        await self.beside(b, 1928)
        for c in (a, b):
            c.send(23607, 'IB', i, 3 if c is b else 1)
            await c.expect(1020)
            await c.loaded()
        from boi.systems import guild_domain as D
        game, hostile = a.p.map.game, self.world.combat.hostile
        self.assertIs(b.p.map, a.p.map)
        self.assertAlmostEqual(a.p.x, D.ENTRANCES[1][0], delta=2)
        self.assertEqual((a.p.map_id, self.d.moves(a.p)), (i, 4))       # a phase set by a GM costs no Movement
        self.assertTrue(self.world.combat.hostile(a.p, b.p) and self.world.combat.hostile(a.p, game.crystal))
        self.assertFalse(self.world.combat.hostile(b.p, game.crystal))
        game.next = 0
        marks = entries(await a.expect(21507))
        self.assertEqual((len(marks), {m[3] for m in marks}), (6, {ga['id'], gb['id'], 0}))
        cars = entries(await a.expect(21511), 0x10)
        self.assertEqual(len(cars), 8)
        self.assertEqual([m[1] for m in entries(await a.expect(21508))], ['Ann'])
        # the vehicle
        v = next(m for m in game.map.monsters.values() if m.monster_id == 59256 and m.guild_id == ga['id'])
        a.p.x, a.p.y = v.x, v.y
        a.p.map.refresh(a.p)
        await a.quiet()
        self.assertTrue(any(p.op == 23527 and p.get('II', 12) == (v.eid, ga['id']) for p in a.log))
        a.send(23530, 'I', v.eid)
        self.assertEqual((await a.expect(23522)).get('IIB', 12), (v.eid, 59256, 1))
        a.walk(v.x + 1, v.y)
        await a.quiet()
        self.assertEqual((round(v.x, 2), a.p.vehicle), (round(a.p.x, 2), v))
        gate = game.gates[0]
        self.assertEqual(self.world.combat.hit(a.p, gate, _any()), (0, 1))                # a sword does nothing to a gate
        self.assertEqual(self.world.combat.hit(v, gate, _any()), (1, 0))
        self.assertEqual(self.world.combat.hit(v, game.crystal, _any()), (0, 1))          # gates first
        v.x, v.y = gate.x + 2, gate.y
        hp = gate.hp
        a.send(11002, 'IIHff', v.eid, gate.eid, 3867, 0.0, 0.0)
        await a.expect(11003)
        self.assertEqual(gate.hp, hp - 1)
        a.send(23532, 'BB', 2, 0)
        self.assertEqual((await a.expect(23524)).get('BB', 12), (2, 0))
        a.send(23531, 'IB', v.eid, 0)
        await a.expect(23523)
        self.assertIsNone(a.p.vehicle)
        self.world.combat.kill(v, gate)
        self.assertEqual(self.world.combat.hit(a.p, game.crystal, _any()), (1, 0))
        self.world.combat.kill(a.p, b.p)
        b.send(18603, 'B', 2)
        await b.expect(12511)
        self.assertAlmostEqual(b.p.x, D.KEEP[0], delta=3)
        gold = game.energy['Gold']
        gold.hate = {a.eid: 1}
        self.world.combat.kill(a.p, gold)
        gold = game.energy['Gold']
        self.assertEqual((gold.monster_id, gold.camp, hostile(b.p, gold), hostile(a.p, gold)), (59280, 'A', True, False))
        game.grow()
        self.assertEqual(sum(isinstance(m, D.Vehicle) and m.camp == 'A' for m in game.map.monsters.values()), 5)
        gold.hate = {b.eid: 1}
        self.world.combat.kill(b.p, gold)
        self.assertEqual(game.energy['Gold'].monster_id, 59285)
        game.crystal.hate = {a.eid: 1}
        self.world.combat.kill(a.p, game.crystal)
        self.assertEqual((await b.expect(21509)).get('BI', 12), (0, ga['id']))
        self.assertEqual((self.d.owner[i], self.d.result[i]), (ga['id'], 0))
        self.assertEqual(self.world.bags.count(a.p, 4988), 20)
        a.send(21506)
        await a.expect(1020)
        self.assertEqual(a.p.map_id, 173)
        coins = a.p.attrs[A.COINS]
        self.d.turn(5)
        self.assertEqual((a.p.attrs[A.COINS] - coins, self.d.battles, b.p.map_id), (2_100_000, {}, 173))
        # foraging
        await a.loaded()
        await b.quiet()
        a.send(23607, 'IB', i, 0)
        await a.expect(1020)
        await a.loaded()
        gem = next(m for m in a.p.map.monsters.values() if m.monster_id == 41091)
        gem.hate = {a.eid: 1}
        self.world.combat.kill(a.p, gem)
        self.assertGreater(self.world.bags.count(a.p, 4667), 0)

    async def test_defended(self):
        a, ga = await self.leader('Ann', 'Dawn')
        self.d.turn(2)
        self.d.declare(a.p, 500, 7_000_000)
        self.d.turn(4)
        self.d.enter(a.p, 500, 0)
        await a.expect(1020)
        await a.loaded()
        self.d.turn(1)                                                 # time over, nobody owned it before
        await a.expect(21509)
        self.assertEqual((self.d.owner, a.p.map.key), ({}, None))


def _any():
    from boi.skills import BOOK
    return BOOK.get(3867, 1)


if __name__ == '__main__':
    unittest.main()
