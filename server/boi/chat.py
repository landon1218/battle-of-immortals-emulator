"""Chat (12002, both directions) and the GM commands typed into it."""
import logging
import time

from . import attrs as A
from . import packets as P
from . import stats
from .data import DATA
from .handlers import on
from .wire import Writer

log = logging.getLogger('chat')
NEARBY, GUILD, TEAM, PRIVATE, WHISPER_SELF, WORLD, BATTLE, BULLETIN, SHOUT, SYSTEM, UNION = 0, 2, 3, 4, 5, 6, 7, 9, 10, 11, 13
WORLD_DELAY = 5.0
COMMANDS = {}


def chat_packet(kind, sender, text, target='', eid=0, items=(), pets=()):
    """CChatData, serialiser 0x694A50. sender is only compared with the block list; the client shows the text as it is
    and cuts the linked name off again for the speech bubble (0x6993C0)."""
    if sender and kind != SYSTEM:
        text = '[url=3%s]%s[/url]:%s' % (sender, sender, text)
    w = Writer(12002, eid).u8(kind).u32(0).u32(eid).string(target).string(sender).u8(0xFF).u8(0xFF).u32(0).u32(0).string(text).u8(0)
    w.u8(0).u16(0).u16(0).u8(len(items))
    for raw in items:
        w.raw(raw)
    return w.u8(0).build()


def parse(pkt):
    r = pkt.reader()
    kind, _, _, target, _ = r.u8(), r.u32(), r.u32(), r.string(), r.string()
    r.raw_bytes(10)
    text = r.string()
    r.raw_bytes(2)
    guids = [[r.u64() for _ in range(r.u16())] for _ in range(2)]      # linked items, linked pets
    return kind, target, text, guids[0]


@on(12002)
def chat(world, p, pkt):
    from .items import pack
    kind, target, text, guids = parse(pkt)
    text = text[:300]
    if text.startswith(('.', '!')) and p.gm:
        return command(world, p, text[1:])
    if target.lower() == '/p':                      # "/p Name text": the client only cuts off the first word
        kind, (target, _, text) = PRIVATE, text.lstrip().partition(' ')
    if not text.strip():
        return
    linked = [pack(it, 0, 0) for g in guids[:2] for _, it in [world.bags.by_guid(p, g)] if it]
    pkt = chat_packet(kind, p.name, text, target, p.eid, linked)
    if kind == NEARBY:
        p.map.broadcast(p, pkt)
    elif kind == TEAM and p.team:
        to = p.team.members
    elif kind == GUILD and p.guild:
        to = world.guilds.online(p.guild)
    elif kind == UNION and p.guild:
        to = [q for g in world.union.members(p.guild) for q in world.guilds.online(g)]
    elif kind == BATTLE and hasattr(p.map.game, 'side_of'):
        side = p.map.game.side_of(p)
        to = [q for q in p.map.players.values() if p.map.game.side_of(q) == side]
    elif kind in (PRIVATE, WHISPER_SELF):
        q = world.find(target)
        if not q or p.name in q.blocked_names():
            return p.send(P.system_text('Character does not exist or is offline.'))
        p.send(pkt)
        to = [q] if q is not p else []
    elif kind in (WORLD, SHOUT):
        now = time.monotonic()
        if now < p.next_world_chat:
            return p.send(P.system_text('Please wait a moment before speaking again.'))
        p.next_world_chat = now + WORLD_DELAY
        to = world.players.values()
    else:
        return
    if kind != NEARBY:
        for q in list(to):
            if p.name not in q.blocked_names():
                q.send(pkt)


def announce(world, text):
    for q in world.players.values():
        q.send(chat_packet(SYSTEM, '', text))


# -- GM commands
def command_(name, usage):
    def deco(fn):
        COMMANDS[name] = (fn, usage)
        return fn
    return deco


def command(world, p, line):
    name, *args = line.split() or ['help']
    fn, usage = COMMANDS.get(name.lower(), COMMANDS['help'])
    say = lambda t: p.send(chat_packet(SYSTEM, '', t))
    log.info('GM %s: %s', p.name, line)
    try:
        fn(world, p, args, say)
    except (IndexError, ValueError, KeyError):
        say('Usage: .' + usage)


def who(world, p, name):
    q = world.find(name) if name else p
    if not q:
        raise KeyError(name)
    return q


@command_('help', 'help')
def _help(world, p, args, say):
    for _, usage in COMMANDS.values():
        say('.' + usage)


@command_('level', 'level N [player]')
def _level(world, p, args, say):
    q = who(world, p, ' '.join(args[1:]))
    n = max(1, min(stats.MAX_LEVEL, int(args[0])))
    q.attrs[A.FREE_POINTS] = q.attrs.get(A.FREE_POINTS, 0) + sum(map(stats.free_points, range(q.level + 1, n + 1)))
    q.attrs[A.LEVEL], q.attrs[A.EXP] = n, 0
    world.combat.changed(q)
    q.hp, q.mp = q.max_hp, q.max_mp
    q.map.broadcast(q, P.attributes(q.eid, {k: q.attrs[k] for k in (A.LEVEL, A.EXP, A.FREE_POINTS, A.HP, A.MP, A.MAX_HP, A.MAX_MP)}))
    world.emit('level', q)


@command_('wear', 'wear PERCENT (durability left on what you wear)')
def _wear(world, p, args, say):
    for slot, it in p.equipment.items():
        it['durability'] = DATA.item(it['id']).durability * max(0, min(100, int(args[0]))) // 100
        world.bags.refresh_gear(p, slot)


@command_('item', 'item ID [COUNT]')
def _item(world, p, args, say):
    info = DATA.item(int(args[0]))
    n = int(args[1]) if len(args) > 1 else 1
    say('No such item.' if not info else 'Got %s x%d.' % (info.name, n) if world.bags.give_new(p, info.id, n) else 'Bag full.')


@command_('find', 'find TEXT   (item ids by name)')
def _find(world, p, args, say):
    text = ' '.join(args).lower()
    hits = [i for i in DATA.item_infos.values() if text in i.name.lower()][:15] if text else []
    say(', '.join('%d %s' % (i.id, i.name) for i in hits) or 'Nothing found.')


@command_('coins', 'coins N')
def _coins(world, p, args, say):
    world.events.add(p, A.COINS, int(args[0]))


@command_('zen', 'zen N')
def _zen(world, p, args, say):
    world.events.add(p, A.ZEN, int(args[0]))


@command_('map', 'map ID [X Y]')
def _map(world, p, args, say):
    m = int(args[0])
    if m not in DATA.maps:
        return say('No such map.')
    if len(args) > 2:
        x, y = float(args[1]), float(args[2])
    else:
        n = next((n for n in DATA.npcs.values() if n.map == m), None)
        x, y = (n.x, n.y + 2) if n else (160.0, 160.0)
    world.teleport(p, m, x, y)


@command_('goto', 'goto PLAYER')
def _goto(world, p, args, say):
    q = who(world, p, args[0])
    world.teleport(p, q.map_id, q.x, q.y)


@command_('summon', 'summon PLAYER')
def _summon(world, p, args, say):
    world.teleport(who(world, p, args[0]), p.map_id, p.x, p.y)


@command_('spawn', 'spawn MONSTER_ID [COUNT]')
def _spawn(world, p, args, say):
    for m in p.map.spawn_group(DATA.monsters[int(args[0])], p.x, p.y, min(20, int(args[1]) if len(args) > 1 else 1)):
        m.summoned = True


@command_('kill', 'kill   (everything near you)')
def _kill(world, p, args, say):
    for m in [m for m in p.map.monsters.values() if p.distance(m) < 20 and m.row.fights and not m.dead]:
        m.hate = {p.eid: 1}
        world.combat.kill(p, m)


@command_('skills', 'skills   (learn every class skill for your level)')
def _skills(world, p, args, say):
    from .skills import BOOK
    from .training import set_skill
    for sid, top in BOOK.by_profession.get(p.profession, {}).items():
        lvl = max((l for l in range(1, top + 1) if (s := BOOK.get(sid, l)) and s.need_level <= p.level), default=0)
        if lvl > p.skills.get(sid, 0) and 'Exalted' not in BOOK.get(sid, lvl).name:           # those are learned at the trainer
            set_skill(world, p, sid, lvl)


@command_('quest', 'quest ID   (finish an active quest)')
def _quest(world, p, args, say):
    q = world.quests.all[int(args[0])]
    if q.id not in p.quests:
        return say('Not active.')
    s = p.quests[q.id]
    s.update(counts=[n for _, n in q.targets], there=1, started=0)
    for i, n in q.needs:
        world.bags.give_new(p, i, max(0, n - world.bags.count(p, i)) or 1)
    world.quests.update(p, q, force=True)


@command_('heal', 'heal')
def _heal(world, p, args, say):
    if p.dead:
        world.combat.revive(p, p.x, p.y)
    p.hp, p.mp, p.sp = p.max_hp, p.max_mp, p.max_sp
    p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp, A.SP: p.sp}))


@command_('hp', 'hp N')
def _hp(world, p, args, say):
    p.hp = max(1, min(p.max_hp, int(args[0])))
    p.map.broadcast(p, P.attributes(p.eid, {A.HP: p.hp}))


@command_('say', 'say TEXT   (announcement)')
def _say(world, p, args, say):
    announce(world, ' '.join(args))


@command_('where', 'where')
def _where(world, p, args, say):
    say('map %d (%s) at %.1f, %.1f' % (p.map_id, DATA.maps.get(p.map_id, '?'), p.x, p.y))
