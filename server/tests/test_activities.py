"""Fate cards, quizzes, scenario book, presents, Odin's Blessing, nobles, butterfly."""
import time
import unittest

from fake_client import ServerTest, give_levels
from boi import attrs as A
from boi.data import DATA
from boi.systems import activities, noble, quiz, tarot


class Cards(ServerTest):
    async def test_deck(self):
        a = await self.player('Ann')
        b = await self.player('Ben')
        give_levels(self.srv, a, 20)
        self.world.emit('level', a.p)
        d = await a.expect(24007)
        self.assertEqual(d.get('HBHH', 12), (101, tarot.FIRST_SLOTS, 20, 5))        # five starter cards, 20 energy
        n = (await a.expect(24019)).get('H', 12)
        self.assertEqual(n, 29)
        hp = a.p.max_hp
        a.send(24003, 'Hi', 110, -1)                                                 # Runed Beetle: Max HP LV1, 10 energy
        r = await a.expect(24004)
        self.assertEqual(r.get('HHBB', 12), (110, 10, 1, 0))
        self.assertEqual(a.p.max_hp, hp + 548)
        a.send(24016, 'BB', 0, 2)
        self.assertEqual((await a.expect(24017)).get('BBHH', 12), (0, 2, 0, 110))
        a.send(24003, 'Hi', 113, 0)
        await a.expect(24004)
        a.send(24003, 'Hi', 103, 1)                                                  # 10 + 10 + 5 is too much
        self.assertEqual((await a.expect(24004)).get('HHBB', 12), (103, 20, 0, 1))
        b.send(24012, 'I', a.eid)
        self.assertEqual((await b.expect(24013)).get('H', 12), 101)
        a.send(24005, 'H', 113)
        self.assertEqual((await a.expect(24006)).get('HBH', 12), (113, 1, 10))
        a.send(24009)
        await a.expect(24006)
        self.assertEqual(a.p.max_hp, hp)

    async def test_claim_and_items(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 20)
        self.world.emit('level', a.p)
        a.send(24021, 'H', 1)                                                        # first bronze card: 10 Fortify Crystals
        await a.expect(24019, lambda p: p.get('HI', 14) == (1, 2))
        self.assertEqual(self.world.bags.count(a.p, 8), 10)
        for item, test in ((tarot.KEY_OF_FATES, lambda s: s['slots'] == 5), (tarot.HEART_OF_FATES, lambda s: tarot.limit(s) == 30),
                           (64479, lambda s: tarot.limit(s) == 35), (54273, lambda s: 12519 in s['cards'] or any(tarot.cards()[c].monster.startswith('Jack') for c in s['cards']))):
            self.world.bags.give_new(a.p, item, 1)
            key = next(k for k, i in a.p.bags.items() if i['id'] == item)
            a.send(17002, 'BBI', *key, a.eid)
            await a.quiet()
            self.assertTrue(test(tarot.state(a.p)), item)
            self.assertEqual(self.world.bags.count(a.p, item), 0)

    async def test_drops_and_special_skills(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 60)
        s = tarot.state(a.p)
        old, tarot.DROP[tarot.BRONZE] = tarot.DROP[tarot.BRONZE], 1.0
        try:
            row = next(m for m in DATA.monsters.values() if tarot.plain_name(m.name) == 'giant scorpion' and m.fights)
            m = a.p.map.spawn_group(row, a.p.x, a.p.y, 1)[0]
            m.hate = {a.eid: 5}
            self.world.combat.kill(a.p, m)
            await a.expect(24002, lambda p: p.get('H', 12) == 101)
        finally:
            tarot.DROP[tarot.BRONZE] = old
        s['cards'].append(1022)                                                      # Heart Mirror: 30,000 HP when below 20 %
        s['deck'][0] = 1022
        a.p.hp = a.p.max_hp // 10
        self.world.emit('blow', m, a.p, 5)
        self.assertEqual(a.p.hp, a.p.max_hp)
        a.p.hp = 5
        self.world.emit('blow', m, a.p, 5)                                           # once in 30 minutes
        self.assertEqual(a.p.hp, 5)


class Quizzes(ServerTest):
    async def test_warning_of_wisdom(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 25)
        npc = await self.beside(a, 282)
        a.send(18806, 'I', npc)
        q = (await a.expect(18807)).reader()
        self.assertEqual(len({q.string() for _ in range(5)}), 5)
        self.assertEqual((q.u8(), q.u8(), q.u8()), (9, quiz.HELPS, 1))
        self.assertEqual((await a.expect(18813)).get('B', 12), 1)
        a.send(18808)
        ok, struck = (await a.expect(18809)).get('BB', 12)
        self.assertNotEqual(struck, a.p.exam.now[2] + 1)
        exp = a.p.attrs[A.EXP]
        for i in range(10):
            a.send(18810, 'B', a.p.exam.now[2] + 1)
            r = await a.expect(18811)
            self.assertEqual((r.get('I', 12), r.get('B', 0x16)), (0, 1))
            a.p.exam.next_at = 1
            if i < 9:
                await a.expect(18807)
        r = await a.expect(18814)
        self.assertEqual((r.get('B', 12), r.get('B', 0x15)), (1, 1))
        self.assertGreater(a.p.attrs[A.EXP], exp)
        self.assertEqual(activities.state(a.p)['done'], {'45': 1})
        a.send(18806, 'I', npc)
        await a.quiet()
        self.assertEqual(a.got(18807), [])

    async def test_love_match(self):
        a, b = await self.player('Ann', 1, 1), await self.player('Ben')
        for c in (a, b):
            give_levels(self.srv, c, 30)
        a.send(10002, raw=b'Two'.ljust(50, b'\0'))
        await a.quiet()
        a.send(10008, 'I', b.eid)
        await b.expect(10008)
        b.send(10009, 'IBH', a.eid, 1, 0)
        await b.quiet()
        npc = await self.beside(b, 2029)
        npc = await self.beside(a, 2029)
        a.send(18702, 'IB', npc, 1)
        for c in (a, b):
            await c.expect(18807)
        for i in range(10):
            a.send(18810, 'B', 1)
            self.assertEqual((await a.expect(18811)).get('B', 0x17), 1)              # waits for the partner
            b.send(18810, 'B', 1 if i < 6 else 2)
            r = await b.expect(18811)
            self.assertEqual(r.get('I', 12), 0 if i < 6 else 1)
            await a.expect(18811)
            a.p.exam.next_at = 1
            if i < 9:
                await a.expect(18807)
        r = await a.expect(18814)
        self.assertEqual((r.get('H', 13), r.get('B', 0x15)), (80, 3))
        a.send(18820)
        self.assertEqual((await a.expect(18821)).get('B', 12), 1)

    async def test_boi_quiz(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        give_levels(self.srv, a, 45)
        quiz.Quiz.read, quiz.Quiz.answer_time, quiz.Quiz.result = .1, .5, .1
        try:
            quiz.start_quiz(self.world, wait=.4, count=2)
            await a.expect(23102)
            self.assertEqual(b.got(23102), [])                                       # too low
            a.send(23110)
            for n in (1, 2):
                await a.expect(23104)
                await a.expect(23103, lambda p: p.get('I', 12) == 4)
                a.send(23112, 'B', self.world.quiz.now[2] + 1)
                r = await a.expect(23108)
                self.assertEqual(r.get('IBB', 12), (1, n, n))
                self.assertGreaterEqual(r.get('I', 18), quiz.POINTS)
                self.assertEqual((await a.expect(23103)).get('IB', 12), (5, self.world.quiz.now[2] + 1))
                self.assertEqual((await a.expect(23107)).get('HI', 12), (1, a.eid))
            r = await a.expect(23105)
            self.assertEqual((r.get('BB', 12), r.get('H', 18), len(r)), ((2, 2), 1, 0x2B))
            coins = a.p.attrs[A.COINS]
            a.send(23113)
            await a.expect(23109)
            self.assertEqual(a.p.attrs[A.COINS], coins + quiz.TOP_COINS[0])
        finally:
            quiz.Quiz.read, quiz.Quiz.answer_time, quiz.Quiz.result = quiz.READ, quiz.ANSWER, quiz.RESULT


class Offers(ServerTest):
    async def test_scenario_book(self):
        a = await self.player('Ann')
        a.p.quests_done.update({501: [1, 1, 1], 502: [1, 1, 1], 515: [1, 1, 1]})
        a.send(14016)
        r = await a.expect(14017)
        self.assertEqual((len(r), r.get('BB', 12)), (12 + 32, (1, 0)))
        a.send(14014, 'B', 0)
        r = await a.expect(14015)
        self.assertEqual(r.get('B6H', 0x10), (3, 210, 211, 0, 0, 0, 0))
        self.assertGreater(r.get('H', 12), 0)

    async def test_newcomer_gifts_and_tips(self):
        a = await self.player('Ann')
        self.assertEqual(len(await a.expect(20103)), 12 + 39)
        r = await a.expect(20106)
        self.assertEqual((r.get('B', 12), r.get('I', 0x12)), (2, 300))
        a.send(20107, 'B', 2)
        self.assertEqual((await a.expect(20108)).get('B', 12), 0)                    # too early
        size = a.p.bag_sizes[0]
        for gift, _, item, n in activities.GIFTS:
            a.p.vars['gifts']['ready'] = time.time() - 1
            a.send(20107, 'B', gift)
            self.assertEqual((await a.expect(20108)).get('B', 12), 1)
        self.assertEqual(a.p.bag_sizes[0], size + 5)
        self.assertEqual(self.world.bags.count(a.p, 6319), 2)
        a.send(20102, 'BB', 7, 1)
        await a.quiet()
        self.assertEqual(a.p.vars['tips'][7], 1)
        a.send(20104)
        await a.quiet()
        self.assertEqual(a.p.vars['tips'][7], 0)

    async def test_event_list_and_presents(self):
        a = await self.player('Ann')
        activities.count(a.p, 45)
        a.send(21702, 'B', 0)
        r = await a.expect(21703)
        n = r.get('H', 19)
        rows = dict(r.get('II', 21 + 8 * i) for i in range(n))
        self.assertEqual((r.get('B', 18), rows[45], rows[47]), (0, 1, 0))
        give_levels(self.srv, a, 30)
        self.world.emit('level', a.p)
        self.assertEqual((await a.expect(20109)).get('BBII', 12), (0, 0, *activities.PRESENTS))
        a.send(20110, 'I', activities.PRESENTS[0])
        self.assertEqual((await a.expect(20111)).get('BI', 12), (1, activities.PRESENTS[0]))
        a.send(20110, 'I', activities.PRESENTS[0])
        self.assertEqual((await a.expect(20111)).get('B', 12), 0)

    async def test_return_and_blessing(self):
        a = await self.player('Ann')
        give_levels(self.srv, a, 40)
        a.p.vars['seen'] = time.time() - 40 * activities.DAY
        a.forget()
        activities.begin(self.world, a.p)
        self.assertEqual((await a.expect(20112)).get('BB', 12), (1, 1))
        r = await a.expect(24303)
        self.assertEqual((r.get('B', 12), r.get('Q', 13)), (1, activities.most(a.p)[0]))
        a.send(20113)
        self.assertEqual((await a.expect(20114)).get('HIH', 12), (1, 2, 0))
        a.send(20115, 'H', 2)
        self.assertEqual((await a.expect(20116)).get('BH', 12), (1, 2))
        self.assertEqual(self.world.bags.count(a.p, 59082), 1)
        a.p.quests_done[1572] = [1, int(time.time()) + 1, 1]
        a.send(20113)
        self.assertEqual((await a.expect(20114)).get('HIHI', 12), (1, 3, 1, 2))
        key = next(k for k, i in a.p.bags.items() if i['id'] == 59082)
        a.send(17002, 'BBI', *key, a.eid)
        await a.expect(11507)
        self.assertTrue(a.p.quests)
        exp = a.p.attrs[A.EXP]
        a.send(24304, 'B', 0)
        await a.expect(24305)
        self.assertEqual(a.p.attrs[A.EXP], exp + activities.most(a.p)[0] // 2)

    async def test_expeditions_and_aid(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        give_levels(self.srv, a, 101)
        self.world.emit('dungeon', a.p, 'pangaea', 'Normal')
        a.send(24353)
        r = await a.expect(24354)
        self.assertEqual((r.get('H4IH', 12), r.get('4B', 32)), ((4, 101, 103, 105, 106, 4), (1, 0, 0, 0)))
        a.send(24352, 'I', 101)
        self.assertEqual((await a.expect(24354)).get('B', 32), 0xFF)
        self.assertEqual(self.world.bags.count(a.p, 44518), 1)
        a.send(14010)
        self.assertEqual((await b.expect(14011)).eid, a.eid)
        a.send(14012)
        self.assertEqual((await b.expect(14013)).eid, a.eid)

    async def test_platinum_noble_and_butterfly(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        for c in (a, b):
            give_levels(self.srv, c, 40)
        self.world.bags.give_new(a.p, 63752, 1)
        key = next(k for k, i in a.p.bags.items() if i['id'] == 63752)
        a.forget()
        a.send(17002, 'BBI', *key, a.eid)
        r = await a.expect(11038)
        self.assertEqual(((r.get('Q', 12) - r.get('Q', 20)) // 86400, r.get('H', 28)), (30, 8))
        self.assertEqual(self.world.mail.box(a.eid)[-1]['item']['id'], noble.DAILY_GIFT)
        self.assertTrue(noble.free_revive(self.world, a.p))
        self.assertEqual(noble.platinum(a.p)['revives'], 7)
        a.p.attrs[A.COINS] = 10000
        a.send(21802)
        self.assertEqual((await a.expect(21810)).get('BI', 12), (4, a.eid))
        a.send(21804, 'I', b.eid)
        self.assertEqual((await b.expect(21805)).get('I', 12), a.eid)
        b.send(21806, 'BI', 1, a.eid)
        r = await b.expect(21810)
        self.assertEqual((r.get('BIBB', 12), len(r)), ((21, a.eid, 4, 3), 47))
        a.p.vars['butterfly']['at'] -= 7200
        exp = a.p.attrs[A.EXP]
        a.send(21807, 'B', 2)
        await a.expect(11023)
        self.assertGreater(a.p.attrs[A.EXP], exp)
        b.send(21808, 'BI', 3, a.eid)
        self.assertEqual((await b.expect(21810)).get('B', 12), 18)


if __name__ == '__main__':
    unittest.main()
