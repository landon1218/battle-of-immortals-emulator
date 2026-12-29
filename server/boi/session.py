"""One client connection: login, character selection, then world packets."""
import asyncio
import logging
import os
import re
import socket
import time

from . import attrs as A
from . import gnet
from . import packets as P
from . import stats
from .data import DATA
from .entities import Player
from .handlers import GUARDS, HANDLERS, on
from .wire import Framer, ProtocolError, Writer, XorChain

log = logging.getLogger('session')
MAX_ROLES = 5
NAME = re.compile(r'^[A-Za-z0-9\u4e00-\u9fff]{2,14}$')
DELETE_DELAY = 24 * 3600
MOVE_LAG = 15.0         # seconds of walking a player may be behind with position reports


class Session:
    def __init__(self, server, reader, writer):
        self.server, self.world, self.db = server, server.world, server.db
        self.reader, self.writer = reader, writer
        self.rx, self.tx, self.framer = XorChain(), XorChain(), Framer()
        self.nonce = os.urandom(16)
        self.account, self.player, self.closing = None, None, False
        self.peer = writer.get_extra_info('peername')
        sock = writer.get_extra_info('socket')
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

    def send(self, pkt):
        if not self.closing:
            if self.server.trace:
                log.debug('S>C %d len %d', int.from_bytes(pkt[8:10], 'little'), len(pkt))
            self.writer.write(self.tx.encode(pkt))

    def close(self):
        self.closing = True
        self.writer.close()

    async def run(self):
        self.send(gnet.challenge(self.nonce))
        try:
            while data := await self.reader.read(65536):
                for pkt in self.framer.feed(self.rx.decode(data)):
                    self.handle(pkt)
                if self.closing:
                    break
                await self.writer.drain()
        except ProtocolError as e:
            log.warning('%s: %s, closing', self.peer, e)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.leave_world()
            self.server.sessions.discard(self)
            self.closing = True
            self.writer.close()

    def leave_world(self):
        if self.player:
            p, self.player = self.player, None
            self.world.leave(p)
            log.info('%s left the world', p.name)

    def handle(self, pkt):
        if self.server.trace:
            log.debug('C>S %d len %d %s', pkt.op, len(pkt), pkt.raw[12:76].hex(' '))
        if self.player:
            fn = HANDLERS.get(pkt.op)
            if not fn:
                n = self.server.unknown[pkt.op] = self.server.unknown.get(pkt.op, 0) + 1
                if n == 1:
                    log.warning('no handler for opcode %d (%d bytes): %s', pkt.op, len(pkt), pkt.raw[4:140].hex(' '))
                return
            try:
                if not any(guard(self.world, self.player, pkt) for guard in GUARDS):
                    fn(self.world, self.player, pkt)
            except ProtocolError as e:
                log.warning('%s: %s', self.player.name, e)
            except Exception:
                log.exception('opcode %d from %s', pkt.op, self.player.name)
        elif pkt.op == gnet.OPCODE:
            self.login(pkt)
        elif pkt.op == 21702:
            activity_record(None, self, pkt)
        elif self.account:
            fn = SELECT.get(pkt.op)
            if fn:
                fn(self, pkt)
            else:
                log.info('opcode %d at character selection: %s', pkt.op, pkt.raw[12:76].hex(' '))
        else:
            log.info('opcode %d before login ignored', pkt.op)      # 21702 arrives right after connecting

    # -- login
    def login(self, pkt):
        kind, r = gnet.parse(pkt)
        if kind == gnet.RESPONSE:
            name, _, response = r.octets().decode('gbk', 'replace').strip(), r.octets(), r.octets()
            acc = self.db.account(name)
            if not acc and self.server.config['open_login'] and re.fullmatch(r'[\w.@-]{1,32}', name):
                acc = self.db.add_account(name, None)
                log.info('created account %s (open login)', name)
            ok = acc and not acc['banned']
            if ok and acc['login_key'] is not None:
                ok = gnet.check_response(acc['login_key'], self.nonce, response)
            elif ok:
                ok = self.server.config['open_login']      # accounts without a password exist only for local testing
            if not ok:
                why = 'no such account - create it with account.py add' if not acc else 'banned' if acc['banned'] \
                    else 'wrong password' if acc['login_key'] is not None else 'account has no password - set one with account.py add'
                log.info('login refused for %r: %s', name, why)
                self.send(gnet.error(3 if acc else 2))          # client texts: 2 incorrect account, 3 incorrect password
                return
            for s in list(self.server.sessions):           # one connection per account
                if s is not self and s.account and s.account['id'] == acc['id']:
                    s.leave_world()
                    s.close()
            self.account = acc
            self.send(gnet.key_exchange(os.urandom(16)))
        elif kind == gnet.KEYEXCHANGE and self.account:
            log.info('%s logged in from %s', self.account['name'], self.peer[0])
            self.send(P.line_list())
        else:
            log.info('gnet message %d ignored', kind)

    def send_roles(self):
        self.send(P.role_list(self.account['id'], self.db.roles(self.account['id'])))

    def own_role(self, role_id):
        r = self.db.role(role_id)
        return r if r and r['account_id'] == self.account['id'] else None

    # -- character selection
    def choose_line(self, pkt):
        """20007: the player picked a realm line; only now does the client show characters."""
        self.send(Writer(1307).u8(pkt.get('H', 0x0C)).build())
        self.send_roles()

    def create(self, pkt):
        name = pkt.cstr(0x12, 15)
        prof, sex = pkt.get('BB', 0x21)
        looks = list(pkt.get('4I', 0x23))
        if len(self.db.roles(self.account['id'])) >= MAX_ROLES:
            code = 2
        elif not NAME.match(name):
            code = 1001
        elif self.db.name_taken(name):
            code = 1000
        elif prof not in stats.CURVES or sex > 1:
            code = 1002
        else:
            role = self.db.add_role(self.account['id'], name, prof, sex, self.world.new_role_state(prof, sex, looks, pkt.get('I', 0x33)))
            log.info('%s created %s (profession %d)', self.account['name'], name, prof)
            return self.send(P.create_result(0, role))
        self.send(P.create_result(code))

    def delete(self, pkt):
        r = self.own_role(pkt.get('I', 0x10))
        if not r:
            return self.send(P.delete_result(1))
        when = int(time.time()) + DELETE_DELAY
        self.db.set_delete_at(r['id'], when)
        self.send(P.delete_result(0, when))

    def restore(self, pkt):
        r = self.own_role(pkt.get('I', 0x10))
        if r:
            self.db.set_delete_at(r['id'], 0)
        self.send(P.restore_result(0 if r else 1))

    def enter(self, pkt):
        r = self.own_role(pkt.get('I', 0x0D))
        if not r or r['delete_at'] or r['state'].get('vars', {}).get('on_sale'):
            return
        max_p = int(self.server.config.get('max_players', 500) or 500)
        if not self.account['gm'] and r['id'] not in self.world.players and len(self.world.players) >= max_p:
            return self.send(P.system_text('Server is full (%d/%d players).' % (len(self.world.players), max_p)))
        old = self.world.players.get(r['id'])
        if old:
            old.session.leave_world()
            old.session.close()
        p = self.player = Player(self, r)
        p.gm = self.account['gm']
        stats.recompute(p)
        if p.hp <= 0:
            p.hp = max(1, p.max_hp // 2)
        self.world.enter(p)
        self.send(P.enter_world(P.player_record(r, p, DATA.role_template, int(time.time()))))
        log.info('%s enters map %d at %.0f,%.0f', p.name, p.map_id, p.x, p.y)

    def end_sale(self, pkt):
        """24704: take a character back from the auction (systems/auction.py)."""
        number = pkt.get('Q', 0x0C)
        self.send(Writer(24735).u64(number).u8(self.world.auction.role_back(self.account['id'], number)).build())
        self.send_roles()


SELECT = {24704: Session.end_sale, 20007: Session.choose_line, 1012: Session.enter, 1014: Session.create, 1016: Session.delete, 1173: Session.restore}


@on(1021)
def map_loaded(world, p, pkt):
    first = not p.ready and not p.greeted
    p.ready = True
    p.reported, p.move_time = True, time.monotonic()
    p.map.refresh(p)
    for q in p.map.players.values():
        if q is not p:
            q.map.refresh(q)
    p.send(P.attributes(p.eid, {k: v for k, v in p.attrs.items() if k < 1000}))
    if first:
        p.greeted = True
        world.emit('login', p)
        if motd := str(world.config.get('motd', '')).strip():
            from . import chat
            p.send(P.system_text(motd, ms=5000))
            p.send(chat.chat_packet(chat.SYSTEM, '', motd))
    world.emit('map', p)


@on(1184)
def moving(world, p, pkt):
    x, y, _ = pkt.get('3f', 0x10)
    p.reported = True
    move(world, p, x, y, False)


@on(1186)
def stopped(world, p, pkt):
    x, y, _ = pkt.get('3f', 0x10)
    move(world, p, x, y, True)


def move(world, p, x, y, stop):
    if p.vehicle and p.ready and 0 <= x < 330 and 0 <= y < 330:
        from .systems.guild_domain import drive
        return drive(world, p, x, y, stop)
    if not p.ready or p.led_by or not (0 <= x < 330 and 0 <= y < 330):       # led_by: walks behind the party leader
        return
    now = time.monotonic()
    dist = ((x - p.x) ** 2 + (y - p.y) ** 2) ** .5
    # The client reports about five times a second (P.report_moves). Whoever was silent for a while, because the line hung, may
    # have walked all that time; only what nobody can have walked is pulled back.
    p.move_credit = min(p.speed * MOVE_LAG, p.move_credit + (now - p.move_time) * p.speed * 1.4)
    p.move_time = now
    if p.dead or dist > p.move_credit + 1.5 or world.combat.flag(p, 'root'):
        if not p.dead and dist > .5:
            log.debug('%s pulled back from %.1f,%.1f to %.1f,%.1f (credit %.1f)', p.name, x, y, p.x, p.y, p.move_credit)
        for pkt in P.positions([P.place(p)]):
            p.send(pkt)
        return
    p.move_credit = max(0.0, p.move_credit - dist)
    p.face(x, y)
    p.x, p.y, p.moving = x, y, not stop
    if dist > .3:
        world.combat.interrupt(p)
    if p.auto:                             # the walk up to the target comes after the attack order; only leaving cancels it
        gap = p.distance(p.auto)
        if not stop and gap > p.auto_gap + .2:
            p.auto = None
        p.auto_gap = gap
    p.map.moves[p.eid] = P.stop_player(p) if stop else P.move_player(p)


@on(1042)
def hotkeys(world, p, pkt):
    v = pkt.get('102H', 0x0C)
    p.hotkeys = [v[i:i + 3] for i in range(0, 102, 3)]


RECORD = []            # fn(player, packet) -> the answer with the list of events, for characters in the world (systems/activities.py)


@on(21702)
def activity_record(world, p, pkt):
    """21703: server clock and a list kind (5 = no list). The client asks every frame until it is told the time."""
    if world and RECORD:
        return p.send(RECORD[0](p, pkt))
    t = time.localtime()
    p.send(Writer(21703).u8(t.tm_sec).u8(t.tm_min).u8(t.tm_hour).u8(t.tm_mday).u8(t.tm_mon).u8(t.tm_wday).u8(5).build())


@on(1018)
def leave(world, p, pkt):
    p.session.leave_world()
    p.session.close()


@on(1295)
def ping(world, p, pkt):
    """The client times the answer for the green / yellow / red connection lamp (0x5469E0)."""
    p.send(Writer(1296).build())


# The exit window counts down and then asks (0x73FAB0): 1308 back to the characters, 1306 {u8 realm line} to another realm. 1309 ends the
# world and shows the character screen (0x761510), 1307 does the same with the line that was chosen.
@on(1308)
def to_characters(world, p, pkt):
    s = p.session
    s.leave_world()
    s.send(Writer(1309).build())
    s.send_roles()


@on(1306)
def to_realm(world, p, pkt):
    s, line = p.session, pkt.get('B', 0x0C)
    s.leave_world()
    s.send(Writer(1307).u8(line).build())
    s.send_roles()


@on(20014)
def realms(world, p, pkt):
    p.send(P.line_list())


@on(1134, 1273, 20707)
def nothing(world, p, pkt):
    """1134: every 30 s from 0x7E7850, two counters of the scene; 1273: the player list of a battle was opened (0x707D40); 20707: client telemetry (CDragonTask 0x46DAB0). No answer is read."""
