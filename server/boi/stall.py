"""Vending stalls (PrivateShop.UI, PlayerPrivateShop.UI, PrivateShop_List.UI).

16702 opens: 21 bytes title at +0C, u8 items +61, u16 wanted +62, 20 x {u8 bag, u64 guid, u8 count, u32 price, u32} +64,
5 x {u8 bag, u16 count, u32 item, u32 price} +1CC, u8 pets +203, 3 x {u64 guid, 15 bytes name, u32 price} +204
(builder 0x565210) -> 16706 {u16 result}, everyone near gets 16707 {u32 player, title}; 16703 closes -> 16708, 16709 {u32 player}
16704 {u32 player} visit -> 16710 (3421 bytes); 16705 {u32 player, u8 pet, u8 count, u64 guid, u32, u32 unit price} buys
-> 16711 {u16 result}; 16715 {u32 player, u8 bag, u8 count, u32 item, u32 price} sells -> 16716 {u16 result}
16712 {u8 pet, u64 guid, u8 count} and 16717 {u8 bag, u16 item, u8 count} tell what is gone
16713 {u32 player} -> 16714 sales; 16718 -> 16719 list of all stalls
Vending list (PrivateShop_gather.UI): 16724 {u8 1} puts the stall on it, 16720 {u32 list} -> 16721 {u8 list, rows}
(0 goods, 1 pets, 3 wanted; readers 0x5CB5F0, 0x5CB7E0, 0x5CB9B0), 16722 {u32 player, u8 bag, u64 guid} -> 16723 {u8 1, item}.
Listed stalls can be used from anywhere; "A successful vending incurs a 1% fee"."""
import time

from . import attrs as A
from . import items
from . import packets as P
from . import pets
from .data import DATA
from .handlers import on
from .social import NAME, fixed, near
from .wire import Writer

GOODS, WANTED, PETS = 20, 5, 3
TITLE = 21
LEVEL = 20
CITY = 475                          # "Vending is only available in Atlantis"
APART = 3.0                         # "too close to one nearby"
OK, FAILED, NO_ITEM, NO_MONEY, NO_MAP, NO_LEVEL, NOT_VENDING, BOUND, FULL, SAME, TOO_FAR, PRICE, CLOSED = 0, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13


class Stall:
    def __init__(self, title, goods, wanted, pets_):
        self.title, self.goods, self.wanted, self.pets = title, goods, wanted, pets_      # guid -> [count, price], item id -> [count, price], guid -> price
        self.sales, self.visitors, self.listed = [], set(), False


def opened(p):
    return Writer(16707).u32(p.eid).raw(fixed(p.stall.title, 0x2A)).build()


def close(world, p):
    if not p.stall:
        return
    watchers, p.stall = [q for q in p.stall.visitors if q.map is p.map], None
    p.send(Writer(16708).build())
    if p.map:
        p.map.broadcast(p, Writer(16709).u32(p.eid).build())
    for q in watchers:
        q.send(Writer(16711).u16(CLOSED).build())


def setup(world):
    for event in ('leave', 'map', 'death'):
        world.listen(event, lambda p, *_: close(world, p))


def tell(p, pkt):
    for q in [p, *p.stall.visitors]:
        q.send(pkt)


def sold(p, other, it=None, pet=None, price=0, bought=False):
    """Remember a sale for the record window of both sides."""
    p.stall.sales.append((other.eid, other.name, time.localtime(), price, it and dict(it), pet and dict(pet), bought))
    del p.stall.sales[:-30]


@on(16702)
def open_stall(world, p, pkt):
    done = lambda code: p.send(Writer(16706).u16(code).build())
    if p.stall or p.trade or p.dead or p.duel:
        return done(FAILED)
    if p.level < LEVEL:
        return done(NO_LEVEL)
    if p.map_id != CITY:
        return done(NO_MAP)
    if any(q.stall and p.distance(q) < APART for q in p.map.players.values()):
        p.send(P.system_text('Your vending stall is too close to one nearby.'))
        return done(FAILED)
    goods, wanted, offered = {}, {}, {}
    n_goods, n_wanted, n_pets = pkt.get('B', 0x61), pkt.get('H', 0x62), pkt.get('B', 0x203)
    for i in range(min(GOODS, n_goods)):
        _, guid, count, price = pkt.get('BQBI', 0x64 + 18 * i)
        key, it = world.bags.by_guid(p, guid)
        if not it or key[0] == 2 or not 0 < count <= it['count']:
            return done(NO_ITEM)
        if it.get('bound') or not DATA.item(it['id']).tradeable:
            return done(BOUND)
        if not 0 < price < 2 ** 31 or guid in goods:
            return done(FAILED)
        goods[guid] = [count, price]
    for i in range(min(WANTED, n_wanted)):
        _, count, item, price = pkt.get('BHII', 0x1CC + 11 * i)
        if not DATA.item(item) or not count or not 0 < price < 2 ** 31:
            return done(NO_ITEM)
        if item in wanted or any(world.bags.by_guid(p, g)[1]['id'] == item for g in goods):
            return done(SAME)
        wanted[item] = [count, price]
    if sum(c * v for c, v in wanted.values()) > p.attrs.get(A.COINS, 0):
        return done(NO_MONEY)
    for i in range(min(PETS, n_pets)):
        guid, price = pkt.get('Q', 0x204 + 27 * i), pkt.get('I', 0x204 + 27 * i + 23)
        d = world.pets.find(p, guid)
        if not d or pets.busy(p, d) or not 0 < price < 2 ** 31:
            return done(NO_ITEM)
        offered[guid] = price
    if not goods and not wanted and not offered:
        return done(NO_ITEM)
    p.stall = Stall(pkt.cstr(0x0C, TITLE) or p.name, goods, wanted, offered)
    done(OK)
    p.map.broadcast(p, opened(p))


@on(16703)
def close_stall(world, p, pkt):
    close(world, p)


@on(16704)
def visit(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    s = q and q.stall
    if not s or q.map is not p.map:
        return p.send(Writer(16710).u16(CLOSED).raw(bytes(3421 - 14)).build())
    s.visitors.add(p)
    goods = [(world.bags.by_guid(q, g)[1], n, price) for g, (n, price) in s.goods.items()]
    goods = [(it, n, price) for it, n, price in goods if it]
    w = Writer(16710).u16(0).u32(q.eid).u8(len(goods))
    for i in range(GOODS):
        w.raw(items.pack(dict(goods[i][0], count=goods[i][1]), 0, i) if i < len(goods) else items.empty(0, i))
    for i in range(GOODS):
        w.u32(goods[i][2] if i < len(goods) else 0)
    w.u8(len(s.pets))
    offered = list(s.pets.items())
    for i in range(PETS):
        d = world.pets.find(q, offered[i][0]) if i < len(offered) else None
        w.u64(d['guid'] if d else 0).raw(fixed(d['name'] if d else '', NAME)).u32(offered[i][1] if d else 0)
    w.u8(len(s.wanted))
    wanted = list(s.wanted.items())
    for i in range(WANTED):
        item, (n, price) = wanted[i] if i < len(wanted) else (0, (0, 0))
        w.u8(0).u16(n).u32(item).u32(price)
    p.send(w.u32(q.attrs.get(A.COINS, 0)).build())       # the client compares it with the price of an order


def other_side(world, p, eid):
    """(owner, result code) of the stall p wants to deal with"""
    q = world.players.get(eid)
    if not q or q is p or not q.stall:
        return None, CLOSED
    if p.stall:
        return None, NOT_VENDING
    if not q.stall.listed and (q.map is not p.map or not near(p, q)):
        return None, TOO_FAR
    return q, OK


@on(16705)
def buy(world, p, pkt):
    eid, is_pet, count, guid, _, price = pkt.get('IBBQII', 0x0C)
    q, code = other_side(world, p, eid)
    if q:
        code = buy_pet(world, p, q, guid, price) if is_pet else buy_item(world, p, q, guid, count, price)
    p.send(Writer(16711).u16(code).build())


def pay(world, a, b, total, owner):
    """a pays b; the owner of a listed stall carries the 1 % fee."""
    fee = max(1, total // 100) if owner.stall.listed else 0
    world.events.add(a, A.COINS, -total)
    world.events.add(b, A.COINS, total)
    if fee:
        world.events.add(owner, A.COINS, -min(fee, owner.attrs.get(A.COINS, 0)))


def buy_item(world, p, q, guid, count, price):
    offer, (key, it) = q.stall.goods.get(guid), world.bags.by_guid(q, guid)
    if not offer or not it or not 0 < count <= min(offer[0], it['count']):
        return NO_ITEM
    if price != offer[1]:
        return PRICE
    total = price * count
    if p.attrs.get(A.COINS, 0) < total:
        return NO_MONEY
    if not world.bags.fits(p, [(it['id'], count)]):
        p.send(P.system_text('Your bag is full.'))
        return FAILED
    tell(q, Writer(16712).u8(0).u64(guid).u8(count).build())
    offer[0] -= count
    if not offer[0]:
        del q.stall.goods[guid]
    got = world.bags.take_slot(q, key, count)
    sold(q, p, it=dict(got, count=count), price=total)
    world.bags.give(p, got, 16)
    pay(world, p, q, total, q)
    world.db.save_roles(p.to_role(), q.to_role())          # one transaction, so nothing can be duplicated
    return OK


def buy_pet(world, p, q, guid, price):
    asked, d = q.stall.pets.get(guid), world.pets.find(q, guid)
    if asked is None or not d:
        return NO_ITEM
    if price != asked:
        return PRICE
    if p.attrs.get(A.COINS, 0) < asked:
        return NO_MONEY
    if world.pets.full(p):
        return FAILED
    tell(q, Writer(16712).u8(1).u64(guid).u8(1).build())
    del q.stall.pets[guid]
    q.pets.remove(d)
    q.send(Writer(17544).u64(guid).build())
    world.pets.add(p, d)
    pay(world, p, q, asked, q)
    sold(q, p, pet=d, price=asked)
    world.db.save_roles(p.to_role(), q.to_role())
    return OK


@on(16715)
def sell(world, p, pkt):
    """Give the owner something from the wanted list."""
    eid, _, count, item, price = pkt.get('IBBII', 0x0C)
    q, code = other_side(world, p, eid)
    p.send(Writer(16716).u16(sell_item(world, p, q, item, count, price) if q else {CLOSED: FAILED, NOT_VENDING: 8}.get(code, code)).build())


def sell_item(world, p, q, item, count, price):
    wish = q.stall.wanted.get(item)
    key = next((k for k, it in p.bags.items() if it['id'] == item and it['count'] >= count and not it.get('bound') and k[0] != 2), None)
    if not wish or not key or not 0 < count <= wish[0] or not DATA.item(item).tradeable:
        return NO_ITEM
    if price != wish[1]:
        return PRICE
    if q.attrs.get(A.COINS, 0) < price * count:
        return NO_MONEY
    if not world.bags.fits(q, [(item, count)]):
        return FULL
    tell(q, Writer(16717).u8(0).u16(item).u8(count).build())
    wish[0] -= count
    if not wish[0]:
        del q.stall.wanted[item]
    got = world.bags.take_slot(p, key, count)
    sold(q, p, it=dict(got, count=count), price=price * count, bought=True)
    world.bags.give(q, got, 16)
    pay(world, q, p, price * count, q)
    world.db.save_roles(p.to_role(), q.to_role())
    return OK


def history(owner, rows):
    """16714 {u32 owner, u16 n, n x {u32 buyer, str name, u8 1 = pet, u8 hour, u8 minute, u32 price, u8 0 + item or the pet record, u8 1 = bought}} (0x5644A0)"""
    w = Writer(16714).u32(owner).u16(len(rows))
    for eid, name, t, price, it, pet, bought in rows:
        w.u32(eid).string(name).u8(1 if pet else 0).u8(t.tm_hour).u8(t.tm_min).u32(price)
        (pets.record(w, pet, eid, True) if pet else w.u8(0).raw(items.pack(it, 0, 0))).u8(1 if bought else 0)
    return w.build()


@on(16713)
def sales(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    s = q and q.stall
    p.send(history(q.eid if q else 0, s.sales if s else ()))


@on(16718)
def stalls(world, p, pkt):
    found = [q for q in world.players.values() if q.stall]
    w = Writer(16719).u16(len(found))
    for q in found:
        w.string(q.name).string(q.stall.title).u32(q.eid).u64(0)
    p.send(w.build())


@on(16724)
def list_stall(world, p, pkt):
    if p.stall:
        p.stall.listed = pkt.get('B', 0x0C) == 1


@on(16720)
def vending_list(world, p, pkt):
    kind = pkt.get('I', 0x0C)
    rows = []
    for q in world.players.values():
        if not q.stall or not q.stall.listed or q is p:
            continue
        if kind == 1:
            rows += [lambda w, q=q, d=d, v=v: w.string(q.name).u32(q.eid).u64(d['guid']).string(d['name']).u32(v)
                     for g, v in q.stall.pets.items() for d in [world.pets.find(q, g)] if d]
        elif kind == 3:
            rows += [lambda w, q=q, i=i, n=n, v=v: w.string(q.name).u32(q.eid).u8(0).u16(n).u32(v).u32(i) for i, (n, v) in q.stall.wanted.items()]
        elif kind == 0:
            rows += [lambda w, q=q, it=it, n=n, v=v: w.string(q.name).u32(q.eid).u8(0).u64(it['guid']).u8(n).u32(v).u32(it['id'])
                     for g, (n, v) in q.stall.goods.items() for it in [world.bags.by_guid(q, g)[1]] if it]
    w = Writer(16721).u8(kind & 0xFF).u16(min(len(rows), 500))
    for add in rows[:500]:
        add(w)
    p.send(w.build())


@on(16722)
def listed_item(world, p, pkt):
    """The full record of a listed item, for its tooltip."""
    eid, _, guid = pkt.get('IBQ', 0x0C)
    q = world.players.get(eid)
    it = q and q.stall and guid in q.stall.goods and world.bags.by_guid(q, guid)[1]
    if it:
        p.send(Writer(16723).u8(1).raw(items.pack(dict(it, count=q.stall.goods[guid][0]), 0, 0)).build())
