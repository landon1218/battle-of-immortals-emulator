"""Auction (XunBaoWang_Sale.UI, NPC function 108): coins, items, pets and whole characters for ZEN.

24702 C>S u8 kind (1 coins, 2 item, 3 pet, 4 character), u64 guid, u32 amount, u32 price, u32 minutes, u8 1 = price and time are set, u8 1 = for one buyer,
          8 bytes, char buyer[15]                                       (0x59EDA0) -> 24733 S>C u8 kind, u64 number, u8 code (0x599A30)
24703 C>S u64 number: take back -> 24734 S>C u64 number, u8 code;  24704 C>S u64 number: the same for a character, sent from the character screen -> 24735
24706 C>S u64 number: the deposit -> 24737;  24705 C>S u64 number: something bought -> 24736
24707 C>S u32 seller (0 = everybody), u32 category, u32 group, u8 0 first page, 1 back, 2 next -> 24738 S>C u8 n (9), u32 all, n x listing
24708 C>S u32, u32, u8 page as above: my purchases -> 24739 S>C the same head, n x purchase
24709 C>S u64 number: a pet's record -> 24740 S>C u64 number, u32 length, record in the short form
listing = u64 number, u8 kind, u32 [not seen in use], u32 item that names the row, u32 price, u32 amount, u32 minutes left, u32 state, char seller[15], u32 length, item or short pet record (0x598040)
purchase = u64 number, u8 kind, u32, u32, u32 price, u32 amount, char seller[15], u32, u32 length, item record (0x598130)
States (0x5996A0): 1 not on sale yet, 3 on sale, 4 sold, 5 expired, 6 taken back.

This was a door to a web shop: goods were paid for on a web page, which this server does not have, and the English client never got its texts.
So the price is ZEN and the auction NPC sells what is on sale through lines of its dialogue. From the client: prices 10 to 1,000,000, one to
seven days, a deposit of 100,000 coins for each listing, characters from level 90."""
import asyncio
import time
from functools import cache

from .. import attrs as A
from .. import items, npcs, pets
from ..data import DATA
from ..gear import QUEST, STORAGE
from ..handlers import on
from ..social import NAME, fixed, text
from ..wire import Writer

MONEY, ITEM, PET, ROLE = 1, 2, 3, 4
POSTED, SELLING, SOLD, EXPIRED, BACK = 1, 3, 4, 5, 6
DEPOSIT, MIN_PRICE, MAX_PRICE, MAX_MINUTES, ROLE_LEVEL = 100_000, 10, 1_000_000, 7 * 1440, 90
MIN_COINS = 100_000                                # from the window
MOST, PAGE, KEEP = 10, 9, 30 * 86400              # own value: listings of one character
FUNCTION = 108
NPC_TITLE = 'zen trade'
BACK_TEXT = {0: 'Taken back.', 1: 'Not found.', 2: 'This is not yours.', 3: 'This cannot be taken back.', 5: 'Your bag is full.', 7: 'You cannot keep more pets.'}
LINES = 12                                         # offers shown in one dialogue


@cache
def eggs():
    """pet type -> the item it hatches from"""
    out = {}
    for i in DATA.item_infos.values():
        k = i.type == 4 and i.name and pets.by_name().get(pets.plain_name(i.name))
        if k:
            out.setdefault(k.id, i.id)
    return out


def shown_as(x):
    """The item whose name stands in the row (0x5B72C5)."""
    return x['item']['id'] if x['kind'] == ITEM else eggs().get(x['pet']['type'], 0) if x['kind'] == PET else 0


class Auction:
    def __init__(self, world):
        self.world = world
        d = world.db.load('auction', {'next': 1, 'lots': []})
        self.next, self.lots = d['next'], {x['id']: x for x in d['lots']}
        self.checked = 0.0

    def save(self):
        self.world.db.store('auction', {'next': self.next, 'lots': list(self.lots.values())})

    # -- lists
    def owned(self, rid):
        return [x for x in self.lots.values() if x['seller'] == rid and not x.get('closed')]

    def on_sale(self, p=None):
        return [x for x in self.lots.values() if x['state'] == SELLING and x['ends'] > time.time() and (not x['buyer'] or p and x['buyer'].lower() == p.name.lower())]

    def bought(self, rid):
        return [x for x in self.lots.values() if x.get('owner') == rid and not x.get('fetched')]

    @staticmethod
    def blob(x):
        if x['kind'] == PET:
            return pets.record(Writer(0), x['pet'], x['seller'], True).build()[12:]
        return items.pack(x['item'], 0, 0) if x['kind'] == ITEM else b''

    @staticmethod
    def title(x):
        if x['kind'] == ITEM:
            return '%s x%d' % (DATA.item(x['item']['id']).name.strip(), x['amount'])
        return '%s coins' % format(x['amount'], ',') if x['kind'] == MONEY else 'Pet %s LV%d' % (x['pet']['name'], x['pet']['level']) if x['kind'] == PET else 'Character %s LV%d' % (x['name'], x['level'])

    def page(self, p, rows, way, key):
        pages = p.__dict__.setdefault('auction_page', {})
        last = max(0, (len(rows) - 1) // PAGE)
        n = pages[key] = max(0, min(last, pages.get(key, 0) + {1: -1, 2: 1}.get(way, 0) if way else 0))
        return rows[n * PAGE:(n + 1) * PAGE]

    def show(self, p, rows, way=0, key='list'):
        part = self.page(p, rows, way, key)
        w = Writer(24738).u8(len(part)).u32(len(rows))
        for x in part:
            raw = self.blob(x)
            left = max(0, int(x['ends'] - time.time()) // 60) if x['state'] == SELLING else 0
            w.u64(x['id']).u8(x['kind']).u32(int(x['posted'])).u32(shown_as(x)).u32(x['price']).u32(x['amount']).u32(left)
            w.u32(x['state']).raw(fixed(x['name'], NAME)).u32(len(raw)).raw(raw)
        p.send(w.build())

    def show_bought(self, p, way=0):
        rows = self.bought(p.eid)
        part = self.page(p, rows, way, 'mine')
        w = Writer(24739).u8(len(part)).u32(len(rows))
        for x in part:
            raw = self.blob(x)
            w.u64(x['id']).u8(x['kind']).u32(int(x['posted'])).u32(shown_as(x)).u32(x['price']).u32(x['amount'])
            w.raw(fixed(x['name'], NAME)).u32(0).u32(len(raw)).raw(raw)
        p.send(w.build())

    # -- posting. Codes are the switch at 0x599A30
    def post(self, p, kind, guid, amount, price, minutes, listed, buyer):
        world = self.world
        if buyer and not world.db.role_by_name(buyer):
            return 1, 0
        if listed and not MIN_PRICE <= price <= MAX_PRICE:
            return 3, 0
        if listed and not 0 < minutes <= MAX_MINUTES or len(self.owned(p.eid)) >= MOST:
            return 13, 0
        if p.attrs.get(A.COINS, 0) < DEPOSIT + (amount if kind == MONEY else 0):
            return 8, 0
        x = {'kind': kind, 'amount': amount, 'item': None, 'pet': None}
        if kind == MONEY:
            if amount < MIN_COINS:
                return 2, 0
            world.events.add(p, A.COINS, -amount)
        elif kind == ITEM:
            key, it = world.bags.by_guid(p, guid)
            if not it or key[0] in (STORAGE, QUEST) or not 0 < amount <= it['count']:
                return 7, 0
            if it.get('bound') or not DATA.item(it['id']).tradeable:
                return 9, 0
            x['item'] = dict(world.bags.take_slot(p, key, amount), count=amount)
        elif kind == PET:
            from . import pet_gear
            d = world.pets.find(p, guid)
            if not d or pets.busy(p, d) or pet_gear.bound_gear(d):
                return 7, 0
            p.pets.remove(d)
            p.send(Writer(17544).u64(guid).build())
            x['pet'] = d
        elif kind == ROLE:
            if p.level < ROLE_LEVEL:
                return 14, 0
            if p.guild and p.guild['members'].get(p.eid, {}).get('rank') == 0:
                return 16, 0
            if self.owned(p.eid):
                return 15, 0
            x['amount'] = 1
        else:
            return 6, 0
        world.events.add(p, A.COINS, -DEPOSIT)
        now = time.time()
        x.update(id=self.next, price=price if listed else 0, posted=now, ends=now + minutes * 60 if listed else 0, state=SELLING if listed else POSTED, seller=p.eid,
                 name=p.name, level=p.level, buyer=buyer, deposit=DEPOSIT)
        self.next += 1
        self.lots[x['id']] = x
        if kind == ROLE:
            p.vars['on_sale'] = x['id']
        self.save()
        world.db.save_roles(p.to_role())
        return 0, x['id']

    # -- goods going to somebody
    def hand_over(self, p, x):
        """False when there is no room; 6 bag full, 7 pets full"""
        if x['kind'] == MONEY:
            self.world.events.add(p, A.COINS, x['amount'])
        elif x['kind'] == ITEM and not self.world.bags.give(p, dict(x['item'], guid=items.new_guid()), 16):
            return 6
        elif x['kind'] == PET:
            if self.world.pets.full(p):
                return 7
            self.world.pets.add(p, x['pet'])
        return 0

    def refund(self, p, x):
        n, x['deposit'] = x.get('deposit', 0), 0
        if n:
            self.world.events.add(p, A.COINS, n)

    def take_back(self, p, number):
        x = self.lots.get(number)
        if not x:
            return 1
        if x['seller'] != p.eid:
            return 2
        if x['kind'] == ROLE or x['state'] not in (POSTED, SELLING, EXPIRED):
            return 3
        full = self.hand_over(p, x)
        if full:
            return {6: 5, 7: 7}[full]
        self.refund(p, x)
        x.update(state=BACK, closed=True)
        del self.lots[number]
        self.save()
        self.world.db.save_roles(p.to_role())
        return 0

    def buy(self, p, number):
        x = self.lots.get(number)
        if not x or x not in self.on_sale(p):
            return text(p, 'This is no longer for sale.')
        if x['seller'] == p.eid:
            return text(p, 'You cannot buy your own goods.')
        if x['kind'] == ROLE and len(self.world.db.roles(p.session.account['id'])) >= 5:
            return text(p, 'You have no free character slot.')
        if not self.world.events.add(p, A.ZEN, -x['price']):
            return text(p, 'You do not have enough ZEN.')
        x.update(state=SOLD, owner=p.eid)
        self.world.mail.deliver(x['seller'], 'Auction', 0, 'Sold', '%s was bought by %s.' % (self.title(x), p.name), 0, None, zen=x['price'])
        if x['kind'] == ROLE:
            self.move_role(x, p.session.account['id'])
            x['fetched'] = True
            text(p, '%s is yours now. You find the character on the character screen.' % x['name'])
        else:
            text(p, 'You bought %s. Collect it from your purchases in the auction window.' % self.title(x))
            self.show_bought(p)
        self.save()
        self.world.db.save_roles(p.to_role())

    def move_role(self, x, account):
        role = self.world.db.role(x['seller'])
        role['state'].setdefault('vars', {}).pop('on_sale', None)
        self.world.db.save_roles(role)
        with self.world.db.con:
            self.world.db.con.execute('UPDATE roles SET account_id=? WHERE id=?', (account, x['seller']))
        x['closed'] = True

    def fetch(self, p, number):
        x = self.lots.get(number)
        if not x:
            return 1
        if x.get('owner') != p.eid:
            return 2
        if x.get('fetched'):
            return 4
        full = self.hand_over(p, x)
        if full:
            return full
        x['fetched'] = True
        self.save()
        self.world.db.save_roles(p.to_role())
        return 0

    def deposit(self, p, number):
        x = self.lots.get(number)
        if not x:
            return 1
        if x['seller'] != p.eid:
            return 2
        if x['state'] != SOLD:
            return 3
        if not x.get('deposit'):
            return 4
        self.refund(p, x)
        x['closed'] = True
        self.save()
        return 0

    def role_back(self, account, number):
        """24704 on the character screen. -> code"""
        x = self.lots.get(number)
        role = x and x['kind'] == ROLE and self.world.db.role(x['seller'])
        if not role or role['account_id'] != account or x['state'] == SOLD:
            return 3 if x and x['state'] == SOLD else 1
        role['state']['vars'].pop('on_sale', None)
        role['state']['attrs'][str(A.COINS)] = role['state']['attrs'].get(str(A.COINS), 0) + x['deposit']
        self.world.db.save_roles(role)
        del self.lots[number]
        self.save()
        return 0

    def tick(self, now):
        if now - self.checked < 30:
            return
        self.checked, t = now, time.time()
        for x in list(self.lots.values()):
            if x['state'] == SELLING and x['ends'] <= t:
                x['state'] = EXPIRED
                self.save()
            elif x['state'] == SOLD and x.get('closed') and x.get('fetched') and t - x['posted'] > KEEP:
                del self.lots[x['id']]
                self.save()


def options(world, p, npc):
    """The buying side: lines in the dialogue of the ZEN trader."""
    if NPC_TITLE not in npc.row_title.lower():
        return []
    a, chosen = world.auction, getattr(p, 'auction_pick', None)
    x = a.lots.get(chosen)
    again = lambda n: (setattr(p, 'auction_pick', n), world.shops.talk(p, npc))
    if x and x in a.on_sale(p):
        return [('Confirm: %s for %d ZEN' % (a.title(x)[:36], x['price']), lambda: (setattr(p, 'auction_pick', None), a.buy(p, chosen))), ('Back', lambda: again(None))]
    rows = [x for x in a.on_sale(p) if x['seller'] != p.eid]
    out = [('Buy %d: %s - %d ZEN' % (x['id'], a.title(x)[:34], x['price']), lambda n=x['id']: again(n)) for x in rows[-LINES:]]
    mine = [x for x in a.owned(p.eid) if x['state'] == SELLING and x['kind'] != ROLE]       # the window only takes back what is not on sale
    return out + [('Take back %d: %s' % (x['id'], a.title(x)[:40]), lambda n=x['id']: text(p, BACK_TEXT[a.take_back(p, n)])) for x in mine]


def setup(world):
    world.auction = Auction(world)
    world.listen('tick', world.auction.tick)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
        npcs.EXTRA_FUNCTIONS.append(lambda npc: [FUNCTION] if NPC_TITLE in npc.row_title.lower() else [])


@on(24702)
def post(world, p, pkt):
    kind, guid, amount, price, minutes, listed, chosen = pkt.get('BQIIIBB', 0x0C)
    code, number = world.auction.post(p, kind, guid, amount, price, minutes, listed, pkt.cstr(0x2B, NAME) if chosen else '')
    p.send(Writer(24733).u8(kind).u64(number).u8(code).build())
    if not code and kind == ROLE:
        text(p, 'The character is on sale and leaves the world now.')
        asyncio.get_running_loop().call_later(2, lambda s=p.session: (s.leave_world(), s.close()))


@on(24703, 24705, 24706)
def by_number(world, p, pkt):
    number = pkt.get('Q', 0x0C)
    fn, answer = {24703: (world.auction.take_back, 24734), 24705: (world.auction.fetch, 24736), 24706: (world.auction.deposit, 24737)}[pkt.op]
    p.send(Writer(answer).u64(number).u8(fn(p, number)).build())


@on(24704)
def role_back(world, p, pkt):
    number = pkt.get('Q', 0x0C)
    p.send(Writer(24735).u64(number).u8(world.auction.role_back(p.session.account['id'], number)).build())


@on(24707)
def browse(world, p, pkt):
    seller, way = pkt.get('I', 0x0C), pkt.get('B', 0x18) if len(pkt) > 0x18 else 0
    rows = world.auction.owned(seller) if seller == p.eid else world.auction.on_sale(p)
    world.auction.show(p, sorted(rows, key=lambda x: -x['id']), way, 'own' if seller == p.eid else 'list')


@on(24708)
def purchases(world, p, pkt):
    world.auction.show_bought(p, pkt.get('B', 0x14) if len(pkt) > 0x14 else 0)


@on(24709)
def pet_record(world, p, pkt):
    x = world.auction.lots.get(pkt.get('Q', 0x0C))
    if x and x['kind'] == PET:
        raw = Auction.blob(x)
        p.send(Writer(24740).u64(x['id']).u32(len(raw)).raw(raw).build())
