"""ZEN trade, auction, raffles, lottery, treasures, marketplace extras."""
import time
import unittest

from fake_client import ServerTest
from boi import attrs as A


class GoldSale(ServerTest):
    async def rich(self, name, coins=1_000_000, zen=5000):
        c = await self.player(name)
        c.p.attrs.update({A.COINS: coins, A.ZEN: zen})
        return c

    def orders(self, pkt):
        r = pkt.reader()
        r.u32()
        return [(r.u32(), r.u8(), r.u32(), r.u32(), r.u16(), r.u32(), r.u32()) for _ in range(r.u16())]

    async def test_sell_order(self):
        a, b = await self.rich('Seller'), await self.rich('Buyer')
        a.send(20606, 'IIH', 0, 1500, 3)                          # 300 ZEN at 1500 coins per 100
        r = await a.expect(20613)
        self.assertEqual((r.get('H', 12), r.get('IB', 14)), (0, (1, 2)))
        self.assertEqual(a.p.attrs[A.ZEN], 5000 - 303)            # 1 % fee
        b.send(20602, 'I', 0)
        row, = self.orders(await b.expect(20609))
        self.assertEqual((row[0], row[1], row[3], row[4], row[6]), (1, 2, 1500, 3, a.eid))
        self.assertTrue(23 * 3600 < row[5] <= 24 * 3600)
        b.send(20603, 'IIH', 0, 1, 2)
        self.assertEqual((await b.expect(20610)).get('H', 12), 0)
        self.assertEqual((b.p.attrs[A.COINS], b.p.attrs[A.ZEN]), (1_000_000 - 3000, 5200))
        self.assertEqual((await a.expect(20616)).get('IH', 12), (1, 1))
        letter = self.world.mail.box(a.eid)[-1]
        self.assertEqual((letter['coins'], letter['body'].split()[:2]), (3000, ['2', '1']))
        a.send(20305, 'I', letter['id'])
        await a.quiet()
        self.assertEqual(a.p.attrs[A.COINS], 1_003_000)
        a.send(20607, 'II', 0, 1)
        self.assertEqual((await a.expect(20614)).get('HI', 12), (0, 1))
        self.assertEqual(self.world.mail.box(a.eid)[-1]['zen'], 100)
        self.assertEqual(self.world.gold_sale.orders, {})

    async def test_buy_order(self):
        a, b = await self.rich('Seller', zen=250), await self.rich('Buyer')
        b.send(20605, 'IIH', 0, 1000, 4)
        self.assertEqual((await b.expect(20612)).get('H', 12), 0)
        self.assertEqual(b.p.attrs[A.COINS], 1_000_000 - 4120)    # 3 % fee
        a.send(20604, 'IIH', 0, 1, 3)
        self.assertEqual((await a.expect(20611)).get('H', 12), 4)  # not enough ZEN
        a.send(20604, 'IIH', 0, 1, 2)
        self.assertEqual((await a.expect(20611)).get('H', 12), 0)
        self.assertEqual((a.p.attrs[A.ZEN], a.p.attrs[A.COINS]), (50, 1_002_000))
        self.assertEqual(self.world.mail.box(b.eid)[-1]['zen'], 200)
        self.world.gold_sale.orders[1]['ends'] = time.time() - 1
        self.world.gold_sale.checked = 0
        await b.quiet(.5)
        self.assertEqual(self.world.mail.box(b.eid)[-1]['coins'], 2000)

    async def test_limits(self):
        a = await self.rich('Seller', zen=50000)
        for _ in range(4):
            a.send(20606, 'IIH', 0, 1500, 3)
            self.assertEqual((await a.expect(20613)).get('H', 12), 0)
        a.send(20606, 'IIH', 0, 1500, 3)
        self.assertEqual((await a.expect(20613)).get('H', 12), 1)
        a.send(20603, 'IIH', 0, 1, 1)                             # own order
        self.assertEqual((await a.expect(20610)).get('H', 12), 1)


class Prizes(ServerTest):
    def carried(self, c):
        out = {}
        for it in c.p.bags.values():
            out[it['id']] = out.get(it['id'], 0) + it['count']
        return out

    def use(self, c, item_id):
        (bag, slot), _ = next((k, it) for k, it in c.p.bags.items() if it['id'] == item_id)
        c.p.item_cooldowns.clear()
        c.send(17002, 'BBI', bag, slot, c.eid)

    async def test_packs(self):
        c = await self.player('Opener')
        for i in (44882, 59774, 59141, 44440, 64454, 4937):
            self.world.bags.give_new(c.p, i, 1)
        self.use(c, 44882)                                        # Major Fortify Crystal (Bound) x5, Fortify Charm (Bound) x6
        self.use(c, 59774)                                        # Holy Water x100
        self.use(c, 59141)                                        # 200 Salary
        self.use(c, 4937)
        self.use(c, 64454)                                        # a level 4 gem
        await c.quiet()
        got = self.carried(c)
        self.assertEqual((got[2], got[2221], got[59122], c.p.attrs[A.SALARY]), (15, 6, 100, 200))
        self.assertNotIn(44882, got)
        self.assertTrue(any(self.item(i).type == 11 for i in got))

    @staticmethod
    def item(i):
        from boi.data import DATA
        return DATA.item(i)

    async def test_treasure(self):
        c = await self.player('Digger')
        c.p.attrs[A.LEVEL] = 60
        for i in (65142, 65342, 65001):
            self.world.bags.give_new(c.p, i, 1)
        guid = lambda i: next(it['guid'] for it in c.p.bags.values() if it['id'] == i)
        c.send(21403, 'QQ', guid(65001), guid(65342))
        r = await c.expect(21409)
        self.assertEqual(r.get('B', 12), 1)
        self.assertIn(r.get('I', 13), (65142, 65442))
        c.send(21402, 'Q', guid(65142))
        self.assertEqual((await c.expect(21406)).get('II', 12), (1040, 1))
        c.send(21404, 'H', 1003)                                  # needs one of 1040
        self.assertEqual((await c.expect(21410)).get('HB', 12), (1003, 1))
        self.assertIn(64350, self.carried(c))
        c.send(21404, 'H', 1003)
        self.assertEqual((await c.expect(21410)).get('HB', 12), (1003, 0))

    async def test_lottery(self):
        c = await self.player('Lucky')
        c.send(24406, 'B', 1)
        self.assertEqual((await c.expect(24407)).get('B', 12), 0)     # no coin
        self.world.bags.give_new(c.p, 2001, 3)
        for _ in range(3):
            c.send(24406, 'B', 1)
            ok, item, n = (await c.expect(24407)).get('BII', 12)
            self.assertTrue(ok and n)
        listed = await c.expect(24402)
        self.assertEqual(listed.get('B', 12), 3)
        c.send(24408, 'I', 0)
        self.assertEqual((await c.expect(24402, lambda p: p.get('B', 12) == 0)).get('B', 12), 0)
        self.assertNotIn(2001, self.carried(c))
        c.p.attrs[220] = 5
        c.send(24410, 'HH', 2, 3)
        await c.quiet()
        self.assertEqual((c.p.attrs[220], self.carried(c).get(2223, 0) >= 3), (2, True))

    async def test_raffle(self):
        c = await self.player('Drawer')
        self.world.bags.give_new(c.p, 44140, 2)
        self.use(c, 44140)
        r = (await c.expect(22110)).reader()
        prizes = {(r.u32(), r.u16()) for _ in range(r.u16())}
        self.assertEqual((len(prizes), r.string(), r.u16(), r.u32(), r.u8()), (28, '', 1, 44140, 0))
        c.send(22102)
        await c.expect(22103)
        won = await c.expect(22105)
        r = won.reader()
        self.assertEqual((r.u8(), r.u8(), r.u16()), (0, 0, 1))
        prize = r.u32(), r.u16()
        self.assertIn(prize, prizes)
        c.send(22102)                                             # the inner wheel
        self.assertEqual((await c.expect(22103)).get('BH', 12), (1, 20))
        self.assertGreaterEqual(self.carried(c).get(prize[0], 0), prize[1])
        self.assertEqual((await c.expect(22105)).get('B', 12), 1)
        c.send(22106)
        await c.quiet()
        self.assertNotIn(44140, self.carried(c))


class Money(ServerTest):
    def use(self, c, item_id):
        (bag, slot), _ = next((k, it) for k, it in c.p.bags.items() if it['id'] == item_id)
        c.send(17002, 'BBI', bag, slot, c.eid)

    def offer(self, tab, sub, money=None):
        from boi import mall
        return next(o for o in mall.offers().values() if (o.tab, o.sub) == (tab, sub) and (money is None or o.money == money))

    async def buy(self, c, o, n=1):
        c.send(16803, 'IHI', o.slot, n, o.cost)
        return (await c.expect(16805)).get('HI', 12)

    async def test_marketplace_money(self):
        c = await self.player('Shopper')
        salary, credit, coins = self.offer(128, 1), self.offer(128, 0), self.offer(0, 0, 107)
        self.assertEqual(await self.buy(c, salary), (7, salary.slot))
        self.assertEqual(await self.buy(c, credit), (6, credit.slot))
        self.assertEqual(await self.buy(c, coins), (13, coins.slot))
        c.p.attrs.update({A.SALARY: 5000, A.ZEN: 1000, A.CREDIT: 0})
        self.assertEqual((await self.buy(c, salary, 2))[0], 0)
        self.assertEqual(c.p.attrs[A.SALARY], 5000 - 2 * salary.cost)
        zen = next(o for o in [self.offer(4, 0)] if o.cost <= 1000)
        n = 900 // zen.cost
        self.assertEqual((await self.buy(c, zen, min(n, 45)))[0], 0)
        self.assertEqual(c.p.attrs[A.CREDIT], zen.cost * min(n, 45) // 10)
        gifts = await c.expect(24204, lambda p: 1 in p.raw[15::2])
        self.assertEqual(gifts.get('H', 12), 5)
        c.send(24652)
        self.assertEqual((await c.expect(24653)).get('B', 12), 0)

    async def test_feedback_gift(self):
        c = await self.player('Spender')
        c.p.vars['spent'] = {'zen': 3000, 'gifts': [], 'purses': 0, 'cards': 0}
        c.send(24202, 'B', 2)
        self.assertEqual((await c.expect(24203)).get('B', 12), 2)
        self.assertTrue(any(it['id'] == 44883 for it in c.p.bags.values()))
        c.forget()
        c.send(24202, 'B', 2)
        c.send(24202, 'B', 3)
        c.send(1275, 'B', 0)
        self.assertEqual((await c.expect(1276)).get('HIIB', 12), (0, 5, 1, 0))
        self.assertEqual(c.got(24203), [])
        c.send(20502, 'H', 300)
        r = await c.expect(20505)
        self.assertEqual((r.get('HH', 12), r.get('I', 22), r.get('H', 26)), ((300, 1), 3000, 1))
        self.use(c, 64297)
        await c.quiet()
        self.assertTrue(any(64386 <= it['id'] <= 64389 for it in c.p.bags.values()))
        c.send(1277)
        self.assertEqual((await c.expect(1277)).get('H', 12), 0)

    async def test_salary(self):
        from boi.systems import bonuses
        c = await self.player('Worker')
        await c.quiet()
        d = c.p.vars['salary']
        d.update(online=4 * 3600 + 5, waiting=100)
        c.send(1347)
        await c.expect(1346)
        await c.quiet()
        self.assertEqual(c.p.attrs[A.SALARY], 710 + 100)
        d['online'] = 6 * 3600 + 5
        c.send(1347)
        await c.quiet()
        self.assertEqual((c.p.attrs[A.SALARY], bonuses.salary(86400)), (920 + 100, 1400))

    async def test_exchanges(self):
        c = await self.player('Changer')
        c.p.attrs.update({A.COINS: 1000, A.ZEN: 2000})
        c.send(1350, 'I', 50)
        self.assertEqual((await c.expect(1351)).get('H', 12), 0)
        c.send(1350, 'I', 5000)
        self.assertEqual((await c.expect(1351)).get('H', 12), 1)
        c.send(1352, 'I', 10)
        self.assertEqual((await c.expect(1353)).get('H', 12), 0)
        c.send(1352, 'I', 1)                                      # 1000 is the most one can carry
        self.assertEqual((await c.expect(1353)).get('H', 12), 1)
        c.p.vars['coupons'] = 250
        c.send(23504, 'I', 200)
        self.assertEqual((await c.expect(23505)).get('II', 12), (0, 1200))
        self.assertEqual([c.p.attrs[a] for a in (A.COINS, 107, 113)], [500, 50, 1000])

    async def test_egg(self):
        c = await self.player('Egger')
        c.p.attrs[A.COINS] = 100000
        self.world.bags.give_new(c.p, 63756, 1)
        for i in range(10):
            c.send(22113)
            r = await c.expect(22114)
            self.assertTrue(r.get('B', 12) and 1 <= r.get('I', 21) <= 10)
        c.send(22113)
        self.assertEqual((await c.expect(22114)).get('B', 12), 0)
        self.assertEqual((await c.expect(22112)).get('III', 12)[1:], (10, 1))


class Selling(ServerTest):
    async def rich(self, name, **attrs):
        c = await self.player(name)
        c.p.attrs.update({A.COINS: 1_000_000, A.ZEN: 5000, A.LEVEL: 30})
        return c

    def post(self, c, kind, guid=0, amount=1, price=300, minutes=1440, buyer=b''):
        c.send(24702, 'BQIIIBB', kind, guid, amount, price, minutes, 1, 1 if buyer else 0, raw=bytes(8) + buyer.ljust(15, b'\0'))

    async def test_items(self):
        a, b = await self.rich('Ann'), await self.rich('Ben')
        self.world.bags.give_new(a.p, 59122, 20)
        guid = next(it['guid'] for it in a.p.bags.values() if it['id'] == 59122)
        self.post(a, 2, guid, 20)
        self.assertEqual((await a.expect(24733)).get('BQB', 12), (2, 1, 0))
        self.assertEqual((a.p.attrs[A.COINS], self.world.bags.count(a.p, 59122)), (900_000, 0))
        b.send(24707, 'IIIB', 0, 0, 0, 0)
        r = (await b.expect(24738)).reader()
        self.assertEqual((r.u8(), r.u32(), r.u64(), r.u8()), (1, 1, 1, 2))
        r.raw_bytes(8)
        self.assertEqual((r.u32(), r.u32()), (300, 20))
        self.assertTrue(1430 < r.u32() <= 1440)
        self.assertEqual(r.u32(), 3)
        self.world.auction.buy(b.p, 1)
        self.assertEqual(b.p.attrs[A.ZEN], 4700)
        self.assertEqual(self.world.mail.box(a.eid)[-1]['zen'], 300)
        b.send(24705, 'Q', 1)
        self.assertEqual((await b.expect(24736)).get('QB', 12), (1, 0))
        self.assertEqual(self.world.bags.count(b.p, 59122), 20)
        b.send(24705, 'Q', 1)
        self.assertEqual((await b.expect(24736)).get('QB', 12), (1, 4))
        a.send(24706, 'Q', 1)
        self.assertEqual((await a.expect(24737)).get('QB', 12), (1, 0))
        self.assertEqual(a.p.attrs[A.COINS], 1_000_000)

    async def test_taking_back(self):
        a, b = await self.rich('Ann'), await self.rich('Ben')
        self.post(a, 1, amount=50_000)
        self.assertEqual((await a.expect(24733)).get('B', 21), 2)
        self.post(a, 1, amount=150_000, buyer=b'Ben')
        await a.expect(24733, lambda p: p.get('B', 21) == 0)
        self.assertEqual(a.p.attrs[A.COINS], 750_000)
        self.assertEqual((len(self.world.auction.on_sale(a.p)), len(self.world.auction.on_sale(b.p))), (0, 1))
        b.send(24703, 'Q', 1)
        self.assertEqual((await b.expect(24734)).get('QB', 12), (1, 2))
        a.send(24703, 'Q', 1)
        self.assertEqual((await a.expect(24734)).get('QB', 12), (1, 0))
        self.assertEqual(a.p.attrs[A.COINS], 1_000_000)
        self.post(a, 1, amount=150_000, price=5)
        self.assertEqual((await a.expect(24733)).get('B', 21), 3)

    async def test_character(self):
        a, b = await self.rich('Ann'), await self.rich('Ben')
        self.post(a, 4)
        self.assertEqual((await a.expect(24733)).get('B', 21), 14)       # level 90
        a.p.attrs[A.LEVEL] = 95
        self.post(a, 4)
        self.assertEqual((await a.expect(24733)).get('B', 21), 0)
        await a.quiet(2.3)
        self.assertNotIn(a.eid, self.world.players)
        self.world.auction.buy(b.p, 1)
        role = self.world.db.role(a.eid)
        self.assertEqual((role['account_id'], 'on_sale' in role['state']['vars']), (b.p.session.account['id'], False))


class Small(ServerTest):
    async def test_teleport_orb(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        await self.go(b, 100, 190, 475)
        self.world.bags.give_new(a.p, 60025, 1)
        a.send(15508, 'I14sBH', 0, b'Ben', 0, 0)
        await a.expect(1020)
        self.assertEqual((a.p.map_id, self.world.bags.count(a.p, 60025)), (475, 0))

    async def test_date_and_repair(self):
        a = await self.player('Ann')
        a.send(24502)
        r = await a.expect(24503)
        self.assertRegex(r.cstr(12), r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')

    async def test_change_sex(self):
        a = await self.player('Ann', 1, 0)
        self.world.bags.give_new(a.p, 3507, 1)
        a.send(1366, 'III', 60141, 60184, 60101)                  # still the looks of a man
        await a.quiet()
        self.assertEqual(a.p.sex, 0)
        portrait = next(i for i in range(60196, 60260) if (x := self.info(i)) and x.type == 17 and x._u('B', 0x94) == 2 and x._u('B', 0x95) == 1)
        a.send(1366, 'III', 60121, portrait, 60161)
        await a.quiet()
        self.assertEqual((a.p.sex, a.p.looks[0], a.p.looks[2], a.p.looks[3]), (1, 60121, portrait, 60161))

    @staticmethod
    def info(i):
        from boi.data import DATA
        return DATA.item(i)

    async def test_revive_offer(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        a.p.hp, a.p.dead = 0, True
        self.world.offer_revive(a.p, b.p)
        await a.expect(18605)
        a.send(18606, 'B', 1, raw=bytes(4))
        await a.expect(12511)
        self.assertFalse(a.p.dead)

    async def test_player_loot(self):
        from boi.systems import services
        a, b = await self.player('Ann'), await self.player('Ben')
        self.world.bags.give_new(a.p, 59122, 40)
        old, services.DROP_CHANCE = services.DROP_CHANCE, 1
        try:
            self.world.emit('death', a.p, b.p)
        finally:
            services.DROP_CHANCE = old
        r = await b.expect(18607)
        n, _, _, item, count, guid = r.get('BBBIBQ', 12)
        self.assertEqual((n, item, count), (1, 59122, 20))
        b.send(18608, 'Q', guid)
        self.assertEqual((await b.expect(18609)).get('Q', 12), guid)
        self.assertEqual((self.world.bags.count(a.p, 59122), self.world.bags.count(b.p, 59122)), (20, 20))

    async def test_recruiter(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        b.send(1334, 'II', a.eid, 1)
        self.assertEqual((await b.expect(1335, lambda p: p.get('I', 12))).get('I', 12), a.eid)
        r = await a.expect(1337, lambda p: p.get('I', 12) == 1)
        self.assertEqual(r.cstr(16, 15), 'Ben')
        b.p.attrs[A.LEVEL] = 72
        self.world.emit('level', b.p)
        self.world.invites.purchase(b.p, 1000)
        self.assertEqual(a.p.attrs[A.BONUS], 300)
        r = await a.expect(1337, lambda p: p.get('I', 16 + 22))
        self.assertEqual((r.get('B', 16 + 19), r.get('I', 16 + 22)), (72, 300))
        self.world.invites.cards['abc'] = 0
        a.send(1314, 'H33s', 0, b'abc')
        self.assertEqual((await a.expect(1315)).get('HH', 12), (0, 0))
        a.send(1314, 'H33s', 0, b'abc')
        self.assertEqual((await a.expect(1315)).get('HH', 12), (0, 2))
        b.send(1314, 'H33s', 0, b'abc')
        self.assertEqual((await b.expect(1315)).get('HH', 12), (0, 1))

    async def test_flower_ranking(self):
        a, b = await self.player('Ann'), await self.player('Ben')
        a.p.vars['charisma'], b.p.vars['charisma'] = 50, 99
        a.send(24506, 'II', 1, 0)
        r = await a.expect(24655)
        self.assertEqual((len(r), r.get('BII', 12), r.cstr(0x19, 16), r.get('I', 0x21D)), (0x221, (1, b.eid, 99), 'Ben', 2))
        a.send(24507, 'I', a.eid)
        r = await a.expect(24656)
        self.assertEqual((r.get('BII', 12), r.get('I', 0x2A)), ((1, a.eid, 50), 2))

    async def test_number_lottery(self):
        from boi.systems import lottery
        a = await self.player('Ann')
        a.p.attrs[A.COINS] = 25000
        for n in (1234, 1299, 7777):
            a.send(24654, 'I', n)
        await a.quiet()
        self.assertEqual((a.p.attrs[A.COINS], len(self.world.tickets['sold'])), (5000, 2))
        lottery.draw(self.world, 1234)
        self.assertEqual([m['coins'] for m in self.world.mail.box(a.eid)], [5_000_000, 20_000])


if __name__ == '__main__':
    unittest.main()
