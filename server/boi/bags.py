"""Inventory: bag tabs, stacking, moving, equipping, using items, and the pool that random loot is drawn from."""
import random
import time
from functools import cache

from . import attrs as A
from . import gear
from . import items
from . import packets as P
from .data import DATA
from .handlers import on
from .skills import BOOK
from .wire import Writer

FIRST_SIZE, MAX_SIZE = 20, 70          # the bag window has 10 x 7 slots and opens them by fives
ANY = 0xFFFF
USES = []                              # fn(world, p, item, info, target) -> True when it used the item
# reasons of 17014 (eText_ReasonAddItem%d / eText_ReasonSubItem%d)
R_REMOVED, R_ACQUIRED, R_COLLECTED, R_LOOTED, R_SHOP, R_TRADE, R_MAIL, R_COMBINE = 2, 3, 6, 7, 8, 16, 23, 24


def uses(fn):
    USES.append(fn)
    return fn


class Bags:
    def __init__(self, world):
        self.world = world
        self._exp_check = 0.0
        world.listen('login', self.expire_items)
        world.listen('tick', self._tick_expiry)

    def _tick_expiry(self, now):
        if now < self._exp_check:
            return
        self._exp_check = now + 30.0
        for p in list(self.world.players.values()):
            self.expire_items(p)

    def expire_items(self, p):
        """Remove timed items whose wall-clock `expires` timestamp has passed."""
        now = time.time()
        expired_bags = [k for k, it in list(p.bags.items()) if 0 < it.get('expires', 0) <= now]
        for k in expired_bags:
            info = DATA.item(p.bags[k]['id'])
            del p.bags[k]
            if info:
                p.send(P.system_text('%s has expired.' % info.name.strip()))
        if expired_bags:
            self.show(p, *expired_bags)
        expired_eq = [s for s, it in list(p.equipment.items()) if 0 < it.get('expires', 0) <= now]
        for s in expired_eq:
            info = DATA.item(p.equipment[s]['id'])
            del p.equipment[s]
            if info:
                p.send(P.system_text('%s has expired.' % info.name.strip()))
        if expired_eq:
            self.refresh_gear(p, *expired_eq)

    # -- queries
    def slots(self, p, bag):
        return range(p.bag_sizes[bag])

    def free_slot(self, p, bag):
        return next((s for s in self.slots(p, bag) if (bag, s) not in p.bags), None)

    def free_count(self, p, bag):
        return sum((bag, s) not in p.bags for s in self.slots(p, bag))

    def count(self, p, item_id):
        return sum(it['count'] for (b, _), it in p.bags.items() if it['id'] == item_id and b != gear.STORAGE)

    def by_guid(self, p, guid):
        return next(((k, it) for k, it in p.bags.items() if it['guid'] == guid), (None, None))

    def fits(self, p, wanted):
        """wanted: [(item id, count)]; counts stacks that already exist."""
        need = {}
        for item_id, n in wanted:
            info = DATA.item(item_id)
            if not info:
                return False
            if info.stack > 1:
                n -= sum(info.stack - it['count'] for (b, _), it in p.bags.items() if b == info.bag and it['id'] == item_id and not it.get('expires'))
            if n > 0:
                need[info.bag] = need.get(info.bag, 0) + -(-n // info.stack)
        return all(self.free_count(p, b) >= n for b, n in need.items())

    # -- changes
    def show(self, p, *keys):
        if keys:
            p.send(P.bag_items([(p.bags.get(k), *k) for k in dict.fromkeys(keys)]))

    def give(self, p, it, reason=R_ACQUIRED, quiet=False):
        """Put an item (dict) in its tab, filling stacks first. All or nothing."""
        info = DATA.item(it['id'])
        if not info or not self.fits(p, [(it['id'], it['count'])]):
            p.send(P.system_text('Your bag is full.'))
            return False
        left, bag, touched = it['count'], info.bag, []
        if info.stack > 1:
            for k in sorted(p.bags):
                have = p.bags[k]
                if left and k[0] == bag and have['id'] == it['id'] and have.get('bound') == it.get('bound') and have['count'] < info.stack:
                    n = min(left, info.stack - have['count'])
                    have['count'] += n
                    left -= n
                    touched.append(k)
        while left:
            n, slot = min(left, info.stack), self.free_slot(p, bag)
            if slot is None:           # stacks differed only in being bound
                bag = gear.COMMON
                slot = self.free_slot(p, bag)
                if slot is None:
                    break
            part = dict(it, count=n)
            if n != it['count'] or touched:
                part['guid'] = items.new_guid()
            p.bags[bag, slot] = part
            left -= n
            touched.append((bag, slot))
        self.show(p, *touched)
        if not quiet:
            p.send(P.item_changes(reason, [(it['id'], it['count'], True)]))
        self.world.emit('item', p, it['id'])
        return True

    def give_new(self, p, item_id, count=1, reason=R_ACQUIRED, **extra):
        it = self.world.new_item(item_id, count, **extra)
        return bool(it) and self.give(p, it, reason)

    def take(self, p, item_id, count, reason=R_REMOVED, quiet=False):
        """Remove count of an item from the carried tabs; nothing happens when there are too few."""
        if count <= 0:
            return True
        if self.count(p, item_id) < count:
            return False
        left, touched = count, []
        for k in sorted(p.bags, key=lambda k: (not p.bags[k].get('bound'), k)):
            it = p.bags[k]
            if left and it['id'] == item_id and k[0] != gear.STORAGE:
                n = min(left, it['count'])
                it['count'] -= n
                left -= n
                touched.append(k)
                if not it['count']:
                    del p.bags[k]
        self.show(p, *touched)
        if not quiet:
            p.send(P.item_changes(reason, [(item_id, count, False)]))
        self.world.emit('item', p, item_id)
        return True

    def take_slot(self, p, key, count=1, reason=R_REMOVED, quiet=True):
        """Remove from one slot; returns the removed item or None."""
        it = p.bags.get(key)
        if not it or not 0 < count <= it['count']:
            return None
        if count == it['count']:
            out = p.bags.pop(key)
        else:
            it['count'] -= count
            out = dict(it, count=count, guid=items.new_guid())
        self.show(p, key)
        if not quiet:
            p.send(P.item_changes(reason, [(out['id'], count, False)]))
        self.world.emit('item', p, out['id'])
        return out

    def move(self, p, src, dst, count):
        it = p.bags.get(src)
        info = it and DATA.item(it['id'])
        if not it or src[0] > 3 or dst[0] > 3:
            return
        bag, slot = dst
        if gear.STORAGE not in (src[0], bag) and src[0] != bag:
            return
        if bag != gear.STORAGE and bag != src[0]:
            bag = info.bag             # out of the stash an item returns to its own tab
        if slot == ANY:
            slot = next((s for s in self.slots(p, bag) if (o := p.bags.get((bag, s))) and o['id'] == it['id'] and o['count'] + it['count'] <= info.stack
                         and (bag, s) != src and o.get('bound') == it.get('bound')), None)
            slot = self.free_slot(p, bag) if slot is None else slot
        if slot is None or not 0 <= slot < p.bag_sizes[bag] or (bag, slot) == src:
            return
        dst, other = (bag, slot), p.bags.get((bag, slot))
        count = it['count'] if not 0 < count <= it['count'] else count
        if other and other['id'] == it['id'] and info.stack > 1 and other.get('bound') == it.get('bound'):
            n = min(count, info.stack - other['count'])
            other['count'] += n
            it['count'] -= n
            if not it['count']:
                del p.bags[src]
        elif count < it['count']:
            if other:
                return
            it['count'] -= count
            p.bags[dst] = dict(it, count=count, guid=items.new_guid())
        else:
            if other and src[0] != gear.STORAGE and src[0] != DATA.item(other['id']).bag:
                return
            p.bags[dst] = it
            if other:
                p.bags[src] = other
            else:
                del p.bags[src]
        self.show(p, src, dst)

    def sort(self, p, bag):
        if bag > 3:
            return
        old = [k for k in p.bags if k[0] == bag]
        stock = sorted((p.bags.pop(k) for k in old), key=lambda i: (DATA.item(i['id']).type, i['id'], -i['count']))
        out = []
        for it in stock:
            last, size = out[-1] if out else None, DATA.item(it['id']).stack
            if last and last['id'] == it['id'] and last.get('bound') == it.get('bound') and last['count'] < size:
                n = min(size - last['count'], it['count'])
                last['count'] += n
                it['count'] -= n
            if it['count']:
                out.append(it)
        for s, it in enumerate(out):
            p.bags[bag, s] = it
        self.show(p, *old, *((bag, s) for s in range(len(out))))

    # -- equipment
    def show_gear(self, p, slot):
        """Only the owner needs to know, and the attributes stay the same."""
        p.send(Writer(1039, p.eid).u8(slot).raw(items.pack(p.equipment.get(slot), 4, slot)).build())

    def refresh_gear(self, p, *slots):
        for s in slots:
            p.map.broadcast(p, Writer(1039, p.eid).u8(s).raw(items.pack(p.equipment.get(s), 4, s)).build())
        self.world.combat.changed(p)

    def equip(self, p, key, want=None):
        it = p.bags.get(key)
        info = it and DATA.item(it['id'])
        slot = info and info.equip_slot
        if slot is None:
            return False
        if not info.usable_by(p):
            p.send(P.system_text('You cannot equip this item.'))
            return False
        if slot == 9:                  # rings: 9 or 10
            slot = want if want in (9, 10) else 9 if 9 not in p.equipment else 10 if 10 not in p.equipment else 9
        old = p.equipment.get(slot)
        del p.bags[key]
        if old:
            p.bags[key] = old
        if info.binds:
            it['bound'] = 1
        p.equipment[slot] = it
        self.show(p, key)
        self.refresh_gear(p, slot)
        self.world.emit('equip', p, slot)
        return True

    def unequip(self, p, slot, to=ANY):
        it = p.equipment.get(slot)
        if not it:
            return
        s = to if to != ANY and to < p.bag_sizes[0] and (0, to) not in p.bags else self.free_slot(p, gear.COMMON)
        if s is None:
            p.send(P.system_text('Your bag is full.'))
            return
        del p.equipment[slot]
        p.bags[gear.COMMON, s] = it
        self.show(p, (gear.COMMON, s))
        self.refresh_gear(p, slot)
        self.world.emit('unequip', p, slot)

    # -- using
    def use(self, p, key, target):
        it = p.bags.get(key)
        info = it and DATA.item(it['id'])
        if not it or p.dead:
            return
        if info.equip_slot is not None:
            return self.equip(p, key)
        if p.level < info.level:
            return
        now, (group, ms) = time.monotonic(), info.cooldown
        if group and now < p.item_cooldowns.get(group, 0) - .1:
            return
        for fn in USES:
            answers = p.sent
            if fn(self.world, p, it, info, target):
                if group:
                    p.item_cooldowns[group] = now + ms / 1000
                return
            if p.sent != answers:                                # refused, and the player was told why
                return


@uses
def potion(world, p, it, info, target):
    """Recovery amounts and the attached status come from item.dat."""
    status = BOOK.item_status(*info.status) if info.status[0] else None
    if info.type != gear.CONSUMABLE or 'Pet' in info.name or not (info.heal_hp or info.heal_mp or status):
        return False
    if (info.heal_hp or info.heal_mp) and not status and p.hp >= p.max_hp and p.mp >= p.max_mp:
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    p.hp, p.mp = min(p.max_hp, p.hp + info.heal_hp), min(p.max_mp, p.mp + info.heal_mp)
    p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp}))
    if status:
        world.combat.add_status(p, p, status)
    return True


MAX_ENERGY = 6000                                           # DAT_01273BE8 (0x53FA30)
ENERGY_POTIONS = {6038: 300, 6049: 300, 6056: 300, 6060: 300, 6061: 500, 6062: 500, 6063: 500, 6064: 800, 6065: 800, 6066: 800, 6067: MAX_ENERGY}


@uses
def energy_potion(world, p, it, info, target):
    """Energy Potions (6038, 6049, 6056, 6060..6067): restore ATTR[76] Energy up to 6000."""
    gain = ENERGY_POTIONS.get(info.id)
    if not gain:
        return False
    cur = p.attrs.get(A.ENERGY, MAX_ENERGY)
    if cur >= MAX_ENERGY:
        p.send(P.system_text('Your Energy is already full.'))
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    p.attrs[A.ENERGY] = min(MAX_ENERGY, cur + gain)
    p.send(P.attributes(p.eid, {A.ENERGY: p.attrs[A.ENERGY]}))
    return True


BAG_EXPANSIONS = (69, 70, 71)


@uses
def bag_expansion(world, p, it, info, target):
    """Bag Expansion (69/70/71): adds 5 slots to Common (tab 0) then Material (tab 1), up to MAX_SIZE (0x6CCAD0)."""
    if info.id not in BAG_EXPANSIONS and info.name.strip() != 'Bag Expansion':
        return False
    tab = next((t for t in (gear.COMMON, gear.MATERIAL) if p.bag_sizes[t] < MAX_SIZE), None)
    if tab is None:
        p.send(P.system_text('Your bag is already fully expanded.'))
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    p.bag_sizes[tab] = min(MAX_SIZE, p.bag_sizes[tab] + 5)
    p.send(Writer(1288).u16(0).u8(tab).u8(p.bag_sizes[tab]).build())
    p.send(P.system_text('Bag expanded to %d slots.' % p.bag_sizes[tab]))
    return True


@on(17002)
def use_item(world, p, pkt):
    bag, slot, target = pkt.get('BBI', 0x0C)
    world.bags.use(p, (bag, slot), target)


@on(17003)
def move_item(world, p, pkt):
    bag, slot, to_bag, to_slot, count = pkt.get('BHBHH', 0x11)
    world.bags.move(p, (bag, slot), (to_bag, to_slot), count)


@on(17011)
def sort_bag(world, p, pkt):
    world.bags.sort(p, pkt.get('B', 0x0C))


@on(13502)
def equip(world, p, pkt):
    slot, want = pkt.get('HH', 0x0C)
    world.bags.equip(p, (gear.COMMON, slot), want)


@on(13504)
def unequip(world, p, pkt):
    slot, to = pkt.get('HH', 0x0C)
    world.bags.unequip(p, slot, to)


@cache
def item_pool():
    return ItemPool()


class ItemPool:
    """Which items random loot and shops may offer. The real tables were on the server; this picks by level."""

    def __init__(self):
        self.by_level = {}
        for i in DATA.item_infos.values():
            if i.is_gear and self.real(i) and i.class_mask and i.quality <= 3 and i.tradeable and i.durability and i.gear_slot <= 12:
                self.by_level.setdefault(i.need_level, []).append(i)

    @staticmethod
    def real(i):
        """Skips the publisher's leftovers: untranslated, test and event records."""
        return i.name and i.name.isascii() and not i.name.startswith(('N/A', '(', '[', 'Create Pet')) and 'est Item' not in i.name and '(Set)' not in i.name

    @staticmethod
    def potion(level, hp=True):
        rank = min(4, level // 18)
        return (6001 if hp else 6006) + rank

    def equipment(self, level, profession=None):
        near = [i for l in range(max(1, level - 6), level + 3) for i in self.by_level.get(l, ()) if not profession or i.class_mask >> profession & 1]
        if not near:
            return None
        return random.choices(near, [{1: 60, 2: 25, 3: 4}.get(i.quality, 10) for i in near])[0].id
