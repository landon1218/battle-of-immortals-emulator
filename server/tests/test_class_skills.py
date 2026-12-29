"""Skills with rules of their own (systems/class_skills.py), and every other class skill once."""
import asyncio
import unittest
from unittest import mock

from fake_client import A, ServerTest, give_levels
from boi import combat
from boi.data import DATA
from boi.skills import BOOK


class ClassSkills(ServerTest):
    async def fighter(self, name, prof, level=100):
        c = await self.player(name, prof)
        p = give_levels(self.srv, c, level)
        p.skills.update({i: top for i, top in BOOK.by_profession[prof].items()})
        self.world.combat.changed(p)
        p.hp, p.mp, p.sp = p.max_hp, p.max_mp, p.max_sp
        return c, p

    def foe(self, p, dx=2.0, monster=20239):
        m = p.map.spawn_group(DATA.monsters[monster], p.x + dx, p.y, 1)[0]
        m.next_think = float('inf')
        return m

    def cast(self, p, t, sid):
        p.cooldowns.clear()
        p.casting, p.mp, p.sp = None, p.max_mp, p.max_sp
        self.world.combat.use(p, t.eid if t else p.eid, sid)

    async def test_berzerker_and_champion(self):
        c, p = await self.fighter('Ann', 1)
        self.cast(p, None, 8025)
        self.assertEqual(p.buffs[10025].charges, 12)
        mo = self.foe(p)
        combat.random.seed(1)
        for _ in range(60):                                      # Counter answers some of the blows
            p.buffs.clear()
            p.cooldowns.clear()
            p.hp = p.max_hp
            self.world.combat.resolve(mo, p, BOOK.get(9502, 1), None, None, combat.BOTH)
        self.assertLess(mo.hp, mo.max_hp)
        d, q = await self.fighter('Bob', 2)
        foes = [self.foe(q, x) for x in (2, 3, 4)]
        self.cast(q, None, 8105)
        for m in foes:
            self.assertLess(m.hp, m.max_hp)
            self.assertIn(q.eid, m.hate)

    async def test_slayer_and_magus(self):
        c, p = await self.fighter('Ann', 3)
        self.cast(p, None, 8222)
        self.assertIn(combat.SHADOW_WARD, p.buffs)
        self.assertEqual(self.world.combat.hit(self.foe(p), p, BOOK.get(8616, 1)), (0, combat.MISS))
        d, q = await self.fighter('Bob', 4)
        x, y = q.x, q.y
        self.cast(q, None, 8314)
        self.assertGreater((q.x - x) ** 2 + (q.y - y) ** 2, 4)
        self.cast(q, None, 8322)
        hp, mp = q.hp, q.mp
        self.world.combat.resolve(self.foe(q), q, BOOK.get(8601, 1), None, None, combat.BOTH)
        self.assertGreaterEqual(q.hp, hp - 1)
        self.assertLessEqual(q.mp, mp)

    async def test_heretic_revives(self):
        c, p = await self.fighter('Ann', 5)
        d, q = await self.fighter('Bob', 1)
        q.x, q.y = p.x + 1, p.y
        self.world.combat.kill(q, q)
        self.assertTrue(q.dead)
        self.cast(p, q, 8427)
        await c.quiet(BOOK.get(8427, 1).cast_ms / 1000 + .5)
        self.assertFalse(q.dead)
        self.assertGreater(q.hp, 500)
        await d.expect(18604)

    async def test_summoner(self):
        c, p = await self.fighter('Ann', 6)
        mo = self.foe(p, 4)
        mo.hp = mo.max_hp = 10 ** 7
        p.sp = p.max_sp
        with mock.patch('boi.combat.random.random', return_value=.5):         # one blow in twenty misses; that is not what is tested
            self.cast(p, mo, 12002)
            await c.quiet(BOOK.get(12002, 1).cast_ms / 1000 + .4)
        self.assertLess(mo.hp, mo.max_hp)
        self.cast(p, None, 12020)
        self.assertEqual(p.buffs[14020].charges, 5)
        self.cast(p, mo, 12011)
        await c.quiet(BOOK.get(12011, 1).cast_ms / 1000 + .6)
        self.assertIn(14026, mo.buffs)
        self.world.combat.add_status(p, mo, BOOK.status(10634, 1))
        p.buffs[10634].source = mo.eid
        from boi.systems import class_skills as C
        C.purify(self.world, p, None, BOOK.get(12016, 1))
        self.assertNotIn(10634, p.buffs)

    async def test_every_skill_of_every_class(self):
        for prof, name in enumerate(('Ann', 'Bob', 'Cid', 'Dan', 'Eva', 'Fay'), 1):
            c, p = await self.fighter(name, prof)
            idle = []
            for sid, top in BOOK.by_profession[prof].items():
                s = BOOK.get(sid, top)
                if s.passive:
                    continue
                mo = self.foe(p)
                mo.hp = mo.max_hp = 10 ** 8
                p.x, p.y, p.hp, p.sp = mo.x - 2, mo.y, p.max_hp // 2, p.max_sp
                for _ in range(8):                                     # blows may miss
                    p.buffs.clear()
                    self.cast(p, mo if s.target == 100 else None, sid)
                    self.world.combat.pending, due = [], self.world.combat.pending
                    for _, fn in due:
                        fn()
                    works = mo.hp < mo.max_hp or mo.buffs or p.buffs or p.hp > p.max_hp // 2 or sid in combat.SPECIAL or s.dash
                    if works:
                        break
                if not works:
                    idle.append((sid, s.name))
                await asyncio.sleep(0)
                p.map.remove(mo)
            self.assertEqual(idle, [], 'class %d' % prof)


if __name__ == '__main__':
    unittest.main()
