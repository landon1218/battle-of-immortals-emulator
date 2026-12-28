"""Renaming, scripted menus, and requests that only ever answer something this server does not send.

S>C 18703 char command[] @0C: a command of the client itself (0x57D190): "changenamedlg" asks for a new name, "help 2", "showchapter N", "fanscard N"
C>S 1358 (27) name[15] @0C, 4-14 characters (0x51B260) -> 1359 stream str name, u32 character, str former name (0x51AFA0): the name over the head
C>S 18702, a line of the dialogue or a button of the airship window (0x5C60B0), is handled by npcs.choose_line
C>S 1181 (24) header of the reviver, 3 x u32 as in the question 1181 S>C "revive?" (0x6AD9F0, 0x6ADA70)

Built by the client but never sent to a server: 10036, 11014, 1194, 1146, 1148 are written by the replay recorder (0x6F9E00, 0x6D7A50), 11038 is the
memory of the Diamond VIP window (0x7E0B40). Accepted and ignored: 1139 / 1140 (12) the X key, "draw / put away the weapon" [H]: the functions behind
it are empty in this version (0x515480, 0x5154F0), so it changes nothing. Answers to messages we do not send: 1207 (32) typed picture code after
1206, 1163 (24) yes to a teleport offer, 1360 (13) u8 cancels the exit countdown 1362, 1107 and 1199 (12) one question box [?], 1144 (13) u8 3-5 mode
of a companion at +0xB5C of the player object, which no message sets [?]."""
import logging
import re

from ..bags import uses
from ..handlers import HANDLERS, on
from ..social import text
from ..wire import Packet, Writer

log = logging.getLogger('character')
ELIXIRS = (3501, 3502, 3503)                 # Name-Changing Elixir
NAME = re.compile(r'^[A-Za-z0-9\u4e00-\u9fff]{4,14}$')


@uses
def elixir(world, p, it, info, target):
    """Opens the client's own question; the elixir is used up by 1358."""
    if info.id not in ELIXIRS:
        return False
    p.send(Writer(18703).raw(b'changenamedlg\0').build())
    return True


@on(1358)
def rename(world, p, pkt):
    name, old = pkt.cstr(0x0C, 15).strip(), p.name
    if not any(world.bags.count(p, i) for i in ELIXIRS):
        return text(p, 'You need a Name-Changing Elixir.')
    if not NAME.match(name):
        return text(p, 'This name cannot be used.')
    if world.db.name_taken(name):
        return text(p, 'This name is already taken.')
    next(i for i in ELIXIRS if world.bags.take(p, i, 1))
    world.by_name.pop(old.lower(), None)
    p.name = p.role['name'] = name
    world.by_name[name.lower()] = p
    world.db.save_roles(p.to_role())
    if p.guild:
        p.guild['members'][str(p.eid) if str(p.eid) in p.guild['members'] else p.eid]['name'] = name
    clan = world.clans.of(p.eid)
    if clan:
        clan['members'][str(p.eid)]['name'] = name
        world.clans.save()
    pkt = Writer(1359, p.eid).string(name).u32(p.eid).string(old).build()
    p.map.broadcast(p, pkt)
    log.info('%s is now called %s', old, name)
    text(p, 'Your name is now %s. Please log in again.' % name)


@on(1181)
def revive_answer(world, p, pkt):
    """Yes to somebody's reviving skill."""
    if p.dead and getattr(p, 'revive_offer', None):
        HANDLERS[18606](world, p, Packet(Writer(18606, p.eid).u8(1).build()))


@on(10036, 11014, 1194, 1146, 1148, 11038, 1207, 1163, 1360, 1107, 1199, 1139, 1140, 1144)
def nothing(world, p, pkt):
    """See the top of the file."""
