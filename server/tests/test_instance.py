"""Private copies of maps (World.instance)."""
import unittest

from fake_client import ServerTest


class Instances(ServerTest):
    async def test_private_copy(self):
        a, b = await self.player('Inna'), await self.player('Outer')
        w = self.world
        m = w.instance(128, 'k')
        self.assertIsNot(m, w.map(128))
        self.assertIs(m, w.instance(128, 'k'))
        home = (a.p.map_id, a.p.x, a.p.y)
        w.teleport(a.p, 128, 92, 210, m)
        await a.expect(1020)
        await a.loaded()
        await a.quiet(.7)
        self.assertNotIn(b.eid, a.seen)
        w.teleport(a.p, 128, 100, 205)                   # moving inside keeps the copy
        self.assertIs(a.p.map, m)
        w.leave_instance(a.p)
        self.assertIs(a.p.map, w.map(128))
        self.assertAlmostEqual(a.p.x, home[1], delta=2)
        self.assertNotIn('outside', a.p.vars)
        m.linger = 0
        await a.quiet(.6)
        self.assertNotIn((128, 'k'), w.maps)

    async def test_logout_inside_and_side_rules(self):
        a, b = await self.player('Inna'), await self.player('Outer')
        w = self.world
        m = w.instance(259, 7, monsters=False)
        self.assertFalse(m.monsters)

        class Game:
            ended = 0
            hostile = staticmethod(lambda x, y: x is not y)
            revive_at = staticmethod(lambda p: (150.0, 150.0))

            def closed(self):
                self.ended += 1
        m.game = Game()
        for c in (a, b):
            w.teleport(c.p, 259, 153, 153, m)
        self.assertTrue(w.combat.hostile(a.p, b.p))
        self.assertEqual(a.p.vars['outside'][0], 128)
        rid = a.eid
        a.p.session.leave_world()
        role = self.srv.db.role(rid)
        self.assertEqual(role['state']['map'], 259)
        c = self.clients[0]
        c.close()
        from fake_client import FakeClient
        n = FakeClient('inna')
        self.clients.append(n)
        await n.login(self.srv.port)
        await n.enter(rid)
        self.assertEqual(w.players[rid].map_id, 128)
        w.close_instance(m)
        self.assertEqual((b.p.map_id, m.game.ended), (128, 1))


if __name__ == '__main__':
    unittest.main()
