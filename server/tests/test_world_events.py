"""Timed events, digging, offerings and exchanges."""
import datetime
import unittest

from fake_client import A, ServerTest, give_levels
from boi.data import DATA
from boi.systems import world_events as W


class WorldEvents(ServerTest):
    def gather(self, p, mo):
        mo.hate = {p.eid: 1}
        self.world.combat.kill(p, mo)

    def test_schedule(self):
        at = lambda *x: datetime.datetime(2026, 12, *x)
        self.assertTrue(W.Loki.due(at(23, 20, 10)))                 # a Wednesday
        self.assertFalse(W.Loki.due(at(24, 20, 10)))
        self.assertTrue(W.Feast.due(at(24, 21, 0)))
        self.assertFalse(W.Feast.due(at(24, 21, 16)))
        self.assertTrue(W.Adventurer.due(at(13, 16, 0)))
        self.assertFalse(W.Adventurer.due(at(20, 16, 0)))

    async def test_nexus_loki_feast(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 100)
        for cls in W.EVENTS.values():                               # whatever the clock says
            self.addCleanup(setattr, cls, 'due', cls.__dict__['due']) if 'due' in cls.__dict__ else self.addCleanup(delattr, cls, 'due')
            cls.due = classmethod(lambda cls, now: False)
        for key in ('nexus', 'loki', 'feast'):
            W.start(self.world, key).forced = True
        n, l, f = (self.world.happening[k] for k in ('nexus', 'loki', 'feast'))
        await self.go(a, n.boss.x, n.boss.y, n.boss.map.id)
        self.gather(p, n.boss)
        chests = [e for e in n.alive if e.name == 'Lunar Arc Chest']
        self.assertEqual(len(chests), 16)
        for c in chests[:5]:
            self.gather(p, c)
        self.assertGreaterEqual(self.world.bags.count(p, W.NIGHTLIGHT), 5)
        W.trade_nightlight(self.world, p)
        generals = [e for e in l.alive if e.row.rank >= 5 and 'Wraith' not in e.name]
        self.assertGreaterEqual(len(generals), 4)
        await self.go(a, generals[0].x, generals[0].y, 44)
        have = sum(it['count'] for it in p.bags.values())
        self.gather(p, generals[0])
        self.assertGreater(sum(it['count'] for it in p.bags.values()), have)
        f.tick(0)
        self.assertEqual(len(f.alive), W.SHARDS_LYING)
        coins = p.attrs[A.COINS]
        for _ in range(W.SHARDS):
            f.killed(p, f.alive[0])
        self.assertEqual(f.winners, [p.eid])
        self.assertGreater(p.attrs[A.COINS], coins)
        self.assertTrue(self.world.bags.count(p, 62630))
        W.stop(self.world, 'feast')
        self.assertFalse(any(m.name == 'Star Shard' and m.summoned for m in f.map.monsters.values()))

    async def test_digging(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 50)
        ev = W.start(self.world, 'ruins')
        ev.forced = True
        for _ in range(W.SHOVELS_A_DAY + 2):
            W.give_shovel(self.world, p)
        self.assertEqual(self.world.bags.count(p, W.SHOVEL), W.SHOVELS_A_DAY)
        x, y = ev.hot[132]
        await self.go(a, x, y, 132)
        slot = next(k for k, it in p.bags.items() if it['id'] == W.SHOVEL)
        for _ in range(3):
            p.item_cooldowns.clear()
            a.send(17002, 'BBI', *slot, 0)
            await a.quiet()
        self.assertLess(self.world.bags.count(p, W.SHOVEL), W.SHOVELS_A_DAY)
        W.start(self.world, 'probe').forced = True
        W.lend_probe(self.world, p)
        self.assertFalse(W.probe(self.world, p))                     # tells the map
        for _ in range(W.PROBES):
            done = W.probe(self.world, p)                           # points to the next place, or finds it when that is right here
            if p.vars.get('probe', {}).get('at'):
                p.map_id, p.x, p.y = p.vars['probe']['at']
                done = W.probe(self.world, p)
        self.assertTrue(done)

    async def test_offerings(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 50)
        w = self.world
        for _ in range(2):
            W.take_seed(w, p)
        self.assertEqual(w.bags.count(p, W.SEED), 1)
        exp = p.attrs[A.EXP]
        W.offer_seed(w, p)
        self.assertGreater(p.attrs[A.EXP], exp)
        for i in W.DREAM_PARTS:
            w.bags.give_new(p, i, 1)
        W.trade_dream(w, p)
        self.assertEqual(w.bags.count(p, W.DREAM_DUST), 1)
        w.bags.give_new(p, 40001 if DATA.item(40001) else next(i.id for i in DATA.item_infos.values() if i.type == 9), 10)
        ore = next(i.id for i in DATA.item_infos.values() if i.type == 9)
        w.bags.give_new(p, ore, 20)
        W.offer_thor(w, p)
        self.assertEqual(p.vars['thor'], 1)

    async def test_escort(self):
        a = await self.player('Ann')
        p, qs = give_levels(self.srv, a, 13), self.world.quests
        q = qs.all[519]
        await self.go(a, 174, 176, 129)
        p.quests_done[q.before] = [1, 0, 1]
        self.assertEqual(qs.accept(p, q), 0)
        servant = p.map.monsters[p.quests[519]['escort']]
        self.assertFalse(self.world.combat.hostile(p, servant))
        for x, y in ((160, 160), (151, 146)):
            p.x, p.y = x, y
            for _ in range(60):
                qs.lead(p, q, p.quests[519])
                p.map.tick(0, .5)
        self.assertTrue(p.quests[519].get('there'), (servant.x / 2.56, servant.y / 2.56))
        p.map.remove(servant)
        p.quests[519].pop('there')
        qs.lead(p, q, p.quests[519])
        self.assertEqual(p.quests[519]['state'], 3)                 # lost with the one to protect


if __name__ == '__main__':
    unittest.main()
