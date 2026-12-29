"""The fight formulas and level tables taken over from the original server."""
import statistics
import unittest
from types import SimpleNamespace as N

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi import pets, stats
from boi.data import DATA
from boi.entities import Monster
from boi.real import REAL

BLOW = N(id=0, phys=100, magic=0, flat=0, ignore_def=False, curhp_pct=0, maxhp_pct=0, maxmp_pct=0, element=None)


class Rules(ServerTest):
    async def fighter(self, name, prof, level=1):
        c = await self.player(name, prof)
        return give_levels(self.srv, c, level) if level > 1 else c.p

    def monster(self, p, **values):
        mo = Monster(DATA.monsters[10001], p.x, p.y)
        row = object.__new__(type(mo.row))
        for k in type(mo.row).__slots__:
            setattr(row, k, values.get(k, getattr(mo.row, k)))
        mo.row, mo.map = row, p.map
        return mo

    async def test_attack_less_defence(self):
        p = await self.fighter('Ann', 1)
        p.attrs.update({A.ATK_MIN: 100, A.ATK_MAX: 100, A.HIT: 10 ** 6, A.CRIT: 0, A.LUCKY_HIT: 0, A.HOLY_HIT: 0, A.FIRE_ATK: 0, A.ICE_ATK: 0, A.LIGHT_ATK: 0, A.DARK_ATK: 0})
        hit = lambda **v: max(self.world.combat.hit(p, self.monster(p, **v), BLOW)[0] for _ in range(20))
        self.assertAlmostEqual(hit(defence=30), 70, delta=4)                # some weapons add a little
        self.assertAlmostEqual(hit(defence=500), 5, delta=1)                          # never less than a twentieth

    async def test_accuracy_against_dodge(self):
        p = await self.fighter('Ann', 1)
        p.attrs.update({A.ATK_MIN: 100, A.ATK_MAX: 100, A.HIT: 100})
        mo = self.monster(p, dodge=300, level=1)
        landed = statistics.mean(self.world.combat.hit(p, mo, BLOW)[0] > 0 for _ in range(4000))
        self.assertAlmostEqual(landed, .8 ** 3 + .005, delta=.04)

    async def test_levels(self):
        w, m = await self.fighter('Ann', 1), await self.fighter('Bob', 4)
        w.equipment.clear(), m.equipment.clear()
        stats.recompute(w), stats.recompute(m)
        self.assertEqual((w.max_hp, w.attrs[A.STR], w.attrs[A.ATK_MAX]), (612 + 5 * 20, 7, 9))
        self.assertEqual((m.max_hp, m.attrs[A.INT], m.attrs[A.MAGIC_ATK]), (367 + 2 * 15, 9, 11))
        for prof in range(1, 7):
            rows = [stats.growth(prof, n) for n in range(1, stats.MAX_LEVEL + 1)]
            for a, b in zip(rows, rows[1:]):
                self.assertTrue(all(y >= x for x, y in zip(a, b)), (prof, a, b))

    @unittest.skipUnless(REAL.classes, 'no server tables')
    async def test_curves_follow_the_tables(self):
        for prof in '12345':
            for level, row, *_ in REAL.classes[prof]:
                if int(level) <= 150:
                    real, own = stats.growth(int(prof), int(level)), [row[k] for k in ('Strength', 'HPMax', 'MPMax')]
                    self.assertEqual([real[0], real[5], real[6]], own)

    async def test_a_beginner_can_fight(self):
        for prof in range(1, 7):
            p = await self.fighter('Ann%d' % prof, prof)
            s = BLOW if prof < 4 else N(**{**BLOW.__dict__, 'phys': 0, 'magic': 100})
            mo = Monster(DATA.monsters[10001], p.x, p.y)
            mo.map = p.map
            blows = mo.max_hp / statistics.mean(self.world.combat.hit(p, mo, s)[0] for _ in range(300))
            taken = p.max_hp / statistics.mean(self.world.combat.hit(mo, p, BLOW)[0] for _ in range(300))
            self.assertLess(blows, 20, prof)
            self.assertGreater(taken, blows, prof)

    async def test_pets_keep_up(self):
        kind = next(k for k in pets.kinds().values() if not k.magic)
        for level in (3, 20, 50, 80):
            s = pets.stats(pets.make(kind, level))
            row = min((m for m in DATA.monsters.values() if m.kind == 'normal' and m.rank == 1 and m.exp and m.atk_max), key=lambda m: abs(m.level - level))
            self.assertGreater(s[A.ATK_MAX], row.defence, level)
            self.assertLess(s[A.DEF], max(row.atk_max * 1.5, 40), level)


if __name__ == '__main__':
    unittest.main()
