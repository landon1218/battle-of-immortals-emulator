"""Battle of the Immortals slk.dat reader.

table := char name[260]; u32 data_offset; u32 datasize; u32 rows; u32 cols; u32 end_offset; data
data  := u32 rows; rows * cols * (u32 | u16 len, bytes[len] incl. NUL)
Offsets are absolute file offsets.
Column types are not stored; infer() finds the unique layout that consumes the data exactly.
"""
import struct, sys, os, json

def tables(d):
    o = 0
    while o + 280 <= len(d):
        name = d[o:o+260].split(b'\0')[0].decode('latin1')
        hdr, size, rows, cols, total = struct.unpack_from('<5I', d, o+260)
        if hdr != o + 280 or total != hdr + size: raise ValueError('table header at %#x %r %r' % (o, name, (hdr, size, rows, cols, total)))
        yield name, rows, cols, d[hdr:total]; o = total
    if o != len(d): raise ValueError('trailing %d bytes' % (len(d)-o))

def getstr(b, o):
    if o + 2 > len(b): return None
    n = struct.unpack_from('<H', b, o)[0]
    if n == 0 or o+2+n > len(b) or b[o+1+n] != 0: return None
    s = b[o+2:o+1+n]
    if b'\0' in s: return None
    return s, o+2+n

def infer(b, rows, cols):
    """Depth-first over column types on row 0, each candidate verified against all rows."""
    sys.setrecursionlimit(10000); budget = [400000]
    def check(t):
        o = 4
        for r in range(rows):
            for c in t:
                if c == 's':
                    g = getstr(b, o)
                    if g is None: return r
                    o = g[1]
                else:
                    o += 4
                    if o > len(b): return r
        return rows if o == len(b) else rows-1
    best = ['', -1]
    def text(s): return all(x >= 0x20 or x in (9, 10, 13) for x in s)
    def go(o, t):
        budget[0] -= 1
        if budget[0] < 0: return None
        if len(t) == cols:
            k = check(t)
            if k > best[1]: best[:] = [t, k]
            return t if k == rows else None
        g = getstr(b, o)
        opts = []
        if g and text(g[0]): opts.append(('s', g[1]))
        if o+4 <= len(b): opts.append(('i', o+4))
        if g and len(g[0]) == 0: opts.reverse()      # u16 1,0 is ambiguous: try int first
        for k, n in opts:
            r = go(n, t+k)
            if r: return r
    return go(4, ''), best

def rows_of(b, rows, t):
    o = 4
    for _ in range(rows):
        out = []
        for c in t:
            if c == 's': s, o = getstr(b, o); out.append(s.decode('gb18030', 'replace'))
            else: out.append(struct.unpack_from('<i', b, o)[0]); o += 4
        yield out

if __name__ == '__main__':
    d = open(sys.argv[1], 'rb').read(); outdir = sys.argv[2]; os.makedirs(outdir, exist_ok=True); schema = {}
    for name, rows, cols, b in tables(d):
        t, best = infer(b, rows, cols) if rows else ('', None)
        schema[name] = {'rows': rows, 'cols': cols, 'types': t}
        print('%-24s rows %-6d cols %-4d %s' % (name, rows, cols, (t or 'FAILED best=%s' % (best,))[:150]))
        if t:
            with open(os.path.join(outdir, name[:-4]+'.tsv'), 'w', encoding='utf-8') as f:
                for r in rows_of(b, rows, t): f.write('\t'.join(str(x).replace('\t', ' ').replace('\n', '\\n').replace('\r', '') for x in r)+'\n')
    json.dump(schema, open(os.path.join(outdir, '_schema.json'), 'w'), indent=1)
