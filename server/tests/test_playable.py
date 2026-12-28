"""What a new player runs into in the first minutes: staying where he is, walking far, and monsters he can reach and hurt."""
import collections
import unittest

from fake_client import A, ServerTest, give_levels, place
from boi.data import DATA
from boi.skills import BOOK
from boi.world import MapInstance


class Playable(ServerTest):
    async def test_quest_reward_leaves_the_player_where_he_is(self):
        a = await self.player('Ann')
        p, q = a.p, self.world.quests.all[501]
        await self.beside(a, q.accept_npc)
        self.world.quests.accept(p, q)
        for i, n in q.needs:
            self.world.bags.give_new(p, i, n)
        for t, n in q.targets:
            for _ in range(n if t else 0):
                self.world.quests.killed(p, type('M', (), {'monster_id': t, 'name': ''}))
        await self.beside(a, q.finish_npc)
        await a.quiet()
        a.forget()
        was = p.map_id, p.x, p.y
        a.send(11508, 'H', 501)
        self.assertEqual((await a.expect(11509)).get('B', 0x14), 0)
        await a.quiet(.3)
        self.assertEqual((p.map_id, p.x, p.y), was)
        self.assertFalse(a.got(1020))

    async def test_only_real_places_are_travelled_to(self):
        """Reward_Success_Map is [0, 0, 0] for nearly every quest; the others are a map and a walkable spot in world units."""
        for q in self.world.quests.all.values():
            if any(q.goto) and q.goto[0] in DATA.maps:
                self.assertIsNotNone(DATA.walk(q.goto[0]).nearest_open(*map(float, q.goto[1:3])), q.id)

    async def test_position_reports_are_asked_for(self):
        """The client sends one 1184 and then nothing until 1304 arrives."""
        a = await self.player('Ann')
        await a.quiet(.3)
        for _ in range(4):
            a.forget()
            a.walk(a.pos[0] + .5, a.pos[1], stop=False)
            await a.expect(1304, timeout=1)

    async def test_late_report_of_a_long_walk_is_believed(self):
        a = await self.player('Ann')
        p, g = a.p, a.p.map.grid
        x, y = next((x, y) for x in range(20, 290, 5) for y in range(20, 290, 5) if g.line_free(x, y, x + 25, y))
        place(self.srv, a, x, y)
        await a.quiet(.2)
        a.forget()
        p.move_time -= 25 / p.speed                       # the time the walk takes
        a.walk(p.x + 25, p.y, stop=False)
        await a.quiet(.4)
        self.assertAlmostEqual(p.x, x + 25, delta=1.5)
        self.assertFalse([m for m in a.got(1154) if m.get('I', 14) == a.eid])

    async def test_monsters_stand_on_open_ground_and_apart(self):
        for map_id, points in DATA.monster_points.items():
            m = MapInstance(self.world, map_id)
            spots = collections.defaultdict(collections.Counter)
            for e in m.monsters.values():
                self.assertTrue(m.grid.free(e.x, e.y), (map_id, e.row.name, e.x, e.y))
                spots[round(e.x, 1), round(e.y, 1)][e.row.id] += 1
            self.assertLessEqual(max((sum(c.values()) for c in spots.values()), default=1), 2, map_id)       # the table has two kinds on one point
            self.assertNotIn((0.0, 0.0), spots)

    async def test_monster_walks_around_an_obstacle(self):
        g = self.world.map(128).grid
        done = 0
        for mo in self.world.map(128).monsters.values():
            for dx, dy in ((14, 0), (0, 14), (-14, 0), (0, -14)):
                x, y = mo.x, mo.y
                if not g.free(x + dx, y + dy) or g.line_free(x, y, x + dx, y + dy):
                    continue
                for _ in range(40):
                    step = g.step_towards(x, y, mo.x + dx, mo.y + dy)
                    if not step:
                        break
                    self.assertTrue(g.free(*step))
                    x, y = step
                    if (x, y) == (mo.x + dx, mo.y + dy):
                        done += 1
                        break
        self.assertGreater(done, 5)

    async def test_character_stuck_in_rock_comes_back_to_the_camp(self):
        a = await self.player('Ann')
        p = a.p
        p.map.remove(p)
        p.map_id, p.x, p.y = 0, 1.28, 1.28
        self.world.enter(p)
        self.assertEqual(p.map_id, 128)
        self.assertTrue(p.map.grid.free(p.x, p.y))

    async def test_starter_rage_skills_hurt(self):
        for i in (8010, 8102, 8302, 8402, 12002):
            for level in (1, 2):
                s = BOOK.get(i, level)
                self.assertTrue(s.phys or s.magic or s.flat, (i, s.name, level))

    async def test_gift_timer_never_starts_at_zero(self):
        """From 0 the client counts on to 71582788 minutes."""
        from boi.systems import activities
        a = await self.player('Ann')
        a.p.vars['gifts'] = {'next': 0, 'ready': 1}
        a.forget()
        activities.offer_gift(a.p)
        self.assertGreater((await a.expect(20106)).get('I', 0x12), 0)


if __name__ == '__main__':
    unittest.main()
