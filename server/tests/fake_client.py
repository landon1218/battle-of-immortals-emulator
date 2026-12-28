"""A scripted client for tests: speaks the real cipher, framing and GNET login over TCP."""
import asyncio
import hashlib
import hmac
import logging
import os
import struct
import sys
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from boi import attrs as A, gnet                               # noqa: E402
from boi.wire import Framer, Writer, XorChain                  # noqa: E402

CONFIG = {'host': '127.0.0.1', 'ports': [0], 'database': ':memory:', 'open_login': True, 'exp_rate': 1.0, 'web_port': 0}


async def start_server(**config):
    from main import Server
    srv = Server({**CONFIG, **config})
    await srv.start()
    srv.port = srv.listeners[0].sockets[0].getsockname()[1]
    return srv


class FakeClient:
    def __init__(self, name='tester', password='pw'):
        self.name, self.password = name, password
        self.rx, self.tx, self.framer = XorChain(), XorChain(), Framer()
        self.log, self.mark = [], 0            # every packet received; expect() searches from mark
        self.eid = 0
        self.seen = {}                         # entity id -> dict of what 1046/1047 told us
        self.attrs, self.bags, self.pos = {}, {}, None

    async def connect(self, port):
        self.reader, self.writer = await asyncio.open_connection('127.0.0.1', port)
        self.task = asyncio.create_task(self.pump())

    async def pump(self):
        try:
            while data := await self.reader.read(65536):
                for p in self.framer.feed(self.rx.decode(data)):
                    self.track(p)
                    self.log.append(p)
        except (ConnectionError, asyncio.CancelledError):
            pass

    def track(self, p):
        if p.op == 1046 or p.op == 1047:
            r = p.reader()
            flags, name = r.u16(), r.string()
            e = {'flags': flags, 'name': name, 'x': r.f32(), 'y': r.f32()}
            r.raw_bytes(16)
            if flags & 0x28:
                e['level'], e['hp'], e['max_hp'] = r.u8(), r.u32(), r.u32()
                r.raw_bytes(18)
            if not flags & 0x20:
                e['id'] = r.u32()
            self.seen[p.eid] = e
        elif p.op == 1019:
            for i in range(p.get('H', 12)):
                self.seen.pop(p.get('I', 14 + 4 * i), None)
        elif p.op == 1041:
            into = self.attrs if p.eid == self.eid else self.seen.setdefault(p.eid, {}).setdefault('attrs', {})
            for i in range(p.get('i', 12)):
                k, v = p.get('Hq', 16 + 10 * i)
                into[k] = v
        elif p.op == 17004:
            for i in range(p.get('H', 14)):
                b, s, iid, n, guid = p.get('BBIBQ', 16 + 0x9F * i)
                if iid == 0xFFFFFFFF:
                    self.bags.pop((b, s), None)
                else:
                    self.bags[b, s] = (iid, n, guid)
        elif p.op == 1020:
            self.pos = p.get('ff', 0x15)
            self.map = p.get('I', 0x0C)
            self.seen = {}
        elif p.op == 1156:
            self.record = zlib.decompress(p.raw[12:])
            self.eid = struct.unpack_from('<I', self.record, 0x16)[0]
            self.map, *self.pos = struct.unpack_from('<Hff', self.record, 0x9FF)

    def send(self, op, fmt='', *v, raw=b''):
        w = Writer(op, self.eid)
        if fmt:
            w.put(fmt, *v)
        self.writer.write(self.tx.encode(w.raw(raw).build()))

    async def expect(self, op, test=None, timeout=5.0):
        """First unread packet with this opcode (that passes the test)."""
        end = asyncio.get_running_loop().time() + timeout
        i = self.mark
        while True:
            while i < len(self.log):
                p = self.log[i]
                i += 1
                if p.op == op and (test is None or test(p)):
                    self.mark = i
                    return p
            if asyncio.get_running_loop().time() > end:
                raise AssertionError('no packet %d; got %s' % (op, [q.op for q in self.log[self.mark:]][:40]))
            await asyncio.sleep(.01)

    async def quiet(self, seconds=.15):
        await asyncio.sleep(seconds)

    def got(self, op):
        return [p for p in self.log[self.mark:] if p.op == op]

    def forget(self):
        self.mark = len(self.log)

    # -- scripted steps
    async def login(self, port):
        await self.connect(port)
        ch = await self.expect(20002)
        nonce = gnet.parse(ch)[1].octets()
        name = self.name.lower()                        # the real client sends and hashes the name in lower case
        key = hashlib.md5((name + self.password).encode()).digest()
        resp = hmac.new(key, nonce, 'md5').digest()
        self.gnet(gnet.RESPONSE, gnet.octets(name.encode()) + gnet.octets(bytes(54)) + gnet.octets(resp) + struct.pack('>I', 0))
        answer = gnet.parse(await self.expect(20002))
        if answer[0] != gnet.KEYEXCHANGE:
            raise PermissionError(answer[1].u32())
        self.gnet(gnet.KEYEXCHANGE, gnet.octets(os.urandom(16)) + b'\0')
        lines = await self.expect(20006)
        self.send(20007, 'H', lines.get('H', 12))
        await self.expect(1307)
        return await self.expect(1285)

    def gnet(self, kind, body):
        self.writer.write(self.tx.encode(gnet.message(kind, body)))

    async def create(self, name, profession=1, sex=0):
        self.send(1014, 'H', 0, raw=struct.pack('<I15sBB4II', 0, name.encode(), profession, sex, 1, 2, 3, 4, 0) + bytes(40))
        p = await self.expect(1015)
        code = p.get('H', 12)
        return code, p.get('I', 18)

    async def enter(self, role):
        self.send(1012, 'BII', 0, role, 0)
        await self.expect(1156)
        await self.loaded()

    async def loaded(self):
        self.send(1021, raw=bytes(6))
        await self.expect(1041)

    async def play(self, port, role_name, profession=1, sex=0):
        await self.login(port)
        code, rid = await self.create(role_name, profession, sex)
        assert code == 0, code
        await self.enter(rid)
        return self

    def walk(self, x, y, stop=True):
        self.pos = (x, y)
        self.send(1186 if stop else 1184, 'I3f', 0, x, y, 0.0, raw=b'' if stop else b'\0\0')

    def npc(self, npc_id):
        return next(i for i, e in self.seen.items() if e.get('id') == npc_id and not e['flags'] & 8)

    def close(self):
        self.task.cancel()
        self.writer.close()


def place(srv, client, x, y, map_id=None):
    """Tests move characters directly instead of walking for minutes."""
    p = srv.world.players[client.eid]
    if map_id is not None and map_id != p.map_id:
        srv.world.teleport(p, map_id, x, y)
    else:
        p.x, p.y = p.map.grid.nearest_free(x, y)
        p.map.refresh(p)
    return p


def give_levels(srv, client, level):
    p = srv.world.players[client.eid]
    p.attrs[A.LEVEL] = level
    srv.world.combat.changed(p)
    p.hp, p.mp = p.max_hp, p.max_mp
    return p


class _Errors(logging.Handler):
    """Collects tracebacks of server handlers so a test cannot pass over them."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.WARNING)
        asyncio.get_running_loop().set_debug(False)
        self.errors = _Errors()
        logging.getLogger().addHandler(self.errors)
        self.srv = await start_server()
        self.world = self.srv.world
        self.clients = []

    async def asyncTearDown(self):
        for c in self.clients:
            c.close()
        await self.srv.stop()
        logging.getLogger().removeHandler(self.errors)
        self.assertEqual(self.errors.lines, [], 'server logged errors')

    async def player(self, name, profession=1, sex=0):
        c = FakeClient(name.lower())
        self.clients.append(c)
        await c.play(self.srv.port, name, profession, sex)
        c.p = self.world.players[c.eid]
        return c

    async def beside(self, c, npc_id):
        """Put a client next to an NPC, changing maps when needed. -> the NPC's entity id"""
        from boi.data import DATA
        n = DATA.npcs[npc_id]
        await self.go(c, n.x + 1, n.y, n.map)
        return c.npc(npc_id)

    async def go(self, c, x, y, map_id):
        changed = c.map != map_id
        place(self.srv, c, x, y, map_id)
        if changed:
            await c.expect(1020)
            await c.loaded()
        await c.quiet(.05)
