"""Decrypt XOR-protected text files from Other.sqp (key: 20-byte GBK phrase)."""
import sys, os, collections, re
KEY = '当我爱上神明的那一刻'.encode('gbk')
def dec(b):
    if b[:2] == b'\xff\xfe' or b[:1] == b'[': return b
    n = len(b); k = (KEY*(n//20+1))[:n]
    return (int.from_bytes(b, 'little') ^ int.from_bytes(k, 'little')).to_bytes(n, 'little')
def text(b):
    if b[:2] == b'\xff\xfe': return b[2:].decode('utf-16le', 'replace')
    return b.decode('gb18030', 'replace')
if __name__ == '__main__':
    src, out = sys.argv[1:3]; os.makedirs(out, exist_ok=True); kinds = collections.Counter(); keys = collections.Counter()
    for f in sorted(os.listdir(src)):
        t = text(dec(open(os.path.join(src, f), 'rb').read())); k = 'def' if '[Accept' in t[:400] else 'txt' if t.startswith('[') else 'other'
        kinds[k] += 1; keys.update(re.findall(r'(?m)^\[(\w+)\]', t)) if k == 'def' else None
        open(os.path.join(out, f[:-4]+'.'+k), 'w', encoding='utf-8', newline='\n').write(t.replace('\r\n', '\n'))
    print(kinds); print(len(keys), sorted(keys.items(), key=lambda x: -x[1]))
