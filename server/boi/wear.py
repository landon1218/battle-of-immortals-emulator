"""Durability and repair.

The price is the client's own (0x524BA0): item.dat +0xBC x missing points / all points. How fast gear wears is not in
the client; WEAR and DEATH_LOSS are our own values. Durability is stored x 100, as in the item record."""
import random

from . import attrs as A
from . import packets as P
from .data import DATA
from .handlers import on

WEAPON_SLOT = 0
WEAR = 4                    # 1/100 points per hit given or taken: a new sword lasts for about 12000 blows
DEATH_LOSS = .02            # share of the full durability every piece loses on death
ALL = 0xFFFF


def points(info, it):
    """(points left, all points)"""
    return it.get('durability', 0) // 100, info.durability // 100


def price(it):
    info = DATA.item(it['id'])
    left, full = points(info, it)
    if not info.is_gear or info._u('B', 0x80) or not full or left == full:
        return 0
    return (full - left) * info._u('I', 0xBC) // full


def wear(world, p, slot, amount):
    it = p.equipment.get(slot)
    info = it and DATA.item(it['id'])
    if not it or not info.durability or it.get('durability', 0) <= 0:
        return
    before = it['durability']
    it['durability'] = max(0, before - int(amount))
    if it['durability'] == 0:
        world.bags.refresh_gear(p, slot)             # broken: its bonuses are gone
        p.send(P.system_text('%s is broken. Have it repaired by a merchant.' % info.name))
    elif before // 100 != it['durability'] // 100:
        world.bags.show_gear(p, slot)


def blow(world, attacker, target, damage):
    """Called for every hit between fighters."""
    if hasattr(attacker, 'equipment'):
        wear(world, attacker, WEAPON_SLOT, WEAR)
    if hasattr(target, 'equipment') and damage > 0:
        armour = [s for s in target.equipment if s != WEAPON_SLOT]
        if armour:
            wear(world, target, random.choice(armour), WEAR * 2)


def died(world, p, killer):
    if hasattr(killer, 'equipment'):
        return
    for slot in list(p.equipment):
        wear(world, p, slot, DATA.item(p.equipment[slot]['id']).durability * DEATH_LOSS)


def setup(world):
    world.listen('blow', lambda a, t, d: blow(world, a, t, d))
    world.listen('death', lambda p, killer: died(world, p, killer))


@on(13511)
def repair(world, p, pkt):
    """u8 worn (0 = in the bag), u16 slot, 0xFFFF = everything worn"""
    worn, slot = pkt.get('BH', 0x0C)
    if slot == ALL:
        todo = [(s, it) for s, it in p.equipment.items()]
    elif worn:
        todo = [(slot, p.equipment[slot])] if slot in p.equipment else []
    else:
        todo = [((0, slot), p.bags[0, slot])] if (0, slot) in p.bags else []
    todo = [(k, it) for k, it in todo if DATA.item(it['id']).is_gear and it.get('durability', 0) < DATA.item(it['id']).durability]
    if not todo:
        return
    if not world.events.add(p, A.COINS, -sum(price(it) for _, it in todo)):
        return p.send(P.system_text('You do not have enough coins.'))
    for key, it in todo:
        it['durability'] = DATA.item(it['id']).durability
        world.bags.show(p, key) if isinstance(key, tuple) else world.bags.refresh_gear(p, key)
