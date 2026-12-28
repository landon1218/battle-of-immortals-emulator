"""Exalted levels, exalted skills, rebirth point."""
import unittest

from fake_client import ServerTest, give_levels  # noqa: I001  (sets the import path)
from boi import attrs as A
from boi.data import DATA
from boi.systems import field_level as F


class FieldLevels(ServerTest):
    async def test_exalt_level_up_and_bonus(self):
        a = await self.player('Exa')
        p, w = a.p, self.world
        self.assertFalse(w.field.exalt(p))                       # too low
        give_levels(self.srv, a, 120)
        hp = p.max_hp
        self.assertTrue(w.field.exalt(p))
        await a.quiet()
        self.assertEqual((a.attrs[209], a.attrs[212]), (1, F.need(1)))
        row = next(r for r in DATA.rows('sWarriorField') if r[0] == '1')
        self.assertGreaterEqual(p.max_hp, hp + int(row[9]))
        a.forget()
        a.send(11039)                                            # not enough exaltation yet
        await a.quiet()
        self.assertEqual(p.field_level, 1)
        w.field.gain(p, F.need(1) + 7)
        got = await a.expect(11041)
        self.assertEqual(got.get('QQ', 12), (F.need(1) + 7, F.need(1) + 7))
        a.send(11039)
        await a.expect(1041, lambda q: any(q.get('Hq', 16 + 10 * i) == (209, 2) for i in range(q.get('i', 12))))
        self.assertEqual((p.field_level, p.attrs[210], p.attrs[211]), (2, 7, 1))

    async def test_monsters_and_quest(self):
        a = await self.player('Exb')
        p, w = a.p, self.world
        give_levels(self.srv, a, 125)
        w.emit('quest', p, w.quests.all[F.EXALT_QUEST])
        self.assertEqual(p.field_level, 1)
        mo = p.map.spawn_group(DATA.monsters[53201], p.x, p.y, 1)[0]
        w.emit('kill', p, mo)
        self.assertEqual(p.attrs[210], mo.row.exp)

    async def test_learn_exalted_skill(self):
        a = await self.player('Exc')
        p, w = a.p, self.world
        give_levels(self.srv, a, 120)
        F.set_level(w, p, 1)
        p.skills[8002] = 9
        p.attrs[A.COINS] = 5_000_000
        w.field.gain(p, 2_000_000)
        a.send(11040, 'I', 8028)
        await a.quiet()
        self.assertNotIn(8028, p.skills)                          # Rage has to be level 10
        p.skills[8002] = 10
        a.forget()
        a.send(11040, 'I', 8028)
        gone = await a.expect(11016)
        self.assertEqual(gone.get('BBH', 12), (2, 0, 8002))
        new = await a.expect(11016)
        self.assertEqual(new.get('BBHH', 12), (1, 0, 8028, 1))
        self.assertEqual(p.attrs[210], 2_000_000 - 356511)
        self.assertEqual(p.attrs[A.COINS], 5_000_000 - 2519089)
        from boi.training import new_skills
        new_skills(w, p)
        self.assertNotIn(8002, p.skills)
        a.send(11015, 'H', 8028)                                  # level 2 costs an exalted skill point
        await a.quiet()
        self.assertEqual(p.skills[8028], 1)
        p.attrs[F.POINTS] = 1
        a.send(11015, 'H', 8028)
        await a.expect(11016, lambda q: q.get('H', 14) == 8028)
        self.assertEqual(p.skills[8028], 2)
        self.assertEqual(p.attrs[F.POINTS], 0)

    async def test_rebirth_point(self):
        a = await self.player('Exd')
        npcs = a.p.map.npcs.values()
        a.p.x, a.p.y = max(((x, y) for x in range(20, 300, 10) for y in range(20, 300, 10)), key=lambda q: min(abs(q[0] - n.x) + abs(q[1] - n.y) for n in npcs))
        a.send(11012)
        await a.quiet()
        self.assertNotIn('rebirth', a.p.vars)
        npc = next(iter(a.p.map.npcs.values()))
        a.p.x, a.p.y = npc.x, npc.y
        a.send(11012)
        await a.quiet()
        self.assertEqual(a.p.vars['rebirth'][0], 128)


if __name__ == '__main__':
    unittest.main()
