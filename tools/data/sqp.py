"""SQP archive reader (Blizzard MPQ v0 with a reordered 32-byte header).
usage: sqp.py ARCHIVE info | list | extract OUTDIR [substring]"""
import struct, sys, os, zlib, bz2
import array
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from explode import explode
M = 0xffffffff
CT = [0]*0x500
def _init():
    s = 0x100001
    for i in range(256):
        for j in range(5):
            s = (s*125+3) % 0x2aaaab; a = (s & 0xffff) << 16
            s = (s*125+3) % 0x2aaaab; CT[i+j*256] = a | (s & 0xffff)
_init()
def hs(name, t):
    a, b = 0x7fed7fed, 0xeeeeeeee
    for c in name.upper().replace('\\', '/').encode('gbk'):
        a = CT[(t << 8)+c] ^ ((a+b) & M); b = (c+a+b+(b << 5)+3) & M
    return a
def dec(b, k):
    n = len(b)//4; v = array.array('I', b[:n*4]); s = 0xeeeeeeee
    for i in range(n):
        s = (s+CT[0x400+(k & 255)]) & M; x = v[i] ^ ((k+s) & M)
        k = ((((~k) << 21)+0x11111111) | (k >> 11)) & M; s = (x+s+(s << 5)+3) & M; v[i] = x
    return v.tobytes()+b[n*4:]
class Sqp:
    def __init__(s, p):
        s.f = open(p, 'rb'); h = s.f.read(32)
        s.magic, s.hl, s.size, s.ho, s.bo, s.hn, s.bn, s.ver, s.sh = struct.unpack('<4s6IHH', h)
        if s.magic != b'MPQ\x1a': raise ValueError('magic')
        s.sec = 512 << s.sh
        s.f.seek(s.ho); s.H = list(struct.iter_unpack('<4I', dec(s.f.read(16*s.hn), hs('(hash table)', 3))))
        s.f.seek(s.bo); s.B = list(struct.iter_unpack('<4I', dec(s.f.read(16*s.bn), hs('(block table)', 3))))
    def find(s, n):
        i = hs(n, 0) & (s.hn-1); a, b = hs(n, 1), hs(n, 2)
        for k in range(s.hn):
            e = s.H[(i+k) % s.hn]   # locale, block, hashA, hashB
            if e[1] == M: return None
            if {e[2], e[3]} == {a, b} and e[1] < s.bn: return e[1]
    def inflate(s, d, want, fl):
        if len(d) >= want: return d
        if fl & 0x200:
            t, d = d[0], d[1:]
            if t & 0x10: d = bz2.decompress(d); t &= ~0x10
            if t & 0x02: d = zlib.decompress(d); t &= ~2
            if t & 0x08: d = explode(d); t &= ~8
            if t: raise ValueError('compression %#x' % t)
            return d
        return explode(d)
    def read(s, bi, name=None):
        off, fl, cs, fs = s.B[bi]
        if not fs: return b''
        key = None
        if fl & 0x10000:
            if name is None: raise ValueError('encrypted, need name')
            key = hs(name.replace('\\', '/').split('/')[-1], 3)
            if fl & 0x20000: key = ((key+off) ^ fs) & M
        s.f.seek(off); d = s.f.read(cs)
        if fl & 0x1000000: return s.inflate(dec(d, key) if key is not None else d, fs, fl)
        n = (fs+s.sec-1)//s.sec
        if fl & 0x300:
            t = d[:4*(n+1)]; t = dec(t, (key-1) & M) if key is not None else t; o = struct.unpack('<%dI' % (n+1), t)
        else: o = [min(i*s.sec, fs) for i in range(n+1)]
        out = []
        for i in range(n):
            c = d[o[i]:o[i+1]]
            if key is not None: c = dec(c, (key+i) & M)
            out.append(s.inflate(c, min(s.sec, fs-i*s.sec), fl) if fl & 0x300 else c)
        return b''.join(out)
    def names(s):
        i = s.find('(listfile)')
        if i is None: return []
        return [x for x in s.read(i, '(listfile)').decode('gbk', 'replace').replace('\r', '\n').replace(';', '\n').split('\n') if x]
if __name__ == '__main__':
    a = Sqp(sys.argv[1]); cmd = sys.argv[2]
    if cmd == 'info':
        import collections
        print('size %#x hash %#x/%d block %#x/%d ver %d sector %d' % (a.size, a.ho, a.hn, a.bo, a.bn, a.ver, a.sec))
        print('flags', collections.Counter(hex(b[1]) for b in a.B).most_common(8)); print('first blocks', a.B[:3])
        n = a.names(); print('listfile', len(n), n[:12])
    elif cmd == 'list':
        for n in a.names(): print(n)
    elif cmd == 'extract':
        out = os.path.abspath(sys.argv[3]); sub = sys.argv[4].lower() if len(sys.argv) > 4 else ''; ok = bad = 0
        for n in a.names():
            if sub not in n.lower(): continue
            i = a.find(n)
            if i is None: bad += 1; continue
            p = os.path.abspath(os.path.join(out, *[q for q in n.replace('/', '\\').split('\\') if q not in ('', '..', '.')]))
            if not p.startswith(out+os.sep): continue
            try: b = a.read(i, n)
            except Exception as e: bad += 1; print('ERR', n, e) if bad < 10 else None; continue
            os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'wb').write(b); ok += 1
        print('extracted', ok, 'failed', bad)
