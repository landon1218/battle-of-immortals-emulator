"""Small requests that belong to no bigger system.

1344   C>S u8, u16 slot       Combat Aid repairs worn gear by itself (0x68FBD0): the same as 13511 for something worn
1366   C>S 3 x u32 look       Gaia Elixir (3507-3509, window Change_Sex.UI): new hair, portrait and face. "You will need to log in again."
15508  C>S u32 player or 0, char name[14], u8, u16 item       Crystal Orb of Teleportation: to the named player (0x6BB220)
15509  C>S                    the player stands on a map exit (0x6B02B0)
18605  S>C                    "Revive?" (eClient_UI_AckAgreeRelive) -> 18606 C>S u8 yes.   world.offer_revive(p, by, share)
18607  S>C u8 n (<= 20), n x item record: loot of a player kill (PKPick_up.UI) -> 18608 C>S u64 item -> 18609 S>C u64 item taken
24502  C>S -> 24503 S>C char[20] "2026-12-24 18:00:00": the server's date (0x40BC70)
1310 is not sent over this connection: it is a UDP packet to port 60536 + realm that times the realms of a list (0x83BF60).

Own values: what a player killed by another player drops (only things that could be traded anyway, and never gear), how long it can be taken."""
import random
import time

from .. import gear, items
from ..bags import uses
from ..data import DATA
from ..entities import Player
from ..handlers import on
from ..social import NAME, text
from ..wire import Writer

ELIXIRS, ORBS = (3507, 3508, 3509), (60025, 60003)
RANDOM_SCROLLS = {44866: 576, 63302: 186}          # Pharaoh's Throne Teleportation Scroll, Starway Random Portal Scroll
BIND_BLANK, BIND_RECORDED, BIND_USES = 60001, 60002, 10
IMPACT_CRYSTALS = {63299: 186, 63484: 219}         # Outer Starway, Frozen Plain; 3-minute cooldown
LOOK, HAIR, FACE, PORTRAIT = 17, 0, 1, 2
DROP_CHANCE, MOST_DROPS, LOOT_LIFE = .15, 3, 60.0
OFFER_LIFE = 60.0


@uses
def scroll_of_binding(world, p, it, info, target):
    """60001 records current open-world location into 60002 (10 uses); 60002 teleports back (0x8B8610)."""
    if info.id == BIND_BLANK:
        if p.dead or p.duel or p.map.key is not None:
            text(p, 'You cannot record a position here.')
            return False
        if not world.bags.fits(p, [(BIND_RECORDED, 1)]):
            text(p, 'Your bag is full.')
            return False
        key = world.bags.by_guid(p, it['guid'])[0]
        if not world.bags.take_slot(p, key):
            return False
        world.bags.give_new(p, BIND_RECORDED, 1, bind_pos=[p.map_id, float(p.x), float(p.y), BIND_USES],
                            **({'bound': 1} if it.get('bound') else {}))
        text(p, 'Position recorded in Scroll of Binding (%d uses).' % BIND_USES)
        return True
    if info.id == BIND_RECORDED:
        pos = it.get('bind_pos')
        if not pos or pos[3] <= 0 or p.dead or p.duel or p.map.game is not None:
            text(p, 'You cannot teleport right now.')
            return False
        key = world.bags.by_guid(p, it['guid'])[0]
        pos[3] -= 1
        if pos[3] <= 0:
            world.bags.take_slot(p, key)
        else:
            world.bags.show(p, key)
        world.teleport(p, int(pos[0]), float(pos[1]), float(pos[2]))
        return True
    return False


@uses
def impact_crystal(world, p, it, info, target):
    """63299 / 63484 Impact Crystal: stun current hostile target in Outer Starway (186) or Frozen Plain (219)."""
    want = IMPACT_CRYSTALS.get(info.id)
    if not want:
        return False
    if p.map_id != want or p.dead:
        text(p, 'This crystal can only be used in %s.' % DATA.maps.get(want, 'its zone'))
        return False
    now = time.monotonic()
    if now < p.item_cooldowns.get('impact', 0):
        text(p, 'Impact Crystal is on cooldown.')
        return False
    t = p.map.entities.get(target) or p.last_target
    if not t or t.dead or t.hp <= 0 or t.map is not p.map or not world.combat.hostile(p, t) or p.distance(t) > 20:
        text(p, 'Select a hostile target in range.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    from ..skills import BOOK
    p.item_cooldowns['impact'] = now + 180
    st = BOOK.status(10631, 1)
    if st:
        world.combat.add_status(t, p, st, 5000)
    return True


@on(1344)
def aid_repair(world, p, pkt):
    from ..handlers import HANDLERS
    from ..wire import Packet
    slot = pkt.get('H', 0x0D)
    if slot in p.equipment:
        HANDLERS[13511](world, p, Packet(Writer(13511, p.eid).u8(1).u16(slot).build()))


@on(1366)
def change_sex(world, p, pkt):
    looks, new = [DATA.item(i) for i in pkt.get('3I', 0x0C)], 1 - p.sex
    if not all(i and i.type == LOOK and i._u('B', 0x95) == new for i in looks):
        return
    kinds = {i._u('B', 0x94): i.id for i in looks}
    if world.marriages.spouse(p.eid):
        return text(p, 'You cannot use this while you are married.')
    if any(DATA.item(it['id']).sex == p.sex for it in p.equipment.values() if DATA.item(it['id']).is_gear and DATA.item(it['id']).sex < 2):
        return text(p, 'Please take off your fashion and back gear first.')
    if not any(world.bags.take(p, i, 1) for i in ELIXIRS):
        return
    p.sex = p.role['sex'] = new
    for place, kind in ((0, HAIR), (2, PORTRAIT), (3, FACE)):
        p.looks[place] = kinds.get(kind, p.looks[place])
    with world.db.con:
        world.db.con.execute('UPDATE roles SET sex=? WHERE id=?', (new, p.eid))
    world.db.save_roles(p.to_role())
    world.respawn(p)
    text(p, 'Please log in again to see the change.')


@on(15508)
def orb(world, p, pkt):
    rid, name = pkt.get('I', 0x0C), pkt.cstr(0x10, NAME)
    q = world.players.get(rid) or (world.find(name) if name else None)
    if not q or q is p:
        return text(p, 'Character does not exist or is offline.')
    if q.map.game is not None or p.map.game is not None or p.dead or p.duel:
        return text(p, 'You cannot teleport there.')
    if not any(world.bags.take(p, i, 1) for i in ORBS):
        return text(p, 'You need a Crystal Orb of Teleportation.')
    world.teleport(p, q.map_id, q.x, q.y)


@uses
def random_scroll(world, p, it, info, target):
    """Random teleport scrolls bound to a specific map (Pharaoh's Throne, Outer Starway)."""
    want = RANDOM_SCROLLS.get(info.id)
    if not want:
        return False
    if p.map_id != want or p.dead or p.duel:
        text(p, 'This scroll can only be used in %s.' % DATA.maps.get(want, 'its zone'))
        return False
    g = p.map.grid
    for _ in range(80):
        x, y = random.uniform(20, max(30, g.w * 2.56 - 20)), random.uniform(20, max(30, g.h * 2.56 - 20))
        if g.free(x, y):
            if world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
                world.teleport(p, p.map_id, x, y, p.map)
                return True
            return False
    return False


@on(15509)
def map_exit(world, p, pkt):
    world.check_portals(p)


@on(24502)
def date(world, p, pkt):
    p.send(Writer(24503).raw(time.strftime('%Y-%m-%d %H:%M:%S').encode() + b'\0').build())


# -- "Revive?"
def offer_revive(world, p, by, share):
    """A skill of somebody else wants to bring p back."""
    if p.dead:
        p.revive_offer = (time.monotonic() + OFFER_LIFE, share)
        p.send(Writer(18605, p.eid).u32(by.eid).build())


@on(18606)
def revive_answer(world, p, pkt):
    ends, share = getattr(p, 'revive_offer', None) or (0, 0)
    p.revive_offer = None
    if p.dead and pkt.get('B', 0x0C) and time.monotonic() < ends:
        p.send(Writer(18604, p.eid).u32(p.eid).build())
        world.combat.revive(p, p.x, p.y, share)


# -- loot of player kills
def killed(world, p, killer):
    if not isinstance(killer, Player) or killer is p or p.map.game is not None or p.session is killer.session:
        return
    lost = []
    for key, it in list(p.bags.items()):
        info = DATA.item(it['id'])
        if key[0] in (gear.STORAGE, gear.QUEST) or it.get('bound') or it.get('lock') or info.is_gear or not info.tradeable or len(lost) >= MOST_DROPS:
            continue
        if random.random() < DROP_CHANCE:
            lost.append(world.bags.take_slot(p, key, max(1, it['count'] // 2), quiet=False))
    if lost:
        killer.kill_loot = {'items': {it['guid']: it for it in lost}, 'ends': time.monotonic() + LOOT_LIFE, 'from': p.eid}
        w = Writer(18607).u8(len(lost))
        for it in lost:
            w.raw(items.pack(it, 0xFF, 0xFF))
        killer.send(w.build())
        world.db.save_roles(p.to_role())


@on(18608)
def pick(world, p, pkt):
    loot, guid = getattr(p, 'kill_loot', None), pkt.get('Q', 0x0C)
    it = loot and loot['items'].get(guid)
    if it and world.bags.give(p, it, 7):
        del loot['items'][guid]
        p.send(Writer(18609).u64(guid).build())


def tick(world, now):
    """What nobody picked up goes back to its owner."""
    for p in list(world.players.values()):
        loot = getattr(p, 'kill_loot', None)
        if loot and now >= loot['ends']:
            give_back(world, p)


def give_back(world, p):
    loot, p.kill_loot = getattr(p, 'kill_loot', None), None
    if not loot:
        return
    q = world.players.get(loot['from'])
    for it in loot['items'].values():
        p.send(Writer(18609).u64(it['guid']).build())
        if not q or not world.bags.give(q, it, 7):
            world.mail.deliver(loot['from'], 'Lost and found', 0, 'Your things', 'You dropped this in a fight.', 0, it)


def setup(world):
    world.offer_revive = lambda p, by, share=.3: offer_revive(world, p, by, share)
    world.listen('death', lambda p, killer: killed(world, p, killer))
    world.listen('tick', lambda now: tick(world, now))
    world.listen('leave', lambda p: give_back(world, p))
