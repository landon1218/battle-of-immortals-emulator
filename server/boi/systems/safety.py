"""Safety: Safe Time after login, safety password with protected areas, item locks and pet locks.

Layouts (0x7B7E90, 0x7B7B30, 0x7B8210, 0x831D80, 0x703820, receiver 0x701860): passwords travel as MD5 in hex, char[33].
20409 first password -> 20418 (all areas on); 20403 password before the area window -> 20416 {u16 areas}; 20404 {u16 areas} set them;
20405 password: protection off until logout -> 20421 {u16 areas}; 20406 {old, new}; 20407 ask to clear the password (15 days), 20408 take
that back; 20420 {u16 area} makes the client ask for the password, 20410 {password, u16 area @2D} -> 20421; 20402 {u32 seconds} Safe Time ->
20415. 20411 / 20412 {u64 item} lock and unlock (48 hours). Pet locks: systems/pet_forge.py.
Which requests belong to which area is our reading of the area names."""
import time

from ..handlers import GUARDS, on
from ..items import lock_state
from ..social import text
from ..wire import Writer

BAG, STORAGE, SHOP, MAIL, PET, RIDE, TECHNOLOGY = 1, 2, 4, 8, 16, 32, 64
ALL_AREAS = 0x3F                   # what the client itself switches on with the first password (0x4FC2)
CLEAR_DELAY, ITEM_UNLOCK = 15 * 86400, 48 * 3600      # from the client's texts
MAX_SAFE_TIME = 24 * 3600          # our own limit
AREAS = {16604: BAG, 16504: BAG, 16702: BAG, 16711: BAG, 13543: BAG,
         16803: SHOP, 20302: MAIL,
         17506: PET, 18515: TECHNOLOGY,
         1265: STORAGE}
SAFE_TIME = {16502, 16503, 16504, 16604, 16702, 16803, 20302, 17506, 18515, 13543}
# requests that never harm a locked item: wearing it, showing it, the locks themselves, moving, linking in chat
HARMLESS = {13502, 13504, 17002, 17003, 12002, 20411, 20412, 20413, 20414, 17505, 17507, 17508, 17509, 17510, 17520, 13511, 16608}


def state(p):
    return p.vars.setdefault('safety', {})


def open_areas(p):
    """Areas unlocked for this session."""
    if not hasattr(p, 'safe_open'):
        p.safe_open = 0
    return p.safe_open


def password(pkt, off=0x0C):
    return pkt.cstr(off, 33)


def protected(p, area):
    s = state(p)
    return bool(s.get('password') and s.get('areas', 0) & area and not open_areas(p) & area)


def ask(p, area):
    p.send(Writer(20420).u16(area).build())


def safe_seconds(p):
    """What is left of the Safe Time after this login."""
    return max(0, state(p).get('time', 0) - (time.monotonic() - getattr(p, 'login_at', 0)))


def guard(world, p, pkt):
    if pkt.op in SAFE_TIME and pkt.op != 16503 and safe_seconds(p) > 0:
        text(p, 'You are in Safe Time for another %d minutes.' % (safe_seconds(p) // 60 + 1))
        return True
    if pkt.op == 16502:
        q = world.players.get(pkt.get('I', 0x0C))
        if q and safe_seconds(q) > 0:
            text(p, 'Target is in Safe Time. Unable to trade.')
            return True
    area = AREAS.get(pkt.op)
    if area and protected(p, area):
        ask(p, area)
        return True
    if pkt.op not in HARMLESS and len(pkt.raw) >= 20:
        for it in locked_things(p):
            if it['guid'].to_bytes(8, 'little') in pkt.raw[12:]:
                text(p, 'This is locked. Unlock it first.')
                return True
        if pkt.op in (13519, 13520):                     # gem windows name bag slots
            slots = pkt.get('HH', 0x0C)
            if any(s in slots and lock_state(it) for (b, s), it in p.bags.items() if b < 2):
                text(p, 'This is locked. Unlock it first.')
                return True
    return False


GUARDS.append(guard)


def locked_things(p):
    for it in [*p.bags.values(), *p.equipment.values(), *p.pets]:
        if it.get('lock') and lock_state(it):
            yield it


def setup(world):
    def login(p):
        p.login_at = time.monotonic()
        s = state(p)
        if s.get('clear_at'):
            if s['clear_at'] <= time.time():
                for k in ('password', 'areas', 'clear_at'):
                    s.pop(k, None)
                text(p, 'Your safety password has been cleared.')
            else:
                p.send(Writer(20417).build())           # shows "abandon" instead of "cancel password"
    world.listen('login', login)


# ------------------------------------------------------------------ Safe Time
@on(20402)
def safe_time(world, p, pkt):
    n = min(MAX_SAFE_TIME, pkt.get('I', 0x0C))
    state(p)['time'] = n
    p.login_at = time.monotonic()                         # the countdown starts again
    p.send(Writer(20415).u32(n).build())


# ------------------------------------------------------------------ password
def check(p, pkt, off=0x0C):
    s = state(p)
    if s.get('password') and s['password'] == password(pkt, off):
        return True
    text(p, 'Incorrect password!')
    return False


@on(20409)
def first_password(world, p, pkt):
    s, new = state(p), password(pkt)
    if s.get('password') or len(new) != 32:
        return
    s.update(password=new, areas=ALL_AREAS)
    p.safe_open = 0
    p.send(Writer(20418).build())


@on(20403)
def open_settings(world, p, pkt):
    if check(p, pkt):
        p.safe_may_set = True
        p.send(Writer(20416).u16(state(p).get('areas', 0)).build())


@on(20404)
def set_areas(world, p, pkt):
    s = state(p)
    if s.get('password') and getattr(p, 'safe_may_set', False):
        s['areas'] = pkt.get('H', 0x0C) & 0x7F
        p.safe_may_set, p.safe_open = False, 0


@on(20405)
def off_for_now(world, p, pkt):
    if check(p, pkt):
        p.safe_open = 0x7F
        p.send(Writer(20421).u16(state(p).get('areas', 0)).build())


@on(20410)
def open_area(world, p, pkt):
    if check(p, pkt):
        area = pkt.get('H', 0x2D)
        p.safe_open = open_areas(p) | area
        p.send(Writer(20421).u16(area).build())


@on(20406)
def new_password(world, p, pkt):
    if check(p, pkt) and len(password(pkt, 0x2D)) == 32:
        state(p)['password'] = password(pkt, 0x2D)
        text(p, 'Password change succeeded.')


@on(20407)
def clear_password(world, p, pkt):
    s = state(p)
    if not s.get('password'):
        return text(p, 'Please set Safety Password first')
    if s.get('clear_at'):
        return text(p, 'You have already applied for a password cleanup.')
    s['clear_at'] = int(time.time()) + CLEAR_DELAY
    text(p, 'Request approved. The password will be cleaned up in 15 days.')


@on(20408)
def keep_password(world, p, pkt):
    if state(p).pop('clear_at', None):
        text(p, 'The password will be kept.')


# ------------------------------------------------------------------ locks
def find_item(world, p, guid):
    key, it = world.bags.by_guid(p, guid)
    if it:
        return it, lambda: world.bags.show(p, key)
    slot = next((s for s, i in p.equipment.items() if i['guid'] == guid), None)
    return (p.equipment[slot], lambda: world.bags.show_gear(p, slot)) if slot is not None else (None, None)


@on(20411)
def lock_item(world, p, pkt):
    from ..data import DATA
    it, show = find_item(world, p, pkt.get('Q', 0x0C))
    if it and DATA.item(it['id']).equip_slot is not None and lock_state(it) >= 0:
        it['lock'] = -1
        show()


@on(20412)
def unlock_item(world, p, pkt):
    it, show = find_item(world, p, pkt.get('Q', 0x0C))
    if it and lock_state(it) < 0:
        it['lock'] = int(time.time()) + ITEM_UNLOCK
        show()

