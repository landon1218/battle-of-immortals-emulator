"""ZEN Trade (Gold_Sale.UI): players sell and buy ZEN for coins, in lots of 100 ZEN.

20602 {u32 npc, 0 from the marketplace} -> 20609 {u32 npc, u16 n, rows} opens the window (reader 0x73D690, handler 0x772B20)
row = u32 number, u8 kind (1 buys ZEN, 2 sells ZEN), u32 [not read], u32 coins per lot, u16 lots, u32 seconds left, u32 player
20603 {u32 npc, u32 number, u16 lots} buy from a seller -> 20610 {u16 code};  20604 the same, sell to a buyer -> 20611 {u16 code}
20605 {u32 npc, u32 coins per lot, u16 lots} order to buy -> 20612 {u16 code, row};  20606 order to sell -> 20613 {u16 code, row}
20607 {u32 npc, u32 number} cancel -> 20614 {u16 code, u32 number};  20616 {u32 number, u16 lots left} tells everybody, 0 = gone
Codes: 0 done, 1 failed, 2 system, 3 coins, 4 ZEN, 5 bad numbers.

From the client: at most four orders each (0x74C4C0), the 3 % fee of a purchase order and the 1 % fee of a sales order
(eGoldSale_ValMoney, eGoldSale_ValGold), letters when an order is filled or runs out (eText_SysMail_GoldSystem*).
The window says that orders last 24 hours. Own value: the highest price."""
import time

from .. import attrs as A
from ..handlers import on
from ..wire import Writer

LIFE = 24 * 3600
MAX_ORDERS, MAX_LOTS, MAX_PRICE = 4, 9999, 100_000_000
LOT = 100
BUYS, SELLS = 1, 2
OK, FAILED, SYSTEM, NO_COINS, NO_ZEN, BAD = range(6)
SENDER = 'ZEN Trade'


class Market:
    def __init__(self, world):
        self.world = world
        d = world.db.load('gold_sale', {'next': 1, 'orders': []})
        self.next, self.orders = d['next'], {o['id']: o for o in d['orders']}
        self.checked = 0.0

    def save(self):
        self.world.db.store('gold_sale', {'next': self.next, 'orders': list(self.orders.values())})

    def row(self, w, o):
        return w.u32(o['id']).u8(o['kind']).u32(0).u32(o['price']).u16(o['lots']).u32(max(0, int(o['ends'] - time.time()))).u32(o['owner'])

    def show(self, p, npc):
        rows = sorted(self.orders.values(), key=lambda o: o['price'] if o['kind'] == SELLS else -o['price'])[:1000]
        w = Writer(20609).u32(npc).u16(len(rows))
        for o in rows:
            self.row(w, o)
        p.send(w.build())

    def tell(self, o):
        for q in self.world.players.values():
            q.send(Writer(20616).u32(o['id']).u16(o['lots']).build())

    def letter(self, o, title, numbers, coins=0, zen=0):
        """The client writes the text itself from the numbers (0x7FA1A0)."""
        self.world.mail.deliver(o['owner'], SENDER, 0, title, ' '.join(map(str, numbers)), coins, zen=zen, form=1)

    # -- orders
    def order(self, p, kind, price, lots):
        if not (0 < price <= MAX_PRICE and 0 < lots <= MAX_LOTS):
            return BAD, None
        if sum(o['owner'] == p.eid for o in self.orders.values()) >= MAX_ORDERS:
            return FAILED, None
        if kind == BUYS:
            if not self.world.events.add(p, A.COINS, -(price * lots + price * lots * 3 // 100)):
                return NO_COINS, None
        elif not self.world.events.add(p, A.ZEN, -(lots * LOT + lots)):
            return NO_ZEN, None
        o = {'id': self.next, 'kind': kind, 'price': price, 'lots': lots, 'ends': time.time() + LIFE, 'owner': p.eid}
        self.next += 1
        self.orders[o['id']] = o
        self.save()
        self.world.db.save_roles(p.to_role())
        return OK, o

    def fill(self, p, number, lots, kind):
        """p takes lots of the order `number`, which must be of this kind."""
        o = self.orders.get(number)
        if not o or o['kind'] != kind or o['owner'] == p.eid:
            return FAILED
        if not 0 < lots <= o['lots']:
            return BAD
        cost, facts = o['price'] * lots, (kind, number, int(time.time()), o['price'], lots, 0)
        if kind == SELLS:
            if not self.world.events.add(p, A.COINS, -cost):
                return NO_COINS
            self.world.events.add(p, A.ZEN, lots * LOT)
            self.letter(o, 'ZEN sold', facts, coins=cost)
        else:
            if not self.world.events.add(p, A.ZEN, -lots * LOT):
                return NO_ZEN
            self.world.events.add(p, A.COINS, cost)
            self.letter(o, 'ZEN purchased', facts, zen=lots * LOT)
        o['lots'] -= lots
        if not o['lots']:
            del self.orders[number]
        self.save()
        self.world.db.save_roles(p.to_role())
        self.tell(o)
        return OK

    def refund(self, o, why):
        """The deposit without the fee goes back by letter."""
        coins, zen = (o['price'] * o['lots'], 0) if o['kind'] == BUYS else (0, o['lots'] * LOT)
        self.letter(o, why, (o['kind'], o['id'], int(o['ends'] - LIFE), coins or o['lots'], int(time.time())), coins, zen)
        o['lots'] = 0
        del self.orders[o['id']]
        self.save()

    def cancel(self, p, number):
        o = self.orders.get(number)
        if not o or o['owner'] != p.eid:
            return FAILED
        self.refund(o, 'Trade cancelled')
        return OK

    def tick(self, now):
        if now - self.checked < 20:
            return
        self.checked = now
        for o in [o for o in self.orders.values() if o['ends'] <= time.time()]:
            self.refund(o, 'Trade expired')
            self.tell(o)


def setup(world):
    world.gold_sale = Market(world)
    world.listen('tick', world.gold_sale.tick)


@on(20602)
def open_window(world, p, pkt):
    world.gold_sale.show(p, pkt.get('I', 0x0C))


@on(20603, 20604)
def take(world, p, pkt):
    _, number, lots = pkt.get('IIH', 0x0C)
    buying = pkt.op == 20603
    p.send(Writer(20610 if buying else 20611).u16(world.gold_sale.fill(p, number, lots, SELLS if buying else BUYS)).build())


@on(20605, 20606)
def order(world, p, pkt):
    _, price, lots = pkt.get('IIH', 0x0C)
    kind = BUYS if pkt.op == 20605 else SELLS
    code, o = world.gold_sale.order(p, kind, price, lots)
    w = Writer(20612 if kind == BUYS else 20613).u16(code)
    p.send((world.gold_sale.row(w, o) if o else w.raw(bytes(23))).build())


@on(20607)
def cancel(world, p, pkt):
    _, number = pkt.get('II', 0x0C)
    p.send(Writer(20614).u16(world.gold_sale.cancel(p, number)).u32(number).build())
