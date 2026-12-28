"""Pets and mounts."""
import random
import time
import unittest
from unittest import mock

from fake_client import A, ServerTest, give_levels
from boi import mounts, pets
from boi.systems import pet_forge, pet_gear, pet_meld

LIGG, CALLEIS, GADRO, BILLOCK, CARDIE = 1530, 729, 1532, 695, 1544


def lucky(yes=True):
    """random() decides every upgrade: 0 wins, almost 1 loses."""
    return mock.patch.object(random, 'random', return_value=0.0 if yes else .9999)


class Pets(ServerTest):
    async def test_hatch_summon_fight_grow(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 30)
        self.world.bags.give_new(p, 62500)                         # Keereeko Egg
        a.send(17002, 'BBI', 0, 0, 0xFFFFFFFF)
        await a.expect(17543)
        d = p.pets[0]
        self.assertEqual((d['name'], self.world.bags.count(p, 62500)), ('Keereeko', 0))
        a.send(17505, 'Q', d['guid'])
        self.assertEqual((await a.expect(17545)).get('Q', 12), d['guid'])
        await a.expect(1046, lambda q: q.eid == p.pet.eid)
        mo = min((m for m in p.map.monsters.values() if m.row.fights and m.level < 8), key=lambda m: m.level)
        p.x, p.y = p.pet.x, p.pet.y = mo.x + 1, mo.y
        p.map.refresh(p)
        hp = mo.hp = mo.max_hp = 400
        p.last_target = mo
        hit = await a.expect(11003, lambda q: q.get('I', 12) == p.pet.eid, timeout=6)
        self.assertEqual(hit.get('I', 0x2A), mo.eid)
        for _ in range(8):                                         # single attacks may miss
            if mo.hp < hp:
                break
            await a.expect(11003, lambda q: q.get('I', 12) == p.pet.eid, timeout=6)
            await a.quiet(.05)
        self.assertLess(mo.hp, hp)
        self.world.pets.gain_exp(p, 200)
        self.assertGreater(d['level'], 1)
        free = d['free']
        a.send(17510, 'Q5H', d['guid'], 1, 1, 0, 0, 0)
        await a.expect(17541, lambda q: d['free'] == free - 2)
        d['types'], d['skills'] = [1, 4], [0, 0]
        self.world.bags.give_new(p, 60511)                         # Basic Toughness, a passive skill
        await a.quiet()
        for slot in (0, 1):                                        # refused by the attack slot, taken by the passive one
            a.send(17513, 'QQH', d['guid'], a.bags[0, 0][2], slot)
            await a.quiet()
            self.assertEqual(d['skills'], [0, 9001 if slot else 0])
        a.send(17507)
        await a.expect(17546)
        self.assertIsNone(p.pet)
        self.assertEqual(p.map.pets, {})
        a.send(17506, 'Q', d['guid'])
        await a.expect(17544)
        self.assertEqual(p.pets, [])

    async def test_catch(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 20)
        pets.CATCH_CHANCE, old = 1, pets.CATCH_CHANCE
        self.addCleanup(setattr, pets, 'CATCH_CHANCE', old)
        wild = pets.Pet(None, pets.make(pets.by_name()['devourer plant'], 5), p.x + 2, p.y)
        wild.ends = 1e18
        p.map.add(wild)
        p.map.refresh(p)
        await a.expect(1046, lambda q: q.eid == wild.eid)
        a.send(17504, 'I', wild.eid)
        await a.expect(17543, timeout=5)
        self.assertEqual(p.pets[0]['name'], 'Devourer Plant')
        self.assertNotIn(wild.eid, p.map.entities)


class Forge(ServerTest):
    """Everything done to a pet at the trainers."""

    async def start(self, npc, level=60, pet='taurus', pet_level=40, quality=2):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, level)
        await self.beside(a, npc)
        self.world.events.add(p, A.COINS, 50_000_000)
        d = pets.make(pets.by_name()[pet], pet_level, quality)
        self.world.pets.add(p, d)
        await a.expect(17543)
        return a, p, d

    def give(self, p, item, n=1):
        self.assertTrue(self.world.bags.give_new(p, item, n))
        return next(it['guid'] for it in p.bags.values() if it['id'] == item)

    async def test_grade(self):
        a, p, d = await self.start(LIGG)
        self.give(p, 60030, 20)
        coins, power = p.attrs[A.COINS], pets.stats(d)[A.MAX_HP]
        with lucky():
            a.send(17511, 'QBBB', d['guid'], 0, 0, 0)
            await a.expect(17541)
        self.assertEqual((d['fortify'], d['top'], d['luck'], coins - p.attrs[A.COINS], self.world.bags.count(p, 60030)), (1, 1, 1, 880, 19))
        self.assertGreater(pets.stats(d)[A.MAX_HP], power)
        d.update(fortify=4, top=4)
        with lucky(False):
            a.send(17511, 'QBBB', d['guid'], 4, 0, 0)
            await a.expect(17541)
            self.assertEqual(d['fortify'], 4 - pet_forge.GRADE_DROP)
            self.give(p, 4909)
            a.send(17511, 'QBBB', d['guid'], 2, 1, 0)
            await a.expect(17541)
            self.assertEqual((d['fortify'], self.world.bags.count(p, 4909)), (1, 0))
        d['luck'] = 30
        a.send(17511, 'QBBB', d['guid'], 1, 0, 1)                  # luck: directly past the highest grade
        await a.expect(17541)
        self.assertEqual((d['fortify'], d['luck']), (5, 0))
        d['fortify'] = 2
        a.send(17591, 'Q', d['guid'])
        await a.expect(17541)
        self.assertEqual(pets.grade_of(d), 5)
        d.update(fortify=10, top=10)                               # from 10 on only with a seal and a charm
        self.give(p, 60032, 5)
        a.send(17511, 'QBBB', d['guid'], 10, 0, 0)
        await a.quiet()
        self.assertEqual(self.world.bags.count(p, 60032), 5)

    async def test_seal_and_exceed(self):
        a, p, d = await self.start(CALLEIS)
        a.send(17537, 'Q', d['guid'])
        await a.quiet()
        self.assertFalse(d.get('sealed'))
        d.update(fortify=11, top=11)
        self.give(p, 4910)
        a.send(17537, 'Q', d['guid'])
        await a.expect(17541)
        self.assertTrue(d['sealed'])
        for sid, want in ((50, [50]), (51, [50, 51]), (52, [50, 51]), (204, [50, 51])):      # two slots at grade 11
            a.send(17538, 'QI', d['guid'], sid)
            await a.quiet()
            self.assertEqual(d['exceed'], want)
        self.give(p, 4934)
        a.forget()
        a.send(17539, 'QB', d['guid'], 0)
        await a.expect(17541)
        self.assertEqual(d['exceed'], [51])

    async def test_boost(self):
        a, p, d = await self.start(GADRO)
        self.give(p, 64175, 6)
        self.give(p, 64178)
        with lucky():
            a.send(17531, 'QB', d['guid'], 1)
            await a.expect(17541)
        self.assertEqual((d['boost'], self.world.bags.count(p, 64175), self.world.bags.count(p, 64178)), (1, 3, 0))
        with lucky(False):
            a.send(17531, 'QB', d['guid'], 0)
            await a.expect(17541)
        self.assertEqual(d['boost'], 0)
        food = pets.make(pets.by_name()['taurus'], 1)
        food['essence'] = 0
        self.world.pets.add(p, food)
        a.send(17530, 'QQ', d['guid'], food['guid'])
        await a.quiet()
        self.assertIn(food, p.pets)
        food['essence'] = 3
        with lucky():
            a.send(17530, 'QQ', d['guid'], food['guid'])
            self.assertEqual((await a.expect(17544)).get('Q', 12), food['guid'])
            await a.expect(17541)
        self.assertEqual((d['boost'], p.pets), (1, [d]))

    async def test_reborn_and_crystal(self):
        a, p, d = await self.start(LIGG, quality=0)
        d.update(fortify=5, top=6, skills=[9001], types=[4])
        a.send(17589, 'Q', d['guid'])
        await a.expect(17541)
        stone, crystal = self.give(p, 60501), self.give(p, 60011)
        a.send(17521, 'QQQ', d['guid'], stone, crystal)
        await a.expect(17541)
        self.assertGreaterEqual(d['quality'], 1)                   # a Medium Rebirth Stone gives Great or better
        self.assertEqual((d['level'], d['fortify'], set(d['skills']), len(p.bags)), (1, 0, {0}, 0))
        a.send(17590, 'Q', d['guid'])
        await a.expect(17541)
        self.assertEqual((d['quality'], d['skills'], d['types'], d.get('saved')), (0, [9001], [4], None))
        a.send(17522, 'Q', d['guid'])
        await a.expect(17544)
        self.assertEqual((p.pets, self.world.bags.count(p, 60030)), ([], 1))

    async def test_slots(self):
        a, p, d = await self.start(LIGG)
        d.update(types=[1, 4], skills=[0, 9001])
        self.give(p, 2311, 20)
        with lucky():
            a.send(17524, 'QQ', d['guid'], 0)
            await a.expect(17541)
        self.assertEqual((len(d['types']), len(d['skills'])), (3, 3))
        guid = self.give(p, 2312, 99)
        a.send(17525, 'QHQB', d['guid'], 0, guid, 5)
        await a.expect(17541)
        self.assertTrue(d['types'][0] == 5 or not self.world.bags.count(p, 2312))
        charm = self.give(p, 64181)
        a.send(17528, 'QQH', d['guid'], charm, 1)
        await a.expect(17541)
        self.assertEqual((d['skills'][1], self.world.bags.count(p, 60511), self.world.bags.count(p, 64181)), (0, 1, 0))

    async def test_characteristics(self):
        a, p, d = await self.start(CALLEIS)
        guid = self.give(p, 4925, 2)
        food = pets.make(pets.by_name()['taurus'], 1)
        self.world.pets.add(p, food)
        power = pets.stats(d)[A.MAX_HP]
        for x in (d, food):
            a.send(17532, 'QQ', x['guid'], guid)
            await a.expect(17541)
        self.assertEqual((len(d['pot']), d['wash']), (6, 1))
        self.assertGreater(pets.stats(d)[A.MAX_HP], power)
        pot = list(food['pot'])
        a.send(17533, 'QQ', d['guid'], food['guid'])
        await a.expect(17544)
        await a.expect(17541)
        self.assertEqual((d['pot'], d['wash'], p.pets), (pot, 0, [d]))

    async def test_soul_transfer(self):
        a, p, d = await self.start(LIGG)
        source = pets.make(pets.by_name()['taurus'], 1, 4)
        source.update(growth=2222, fruits=1)
        self.world.pets.add(p, source)
        a.send(17535, 'QQ', d['guid'], source['guid'])
        await a.expect(17544)
        await a.expect(17541)
        self.assertEqual((d['growth'], d['quality'], d['level'], p.pets), (2122, 4, 40, [d]))

    async def test_exalt(self):
        a, p, d = await self.start(CALLEIS, pet_level=130)
        p.attrs[A.LEVEL] = 140
        a.send(17536, 'Q', d['guid'])
        await a.quiet()
        self.assertFalse(d.get('field'))
        p.attrs[A.FIELD_LEVEL], p.attrs[A.FIELD_EXP] = 1, 500000
        a.send(17536, 'Q', d['guid'])
        self.assertEqual((await a.expect(17582)).get('B', 12), 1)
        self.assertEqual((d['field'], p.attrs[A.FIELD_EXP]), (1, 500000 - 20000 * pets.star(d)))
        n = p.attrs[A.FIELD_EXP]
        p.x, p.y = p.map.grid.nearest_free(*next((n.x, n.y + 1) for n in p.map.npcs.values() if pet_forge.SHARDS in self.world.shops.functions(n)))
        a.send(17023, 'I', 2)
        await a.quiet()
        self.assertEqual((n - p.attrs[A.FIELD_EXP], self.world.bags.count(p, 4933)), (20000, 2))

    async def test_awakening(self):
        a, p, d = await self.start(LIGG, pet_level=130)
        d['field'] = 30
        a.send(17583, 'Q', d['guid'])
        await a.expect(17585)
        self.assertGreater(d['evo_end'], time.time())
        a.send(17588)
        await a.expect(17541)
        self.assertNotIn('evo_end', d)
        a.send(17583, 'Q', d['guid'])
        await a.expect(17585)
        d['evo_end'], d['evo'] = int(time.time()) + 3000, 9
        self.give(p, 59983, 3)
        star = pets.star(d)
        a.send(17584, 'Q', d['guid'])
        await a.expect(17586)
        self.assertEqual((await a.expect(17587)).get('Q', 12), d['guid'])
        self.assertEqual((d['evo'], pets.star(d), self.world.bags.count(p, 59983)), (0, star + 1, 2))

    async def test_stash_name_lock(self):
        a, p, d = await self.start(GADRO)
        a.send(17526, 'QBB', d['guid'], 0, 1)
        await a.expect(17557)
        self.assertEqual((p.pets, len(p.vars['pet_stash'])), ([], 1))
        a.send(17526, 'QBB', d['guid'], 1, 0)
        self.assertEqual((await a.expect(17558)).get('Q', 12), d['guid'])
        await a.expect(17543)
        self.assertEqual((p.pets, p.vars['pet_stash']), ([d], []))
        self.give(p, 63551)
        a.send(17527)
        self.assertEqual((await a.expect(17559)).get('B', 12), 4)
        a.send(17512, 'Q32s', d['guid'], b'Rex')
        await a.expect(17541)
        self.assertEqual(d['name'], 'Rex')
        a.send(20413, 'Q', d['guid'])
        await a.expect(17541)
        a.send(17506, 'Q', d['guid'])
        await a.quiet()
        self.assertEqual((p.pets, pets.locked(d)), ([d], 2))
        a.send(20414, 'Q', d['guid'])
        await a.expect(17541)
        self.assertEqual(pets.locked(d), 1)

    async def test_fusion_and_view(self):
        a, p, d = await self.start(LIGG)
        b = await self.player('Ben')
        await self.go(b, p.x + 1, p.y, p.map_id)
        hp = p.max_hp
        a.send(17571, 'Q', d['guid'])
        for c in (a, b):
            self.assertEqual((await c.expect(17572)).get('IQ', 12), (p.eid, d['guid']))
        self.assertEqual((await a.expect(17573)).get('I', 12), pet_forge.fusion_share(d)[0])
        await a.quiet()
        self.assertGreater(p.max_hp, hp)
        self.assertEqual(len(pet_forge.fusion_skills(d)), 2)
        a.send(17574)
        await b.expect(17575)
        await a.quiet()
        self.assertEqual(p.max_hp, hp)
        b.send(17523, 'IQ', p.eid, d['guid'])
        self.assertEqual((await b.expect(17555)).get('QI', 12), (d['guid'], p.eid))
        a.send(17562, 'Q', d['guid'])
        self.assertEqual((await a.expect(17563)).get('B', 12), 1)

    async def test_fruit(self):
        a, p, d = await self.start(LIGG)
        self.give(p, 63360, 4)
        self.world.pets.summon(p, d)
        g = d['growth']
        for _ in range(4):
            a.send(17002, 'BBI', 0, 0, 0xFFFFFFFF)
            await a.quiet()
        self.assertEqual((d['growth'] - g, d['fruits'], self.world.bags.count(p, 63360)), (300, 3, 1))


class Meld(ServerTest):
    async def pair(self, kind, gen):
        out = []
        for i, name in enumerate(('Ann', 'Ben')):
            c = await self.player(name)
            p = give_levels(self.srv, c, 60)
            await self.beside(c, GADRO)
            self.world.events.add(p, A.COINS, 1_000_000)
            d = pets.make(pets.by_name()[kind], 10, 2)
            d.update(sex=i, growth=1600)
            self.assertEqual(d['gen'], gen)
            self.world.pets.add(p, d)
            out += [c, p, d]
        a, p, _, b, q, _ = out
        a.send(10002, '50s', b'Pair')
        await a.expect(10026)
        a.send(10008, 'I', q.eid)
        await b.expect(10008)
        b.send(10009, 'IBH', p.eid, 1, 0)
        await b.expect(10026)
        return out

    async def test_meld(self):
        a, p, d, b, q, e = await self.pair('taurus', 1)
        a.send(17514, 'B', 0)
        for c in (a, b):
            self.assertEqual((await c.expect(17548)).get('B', 12), 0)
        a.send(17515, 'Q', d['guid'])
        self.assertEqual((await b.expect(17549)).get('QI', 12), (d['guid'], p.eid))
        b.send(17515, 'Q', e['guid'])
        await a.expect(17549, lambda k: k.get('I', 20) == q.eid)
        eid, lo, hi = (await a.expect(17581)).get('IHH', 12)
        self.assertLess(lo, hi)
        a.send(17517)
        self.assertEqual((await b.expect(17551)).get('I', 12), p.eid)
        b.send(17517)
        for c in (a, b):
            await c.expect(17544)
            await c.expect(17553)
        self.assertEqual((p.pets, q.pets, p.attrs[A.COINS]), ([], [], 1_001_000 - 400 * pets.by_name()['taurus'].carry))
        a.send(17519)
        await a.quiet()
        self.assertEqual(p.pets, [])                               # five hours
        p.vars['meld']['ready'] = 0
        a.send(17519)
        await a.expect(17543)
        self.assertEqual((p.pets[0]['name'], p.pets[0]['gen']), ('Mutant Taurus', 2))
        self.assertTrue(lo <= p.pets[0]['growth'] <= hi)

    async def test_soul_fusion(self):
        a, p, d, b, q, e = await self.pair('mutant taurus', 2)
        d.update(types=[4, 4], skills=[9001, 0])
        extra = pets.make(pets.by_name()['keereeko'], 1)
        self.world.pets.add(p, extra)
        a.send(17514, 'B', 1)
        await b.expect(17548)
        a.send(17515, 'Q', d['guid'])
        b.send(17515, 'Q', e['guid'])
        a.send(17577, 'Q', extra['guid'])
        await b.expect(17579)
        a.send(17517)
        b.send(17517)
        await a.expect(17553)
        child = p.vars['meld']['pet']
        self.assertEqual((child['name'], child['skills'], p.pets), ('Taurus 3G', [9001, 0], []))
        self.assertGreaterEqual(child['growth'], 1600)

    async def test_cancel(self):
        a, p, d, b, q, e = await self.pair('taurus', 1)
        a.send(17514, 'B', 0)
        await b.expect(17548)
        b.send(17518)
        await a.expect(17552)
        a.send(17515, 'Q', d['guid'])
        await a.quiet()
        self.assertEqual((a.got(17549), p.pets), ([], [d]))

    async def test_cards(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 30)
        await self.beside(a, CARDIE)
        for i in (60068, 60073):                                   # growth 2500, quality Perfect
            self.world.bags.give_new(p, i)
        await a.quiet()
        a.send(13533, 'BQQQ', 1, a.bags[0, 0][2], 60073, 0, raw=bytes(8))      # cards are named by item id (0x896AD0)
        self.assertGreater((await a.expect(13533)).get('H', 17), 0)            # a chance above 0 lets the window go on (0x7A2E40)
        a.send(13532, 'QHHBB', a.bags[0, 0][2], 60073, 0, 0, 7)
        await a.quiet()
        self.assertEqual({i[0] for i in a.bags.values()}, {60077})
        a.send(17002, 'BBI', 0, 0, 0xFFFFFFFF)
        await a.expect(17543)
        self.assertEqual((p.pets[0]['name'], p.pets[0]['growth'], p.pets[0]['quality']), ('Pingo Swordsman', 2500, 4))


class Gear(ServerTest):
    async def test_all(self):
        a = await self.player('Ann')
        p = give_levels(self.srv, a, 80)
        await self.beside(a, BILLOCK)
        self.world.events.add(p, A.COINS, 50_000_000)
        d = pets.make(pets.by_name()['taurus'], 75, 2)
        self.world.pets.add(p, d)
        bags = self.world.bags
        guid = lambda item: next(it['guid'] for it in p.bags.values() if it['id'] == item)
        bags.give_new(p, 49014)                                    # sealed Greatsword
        a.send(23704, 'Q', guid(49014))
        await a.quiet()
        it = next(i for i in p.bags.values() if i['id'] == 49514)
        e = it['pe']
        bags.give_new(p, 4902, 99)
        with lucky():
            for level in range(1, 7):
                a.send(23705, 'QB', it['guid'], 0)
                await a.quiet(.05)
                self.assertEqual(e['level'], level)
            a.send(23705, 'QB', it['guid'], 0)                     # LV70 pieces stop at +6
            await a.quiet()
        self.assertEqual((e['level'], pet_gear.power(e)), (6, 45))
        with lucky(False):
            e['level'] = 5
            a.send(23705, 'QB', it['guid'], 0)
            await a.quiet()
            self.assertEqual(e['level'], 2)                        # PetEquipIntensify.slk: an attempt at 6 falls back to 2
        old = list(e['value'])
        bags.give_new(p, 49514)
        a.send(23706, 'QQ', it['guid'], next(i['guid'] for i in p.bags.values() if i['id'] == 49514 and i is not it))
        await a.quiet()
        self.assertEqual((e['made'], sum(i['id'] == 49514 for i in p.bags.values())), (1, 1))
        self.assertTrue(all(v >= o for v, o in zip(e['value'], old)))
        bags.give_new(p, 4906)
        a.send(23709, 'QQ', it['guid'], guid(4906))
        await a.quiet()
        self.assertEqual((e['conduits'], pet_gear.power(e)), (1, 10))
        bags.give_new(p, 4913)
        a.send(23707, 'QQ', it['guid'], guid(4913))                # quality 2 is asked, this piece has 1
        await a.quiet()
        self.assertEqual(e['glyph'], 0)
        plain = pets.stats(d)[A.MAX_HP], pets.stats(d)[A.ATK_MAX]
        slot = next(k[1] for k, i in p.bags.items() if i is it)
        a.send(23702, 'HQB', slot, d['guid'], 0)
        rec = await a.expect(17541)
        self.assertIn(it['guid'].to_bytes(8, 'little'), rec.raw)
        self.assertGreater(pets.stats(d)[A.ATK_MAX], plain[1])
        a.send(23703, 'QBI', d['guid'], 0, 0xFFFFFFFF)
        await a.expect(17541)
        self.assertEqual((d['gear'], pets.stats(d)[A.ATK_MAX]), ({}, plain[1]))
        better = self.world.new_item(49510)                        # LV100, quality 2
        bags.give(p, better)
        a.send(23711, 'QQ', better['guid'], it['guid'])
        await a.quiet()
        self.assertEqual((better['pe']['level'], better['pe']['conduits'], bags.by_guid(p, it['guid'])[1]), (2, 1, None))
        a.send(23707, 'QQ', better['guid'], guid(4913))
        await a.quiet()
        better = bags.by_guid(p, better['guid'])[1]                # the bag keeps its own copy
        self.assertEqual((better['pe']['glyph'], better['bound']), (4913, 1))
        bags.give_new(p, 4908)
        a.send(23710, 'QQ', better['guid'], guid(4908))
        await a.quiet()
        self.assertEqual((better['pe']['glyph'], better.get('bound')), (0, None))
        a.send(23708, 'Q', better['guid'])
        await a.quiet()
        self.assertEqual((bags.by_guid(p, better['guid'])[1], bags.count(p, 4677), bags.count(p, 4906)), (None, 3, 1))


class Mounts(ServerTest):
    async def test_mount(self):
        a = await self.player('Ann', 2)
        p = give_levels(self.srv, a, 30)
        self.world.bags.give_new(p, 62000)                         # Charger
        a.send(17002, 'BBI', 0, 0, 0xFFFFFFFF)
        mount = (await a.expect(16007)).get('H', 12)
        speed = p.speed
        a.send(16003, 'HB', mount, 1)
        a.send(11002, 'IIHff', a.eid, 0xFFFFFFFF, 9550, 0, 0)
        r = await a.expect(16009, timeout=5)
        self.assertEqual((len(r), r.get('IHI', 12)), (23, (a.eid, mount, a.eid)))
        await a.quiet()
        self.assertAlmostEqual(p.speed / speed, 1.3, 2)
        a.send(16010)
        await a.expect(16010)
        self.assertAlmostEqual(p.speed, speed)

    async def test_upgrade(self):
        a = await self.player('Ann', 2)
        p = give_levels(self.srv, a, 30)
        p.mounts = [1]
        self.world.bags.give_new(p, 60490, 60)
        with lucky():
            a.send(16004, 'HB', 1, 0)
            self.assertEqual((await a.expect(16008)).get('H', 12), 1)
            self.assertEqual((await a.expect(16007)).get('H', 12), 2)
            self.assertEqual((await a.expect(16017)).get('3H', 12), (2, 10, 40))
        with lucky(False):
            a.send(16004, 'HB', 2, 0)
            self.assertEqual((await a.expect(16017)).get('3H', 12), (1, 20, 20))
        a.send(16018, 'H', 1)
        self.assertEqual((await a.expect(16019)).get('2H', 12), (1, 1))
        a.send(16004, 'HB', 1, 1)                                  # full kismet: sure, without a gem
        await a.expect(16007)
        self.assertEqual((p.mounts, self.world.bags.count(p, 60490)), ([2], 58))
        a.send(16022, 'H', 2)
        self.assertEqual((await a.expect(16027)).get('HI', 12), (2, 0xFFFFFFFF))
        a.send(16002, 'H', 2)
        await a.quiet()
        self.assertEqual(p.mounts, [2])
        a.send(16024, 'H', 2)
        self.assertGreater((await a.expect(16027)).get('HI', 12)[1], time.time() + 47 * 3600)
        p.vars['mount_state']['2']['lock'] = 0
        a.send(16002, 'H', 2)
        await a.expect(16008)
        self.assertEqual(p.mounts, [])
        self.world.bags.give_new(p, 60484)
        p.mounts = [65]                                            # Death Bonedragon, level 4 -> the scroll of its first level
        a.send(16014, 'H', 65)
        await a.expect(16008)
        self.assertEqual([mounts.of_item(mounts.DATA.item(i['id'])).id for i in p.bags.values() if i['id'] != 60490], [61])

    async def test_two_riders(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        p, q = give_levels(self.srv, a, 40), give_levels(self.srv, b, 40)
        p.mounts = [2002]                                          # BOI Kart has two seats
        mounts.ride(self.world, p, mounts.mounts()[2002])
        a.send(16005, 'I', q.eid)
        self.assertEqual((await b.expect(16012)).eid, p.eid)
        b.send(16006, 'BI', 1, p.eid)
        for c in (a, b):
            r = await c.expect(16009, lambda k: k.eid == q.eid)
            self.assertEqual(r.get('IHIB', 12), (q.eid, 2002, p.eid, 1))
        p.x, p.y = p.map.grid.nearest_free(p.x + 6, p.y)
        await a.quiet(.5)
        self.assertEqual((q.x, q.y), (p.x, p.y))
        a.send(16010)
        await b.expect(16010, lambda k: k.eid == q.eid)
        self.assertEqual((q.riding, p.riding), (0, 0))


if __name__ == '__main__':
    unittest.main()
