"""Mail: a letter with coins and one item. Letters are stored in the world table under 'mail': {role id: [letter]}."""
import time

from . import attrs as A
from . import gear
from . import items
from .bags import MAX_SIZE
from .data import DATA
from .handlers import on
from .social import text
from .wire import Writer

VERSION, ITEM_VERSION = 0x66, 0x2F52
POSTAGE, MAX_LETTERS, LIFE = 50, 60, 30 * 86400
TITLE, BODY = 20, 200


def letter_out(w, m):
    """CMail 0x60A380. form 1 or 2: the body is a row of numbers that the client turns into a ZEN trade letter (0x7FA1A0)."""
    it = m.get('item')
    w.u32(m['id']).u32(m['from_id']).u32(0).u32(m['time']).u16(VERSION).string(m['from']).string(m['title']).string(m['body'])
    w.u8(1 if m['read'] else 0).u32(m['coins']).u32(m.get('zen', 0)).u32(m.get('exp', 0)).u64(it['guid'] if it else 0)
    if it:
        w.u16(ITEM_VERSION).raw(items.pack(it, 0xFF, 0xFF))
    return w.u8(m.get('form', 0))


class Mail:
    def __init__(self, world):
        self.world = world
        self.boxes = {int(k): v for k, v in world.db.load('mail', {}).items()}
        self.next_id = 1 + max((m['id'] for b in self.boxes.values() for m in b), default=0)
        world.listen('login', self.login)

    def save(self):
        self.world.db.store('mail', self.boxes)

    def box(self, rid):
        now, old = time.time(), self.boxes.get(rid, [])
        keep = [m for m in old if now - m['time'] < LIFE]
        self.boxes[rid] = keep
        return keep

    def login(self, p):
        box = self.box(p.eid)[-100:]
        w = Writer(20311).u8(len(box))
        for m in box:
            letter_out(w, m)
        p.send(w.build())

    def deliver(self, rid, sender, sender_id, title, body, coins=0, item=None, **extra):
        """extra: zen, exp, form"""
        m = {**extra, 'id': self.next_id, 'from': sender, 'from_id': sender_id, 'title': title, 'body': body, 'coins': coins, 'item': item, 'time': int(time.time()), 'read': False}
        self.next_id += 1
        self.box(rid).append(m)
        self.save()
        q = self.world.players.get(rid)
        if q:
            q.send(letter_out(Writer(20308), m).build())
        return m


def result(p, ok, why=''):
    p.send(Writer(20312).u8(1 if ok else 0).build())
    if why:
        text(p, why)


@on(20302)
def send(world, p, pkt):
    r = pkt.reader()
    target = r.string()
    r.raw_bytes(16)
    r.u16()
    _, title, body = r.string(), r.string()[:TITLE], r.string()[:BODY]
    r.u8()
    coins, _, _, guid = r.u32(), r.u32(), r.u32(), r.u64()
    role = world.db.role_by_name(target)
    if not role or role['id'] == p.eid:
        return result(p, False, 'There is no such player.')
    q = world.players.get(role['id'])
    if q and p.name in q.blocked_names():
        return result(p, False)
    if len(world.mail.box(role['id'])) >= MAX_LETTERS:
        return result(p, False, 'The mailbox of this player is full.')
    if p.attrs.get(A.COINS, 0) < coins + POSTAGE:
        return result(p, False, 'You do not have enough coins.')
    key, it = world.bags.by_guid(p, guid) if guid else (None, None)
    if guid and (not it or key[0] in (gear.STORAGE, gear.QUEST) or it.get('bound') or not DATA.item(it['id']).tradeable):
        return result(p, False, 'This item cannot be sent.')
    if it:
        world.bags.take_slot(p, key, it['count'])
    world.events.add(p, A.COINS, -coins - POSTAGE)
    world.mail.deliver(role['id'], p.name, p.eid, title, body, coins, it)
    world.db.save_roles(p.to_role())                  # the item left the bag for good
    result(p, True)


def valuables(m):
    return m['item'] or m['coins'] or m.get('zen') or m.get('exp')


def own(world, p, pkt):
    mid = pkt.get('I', 0x0C)
    return next((m for m in world.mail.box(p.eid) if m['id'] == mid), None)


@on(20306)
def read(world, p, pkt):
    m = own(world, p, pkt)
    if m and not m['read']:
        m['read'] = True
        world.mail.save()
        p.send(letter_out(Writer(20310), m).build())


@on(20305)
def take(world, p, pkt):
    m = own(world, p, pkt)
    if not m or not valuables(m):
        return
    if m['item']:
        if not world.bags.give(p, m['item'], 23):
            return
        m['item'] = None
    if m['coins']:
        world.events.add(p, A.COINS, m['coins'])
        m['coins'] = 0
    if m.get('zen'):
        world.events.add(p, A.ZEN, m.pop('zen'))
    if m.get('exp'):
        world.events.gain_exp(p, m.pop('exp'))
    m['read'] = True
    world.mail.save()
    world.db.save_roles(p.to_role())
    p.send(letter_out(Writer(20310), m).build())


@on(20303)
def delete(world, p, pkt):
    m = own(world, p, pkt)
    if m and not valuables(m):
        world.mail.box(p.eid).remove(m)
        world.mail.save()
        p.send(Writer(20309).u32(m['id']).build())


# -- coins in the stash; 1265 store, 1267 fetch
def _stash(world, p, pkt, op, sign):
    n, held = pkt.get('I', 0x0C), p.vars.get('stash_coins', 0)
    ok = n > 0 and (p.attrs.get(A.COINS, 0) >= n if sign > 0 else held >= n)
    if ok:
        p.vars['stash_coins'] = held + sign * n
        world.events.add(p, A.COINS, -sign * n)
    p.send(Writer(op).u16(0 if ok else 1).u32(p.attrs.get(A.COINS, 0)).u32(p.vars.get('stash_coins', 0)).build())


@on(1265)
def store(world, p, pkt):
    _stash(world, p, pkt, 1266, 1)


@on(1267)
def fetch(world, p, pkt):
    _stash(world, p, pkt, 1268, -1)


@on(1287)
def expand(world, p, pkt):
    """Five more slots for a bag tab; uses a Bag Expansion item, else coins that double with each step. Own price."""
    tab = pkt.get('B', 0x0C)
    if tab > 3 or p.bag_sizes[tab] >= MAX_SIZE:
        return text(p, 'This bag cannot grow any further.')
    cost = 10000 * 2 ** ((p.bag_sizes[tab] - 20) // 5)
    if not any(world.bags.take(p, i, 1) for i in (69, 70, 71)) and not world.events.add(p, A.COINS, -cost):
        return text(p, 'Five more slots cost %d coins or a Bag Expansion.' % cost)
    p.bag_sizes[tab] += 5
    p.send(Writer(1288).u16(0).u8(tab).u8(p.bag_sizes[tab]).build())


def setup(world):
    world.mail = Mail(world)
