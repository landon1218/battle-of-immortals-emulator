"""Server -> client packet builders. Offsets and serialiser addresses: docs/PROTOCOL.md."""
import struct
import time
import zlib

from . import attrs as A
from . import items
from .skills import CLASS_ATTACK
from .wire import Writer, encode_text

# entity flags (first field of every snapshot)
F_NPC, F_MONSTER, F_PLAYER, F_PET, F_CUSTOM_NPC, F_STATUE = 0x02, 0x08, 0x20, 0x40, 0x80, 0x100
RECORD_SIZE = 0xED0B
VISUAL_VERSION = 0x2F52
EQUIP_SLOTS, EXTRA_SLOTS = 0x1A, 9


def visual_blob(equipment):
    """Equipment stream read by 0x82FC30: u16 version, u8, {u8 slot, item}* 0xFF, {u8 slot, item}* 0xFF."""
    b = bytearray(struct.pack('<HB', VISUAL_VERSION, 0))
    for slot in range(EQUIP_SLOTS):
        it = equipment.get(slot)
        if it:
            b += bytes([slot]) + items.pack(it, 4, slot)
    return bytes(b + b'\xff\xff')


def line_list(lines=((1, 0),)):
    """20006: 30 x {u16 line, u16 state (0 excellent, 1 great, 2 busy ..), 6 bytes}; line 0 = unused entry"""
    w = Writer(20006)
    for line, state in lines:
        w.u16(line).u16(state).raw(bytes(6))
    return w.raw(bytes(10 * (30 - len(lines)))).build()


def role_list(account_id, roles, flag=0):
    w = Writer(1285).u16(0).u32(account_id).u8(len(roles)).u8(flag).u8(0)
    for r in roles:
        s = r['state']
        blob = visual_blob({int(k): v for k, v in s.get('equipment', {}).items()})
        w.u32(r['id']).u8(0).string(r['name'], 14).u8(r['profession']).u8(r['sex'])
        for v in s['looks']:
            w.u32(v)
        w.u16(r['level']).u16(len(blob)).raw(blob)
        sale = s.get('vars', {}).get('on_sale', 0)                    # number of its listing in the auction
        w.u8(1 if r['delete_at'] else 0).u8(1 if sale else 0).u64(sale).u32(r['delete_at']).u8(0)
    return w.build()


def create_result(code, role=None):
    """1015: u16 result, u32, role struct (0x19B4)."""
    w = Writer(1015).u16(code).u32(0)
    if role is None:
        return w.raw(bytes(0x19B4)).build()
    b = bytearray(0x19B4)
    s = role['state']
    struct.pack_into('<IB', b, 0, role['id'], 0)
    n = encode_text(role['name'], 14)
    b[5:5 + len(n)] = n
    b[0x14], b[0x15] = role['profession'], role['sex']
    struct.pack_into('<4I', b, 0x16, *s['looks'])
    blob = visual_blob({int(k): v for k, v in s.get('equipment', {}).items()})
    struct.pack_into('<HH', b, 0x3D, role['level'], len(blob))
    b[0x41:0x41 + len(blob)] = blob
    return w.raw(b).build()


def delete_result(code, when=0):
    return Writer(1017).u16(code).raw(bytes(8)).u32(when).build()


def restore_result(code):
    return Writer(1174).u16(code).build()


def enter_world(record):
    """1156: zlib-compressed packet 1013."""
    assert len(record) == RECORD_SIZE
    return Writer(1156).raw(zlib.compress(record, 6)).build()


def _base(w, flags, e):
    return w.u16(flags).string(e.name, 63).f32(e.x, e.y).u32(0).f32(e.dx, e.dy, e.speed)


def _fighter(w, e):
    return w.u8(min(255, e.level)).u32(e.hp).u32(e.max_hp).u32(e.mp).u32(e.max_mp).u32(e.sp).u32(e.max_sp).u8(0).u8(0)


def _buffs(w, e):
    w.u16(len(e.buffs))
    for b in e.buffs.values():
        w.u32(b.id).u8(b.level)
    return w


def spawn_npc(e):
    if hasattr(e, 'snapshot'):                             # NPCs with a look of their own, see systems/hero_stage.py
        return e.snapshot()
    return _base(Writer(1046, e.eid), F_NPC, e).u32(e.npc_id).u8(0).u8(0).build()


COLLECT = 10                       # kind of a monster that is searched, not fought (+0x1E32): own cursor, and the cast bar goes with the result


def spawn_monster(e):
    w = _fighter(_base(Writer(1046, e.eid), getattr(e, 'flags', F_MONSTER), e), e)
    return _buffs(w.u32(e.monster_id).u16(COLLECT if e.row.kind == 'collection' else 0).string(getattr(e, 'label', '')).u8(0), e).build()     # label: driver of a vehicle


def guild_marks(e):
    from .guild import marks
    return marks(e)


SITTING = 4                        # state bit in the snapshot (0x6E811A)


def pk_color(e):
    """0 white, 1 yellow (PK mode or flagged), 2 red (murderer), matching 0x55FFE0 (+0xB1A)."""
    v = e.vars.get('pk_value', 0) if hasattr(e, 'vars') else 0
    return 2 if v >= 3 else 1 if (v > 0 or getattr(e, 'pk_mode', 0)) else 0


def pk_color_packet(e):
    """17605 (0x6AE610): live PK name color update {u32 eid, u8 color, u8 protect}."""
    return Writer(17605).u32(e.eid).u8(pk_color(e)).u8(getattr(e, 'pk_protect', 0)).build()


def spawn_player(e):
    """1047, player block 0x5DF4C0 / 0x5DB1F0 + equipment 0x5DF960 + buffs."""
    from .systems import noble
    w = _fighter(_base(Writer(1047, e.eid), F_PLAYER, e), e)
    w.u8(e.sex).u16(e.profession).u8(0).u16(e.title).u8(0).u16(SITTING if e.sitting else 0).u16(0).u32(e.relic).u8(0).u32(0).string('')
    emblem, own, fort = guild_marks(e)
    w.u32(e.guild_id).string(e.guild_name).u8(emblem).u8(own).u8(fort).u8(pk_color(e)).u32(e.vars.get('pk_value', 0)).string(e.title_name)
    w.u8(1 if e.gm else 0).u8(getattr(e, 'pk_mode', 0)).raw(bytes(2)).u32(0).u32(0).u8(0).u8(0).u32(0).u32(0).u32(0).u32(0).u8(0).u32(0).u32(0).u32(0).string('')
    prefix, ends, shown = e.prefix                          # words before the name, PreName.slk (0x5DB1F0 +0xF4 / +0xF8)
    w.u32(0).u8(1 if noble.active(e) else 0).u32(prefix).u8(shown).u8(0).u32(0)
    if prefix:
        w.u32(prefix).u32(ends).u8(0)
    w.u8(e.field_level).u8(0)
    for v in e.looks:
        w.u32(v)
    return _buffs(_equipment(w, e), e).build()


SHOW_ALL = 7            # 1 fashion, 2 god gear, 4 helmet; the check boxes of the character sheet (13516)


def _equipment(w, e):
    """0x5DF580: u8 what is shown, u8, {u16 slot, raw item} until slot 26, then the nine extra slots until 9."""
    w.u8(e.vars.get('show', SHOW_ALL)).u8(0)
    for slot in range(EQUIP_SLOTS):
        it = e.equipment.get(slot)
        if it:
            w.u16(slot).raw(items.pack(it, 4, slot))
    return w.u16(EQUIP_SLOTS).u16(EXTRA_SLOTS)


def inspect(e):
    """13528, 0x87EA20 / 0x882230: what the See button shows of another player."""
    from . import ranking
    from .systems import gear_services
    score = ranking.power(e.attrs)
    eq_grade = gear_services.grade(e, gear_services.WEAPON_SLOTS, 'EquipGrade')[0]
    am_grade = gear_services.grade(e, gear_services.JEWEL_SLOTS, 'AmuletGrade')[0]
    w = _equipment(Writer(13528).u32(e.eid).u8(e.sex).u16(e.profession), e)
    w.u32(e.relic).u8(e.relic_level).u32(score)                                            # relic, level, battle power
    return w.u8(0).u8(0).u8(0).u16(0).u32(eq_grade).u32(am_grade).u8(0).u32(score).build() # talents (none), equip & amulet grades


def remove_entities(ids):
    w = Writer(1019).u16(len(ids))
    for i in ids:
        w.u32(i)
    return w.build()


def change_map(map_id, x, y):
    return Writer(1020).u32(map_id).put('hh', int(x / 2.56), int(y / 2.56)).u8(0).f32(x, y).raw(bytes(3)).build()


def attributes(eid, values):
    w = Writer(1041, eid).i32(len(values))
    for a, v in values.items():
        w.u16(a).i64(int(v))
    return w.build()


# 1154 movement bundle entries: (entity id, type, payload)
def move_player(e): return e.eid, 0, struct.pack('<3f', e.x, e.y, 0.0)
def stop_player(e): return e.eid, 2, struct.pack('<3f', e.x, e.y, 0.0)
def place(e): return e.eid, 5, struct.pack('<3f', e.x, e.y, 0.0)
def report_moves():
    """1304: the client sends one "moving" (1184) and then stays silent until this allows the next one (0x518010 sets the flag that
    0x5556C0 clears). Without it the server learns nothing of a walk but its end."""
    return Writer(1304).build()


def walk_to(e, x, y): return e.eid, 6, struct.pack('<6f', e.x, e.y, 0.0, x, y, 0.0)


def stop_facing(e):
    return e.eid, 7, struct.pack('<3b3f', int(e.dx * 100), int(e.dy * 100), 0, e.x, e.y, 0.0)


def positions(entries):
    """Splits into packets of at most 200 entries; bodies over 1 KiB are compressed like the original."""
    for i in range(0, len(entries), 200):
        part = entries[i:i + 200]
        body = b''.join(struct.pack('<IB', eid, kind) for eid, kind, _ in part) + b''.join(p for _, _, p in part)
        small = zlib.compress(body) if len(body) > 1024 else b''
        if small and len(small) < len(body):
            yield Writer(1154).u8(1).u8(len(part)).raw(small).build()
        else:
            yield Writer(1154).u8(0).u8(len(part)).raw(body).build()


def system_text(text, channel=0, color=0xFF00FF00, ms=3000):
    """1098: milliseconds and ARGB colour as the client's own notes use them (0x5EA480: 1000, green; red is FFFF0000)."""
    return Writer(1098).u8(channel).u32(ms).u32(color).u8(0).raw(encode_text(text, 254) + b'\0').build()


def bag_items(entries):
    """17004: full item structs, written into (bag, slot). entries: [(item or None, bag, slot)]"""
    w = Writer(17004).u16(0).u16(len(entries))
    for it, bag, slot in entries:
        w.raw(items.pack(it, bag, slot))
    return w.build()


def item_changes(reason, changes):
    """17014 text log: [(item id, count, added)]"""
    w = Writer(17014).u8(reason).u8(len(changes))
    for item_id, count, added in changes:
        w.u32(item_id).u16(count).u8(1 if added else 0)
    return w.build()


def player_record(role, player, template, now):
    """Packet 1013 for one character: the client's own default record with our values patched in."""
    b = bytearray(template)
    def put(off, fmt, *v): struct.pack_into('<' + fmt, b, off, *v)
    put(0x0C, 'B', 1)
    put(0x0E, 'I', now)
    put(0x12, 'I', now)
    put(0x16, 'I', player.eid)
    put(0x1A, 'I', role['id'])
    put(0x1E, 'ff', player.dx, player.dy)
    b[0x26:0x35] = encode_text(role['name'], 14).ljust(15, b'\0')
    put(0x35, 'BB', role['profession'], role['sex'])
    put(0x37, '4I', *player.looks)
    put(0x47, 'I', role['state'].get('birthday', 0))
    for a, (off, fmt) in A.RECORD.items():
        v = player.attrs.get(a, 0)
        put(off, fmt, max(0, min(int(v), A.LIMIT[fmt])))
    put(0x36B, 'f', player.speed)
    put(0x9FF, 'H', player.map_id)
    put(0xA01, 'ff', player.x, player.y)
    # learned skills: 80 x {u8, u8 level, u16 id}; the client counts them itself (0x563990)
    b[0x415:0x555] = bytes(320)
    known = {CLASS_ATTACK[player.profession]: 1, **player.skills}
    for i, (sid, lvl) in enumerate(sorted(known.items())[:80]):
        put(0x415 + 4 * i, 'BBH', 0, lvl, sid)
    # running timers: 150 x {u16 id, u8 status level or 0 for a skill cooldown, u32 ms left}
    b[0x555:0x555 + 1050] = bytes(1050)
    now = time.monotonic()
    timers = [(u.id, u.level, u.ends - now) for u in player.buffs.values()] + [(sid, 0, t - now) for sid, t in player.cooldowns.items()]
    for i, (vid, lvl, left) in enumerate([t for t in timers if 0 < t[2] < 1e6][:150]):
        put(0x555 + 7 * i, 'HBI', vid, lvl, int(left * 1000))
    b[0xA0B:0xA0B + 900] = bytes(900)                       # demo skill list of the offline builder
    for i, (kind, vid, lvl) in enumerate(player.hotkeys[:34]):
        put(0xD8F + 6 * i, 'HHH', kind, vid, lvl)
    # equipment: SCharVisual at 0x2A19 = vtable, 26 x 0xA9, 9 x 0xA9
    for slot in range(EQUIP_SLOTS):
        put_slot = 0x2A19 + 4 + slot * 0xA9
        b[put_slot:put_slot + items.SIZE] = items.pack(player.equipment.get(slot), 4, slot)
    put(0x4138, 'B', player.vars.get('show', SHOW_ALL))
    # bags: 4 x u16 capacity, 270 x 0x9F
    put(0x4139, '4H', *player.bag_sizes)
    slots = [(it, bag, s) for (bag, s), it in sorted(player.bags.items())][:270]
    for i in range(270):
        off = 0x4141 + i * items.SIZE
        b[off:off + items.SIZE] = items.pack(*slots[i]) if i < len(slots) else items.empty()
    put(0xE8F3, 'H', player.title or 0xFFFF)
    # learned emotes: 300 x u16 at 0xEA85..0xECDC (0x576D60 + 0x517B20)
    b[0xEA85:0xEA85 + 600] = bytes(600)
    for i, eid in enumerate(player.vars.get('emotes', ())[:300]):
        put(0xEA85 + 2 * i, 'H', eid)
    safety = player.vars.get('safety', {})                  # 0x4658F0: password (empty = none set), protected areas, Safe Time
    b[0xC4:0xE5] = safety.get('password', '').encode()[:32].ljust(33, b'\0')
    put(0x35D, 'H', safety.get('areas', 0) if safety.get('password') else 0)
    put(0xECDD, 'I', safety.get('time', 0))
    put(0xECE1, 'B', 1 if player.gm else 0)                 # shows a red GM tag behind the name
    for t in player.titles:
        b[0xE8F6 + t // 8] |= 1 << t % 8
    return bytes(b)
