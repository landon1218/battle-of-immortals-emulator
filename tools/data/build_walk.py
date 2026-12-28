"""Export the 'walk' grid of every map as zlib(512*512 bytes) -> server/data/walk/<mapid>.z"""
import sys, os, struct, zlib, collections
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sqp import Sqp
A = None
def init(p):
    global A; A = Sqp(p)
def job(x):
    mid, name, out = x; f = os.path.join(out, '%s.z' % mid)
    try:
        if len(zlib.decompress(open(f, 'rb').read())) == 512*512: return mid, 'ok', None
    except (OSError, zlib.error): pass
    i = A.find('../Data/World/%s.map' % name)
    if i is None: return mid, 'missing', None
    b = A.read(i); o = b.find(b'walk\x14\x00\x04\x00tex0')
    if o < 0: return mid, 'nowalk', None
    fmt, w, h = struct.unpack_from('<III', b, o+16)
    if (fmt, w, h) != (0x29, 512, 512): return mid, 'dim %r' % ((fmt, w, h),), None
    g = b[o+28:o+28+w*h]
    open(f+'.tmp', 'wb').write(zlib.compress(g, 9)); os.replace(f+'.tmp', f); return mid, 'ok', collections.Counter(g)
if __name__ == '__main__':
    rows = [l.split('\t') for l in open(sys.argv[2], encoding='utf-8')]; st = collections.Counter(); v = collections.Counter()
    with ProcessPoolExecutor(8, initializer=init, initargs=(sys.argv[1],)) as ex:
        for mid, s, c in ex.map(job, [(r[0], r[2], sys.argv[3]) for r in rows], chunksize=4):
            st[s] += 1; v.update(c or {})
            if s != 'ok': print(mid, s)
    print(st, v.most_common(12))
