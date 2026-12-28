"""Transport cipher, packet framing and packet builders. Layouts: docs/PROTOCOL.md."""
import operator
import struct
from itertools import accumulate

KEY = 0xCD
HEADER = struct.Struct('<IIHBB')   # total length, entity id, opcode, byte, byte
MAX_PACKET = 0x100000


class XorChain:
    """c = p ^ k; k = p. One instance per direction, state runs for the whole connection."""

    def __init__(self, key=KEY):
        self.key = key

    def encode(self, data):
        if not data:
            return b''
        prev = bytes([self.key]) + data[:-1]
        self.key = data[-1]
        return (int.from_bytes(data, 'little') ^ int.from_bytes(prev, 'little')).to_bytes(len(data), 'little')

    def decode(self, data):
        if not data:
            return b''
        out = bytes(accumulate(data, operator.xor, initial=self.key))[1:]
        self.key = out[-1]
        return out


class ProtocolError(Exception):
    pass


class Framer:
    """Reassembles packets from decoded bytes."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        while len(self.buf) >= 12:
            n = struct.unpack_from('<I', self.buf)[0]
            if not 12 <= n <= MAX_PACKET:
                raise ProtocolError('bad packet length %d' % n)
            if len(self.buf) < n:
                return
            pkt = bytes(self.buf[:n])
            del self.buf[:n]
            yield Packet(pkt)


class Packet:
    """A received packet. Offsets are from the packet start, as in the docs."""
    __slots__ = ('raw', 'eid', 'op')

    def __init__(self, raw):
        self.raw = raw
        _, self.eid, self.op, _, _ = HEADER.unpack_from(raw)

    def __len__(self):
        return len(self.raw)

    def get(self, fmt, off):
        """Unpack little-endian fields at off; raises ProtocolError when the packet is too short."""
        try:
            v = struct.unpack_from('<' + fmt, self.raw, off)
        except struct.error:
            raise ProtocolError('opcode %d too short (%d bytes)' % (self.op, len(self.raw))) from None
        return v[0] if len(v) == 1 else v

    def cstr(self, off, size=None):
        end = len(self.raw) if size is None else min(len(self.raw), off + size)
        return decode_text(self.raw[off:end].split(b'\0', 1)[0])

    def reader(self, off=12):
        return Reader(self.raw, off)


def decode_text(b):
    try:
        return b.decode('gbk')
    except UnicodeDecodeError:
        return b.decode('latin-1')


def encode_text(s, limit=None):
    b = s.encode('gbk', 'replace')
    if limit is not None and len(b) > limit:
        b = b[:limit].decode('gbk', 'ignore').encode('gbk')
    return b


class Reader:
    """CDynamicPacket reader (client writes with 0x401610)."""

    def __init__(self, raw, off=12):
        self.raw, self.off = raw, off

    def _n(self, fmt, n):
        if self.off + n > len(self.raw):
            raise ProtocolError('stream underrun')
        v = struct.unpack_from(fmt, self.raw, self.off)[0]
        self.off += n
        return v

    def u8(self): return self._n('<B', 1)
    def u16(self): return self._n('<H', 2)
    def u32(self): return self._n('<I', 4)
    def i32(self): return self._n('<i', 4)
    def u64(self): return self._n('<Q', 8)
    def f32(self): return self._n('<f', 4)

    def raw_bytes(self, n):
        if self.off + n > len(self.raw):
            raise ProtocolError('stream underrun')
        v = self.raw[self.off:self.off + n]
        self.off += n
        return v

    def string(self):
        return decode_text(self.raw_bytes(self.u16()).split(b'\0', 1)[0])


class Writer:
    """Builds a packet body; fixed structs and streams use the same primitives."""

    def __init__(self, op, eid=0, b10=0):
        self.op, self.eid, self.b10 = op, eid, b10
        self.parts = []

    def put(self, fmt, *v):
        self.parts.append(struct.pack('<' + fmt, *v))
        return self

    def u8(self, v): return self.put('B', v & 0xff)
    def i8(self, v): return self.put('b', v)
    def u16(self, v): return self.put('H', v & 0xffff)
    def u32(self, v): return self.put('I', v & 0xffffffff)
    def i32(self, v): return self.put('i', v)
    def u64(self, v): return self.put('Q', v & 0xffffffffffffffff)
    def i64(self, v): return self.put('q', v)
    def f32(self, *v): return self.put('%df' % len(v), *v)

    def raw(self, b):
        self.parts.append(bytes(b))
        return self

    def string(self, s, limit=0xfffe):
        """u16 length including the NUL, then the bytes."""
        b = encode_text(s, limit) + b'\0'
        return self.put('H', len(b)).raw(b)

    def fixed(self, s, size):
        """NUL-padded char array that always keeps a terminator."""
        return self.raw(encode_text(s, size - 1).ljust(size, b'\0'))

    def build(self):
        body = b''.join(self.parts)
        return HEADER.pack(12 + len(body), self.eid & 0xffffffff, self.op, self.b10, 0) + body
