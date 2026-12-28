"""Parse client/app/Data/item.dat -> re/items.json

File layout (loader CItemDetail::LoadBinFile, game.exe 0x4BE500):
    u32 count
    u32 offset[count]        record offsets, relative to the blob
    u32 blob_size
    u8  blob[blob_size]      records are raw C++ structs; char* members are blob offsets.
                             A record's strings are stored directly BEFORE its struct.
    (the loader then asks for 'trea', 'itot' and 'aift' sections; this client's file has none)

Header fields below are common to every record. Fields named uXX are read but not understood yet;
the type-specific tail is kept verbatim as hex so nothing is lost.
Usage: python -I itemdat.py [item.dat] [out.json]
"""
import json
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Counted from the data (names of the records in each class), not from client symbols.
TYPE_NAMES = {
    0: 'consumable', 1: 'weapon', 2: 'armour', 4: 'misc', 7: 'skillbook', 9: 'ore', 10: 'junk',
    11: 'seal', 12: 'recipe_material', 13: 'crystal', 14: 'removal_charm', 15: 'chalice',
    17: 'emote', 18: 'collector', 20: 'stardust', 21: 'starword', 24: 'phasing_compass',
    25: 'noble_card', 26: 'fashion_weapon', 27: 'fashion_weapon_test', 28: 'compass',
}


def load(path):
    data = open(path, 'rb').read()
    count, = struct.unpack_from('<I', data)
    offs = struct.unpack_from('<%dI' % count, data, 4)
    size, = struct.unpack_from('<I', data, 4 + 4 * count)
    base = 8 + 4 * count
    if base + size != len(data):
        raise ValueError('item.dat: %d bytes left over' % (len(data) - base - size))
    if list(offs) != sorted(offs):
        raise ValueError('item.dat: offsets not ascending')
    return data[base:], offs


def cstr(blob, off, lo, hi):
    """Pointer members must land in the string area before their struct; anything else is not a string."""
    if not lo <= off < hi:
        return None
    return blob[off:blob.index(b'\0', off)].decode('gbk', 'replace') or None


def struct_sizes(blob, offs):
    """sizeof() per item type: the next record's strings start where this struct ends."""
    size = {}
    for i, lo in enumerate(offs):
        if i + 1 < len(offs):
            nxt = offs[i + 1]
            ptrs = struct.unpack_from('<2I', blob, nxt + 0x2C) + struct.unpack_from('<3I', blob, nxt + 0x4C)
            end = min([p for p in ptrs if lo < p < nxt] or [nxt])
        else:
            end = len(blob)
        kind = blob[lo + 0x1C]
        size[kind] = min(size.get(kind, 1 << 30), end - lo)
    return size


def parse(path, names):
    blob, offs = load(path)
    sizes = struct_sizes(blob, offs)
    prev = 0
    for lo in offs:
        r = blob[lo:lo + sizes[blob[lo + 0x1C]]]
        u32 = lambda o: struct.unpack_from('<I', r, o)[0]
        kind = r[0x1C]
        yield {
            'id': u32(0x14), 'type': kind, 'type_name': TYPE_NAMES.get(kind),
            'name': names.get(str(u32(0x20))), 'desc': names.get(str(u32(0x24))),
            'duration': None if u32(4) == 0xFFFFFFFF else u32(4),
            'price': u32(0x10), 'u00': u32(0), 'u18': r[0x18] | r[0x19] << 8, 'level': r[0x1A] | r[0x1B] << 8,
            'icon': cstr(blob, u32(0x2C), prev, lo), 'sound': cstr(blob, u32(0x4C), prev, lo),
            'u3c': u32(0x3C), 'flags40': r[0x40:0x4C].hex(), 'u58': u32(0x58),
            'raw': r.hex(),
        }
        prev = lo + len(r)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'client', 'app', 'Data', 'item.dat')
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, 're', 'items.json')
    names = json.load(open(os.path.join(ROOT, 're', 'strings', 'Data_item.string.json'), encoding='utf-8'))
    items = list(parse(src, names))
    ids = {x['id'] for x in items}
    if len(ids) != len(items):
        print('warning: %d duplicate ids' % (len(items) - len(ids)))
    print('struct sizes', {k: v for k, v in sorted(struct_sizes(*load(src)).items())})
    json.dump(items, open(out, 'w', encoding='utf-8'), ensure_ascii=False)
    print('%d items, %d named, %d with icon -> %s' % (
        len(items), sum(1 for x in items if x['name']), sum(1 for x in items if x['icon']), out))


if __name__ == '__main__':
    main()
