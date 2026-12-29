"""Doors, dungeons, Endless Stairs and monster skills."""
import unittest
from unittest import mock

from fake_client import ServerTest, give_levels
from boi import dungeon_data as D
from boi.data import DATA
from boi.real import REAL
from boi.systems import dungeons as G


def lines(pkt):
    """[(option, text)] of an 11505"""
    out = []
    for i in range(pkt.get('B', 0x15)):
        e = pkt.raw[0x16 + 0x42 * i:0x16 + 0x42 * (i + 1)]
        if e[0] == 1:
            out.append((e[65], e[1:65].split(b'\0')[0].decode()))
    return out


class Dungeons(ServerTest):
    async def ask(self, c, npc, text):
        """Open an NPC's dialogue and click the line that holds the text."""
        c.forget()
        c.send(11504, 'IB', npc, 0)
        n = next(o for o, t in lines(await c.expect(11505)) if text in t)
        c.send(18702, 'IB', npc, n)

    async def test_all_layouts(self):
        for d in D.ALL:
            for m in d.maps:
                self.assertIn(m, DATA.maps)
                for area in G.route(m):
                    for x, y in area:
                        self.assertTrue(DATA.walk(m).free(x, y), (d.name, m, x, y))
            for need, guards, bosses, _ in d.modes.values():
                self.assertTrue(bosses)
                self.assertTrue(all(DATA.monsters[i].fights for i in guards + bosses), d.name)

    async def test_door_and_back(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 40)
        meryl = await self.beside(a, 199)
        await self.ask(a, meryl, 'Foraging Grounds')
        self.assertEqual((await a.expect(1020)).get('I', 12), 59)
        await a.loaded()
        arsik = await self.beside(a, 200)
        await self.ask(a, arsik, 'Exit Foraging Grounds' if REAL.scripts['npc'] else 'Return to Atlantis')
        self.assertEqual((await a.expect(1020)).get('I', 12), 475)

    @mock.patch.object(G, 'ANYTIME', set())                      # ours, not the original one
    async def test_clear_a_dungeon(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 60)
        gate = await self.beside(a, 1908)
        await self.ask(a, gate, 'Specter Island, Easy')
        self.assertEqual((await a.expect(1020)).get('I', 12), 222)
        await a.loaded()
        run = p.map.game
        self.assertIsInstance(run, G.Run)
        self.assertEqual(len(run.left), 5)
        self.assertGreater(len(p.map.monsters), 30)
        self.assertEqual(G.used(p, 'specter')[1], 1)
        exp = p.attrs[5], p.level
        bosses = {m.eid: m for m in p.map.monsters.values() if m.eid in run.left}
        self.assertIn('Pirate Captain Barbert', [m.name for m in bosses.values()])
        for m in bosses.values():
            m.hate = {p.eid: 1}
            self.world.combat.kill(p, m)
        self.assertTrue(run.done)
        self.assertNotEqual((p.attrs[5], p.level), exp)
        way_out = next(n for n in p.map.npcs.values() if any(t.startswith('Leave') for t, *_ in getattr(n, 'lines', ())))
        p.x, p.y = way_out.x, way_out.y
        a.forget()
        await self.ask(a, way_out.eid, 'Leave')
        self.assertEqual((await a.expect(1020)).get('I', 12), 7)

    @mock.patch.object(G, 'ANYTIME', set())
    async def test_party_mode(self):
        cs = [await self.player(n) for n in ('Ann', 'Bob', 'Cid')]
        ps = [give_levels(self.srv, c, 60) for c in cs]
        for c in cs:
            gate = await self.beside(c, 1908)
        await self.ask(cs[0], gate, 'Specter Island, Normal')
        await cs[0].quiet()
        self.assertIsNone(ps[0].map.key)                       # alone: refused
        teams = self.world.teams
        t = teams.create(ps[0])
        teams.add(t, ps[1])
        teams.add(t, ps[2])
        await self.ask(cs[0], gate, 'Specter Island, Normal')
        for c in cs:
            self.assertEqual((await c.expect(1020)).get('I', 12), 222)
        self.assertEqual(len({id(p.map) for p in ps}), 1)

    async def test_stairs(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 120)
        npc = await self.beside(a, D.STAIRS_NPC)
        await self.ask(a, npc, 'Climb')
        self.assertEqual((await a.expect(1020)).get('I', 12), 1001)
        await a.loaded()
        f = p.map.game
        for m in [m for m in p.map.monsters.values()]:
            m.hate = {p.eid: 1}
            self.world.combat.kill(p, m)
        self.assertEqual(p.vars['stairs']['best'], 1)
        f.next_at = 1.0
        self.assertEqual((await a.expect(1020)).get('I', 12), 1002)

    async def test_boss_uses_its_skills(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 100)
        mo = p.map.spawn_group(DATA.monsters[51115], p.x + 2, p.y, 1)[0]
        await a.expect(1046, lambda q: q.eid == mo.eid)
        mo.hate, mo.next_special = {p.eid: 1}, 0
        await a.expect(11003, lambda q: q.get('I', 12) == mo.eid and q.get('H', 0x1C) in range(8601, 8644), timeout=6)


if __name__ == '__main__':
    unittest.main()
