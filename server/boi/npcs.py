"""Talking to NPCs: dialogue, teleports and shops.

NpcCarry.slk tells which NPC teleports where. Every other service of an NPC, and what a shop stocks, was server
data; here both follow from the NPC's title. Prices are the ones in item.dat, which the client shows itself."""
import re

from . import attrs as A
from . import gear
from . import packets as P
from .data import DATA
from .real import REAL
from .handlers import on
from .items import SIZE, new_guid, pack
from .quests import near_npc
from .wire import Writer

RANGE = 16.0
QUEST, OPTION, FUNCTION = 0, 1, 2                          # dialogue entry kinds of 11505
SHOP, TELEPORT = 2, 3
ALL_CLASSES = 126
TUTOR = [7, 8, 9, 10, 11, 12, 13, 14, 15, 30, 31, 32, 33, 37]
# (title pattern, NPC functions). Ids are the client's own, see docs/PROTOCOL.md "NPC functions"
SERVICES = [(re.compile(p, re.I), f) for p, f in (
    (r'suppl|merchant|weapons dealer|remedy trader|healer|^(berzerker|slayer|summoner|champion|heretic|magus) gear$|antique|other features', [SHOP]),
    (r'stashkeeper', [34, 45]), (r'^skill trainer', [16]), (r'tutorship regulator', TUTOR), (r'quiz agent', [35]),
    (r'^pet trainer', [4, 5, 18, 19, 20, 21, 38, 39, 57, 58, 91, 92, 98, 99]), (r'pet enhancement', [84, 85, 86, 96, 103]),
    (r'pet card meld', [71]), (r'pet melder', [4, 5]), (r'crystallize pet', [21]), (r'pet skill trader', [18, 38, 39, 57]),
    (r'fortifying gear', [22]), (r'other features of gear', [41, 42, 46]), (r'^upgrade gear', [47]),
    (r'gem, stardust', [40, 65, 66, 67, 68, 87, 88]), (r'stardust alchemist', [65, 66, 67, 68]), (r'exalted fortification', [89, 90]),
    (r'beautician', [23, 24, 25]), (r'zen trade', [28, 73]), (r'coordinator|guild administrator', [26, 27, 36, 43, 76]),
    (r'expedition union|expeditionist', [44]), (r'general merchant', [73]),
    (r'guild (arsenal|knowledge)', [17]), (r'guild bounty tavern', [82]), (r'constellation agent|cosmos agent', [47]))]
EXTRA_FUNCTIONS = []          # fn(npc) -> [function id] of other systems
OPTIONS = []                  # fn(world, player, npc) -> [(text, fn())]: lines of the dialogue that run something on the server
SUPPLY_LEVELS = {475: (1, 60), 119: (1, 30), 128: (1, 20), 8: (30, 60), 14: (45, 75), 21: (60, 90)}
CLASSES = {'berzerker': 1, 'champion': 2, 'slayer': 3, 'magus': 4, 'heretic': 5, 'summoner': 6}
POTIONS = list(range(6001, 6011)) + [6019, 6020, 6021, 6024, 6025, 6026]
PET_REMEDIES = [6029, 6030, 6031, 6032]
EXPEDITION_GOODS = [6001, 6002, 6003, 6006, 6007, 6008, 6019, 6020, 6024, 6025, 6034, 6035, 60025, 63670, 1, 2213]
MAX_STOCK = 100
ALMS = 100                    # the 'item' that stands for alms in item.dat's trade price


class Shops:
    def __init__(self, world):
        self.world, self.cache = world, {}

    def functions(self, npc):
        out = []
        for pattern, ids in SERVICES:
            if pattern.search(npc.row_title):
                out += [i for i in ids if i not in out]
        if (npc.npc_id in REAL.shops or npc.npc_id in self.world.quests.sources.sold) and SHOP not in out:
            out.insert(0, SHOP)
        if npc.npc_id in DATA.carries:
            out.insert(0, TELEPORT)
        for extra in EXTRA_FUNCTIONS:
            out += [i for i in extra(npc) if i not in out]
        return out

    def stock(self, npc):
        """[item id], at most 100, stable for the life of the server."""
        if npc.npc_id not in self.cache:
            t, lvl = npc.row_title.lower(), SUPPLY_LEVELS.get(npc.map.id, (1, 60))
            prof = next((v for k, v in CLASSES.items() if k in t), 0)
            real = [r[0] for r in REAL.shops.get(npc.npc_id, ()) if DATA.item(r[0])]
            ids = list(dict.fromkeys(i for i in self.world.quests.sources.sold.get(npc.npc_id, ()) if DATA.item(i)))
            if real:
                ids = real + ids
            elif 'pet remedy' in t:
                ids += PET_REMEDIES
            elif prof or 'weapons dealer' in t:
                goods = [i for l in range(lvl[0], lvl[1] + 1) for i in self.world.item_pool.by_level.get(l, ()) if i.quality <= 2 and i.price > 1]
                if prof:
                    goods = [i for i in goods if i.class_mask >> prof & 1 and (i.class_mask != ALL_CLASSES or i.gear_slot in (9, 10, 11))]
                ids += [i.id for i in sorted(goods, key=lambda i: (i.need_level, i.gear_slot, i.id))]
            elif 'expedition union' in t or 'expeditionist' in t:
                ids += [i for i in EXPEDITION_GOODS if DATA.item(i)]
            elif self.has_shop(t):
                ids += POTIONS
                if 'general' in t:
                    ids += PET_REMEDIES
            self.cache[npc.npc_id] = list(dict.fromkeys(ids))[:MAX_STOCK]
        return self.cache[npc.npc_id]

    @staticmethod
    def has_shop(title):
        return any(SHOP in ids and p.search(title) for p, ids in SERVICES)

    def talk(self, p, npc):
        """11505: quests first, then the services of this NPC."""
        self.world.scripts.talk(p, npc)
        entries = [struct_entry(QUEST, q.id, s) for q, s in self.world.quests.offers(p, npc.npc_id)][:40]
        entries += [text_entry(t, i) for i, (t, _) in enumerate(self.options(p, npc), 1)]
        entries += [struct_entry(FUNCTION, f) for f in self.functions(npc)]
        p.send(Writer(11505).u32(npc.eid).u32(npc.npc_id).u8(0).u8(len(entries)).raw(b''.join(entries)).build())

    def options(self, p, npc):
        return [o for fn in OPTIONS for o in fn(self.world, p, npc)][:100]

    def open(self, p, npc):
        w = Writer(16605).u16(0).u32(npc.eid)
        ids, prices = self.stock(npc), self.prices(npc)
        w.u16(len(ids))
        for i in ids:
            w.u16(i).u8(prices[i][0]).put('4I', *prices[i][1:]) if i in prices else w.u16(i).u8(0).put('4I', 0, 0, 0, 0)      # kind 0: the client shows the item.dat price
        p.send(w.build())
        self.show_buyback(p, npc.eid)

    @staticmethod
    def prices(npc):
        """item id -> (1, reputation paid with, amount, reputation needed, amount) of what is not sold for its item.dat price."""
        return {r[0]: tuple(r[1:6]) for r in REAL.shops.get(npc.npc_id, ()) if r[1] == 1}

    def buy(self, p, npc, item_id, count):
        """Error numbers as in the client's messages: 2 coins, 5 bag full, 8 medals, 9 reputation, 10 alms."""
        info = DATA.item(item_id)
        if not info or item_id not in self.stock(npc) or not 0 < count <= 200:
            return 1
        bags, events, rep = self.world.bags, self.world.events, p.vars.setdefault('prestige', {})
        price = self.prices(npc).get(item_id)
        if price:
            _, paid, amount, needed, least = price
            if rep.get(str(paid), 0) < amount * count or needed and rep.get(str(needed), 0) < least:
                return 9
        elif info.trade:
            item, amount = info.trade
            if (p.attrs.get(A.ALMS, 0) if item == ALMS else bags.count(p, item)) < amount * count:
                return 10 if item == ALMS else 8
        elif p.attrs.get(A.COINS, 0) < info.price * count:
            return 2
        if not bags.fits(p, [(item_id, count)]):
            return 5
        if price:
            events.add_reputation(p, paid, -amount * count)
        elif info.trade:
            events.add(p, A.ALMS, -amount * count) if item == ALMS else bags.take(p, item, amount * count)
        else:
            events.add(p, A.COINS, -info.price * count)
        bags.give_new(p, item_id, count, 8)
        return 0

    def sell(self, p, npc, guid, count):
        key, it = self.world.bags.by_guid(p, guid)
        info = it and DATA.item(it['id'])
        if not it or key[0] in (gear.STORAGE, gear.QUEST) or not 0 < count <= it['count'] or not info.sellable:
            return 4
        out = self.world.bags.take_slot(p, key, count)
        self.world.events.add(p, A.COINS, info.sell_price * count)
        p.buyback.append(out)
        del p.buyback[:-12]
        self.show_buyback(p, npc.eid)
        return 0

    def show_buyback(self, p, npc_eid):
        w = Writer(16610).u32(npc_eid).u8(len(p.buyback))
        for it in p.buyback:
            w.raw(pack(it, 0xFF, 0xFF)).raw(bytes(0xAD - SIZE))
        p.send(w.build())

    def buy_back(self, p, npc, guid):
        it = next((i for i in p.buyback if i['guid'] == guid), None)
        if not it:
            return 1
        cost = DATA.item(it['id']).sell_price * it['count']
        if p.attrs.get(A.COINS, 0) < cost:
            return 2
        if not self.world.bags.give(p, dict(it, guid=new_guid()), 8):
            return 5
        p.buyback.remove(it)
        self.world.events.add(p, A.COINS, -cost)
        self.show_buyback(p, npc.eid)
        return 0


def struct_entry(kind, value, state=0):
    """0x42-byte entry of 11505."""
    body = bytes([kind]) + (value.to_bytes(2, 'little') + bytes([state]) if kind == QUEST else bytes([value]))
    return body.ljust(0x42, b'\0')


def text_entry(text, option):
    """Kind 1: a line of text; clicking it sends 18702 with its number (0x58BCC0, "script")."""
    return (bytes([OPTION]) + text.encode('gbk', 'replace')[:63].ljust(64, b'\0') + bytes([option])).ljust(0x42, b'\0')


def npc_at(p, eid):
    n = p.map.npcs.get(eid)
    return n if n and not p.dead and p.distance(n) <= RANGE else None


@on(11504)
def talk(world, p, pkt):
    npc = npc_at(p, pkt.get('I', 0x0C))
    if npc:
        world.shops.talk(p, npc)


@on(18702)
def choose_line(world, p, pkt):
    eid, option = pkt.get('IB', 0x0C)
    npc = npc_at(p, eid)
    chosen = world.shops.options(p, npc)[max(0, option - 1):option] if npc else ()
    if chosen:
        chosen[0][1]()
    elif npc and npc.npc_id in DATA.carries:                      # the airship window sends its destinations this way
        teleport(world, p, pkt)


@on(15504)
def teleport(world, p, pkt):
    eid, option = pkt.get('IB', 0x0C)
    npc = npc_at(p, eid) or near_npc(p, eid)
    dest = npc and DATA.carries.get(npc.npc_id, {}).get(option)
    if not dest:
        return
    map_id, x, y, level, name = dest
    if p.level < level:
        return p.send(P.system_text('You need to be level %d to go there.' % level))
    fee = re.search(r'([\d,]+) Coins?', name)                  # "To Aries (500 Coins, LV20+)"
    if fee and not world.events.add(p, A.COINS, -int(fee[1].replace(',', ''))):
        return p.send(P.system_text('You do not have enough coins.'))
    world.teleport(p, map_id, x, y)


@on(16602)
def open_shop(world, p, pkt):
    npc = npc_at(p, pkt.get('I', 0x0C))
    if npc and world.shops.stock(npc):
        world.shops.open(p, npc)


@on(16603)
def buy(world, p, pkt):
    eid, item_id, count = pkt.get('3I', 0x0C)
    npc = npc_at(p, eid)
    p.send(Writer(16606).u16(world.shops.buy(p, npc, item_id, count) if npc else 1).build())


@on(16604)
def sell(world, p, pkt):
    eid, _, guid, count = pkt.get('IBQI', 0x0C)
    npc = npc_at(p, eid)
    p.send(Writer(16607).u16(world.shops.sell(p, npc, guid, count) if npc else 4).build())


@on(16608)
def buy_back(world, p, pkt):
    eid, guid = pkt.get('IQ', 0x0C)
    npc = npc_at(p, eid)
    if npc:
        p.send(Writer(16609).u32(eid).u64(guid).u16(world.shops.buy_back(p, npc, guid)).build())
