"""Item instances and their 0x9F-byte wire form (field sources: tooltip code 0x8B6630, 0x8B8610, 0x8B4F10).

+0 u8 bag, +1 u8 slot, +2 u32 item id (0xFFFFFFFF = empty), +6 u8 count, +7 u64 guid, +0F u32 expiry time,
+13 u8 flags, +14 union by type: 6 x {u8 attribute, u16 value, u16 RandAttr row} on unpurified gear, +37 4 x {u8 state (2 = filled),
u32 gem, u8 attribute, u16 value, u8 perfect}, +5B the same without the last byte for the Talisman, +64 u16 durability x 100, +66 u8 fortify level,
+69 u8 weapon level, +6A i32 its exp, +6E 6 random attributes, +8C u8 awakening level, +8D u8 sealed. Fields without a confirmed meaning stay zero."""
import itertools
import struct
import time

from . import gear

SIZE = 0x9F
NONE_ID = 0xFFFFFFFF
BOUND, LOCKED, UNLOCKING = 4, 0x20, 0x40
FLAGS = {'insignia': 2, 'bound': BOUND, 'glow': 8, 'bless': 0x10, 'astral': 0x80}      # +13
_guids = itertools.count(int(time.time() * 1000) << 16)      # restarts never reuse an id


def new_guid():
    return next(_guids)


def lock_state(it):
    """-1 locked, > now: being unlocked until then, 0 free"""
    lock = it.get('lock', 0)
    return lock if lock < 0 or lock > time.time() else 0


def empty(bag=0xFF, slot=0xFF):
    b = bytearray(SIZE)
    struct.pack_into('<BBI', b, 0, bag & 0xFF, slot & 0xFF, NONE_ID)
    return bytes(b)


def pack(item, bag, slot):
    """item: dict with id, guid, count and optional durability, fortify, bound, expires, gems, level"""
    if not item:
        return empty(bag, slot)
    b = bytearray(SIZE)
    struct.pack_into('<BBIBQI', b, 0, bag & 0xFF, slot & 0xFF, item['id'], min(255, item.get('count', 1)), item['guid'], item.get('expires', 0))
    b[0x13] = sum(bit for key, bit in FLAGS.items() if item.get(key))
    if lock := lock_state(item):                               # locked, or the time the unlocking ends (0x6B6760, 0x8B7770)
        b[0x13] |= LOCKED if lock < 0 else UNLOCKING
        if lock > 0:
            struct.pack_into('<I', b, 0x0F, lock)
    b[0x14] = item.get('level', 0)
    if 'bind_pos' in item:                                     # 60002 Scroll of Binding (0x8B8610): map, x, y, uses
        struct.pack_into('<IffB', b, 0x14, *item['bind_pos'])
    if 'points' in item:                                       # compasses: 9 x {u16 map or station, i16 x, y, u8 recorded}, u8 energy
        for i, place in enumerate(item['points'][:9]):
            struct.pack_into('<HhhB', b, 0x14 + 7 * i, *(place or (0, 0, 0)), 1 if place else 0)
        b[0x53] = item.get('energy', 0)
    for off, rolled in ((0x14, item.get('rand')), (0x6E, item.get('rand2'))):      # gear.roll: attribute id, value, RandAttr id
        for i, r in enumerate((rolled or ())[:6]):
            struct.pack_into('<BHH', b, off + 5 * i, r[0], min(0xFFFF, r[1]), r[2])
    if item.get('gems') or item.get('charm'):
        for i, g in enumerate(gear.gem_values(item)):          # state 1 open, 2 filled; gem, attribute id, value, perfect
            struct.pack_into('<BIBHB', b, 0x37 + 9 * i, *((2, g[0], g[1], min(0xFFFF, g[2]), g[3]) if g else (1, 0, 0, 0, 0)))
        if item.get('charm'):
            struct.pack_into('<BIBH', b, 0x5B, 2, item['charm'], *(gear.talisman(item['charm']) or gear.engraving(item['charm']) or (0, 0)))
    struct.pack_into('<Bi', b, 0x69, item.get('grow', 0), item.get('grow_exp', 0))
    b[0x8C], b[0x8D] = item.get('up', 0), 1 if item.get('sealed') else 0
    for i, star in enumerate(item.get('stars', ())[:4]):       # systems/stardust.py: slot shape, stardust, value
        struct.pack_into('<BIH', b, 0x14 + 7 * i, *star)
    if item.get('word'):
        struct.pack_into('<BIH', b, 0x30, item.get('word_on', 0), item['word'], item.get('charge', 0))
    if 'spirit' in item or 'growth' in item:                   # systems/adornments.py: radiance type, attribute kind, value; evolution
        struct.pack_into('<BBH', b, 0x8E, *item.get('spirit', (0, 0, 0)))
        struct.pack_into('<H', b, 0x94, item.get('growth', 0))
    struct.pack_into('<HB', b, 0x64, item.get('durability', 0), item.get('fortify', 0))
    if 49501 <= item['id'] < 49569:                            # systems/pet_gear.py: what a pet wears
        from .systems.pet_gear import wire
        b[0x15:0x4E] = wire(item)
    return bytes(b)
