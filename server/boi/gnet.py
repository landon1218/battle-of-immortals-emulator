"""GNET login messages carried inside opcode 20002. Integers are big endian."""
import hashlib
import hmac
import struct

from .wire import ProtocolError, Writer

OPCODE = 20002
CHALLENGE, KEYEXCHANGE, RESPONSE, ERROR = 1, 2, 3, 22
VERSION = 0x4E092221


def compact(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return struct.pack('>H', n | 0x8000)
    if n < 0x20000000:
        return struct.pack('>I', n | 0xC0000000)
    return b'\xe0' + struct.pack('>I', n)


class GnetReader:
    def __init__(self, b):
        self.b, self.o = b, 0

    def take(self, n):
        if self.o + n > len(self.b):
            raise ProtocolError('gnet underrun')
        v = self.b[self.o:self.o + n]
        self.o += n
        return v

    def compact(self):
        c = self.take(1)[0]
        if c < 0x80:
            return c
        if c < 0xC0:
            return (c & 0x3F) << 8 | self.take(1)[0]
        if c < 0xE0:
            return (c & 0x1F) << 24 | int.from_bytes(self.take(3), 'big')
        return int.from_bytes(self.take(4), 'big')

    def octets(self): return self.take(self.compact())
    def u8(self): return self.take(1)[0]
    def u32(self): return int.from_bytes(self.take(4), 'big')


def octets(b):
    return compact(len(b)) + b


def message(kind, payload):
    return Writer(OPCODE).raw(compact(kind)).raw(octets(payload)).build()


def parse(pkt):
    """-> (type, GnetReader over the payload)"""
    r = GnetReader(pkt.raw[12:])
    kind = r.compact()
    return kind, GnetReader(r.octets())


def challenge(nonce):
    return message(CHALLENGE, octets(nonce) + struct.pack('>I', VERSION))


def key_exchange(nonce):
    return message(KEYEXCHANGE, octets(nonce) + b'\0')


def error(code):
    return message(ERROR, struct.pack('>I', code))


def account_key(username, password):
    """What the database stores: MD5(username + password), the HMAC key of login type 0.
    The client lowercases the account name before it hashes it; the password keeps its case."""
    return hashlib.md5(username.lower().encode('gbk') + password.encode('gbk')).digest()


def check_response(key, nonce, response):
    return hmac.compare_digest(hmac.new(key, nonce, 'md5').digest(), response)
