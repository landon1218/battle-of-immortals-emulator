"""Gear services: looks, charms, glow, upgrades, awakening, reforging, sealing, transfer, deconstruction, compass."""
import struct
import unittest
from unittest import mock

from fake_client import A, ServerTest, give_levels
from boi import forge, gear
from boi.data import DATA
from boi.systems import gear_services as G

ids = {}


def item(name, **want):
    """id by exact name"""
    return next(i.id for i in DATA.item_infos.values() if i.name.strip() == name and all(getattr(i, k) == v for k, v in want.items()))


class Gear(ServerTest):
    async def hero(self, level=120, coins=50000000):
        c = await self.player('Ann')
        give_levels(self.srv, c, level)
        c.p.attrs[A.COINS] = coins
        c.p.bag_sizes[0] = 60
        return c

    def give(self, c, item_id, count=1, **extra):
        it = self.world.new_item(item_id, count, **extra)
        self.assertTrue(self.world.bags.give(c.p, it))
        return next(i for i in c.p.bags.values() if i['id'] == item_id and i['guid'] == it['guid'] or i['id'] == item_id and count > 1)

    def slot(self, c, it):
        return next(k[1] for k, i in c.p.bags.items() if i is it)

    async def ask(self, c, kind, fmt, *v):
        """13533 -> (coins, chance, id1, need1, id2, need2, have1, have2, note)"""
        body = struct.pack('<' + fmt, *v)
        c.send(13533, 'B', kind, raw=body.ljust(32, b'\0'))
        p = await c.expect(13533)
        self.assertEqual((len(p), p.get('B', 12)), (45, kind))
        return p.get('IH6Ih', 13)

    async def test_looks(self):
        a, b = await self.hero(), await self.player('Ben')
        hair = next(i for i in DATA.item_infos.values() if i.type == 17 and i._u('B', 0x94) == 0 and i._u('B', 0x95) == 0 and i.id != a.p.looks[0] and not i._u('H', 0xA0))
        a.send(13512, 'H', hair.id)
        for c in (a, b):
            p = await c.expect(13517)
            self.assertEqual((len(p), p.get('IHH', 12)), (26, (a.eid, a.p.looks[3], hair.id)))
        self.assertEqual((a.p.looks[0], a.p.attrs[A.COINS]), (hair.id, 50000000 - 5000))
        a.send(13514, 'H', hair.id)                                    # a hair style is no face
        await a.quiet()
        self.assertNotEqual(a.p.looks[3], hair.id)
        a.send(13516, 'B', 5)
        self.assertEqual((await b.expect(13518)).get('IB', 12), (a.eid, 5))

    async def test_charms(self):
        a = await self.hero()
        sword = self.give(a, 18103)
        sword['fortify'] = 6
        charm = self.give(a, 2201)
        a.send(13522, 'HHB', self.slot(a, sword), self.slot(a, charm), 0)
        await a.quiet()
        self.assertEqual((sword.get('insignia'), self.world.bags.count(a.p, 2201)), (1, 0))
        self.assertIn((A.ATK_MIN, 4, 0), gear.mods(sword, DATA.item(18103)))
        ham = self.give(a, item("Hephaestus' Hammer +7"))
        a.send(13547, 'QQ', sword['guid'], ham['guid'])
        await a.quiet()
        self.assertEqual((sword['fortify'], self.world.bags.count(a.p, ham['id'])), (7, 0))
        ring = self.give(a, 37715)
        t = self.give(a, 5570)
        a.send(13519, 'HHI', self.slot(a, t), self.slot(a, ring), 0)
        await a.quiet()
        self.assertEqual(ring['charm'], 5570)
        self.assertIn((A.FIRE_ATK, 0, 66), gear.mods(ring, DATA.item(37715)))
        off = self.give(a, 2500)
        a.send(13566, 'HHB', self.slot(a, ring), self.slot(a, off), 0)
        await a.quiet()
        self.assertEqual((ring.get('charm'), ring.get('bound'), self.world.bags.count(a.p, 5570)), (None, 1, 1))

    async def test_glow_and_bless(self):
        a = await self.hero()
        mail = self.give(a, 31081)
        ids, n, coins = DATA.item(31081).glow
        self.give(a, ids[1], n)
        a.send(13529, 'Q', mail['guid'])                               # needs fortify level 4
        await a.quiet()
        self.assertNotIn('glow', mail)
        mail['fortify'] = 4
        a.send(13529, 'Q', mail['guid'])
        await a.quiet()
        self.assertEqual((mail['glow'], self.world.bags.count(a.p, ids[1]), a.p.attrs[A.COINS]), (1, 0, 50000000 - coins))
        plain = gear.main_stats(mail, DATA.item(31081))
        self.give(a, DATA.item(31081).bless[0][0], 5)
        a.send(13530, 'Q', mail['guid'])
        await a.quiet()
        after = gear.main_stats(mail, DATA.item(31081))
        self.assertTrue(all(abs(after[k] - v * 1.15) < 2 for k, v in plain.items()))

    async def test_upgrades(self):
        a = await self.hero()
        bags = self.world.bags
        # Oracle ring -> Holy Ring with 4 Poseidon's Force
        ring, force = self.give(a, 37715, fortify=5), item("Poseidon's Force")
        self.give(a, force, 10)
        self.give(a, 2467)
        cost = await self.ask(a, 1, 'QQQB', ring['guid'], force, 0, 0)
        self.assertEqual((cost[1], cost[2], cost[3], cost[6], cost[8]), (10000, force, 4, 10, -1))
        a.send(13532, 'QHHBB', ring['guid'], force, 0, 1, 0)
        self.assertEqual((await a.expect(13534)).get('BB', 12), (1, 1))
        self.assertEqual((DATA.item(ring['id']).name, ring['fortify'], bags.count(a.p, force), bags.count(a.p, 2467)), ('Holy Ring (Brzk)', 5, 6, 0))
        a.send(13532, 'QHHBB', ring['guid'], force, 0, 0, 0)            # Holy -> Eloquent without a Glow of Athena
        await a.expect(13534)
        self.assertEqual((DATA.item(ring['id']).name, ring['fortify'], bags.count(a.p, force)), ('Eloquent Ring (Brzk)', 0, 0))
        # Talisman with a Charmstone
        t, stone = self.give(a, 5570), self.give(a, item('Charmstone LV2'))
        a.send(13532, 'QHHBB', t['guid'], stone['id'], 0, 0, 0)
        await a.expect(13534)
        self.assertEqual((t['id'], bags.count(a.p, stone['id'])), (5571, 0))
        # chalice: the texts say what a failure does
        cup = self.give(a, 20136)
        self.give(a, 59122, 30)
        cost = await self.ask(a, 1, 'QQQB', cup['guid'], 59122, 0, 4)
        self.assertEqual((cost[1], cost[3]), (G.CHALICE_CHANCE[5] * 100, 5))
        with mock.patch.object(G.random, 'random', return_value=.999):
            a.send(13532, 'QHHBB', cup['guid'], 59122, 0, 0, 4)
            self.assertEqual((await a.expect(13534)).get('BB', 12), (1, 0))
        self.assertEqual(DATA.item(cup['id']).name, 'Bronze Chalice LV4')
        cup['id'] = 20138
        with mock.patch.object(G.random, 'random', return_value=.999):
            a.send(13532, 'QHHBB', cup['guid'], 59122, 0, 0, 4)
            await a.expect(13534)
        self.assertEqual(cup['id'], 20131)
        cup['id'] = 20142
        with mock.patch.object(G.random, 'random', return_value=.999):
            a.send(13532, 'QHHBB', cup['guid'], 59122, 0, 0, 4)
            await a.expect(13534)
        self.assertEqual((bags.by_guid(a.p, cup['guid'])[1], bags.count(a.p, 65457)), (None, 1))
        # purify
        sword, gem = self.give(a, 18103, fortify=7), item('LV75 Soul Gear Purify Gem')
        self.give(a, gem)
        a.send(13532, 'QHHBB', sword['guid'], gem, 0, 0, 6)
        await a.expect(13534)
        self.assertEqual((sword['id'], sword['fortify'], DATA.item(sword['id']).purified), (19611, 7, True))
        # three jades make the next one
        jades = [self.give(a, 20270) for _ in range(3)]
        a.send(13532, 'QHHBB', jades[0]['guid'], 20270, 20270, 0, 8)
        self.assertEqual((await a.expect(13534)).get('BB', 12), (0, 1))
        self.assertEqual((bags.count(a.p, 20270), bags.count(a.p, 20271)), (0, 1))
        # fashion, medal, pet cards
        dress = self.give(a, 36221)
        self.give(a, 64398)
        a.send(13532, 'QHHBB', dress['guid'], 64398, 0, 0, 3)
        await a.expect(13534)
        self.assertTrue(1 <= len(dress['rand']) <= 3 and all(10 <= r[1] <= 30 for r in dress['rand']))
        medal = self.give(a, 21043)
        self.give(a, 59291, 5)
        a.send(13532, 'QHHBB', medal['guid'], 59291, 0, 0, 9)
        await a.expect(13534)
        self.assertEqual((medal['id'], bags.count(a.p, 59291)), (21044, 2))
        card = self.give(a, 60066)
        self.give(a, 60073)
        self.assertEqual((await self.ask(a, 1, 'QQQB', card['guid'], 60073, 0, 0))[1], 10000)
        a.send(13532, 'QHHBB', card['guid'], 60073, 0, 0, 7)
        await a.expect(13534)
        self.assertEqual(DATA.item(card['id']).name, 'Perfect Pingo Pirate Card')

    async def test_awake_reforge_seal(self):
        a = await self.hero()
        bags = self.world.bags
        sword = self.give(a, 18500)
        self.give(a, 59144, 99)
        before = gear.main_stats(sword, DATA.item(18500))
        cost = await self.ask(a, 7, 'QQQB', sword['guid'], 0, 0, 5)
        self.assertEqual((cost[0], cost[2], cost[3], cost[6], cost[8]), (53000, 59144, 10, 99, 1))
        a.send(13550, 'Q', sword['guid'])
        await a.quiet()
        self.assertEqual((sword['up'], bags.count(a.p, 59144)), (1, 89))
        after = gear.main_stats(sword, DATA.item(18500))
        self.assertEqual((after[A.ATK_MIN] - before[A.ATK_MIN], after[A.ATK_MAX] - before[A.ATK_MAX]), (3, 7))      # growth 3.0 and 7.2
        blade = self.give(a, 19631)
        old = [list(r) for r in blade['rand2']]
        self.assertGreaterEqual(len(old), 3)
        n, before = G.reforge_rules()[19631][1], a.p.attrs[A.COINS]
        self.give(a, 44118, 2 * n)
        a.send(13551, 'QBB', blade['guid'], old[0][0], 0)
        self.assertEqual((await a.expect(13551)).get('I', 12), 0)
        self.assertEqual((blade['rand2'][0], len(blade['rand2']), bags.count(a.p, 44118)), (old[0], len(old), 0))
        self.assertEqual(before - a.p.attrs[A.COINS], 2 * G.reforge_rules()[19631][4])
        self.assertLessEqual({r[0] for r in blade['rand2']}, set(gear.reforge_pool(19631)))
        a.send(13551, 'QBB', blade['guid'], 0, 0)
        self.assertEqual((await a.expect(13551)).get('I', 12), 2)      # no material
        blade['fortify'] = 10
        bags.give_new(a.p, 5, 6)
        a.send(13506, 'Q3H3B', blade['guid'], 0, 6, 0, 0, 11, 0)       # needs the seal first
        await a.quiet()
        self.assertEqual(bags.count(a.p, 5), 6)
        self.give(a, 2401)
        a.send(13558, 'Q', blade['guid'])
        self.assertEqual((await a.expect(13557)).get('B', 12), 1)
        self.assertEqual((blade['sealed'], bags.count(a.p, 2401)), (1, 0))
        self.give(a, 2223)
        with mock.patch.object(forge.random, 'random', return_value=.999):
            a.send(13506, 'Q3H3B', blade['guid'], 0, 1, 0, 1, 11, 0)
            await a.expect(13507)
        self.assertEqual(blade['fortify'], 10)                         # sealed gear never falls below 10
        soul = DATA.item(19631).astral
        self.give(a, soul[2][0])
        a.send(13567, 'QI', blade['guid'], 0)
        await a.quiet()
        self.assertEqual((blade['astral'], bags.count(a.p, soul[2][0])), (1, 0))

    async def test_transfer_and_analyze(self):
        a = await self.hero()
        bags = self.world.bags
        old = self.give(a, 19611, fortify=8, gems=[5141, None])
        new = self.give(a, 19631)
        self.give(a, 2467)
        self.assertEqual((await self.ask(a, 5, 'QQ', new['guid'], old['guid']))[3], 1)
        a.send(13542, 'QQH', new['guid'], old['guid'], 0)
        await a.quiet()
        self.assertEqual((new['fortify'], new['gems'], bags.by_guid(a.p, old['guid'])[1], bags.count(a.p, 2467)), (8, [5141, None], None, 0))
        a.send(13543, 'Q', new['guid'])
        self.assertEqual((await a.expect(13544)).get('B', 12), 0)      # a gem is in it
        new['gems'] = [None]
        a.send(13545, 'Q', new['guid'])
        self.assertEqual((await a.expect(13546)).get('I', 12), G.ANALYZE_COINS)
        a.send(13543, 'Q', new['guid'])
        self.assertEqual((await a.expect(13544)).get('B', 12), 1)
        self.assertEqual(bags.count(a.p, 44118), G.ANALYZE_YIELD + 2)

    async def test_perfect_gems(self):
        a = await self.hero()
        bags = self.world.bags
        sword = self.give(a, 19611, gems=[5141, None, None])
        self.assertEqual(gear.gem_values(sword)[0], (5141, 20, 12, False))
        self.give(a, 2241)
        with mock.patch.object(G.random, 'random', return_value=0):
            a.send(13535, 'QB', sword['guid'], 0)
            await a.quiet()
        self.assertEqual((sword['perfect'], gear.gem_values(sword)[0], bags.count(a.p, 2241)), ([0], (5141, 20, 14, True), 0))
        stones = [self.give(a, 5141) for _ in range(4)]
        self.give(a, 2471)
        a.send(13548, 'QB4Q', sword['guid'], 0, *[s['guid'] for s in stones])
        await a.quiet()
        self.assertEqual((sword['gems'][0], bags.count(a.p, 5141), bags.count(a.p, 2471)), (5142, 0, 0))

    async def test_sets_grades_and_growth(self):
        a = await self.hero()
        self.assertEqual((await a.expect(13556)).get('II', 12), (0, 0))
        sword = self.give(a, 19611)
        a.send(13502, 'HHB', self.slot(a, sword), 0xFFFF, 1)
        await a.expect(1039)
        for i in DATA.item_infos.values():
            if i.is_gear and i.set_id == 106 and i.purified and i.gear_slot in (2, 3, 4, 5, 6, 7, 8) and i.gear_slot not in a.p.equipment:
                piece = self.give(a, i.id)
                self.world.bags.equip(a.p, next(k for k, x in a.p.bags.items() if x is piece))
        self.assertEqual({0, 2, 3, 4, 5, 6, 7, 8} - set(a.p.equipment), set())
        hp = a.p.attrs[A.MAX_HP]
        for it in a.p.equipment.values():
            it['fortify'] = 5
        self.world.combat.changed(a.p)
        G.send_grades(self.world, a.p)
        self.assertEqual((await a.expect(13556)).get('II', 12), (5, 0))
        self.assertGreater(a.p.attrs[A.MAX_HP], hp + 1700)
        sword['grow_exp'] = 3999
        G.weapon_exp(self.world, a.p, type('M', (), {'level': 5}))
        self.assertEqual((sword['grow'], sword['grow_exp']), (2, 4))
        self.assertIn((A.ATK_MIN, 0, 11), gear.mods(sword, DATA.item(19611)))

    async def test_compass(self):
        a = await self.hero()
        c = self.give(a, 63664)
        x, y = int(a.p.x), int(a.p.y)
        a.send(17017, 'QB', c['guid'], 3)
        self.assertEqual((await a.expect(17018)).get('QBHhh', 12), (c['guid'], 3, a.p.map_id, x, y))
        await self.go(a, 200, 150, 475)
        a.send(17019, 'QB', c['guid'], 3)
        self.assertEqual((await a.expect(17022)).get('QB', 12), (c['guid'], 99))
        await a.expect(1020)
        self.assertEqual(a.map, 128)
        self.give(a, item('Recall Stone'))
        a.send(17021, 'Q', c['guid'])
        self.assertEqual((await a.expect(17022)).get('QB', 12), (c['guid'], 100))
        e = self.give(a, 44271)
        await a.loaded()
        a.send(17026, 'IIQBH', 0, 0, e['guid'], 2, 1)
        self.assertEqual((await a.expect(17027)).get('BH', 0x20), (2, 1))
        a.send(17028, 'QQB', 0, e['guid'], 1)
        self.assertEqual((await a.expect(17031)).get('B', 0x18), 198)
        await a.expect(1020)
        self.assertEqual(a.map, 536)


if __name__ == '__main__':
    unittest.main()
