"""Personal info window, flowers and charisma, words before the name (prefixes), calling back old friends, sitting down.

Layouts: docs/systems/social_extras.md. The personal info record (0x9B bytes) is the same in both directions: +0D who may
read it 0 all, 1 friends, 2 nobody, +0E class, +0F kind, +10 sex, +11 age, +12 state, +13 level, +14 u64 messenger number,
+20 u32 asking, +24 u32 asked, +28 charisma, +2C attention, +30 birthday month * 100 + day, +34 name[15], +43 interests[17],
+54 city[11], +5F job[11], +6A signature[33], +8B guild[15], +9A exalted level (0x747A40, 0x78EAE0, 0x837180, 0x82AD80)."""
import struct
import time
from functools import cache

from .. import attrs as A

from .. import stats
from ..chat import command_
from ..data import DATA
from ..handlers import on
from ..social import FRIEND, NAME, fixed, text
from ..wire import Writer

INFO_SIZE = 0x9B
OTHER, OWN, SAVE, PRIVATE = 0, 1, 2, 3                      # kinds at +0F: asked for / answered with
FIELDS = {'interests': (0x43, 17), 'city': (0x54, 11), 'job': (0x5F, 11), 'sign': (0x6A, 33)}
# number of flowers -> (items that count as such a bouquet, friendship); numbers from their tooltips
FLOWERS = {1: ((15, 19), 50), 6: ((16,), 300), 66: ((17,), 3300), 99: ((18, 20), 4950), 199: ((21,), 0)}
TOKENS = {59264: 300, 59265: 200, 59266: 100}               # Charm Tokens
AWAY = 7 * 86400                   # an "old friend" has not played for this long; our own value
CALLS_A_DAY = 5                    # 0x8778A0 closes the button at five
SIT_REGEN = 100                    # percent more recovery while sitting; our own value
MAX_PREFIXES = 100


# ------------------------------------------------------------------ personal info
def card(world, rid):
    """(online player or None, vars, name, level, class, guild) or None"""
    q = world.players.get(rid)
    if q:
        return q, q.vars, q.name, q.level, q.profession, q.guild_name
    r = world.db.role(rid)
    g = world.guilds.of.get(rid)
    return r and (None, r['state'].get('vars', {}), r['name'], r['level'], r['profession'], g['name'] if g else '')


def info(world, rid, kind):
    q, v, name, level, prof, guild = card(world, rid)
    d = v.get('profile', {})
    b = bytearray(INFO_SIZE)
    struct.pack_into('<IIHBB', b, 0, INFO_SIZE, 0, 11031, 0, 0)
    struct.pack_into('<BBB', b, 0x0D, d.get('open', 0), prof, kind)
    struct.pack_into('<B', b, 0x13, min(255, level))
    struct.pack_into('<IIII', b, 0x1C, 0xFFFFFFFF, 0xFFFFFFFF, rid, v.get('charisma', 0))
    struct.pack_into('<I', b, 0x2C, v.get('attention', 0))
    if kind != PRIVATE:
        struct.pack_into('<BBB', b, 0x10, *d.get('basic', (0, 0, 0)))
        struct.pack_into('<Q', b, 0x14, d.get('number', 0))
        struct.pack_into('<I', b, 0x30, d.get('birthday', 0))
        for k, (off, n) in FIELDS.items():
            b[off:off + n] = fixed(d.get(k, ''), n)
    b[0x34:0x43], b[0x8B:0x9A] = fixed(name, NAME), fixed(guild, NAME)
    b[0x9A] = min(255, q.field_level if q else 0)
    return bytes(b)


@on(11030)
def personal_info(world, p, pkt):
    kind = pkt.get('B', 0x0F)
    if kind == SAVE:
        d = p.vars.setdefault('profile', {})
        birthday = pkt.get('I', 0x30)
        d.update(open=min(2, pkt.get('B', 0x0D)), basic=list(pkt.get('BBB', 0x10)), number=pkt.get('Q', 0x14), birthday=birthday if 101 <= birthday <= 1231 else 0,
                 **{k: pkt.cstr(off, n) for k, (off, n) in FIELDS.items()})
        return p.send(info(world, p.eid, OWN))
    if kind == OWN:
        return p.send(info(world, p.eid, OWN))
    rid = pkt.get('I', 0x24)
    c = card(world, rid)
    if not c:
        return
    rule = c[1].get('profile', {}).get('open', 0)
    friend = world.friends.bits(p, rid) & FRIEND
    if c[0] and rid != p.eid:
        c[1]['attention'] = c[1].get('attention', 0) + 1
    p.send(info(world, rid, PRIVATE if rid != p.eid and (rule == 2 or rule == 1 and not friend) else OTHER))


@on(11028)
def give_flowers(world, p, pkt):
    """u32 number, u32 player -> 11029 {i32 number (below 0: the giver's own success), u32 charisma, u32 0 ok / 1 no flowers}"""
    n, rid = pkt.get('II', 0x0C)
    q = world.players.get(rid)
    ids, amity = FLOWERS.get(n, ((), 0))
    if not q or q is p:
        return text(p, 'Character does not exist or is offline.')
    item = next((i for i in ids if world.bags.count(p, i)), None)
    if not item or not world.bags.take(p, item, 1):
        return p.send(Writer(11029).i32(n).u32(q.vars.get('charisma', 0)).u32(1).build())
    q.vars['charisma'] = q.vars.get('charisma', 0) + n
    q.vars['luck_points'] = q.vars.get('luck_points', 0) + (10 if n == 199 else 0)
    if amity and world.friends.bits(p, rid) & FRIEND and world.friends.bits(q, p.eid) & FRIEND:
        world.friends.add_amity(p.eid, rid, amity)
    p.send(Writer(11029).i32(-n).u32(q.vars['charisma']).u32(0).build())
    q.send(Writer(11029).i32(n).u32(q.vars['charisma']).u32(0).build())
    text(q, '%s sent you flowers.' % p.name)


@on(11026)
def who_is_online(world, p, pkt):
    """u8 list (0 ranking, 1 auction), 20 x u32 player -> 11027 {u8 list, u32 one bit per online player} (0x8848D0)"""
    kind, *ids = pkt.get('B20I', 0x0C)
    mask = sum(1 << i for i, rid in enumerate(ids) if rid in world.players)
    p.send(Writer(11027).u8(kind).u32(mask).build())


# ------------------------------------------------------------------ prefixes
@cache
def prefixes():
    """id -> seconds it lasts, from PreName.slk"""
    return {int(r[0]): int(r[1]) for r in DATA.rows('PreName')}


def own_prefixes(p):
    v = p.vars.setdefault('prefix', {'own': {}, 'now': 0, 'show': 1})
    now = time.time()
    expired = [int(k) for k, t in v['own'].items() if t <= now]
    v['own'] = {k: t for k, t in v['own'].items() if t > now}
    if str(v['now']) not in v['own']:
        v['now'] = 0
    p.prefix = (v['now'], v['own'].get(str(v['now']), 0), v['show'])
    if expired and getattr(p, 'ready', False):
        for pid in expired:
            p.send(Writer(23405, p.eid).u32(pid).build())
    return v


def grant_prefix(world, p, pid):
    v = own_prefixes(p)
    end = int(time.time()) + prefixes()[pid]
    v['own'][str(pid)] = end
    p.send(Writer(23404, p.eid).u32(pid).u32(pid).u32(end).u8(0).build())


def wear_prefix(world, p):
    """23406: the owner is told the id only, everyone else the whole entry (0x672500)."""
    v = own_prefixes(p)
    p.send(Writer(23406, p.eid).u32(v['now']).build())
    w = Writer(23406, p.eid).u32(v['now'])
    if v['now']:
        w.u32(v['now']).u32(p.prefix[1]).u8(0)
    p.map.broadcast(p, w.build(), include_self=False)


@on(23402)
def choose_prefix(world, p, pkt):
    pid = pkt.get('I', 0x0C)
    v = own_prefixes(p)
    if str(pid) in v['own'] or pid == 0:
        v['now'] = 0 if v['now'] == pid else pid
        wear_prefix(world, p)


@on(23403)
def show_prefix(world, p, pkt):
    v = own_prefixes(p)
    v['show'] = 1 if pkt.get('B', 0x0C) else 0
    own_prefixes(p)
    p.map.broadcast(p, Writer(23407, p.eid).u8(v['show']).build())


def send_prefixes(p):
    """23408: u32 current, u8 shown, u16 n, n x {u32 id, u32 end, u8}"""
    v = own_prefixes(p)
    w = Writer(23408, p.eid).u32(v['now']).u8(v['show']).u16(len(v['own']))
    for pid, end in list(v['own'].items())[:MAX_PREFIXES]:
        w.u32(int(pid)).u32(end).u8(0)
    p.send(w.build())


@command_('prefix', 'prefix [ID]   (words before the name, no ID lists them)')
def _prefix(world, p, args, say):
    if not args:
        return say(', '.join('%d %s' % (int(r[0]), DATA.text(r[2])) for r in DATA.rows('PreName')))
    if int(args[0]) not in prefixes():
        return say('No such prefix.')
    grant_prefix(world, p, int(args[0]))


# ------------------------------------------------------------------ calling back old friends
def calls_today(p):
    day = int(time.time() // 86400)
    v = p.vars.setdefault('beckon', {'day': day, 'n': 0, 'who': []})
    if v['day'] != day:
        v.update(day=day, n=0)
    return v


@on(23902)
def old_friends(world, p, pkt):
    """23905: u16 n, n x {u32 id, u32 id, str name, u8 1 = not called yet}, u8 letters sent today (0x8778A0)"""
    v, now, rows = calls_today(p), time.time(), []
    for rid, bits in p.friends.items():
        r = bits & FRIEND and rid not in world.players and world.db.role(rid)
        if r and now - r['state'].get('vars', {}).get('seen', now) >= AWAY:
            rows.append((rid, r['name'], rid not in v['who']))
    w = Writer(23905).u16(len(rows))
    for rid, name, free in rows:
        w.u32(rid).u32(rid).string(name).u8(1 if free else 0)
    p.send(w.u8(v['n']).build())


@on(23903)
def call_friend(world, p, pkt):
    """u32 friend, u8 number of the letter 1-10"""
    rid, model = pkt.get('IB', 0x0C)
    v = calls_today(p)
    if v['n'] >= CALLS_A_DAY or rid in v['who'] or not p.friends.get(rid, 0) & FRIEND or not 1 <= model <= 10:
        return
    v['n'] += 1
    v['who'].append(rid)
    world.mail.deliver(rid, p.name, p.eid, 'Friendship', 'Your old friend %s is calling you back. Remember the partners that once fought with you side by side?' % p.name)
    old_friends(world, p, pkt)


# ------------------------------------------------------------------ sitting
def sit(world, p, down):
    if p.sitting != down:
        p.sitting = down
        world.combat.changed(p)
        world.respawn(p)


@on(1224)
def sit_down(world, p, pkt):
    if pkt.get('B', 0x0C) and not p.dead and not p.riding and not p.moving and not p.casting and not p.stall:
        sit(world, p, True)
        p.send(Writer(11008).build())


@on(11009)
def stand_up(world, p, pkt):
    """The client gets up by itself when it walks and says so (0x6AAD10)."""
    sit(world, p, False)


stats.SOURCES.append(lambda p: [(A.HP_REGEN, SIT_REGEN, 0), (A.MP_REGEN, SIT_REGEN, 0)] if getattr(p, 'sitting', False) else [])


def setup(world):
    def login(p):
        send_prefixes(p)
    world.listen('login', login)
    world.listen('blow', lambda a, b, dmg: [sit(world, e, False) for e in (a, b) if getattr(e, 'sitting', False)])
    from ..bags import uses

    @uses
    def charm_token(world, p, it, info_, target):
        n = TOKENS.get(info_.id)
        if not n or not world.bags.take(p, info_.id, 1):
            return False
        p.vars['charisma'] = p.vars.get('charisma', 0) + n
        text(p, 'Charisma +%d' % n)
        return True



