"""PKWARE DCL explode (as used by MPQ compression 0x08). Table layout per the published blast format."""
def _canon(rep):
    ls = []
    for x in rep: ls += [x & 15]*((x >> 4)+1)
    cnt = [0]*16
    for l in ls: cnt[l] += 1
    off = [0]*16
    for i in range(1, 15): off[i+1] = off[i]+cnt[i]
    sym = [0]*len(ls)
    for i, l in enumerate(ls):
        if l: sym[off[l]] = i; off[l] += 1
    # flat table: code bits arrive LSB-first and inverted
    mx = max(ls); T = [None]*(1 << mx); code = first = index = 0
    for l in range(1, mx+1):
        for k in range(cnt[l]):
            c = first+k; r = 0
            for b in range(l): r |= (((c >> (l-1-b)) & 1) ^ 1) << b
            for hi in range(0, 1 << mx, 1 << l): T[r | hi] = (sym[index+k], l)
        index += cnt[l]; first = (first+cnt[l]) << 1
    return T, (1 << mx)-1
LIT = _canon([11,124,8,7,28,7,188,13,76,4,10,8,12,10,12,10,8,23,8,9,7,6,7,8,7,6,55,8,23,24,12,11,7,9,11,12,6,7,22,5,7,24,6,11,9,6,7,22,7,11,38,7,9,8,25,11,8,11,9,12,8,12,5,38,5,38,5,11,7,5,6,21,6,10,53,8,7,24,10,27,44,253,253,253,252,252,252,13,12,45,12,45,12,61,12,45,44,173])
LEN = _canon([2,35,36,53,38,23]); DST = _canon([2,20,53,230,247,151,248])
BASE = [3,2,4,5,6,7,8,9,10,12,16,24,40,72,136,264]; EXTRA = [0,0,0,0,0,0,0,0,1,2,3,4,5,6,7,8]
def explode(d):
    lit, dbits = d[0], d[1]
    if lit > 1 or not 4 <= dbits <= 6: raise ValueError('implode header')
    v = int.from_bytes(d[2:], 'little'); n = (len(d)-2)*8; p = 0; out = bytearray()
    (LT, LM), (NT, NM), (DT, DM) = LIT, LEN, DST
    # refill in 32-bit steps from bytes to avoid shifting one huge integer
    buf = d[2:]+b'\0'*8; bp = 0; acc = 0; nb = 0; frm = int.from_bytes
    while True:
        if nb < 32: acc |= frm(buf[bp:bp+4], 'little') << nb; bp += 4; nb += 32
        if bp > len(buf)+8: raise ValueError('implode overrun')
        if acc & 1:
            s, l = NT[(acc >> 1) & NM]; acc >>= 1+l; nb -= 1+l
            e = EXTRA[s]; ln = BASE[s]+(acc & ((1 << e)-1)); acc >>= e; nb -= e
            if ln == 519: return bytes(out)
            if nb < 32: acc |= frm(buf[bp:bp+4], 'little') << nb; bp += 4; nb += 32
            s, l = DT[acc & DM]; acc >>= l; nb -= l
            k = 2 if ln == 2 else dbits
            dist = (s << k)+(acc & ((1 << k)-1))+1; acc >>= k; nb -= k
            q = len(out)-dist
            if q < 0: raise ValueError('implode distance')
            if dist >= ln: out += out[q:q+ln]
            else:
                for i in range(ln): out.append(out[q+i])
        else:
            acc >>= 1; nb -= 1
            if lit: s, l = LT[acc & LM]; out.append(s); acc >>= l; nb -= l
            else: out.append(acc & 255); acc >>= 8; nb -= 8
